#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_LAB：把 4 个关键修复变量做成运行时 debugfs 开关 + 补 resume 采样点。

依据：刷机实验决策报告（2026-12-18）。目的：一次刷机跑完整 A/B 矩阵，
无需反复重编译。所有开关默认设为当前实测值(1)，不影响正常开机；
默认 skip_teardown 仍=1（本补丁不碰 skip，走真实路径由实验时手工置 0）。

== 注册到 /sys/kernel/debug/s3pro_lab/ ==
  s3pro_vmcmd_clr   (默认1) 0=不清 VM_CMD_CON（看 SLEEP IN 是否滞留）
  s3pro_lcm_early   (默认1) 0=回原厂位置(path_stop 后发 sleep)
  s3pro_mipitx_fix  (默认1) 0=不恢复 video 态
  s3pro_start_fix   (默认1) 0=不补 DSI_Start
  （skip_teardown 和 cmd_mode_init 是已有节点，本补丁不动）

== 采样点 ==
  复用 s3pro_dsi_regs(tag)，在 resume 的 power_on 后 / lcm_resume 前后 /
  trigger 后各插一次；s3pro_dsi_regs 的 tag 打印带 jiffies（本补丁给 tag 加时间戳）。

必须在以下补丁之后运行（改它们注入的代码）：
  disp_debug / dsi_start_fix / config_mipitx_fix / resume_rdma_fb / video_kick
用法: python patch_s3pro_lab.py <内核树根> [--dry-run]
"""

import os
import sys

MARK = "S3PRO_LAB"

# ---------------- ddp_dsi.c ----------------
DS_INC_OLD = "#include <linux/mutex.h>"
DS_INC_NEW = "#include <linux/mutex.h>\n#include <linux/debugfs.h>   /* S3PRO_LAB */"

# 开关定义 + debugfs 初始化：插在 s3pro_dsi_regs 函数定义之前
DS_DEF_ANCHOR = "void s3pro_dsi_regs(const char *tag)"
DS_DEF_NEW = """/* S3PRO_LAB: 运行时实验开关（默认=当前实测值，不影响正常开机）*/
u32 s3pro_vmcmd_clr = 1;
u32 s3pro_mipitx_fix = 1;
u32 s3pro_start_fix = 1;
extern int s3pro_cmd_mode_init;   /* disp_debug 定义于本文件, 用 int */
extern u32 s3pro_lcm_suspend_early;
static struct dentry *s3pro_lab_dent;

static void s3pro_lab_init_once(void)
{
\tif (IS_ERR_OR_NULL(s3pro_lab_dent)) {
\t\tpr_alert("[S3PRO_LAB_DSI] runtime A/B switches ready\\n");
\t\ts3pro_lab_dent = debugfs_create_dir("s3pro_lab", NULL);
\t\tdebugfs_create_u32("s3pro_vmcmd_clr", 0644, s3pro_lab_dent, &s3pro_vmcmd_clr);
\t\tdebugfs_create_u32("s3pro_mipitx_fix", 0644, s3pro_lab_dent, &s3pro_mipitx_fix);
\t\tdebugfs_create_u32("s3pro_start_fix", 0644, s3pro_lab_dent, &s3pro_start_fix);
\t\tdebugfs_create_u32("s3pro_cmd_mode_init", 0644, s3pro_lab_dent,
\t\t\t\t   (u32 *)&s3pro_cmd_mode_init);
\t\tdebugfs_create_u32("s3pro_lcm_early", 0644, s3pro_lab_dent, &s3pro_lcm_suspend_early);
\t}
}

void s3pro_dsi_regs(const char *tag)"""

# VM_CMD_CLR：在复合语句块前加 if
VM_ANCHOR = "\t{\n\t\tint s3pro_i;\n\t\tfor (s3pro_i = 0; s3pro_i < 2; s3pro_i++) {"
VM_NEW = "\tif (s3pro_vmcmd_clr) {\n\t\tint s3pro_i;\n\t\tfor (s3pro_i = 0; s3pro_i < 2; s3pro_i++) {"

# MIPITX_FIX：在恢复块前加 if
MIPI_ANCHOR = ("\t\t{\n\t\t\tunsigned s3pro_i = 0;\n"
               "\t\t\tfor (s3pro_i = DSI_MODULE_BEGIN(module);")
MIPI_NEW = ("\t\tif (s3pro_mipitx_fix) {\n\t\t\tunsigned s3pro_i = 0;\n"
            "\t\t\tfor (s3pro_i = DSI_MODULE_BEGIN(module);")

# DSI_START_FIX：单句包 if
START_ANCHOR = "\tDSI_Start(module, cmdq);\n\n\treturn 0;\n}\n\nint ddp_dsi_stop"
START_NEW = "\tif (s3pro_start_fix)\n\t\tDSI_Start(module, cmdq);\n\n\treturn 0;\n}\n\nint ddp_dsi_stop"

# 调用 init_once：挂在 ddp_dsi_init 开头（开机必走，避免 unused-function -Werror）
DS_INIT_OLD = ("int ddp_dsi_init(DISP_MODULE_ENUM module, void *cmdq)\n"
               "{\n"
               "\tDSI_STATUS ret = DSI_STATUS_OK;\n"
               "\tint i = 0;\n"
               "\n"
               "\tDISPFUNC();")
DS_INIT_NEW = ("static void s3pro_lab_init_once(void);  /* S3PRO_LAB 前向声明 */\n"
               "int ddp_dsi_init(DISP_MODULE_ENUM module, void *cmdq)\n"
               "{\n"
               "\tDSI_STATUS ret = DSI_STATUS_OK;\n"
               "\tint i = 0;\n"
               "\n"
               "\tDISPFUNC();\n"
               "\ts3pro_lab_init_once();  /* S3PRO_LAB */")

# ---------------- primary_display.c ----------------
# s3pro_lcm_suspend_early 从 static 改成全局（供 ddp_dsi.c debugfs 引用）
PD_EARLY_OLD = "static u32 s3pro_lcm_suspend_early = 0;"
PD_EARLY_NEW = "u32 s3pro_lcm_suspend_early = 0;   /* S3PRO_LAB: 供 debugfs 引用 */"

# resume 采样点：4 处插 s3pro_dsi_regs("resume_xxx")
PD_S1_OLD = "\tdpmgr_path_power_on(pgc->dpmgr_handle, CMDQ_DISABLE);\n"
PD_S1_NEW = ("\tdpmgr_path_power_on(pgc->dpmgr_handle, CMDQ_DISABLE);\n"
             "\ts3pro_dsi_regs(\"r1_poweron\");  /* S3PRO_LAB 采样1: power_on 后 */\n")

PD_S2_OLD = "\tdisp_lcm_resume(pgc->plcm);\n"
# 注意 disp_lcm_resume(pgc->plcm) 出现多次（正常推表 + re-push 二次推表），只在第一处前后加
# 用带上下文的锚点（call lcm_resume 打印之后那处）
PD_S2_CTX_OLD = ('\tDISPMSG("S3PRO_DBG resume: call lcm_resume, state=%d\\n", pgc->state);\n'
                 '\t/* S3PRO_CMDMODE')
PD_S2_CTX_NEW = ('\ts3pro_dsi_regs("r2_pre_lcmresume");  /* S3PRO_LAB 采样2: lcm_resume 前 */\n'
                 '\tDISPMSG("S3PRO_DBG resume: call lcm_resume, state=%d\\n", pgc->state);\n'
                 '\t/* S3PRO_CMDMODE')

PD_S3_CTX_OLD = ('\tDISPMSG("S3PRO_DBG resume: lcm_resume returned\\n");\n')
PD_S3_CTX_NEW = ('\tDISPMSG("S3PRO_DBG resume: lcm_resume returned\\n");\n'
                 '\ts3pro_dsi_regs("r3_post_lcmresume");  /* S3PRO_LAB 采样3: lcm_resume 后 */\n')

# 采样4 锚点必须用 resume 内独有上下文。
# 2026-12-18 修复：旧锚点只有两 tab 的 dpmgr_path_trigger，
# 第一处匹配落在 video_kick 的 s3pro_vk_dump_state()（它注释"照抄 resume"也用两 tab），
# 导致采样4 插进 debugfs 函数而非 resume。改为带 video_mode 分支的唯一上下文。
PD_S4_CTX_OLD = (
    '\tif (primary_display_is_video_mode()) {\n'
    '\t\tMMProfileLogEx(ddp_mmp_get_events()->primary_resume, MMProfileFlagPulse, 1, 7);\n'
    '\t\t/* for video mode, we need to force trigger here */\n'
    '\t\t/* for cmd mode, just set DPREC_EVENT_CMDQ_SET_EVENT_ALLOW when trigger loop start */\n'
    '\t\tdpmgr_path_trigger(pgc->dpmgr_handle, NULL, CMDQ_DISABLE);\n'
)
PD_S4_CTX_NEW = (
    '\tif (primary_display_is_video_mode()) {\n'
    '\t\tMMProfileLogEx(ddp_mmp_get_events()->primary_resume, MMProfileFlagPulse, 1, 7);\n'
    '\t\t/* for video mode, we need to force trigger here */\n'
    '\t\t/* for cmd mode, just set DPREC_EVENT_CMDQ_SET_EVENT_ALLOW when trigger loop start */\n'
    '\t\tdpmgr_path_trigger(pgc->dpmgr_handle, NULL, CMDQ_DISABLE);\n'
    '\t\ts3pro_dsi_regs("r4_post_trigger");  /* S3PRO_LAB 采样4: trigger 后 */\n'
)


def brace_balance(s):
    depth = 0
    in_str = False
    esc = False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
    return depth


def apply_one(path, pairs, label):
    t = open(path, encoding="utf-8", errors="surrogateescape").read()
    if MARK + "_" + label in t:
        print("  %s: 已打过，跳过" % label)
        return t
    for old, new in pairs:
        cnt = t.count(old)
        if cnt < 1:
            print("  !! %s 锚点未找到(0次): %s" % (label, old[:50].replace("\n", "\\n")))
            return None
        t = t.replace(old, new, 1)
    t = "/* %s_%s */\n" % (MARK, label) + t
    print("  %s: OK" % label)
    return t


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv
    ds = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                      "dispsys", "ddp_dsi.c")
    pd = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                      "videox", "primary_display.c")
    for p in (ds, pd):
        if not os.path.exists(p):
            raise SystemExit("找不到: %s" % p)

    ds_t = apply_one(ds, [
        (DS_INC_OLD, DS_INC_NEW),
        (DS_DEF_ANCHOR, DS_DEF_NEW),
        (DS_INIT_OLD, DS_INIT_NEW),
        (VM_ANCHOR, VM_NEW),
        (MIPI_ANCHOR, MIPI_NEW),
        (START_ANCHOR, START_NEW),
    ], "DSI")
    pd_t = apply_one(pd, [
        (PD_EARLY_OLD, PD_EARLY_NEW),
        (PD_S1_OLD, PD_S1_NEW),
        (PD_S2_CTX_OLD, PD_S2_CTX_NEW),
        (PD_S3_CTX_OLD, PD_S3_CTX_NEW),
        (PD_S4_CTX_OLD, PD_S4_CTX_NEW),
    ], "PD")
    if ds_t is None or pd_t is None:
        return 1
    if dry:
        print("  [dry-run] 未写文件")
        return 0
    open(ds, "w", encoding="utf-8", errors="surrogateescape", newline="").write(ds_t)
    open(pd, "w", encoding="utf-8", errors="surrogateescape", newline="").write(pd_t)

    c = open(ds, encoding="utf-8", errors="surrogateescape").read()
    p = open(pd, encoding="utf-8", errors="surrogateescape").read()

    # 2026-12-18: 采样点必须在 primary_display_resume 函数体内。
    # 旧自检只查字符串存在，抓不到采样4 插进 s3pro_vk_dump_state 的 bug。
    import re as _re
    resume_pos = p.find("int primary_display_resume(void)")
    resume_end = len(p)
    if resume_pos >= 0:
        m = _re.search(r"^\}", p[resume_pos:], _re.M)   # 函数结束的顶格 }
        if m:
            resume_end = resume_pos + m.start()
    def in_resume(tag):
        pos = p.find('s3pro_dsi_regs("%s")' % tag)
        return resume_pos >= 0 and pos > resume_pos and pos < resume_end

    checks = {
        "标签在两文件": MARK + "_DSI" in c and MARK + "_PD" in p,
        "标记能进镜像(pr_alert)": 'pr_alert("[%s_DSI]' % MARK in c,
        "debugfs.h": "#include <linux/debugfs.h>" in c,
        "s3pro_lab目录": 'debugfs_create_dir("s3pro_lab"' in c,
        "init_once有调用": c.count("s3pro_lab_init_once();") >= 1,
        "vmcmd开关节点": 'debugfs_create_u32("s3pro_vmcmd_clr"' in c,
        "early开关节点": 'debugfs_create_u32("s3pro_lcm_early"' in c,
        "vmcmd包if": "if (s3pro_vmcmd_clr) {" in c,
        "mipitx包if": "if (s3pro_mipitx_fix) {" in c,
        "start包if": "if (s3pro_start_fix)" in c,
        "early非static": "u32 s3pro_lcm_suspend_early = 0;" in p,
        "采样1在resume内": in_resume("r1_poweron"),
        "采样2在resume内": in_resume("r2_pre_lcmresume"),
        "采样3在resume内": in_resume("r3_post_lcmresume"),
        "采样4在resume内": in_resume("r4_post_trigger"),
        "ddp_dsi.c花括号": brace_balance(c) == 0,
        "primary_display.c花括号": brace_balance(p) == 0,
    }
    print()
    ok = True
    for k, v in checks.items():
        print("  %-26s %s" % (k, "OK" if v else "FAIL"))
        if not v:
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
