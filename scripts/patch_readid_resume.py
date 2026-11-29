#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 DCS 回读放到 resume 的正确窗口，并加 RD_RDY/CMD_DONE 消除 ret=0 的歧义。

=== 上一版的两个方法论错误（已修正）===
1. 【位置错】把回读放在 primary_display_suspend 的 path_stop 之后：
   那里读到的是「熄屏前健康态」（面板本来还醒着、0x0A=0x9C），
   而黑屏发生在 resume 之后 —— 根本读不到要诊断的状态。

2. 【判据错】ret=0 不能单独当"面板没响应"：
   read_reg_v2 在 suspend 下 CMDQ 已停、DSI_Reset 会被触发，
   ret=0 同样可能是"回读通道本身不通"。

=== 正确位置：primary_display_resume 里 ===
真实顺序（primary_display.c:3313）：
    3332  disp_lcm_resume_power()           regulator 上电
    3335  dpmgr_path_power_on()             ← DSI_SleepOut + DSI_Wakeup 完成
    [★ 插入点：面板刚唤醒、还没推表、loop 还没启动]
    3347  _cmdq_start_trigger_loop()        ← trigger loop 才启动
    3394  dpmgr_path_config()
    3414  disp_lcm_resume()                 ← 推表
    3428  dpmgr_path_start()                ← video timing 才跑

窗口性质：
    - 面板已收到 sleep-out 握手（DSI_Wakeup 已跑）
    - CMDQ 空闲（loop 未启动）→ 裸写 MODE 安全，不会 78+ 次 timeout
    - video timing 未跑 → 没有 VFP 干扰
    - 面板处于「唤醒后、推表前」→ 这正是要诊断的时刻

=== 消除 ret=0 歧义 ===
read_reg_v2 返回 0 时读 DSI_INTSTA：
    CMD_DONE=1 RD_RDY=0  → 命令发出去了，面板没回 → 面板侧问题
    CMD_DONE=0 RD_RDY=0  → 命令没发出去 → 通道问题，不能怪面板

=== debugfs ===
  /sys/kernel/debug/s3pro_readid_on_resume   1=唤醒时回读（默认 1）
  /sys/kernel/debug/s3pro_read_id            手动触发（保留）

=== 注意 read_reg_v2 的副作用 ===
失败时会 DSI_DumpRegisters + DSI_Reset(module, NULL)。
在 resume 的这个窗口里 loop 未启动，reset 是相对安全的（power_on 本身也做 reset），
但日志里会看到 DSI_DumpRegisters 的输出，判读时要排除这部分噪音。

用法：
    python patch_readid_resume.py <内核树根> [--dry-run]
开关：READID_RESUME（build.sh 默认 1）
"""

import os
import sys

MARK = "S3PRO_READID_RESUME"

# primary_display.c：在 _cmdq_start_trigger_loop 之前插入（IPOH 分支已带 DISPCHECK）
ANCHOR_CALL = '\tDISPCHECK("[POWER]start cmdq[begin]--IPOH\\n");\n'
NEW_CALL = (
    '\t/* S3PRO_READID_RESUME: 在 loop 启动前回读面板 DCS。\n'
    '\t * 位置：dpmgr_path_power_on 已执行(SleepOut/Wakeup 完成)、\n'
    '\t * _cmdq_start_trigger_loop 未启动(CMDQ 空闲)、dpmgr_path_start 未执行\n'
    '\t * (video timing 未跑)、disp_lcm_resume 未执行(还没推表)。\n'
    '\t * 此时读到的才是「唤醒后、推表前」的面板状态。 */\n'
    '\tif (s3pro_readid_on_resume) {\n'
    '\t\tpr_alert("[S3PRO_READID_RESUME] pre-trigger-loop readback begin\\n");\n'
    '\t\tmtk_lcm_s3pro_readback();\n'
    '\t\tpr_alert("[S3PRO_READID_RESUME] pre-trigger-loop readback done\\n");\n'
    '\t}\n'
    '\n'
    '\tDISPCHECK("[POWER]start cmdq[begin]--IPOH\\n");\n'
)

ANCHOR_INC = '#include "disp_drv_log.h"\n'
NEW_INC = (
    '#include "disp_drv_log.h"\n'
    '\n'
    '/* S3PRO_READID_RESUME */\n'
    'extern void mtk_lcm_s3pro_readback(void);\n'
    'static int s3pro_readid_on_resume = 1;\n'
)

ANCHOR_NODE = "\tif (s3pro_cmdmode_dent == NULL)"
NEW_NODE = (
    "\t/* S3PRO_READID_RESUME: 唤醒时自动回读面板状态 */\n"
    "\tif (s3pro_readidres_dent == NULL)\n"
    "\t\ts3pro_readidres_dent = debugfs_create_u32(\"s3pro_readid_on_resume\", 0644,\n"
    "\t\t\t\t\t\t\t NULL, (u32 *)&s3pro_readid_on_resume);\n"
    "\tif (s3pro_cmdmode_dent == NULL)"
)

ANCHOR_DENT = "static struct dentry *s3pro_cmdmode_dent;"
NEW_DENT = (
    "static struct dentry *s3pro_cmdmode_dent;\n"
    "static struct dentry *s3pro_readidres_dent;  /* S3PRO_READID_RESUME */"
)


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    pd = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                      "videox", "primary_display.c")
    if not os.path.exists(pd):
        raise SystemExit("找不到文件: %s" % pd)

    t_pd = open(pd, encoding="utf-8", errors="surrogateescape").read()

    if MARK in t_pd:
        print("  已打过 %s，跳过" % MARK)
        return 0

    must = {
        "resume 插入点": t_pd.count(ANCHOR_CALL),
        "include 锚点": t_pd.count(ANCHOR_INC),
    }
    opt = {
        "dentry": t_pd.count(ANCHOR_DENT),
        "debugfs 节点": t_pd.count(ANCHOR_NODE),
    }
    print("  必备锚点: %s" % ", ".join("%s=%d" % (k, v) for k, v in must.items()))
    print("  可选锚点: %s" % ", ".join("%s=%d" % (k, v) for k, v in opt.items()))
    for k, v in must.items():
        if v != 1:
            print("!! 必备锚点 %s 匹配 %d 次（应为 1），中止" % (k, v))
            return 1
    have_node = all(v == 1 for v in opt.values())
    if not have_node:
        print("  !! primary_display.c 无 disp_debug 的 debugfs 锚点 -> 用独立初始化（不依赖节点）")

    t_pd = t_pd.replace(ANCHOR_INC, NEW_INC, 1)
    t_pd = t_pd.replace(ANCHOR_CALL, NEW_CALL, 1)
    if have_node:
        t_pd = t_pd.replace(ANCHOR_DENT, NEW_DENT, 1)
        t_pd = t_pd.replace(ANCHOR_NODE, NEW_NODE, 1)
        print("  primary_display.c: 加 extern + 变量 + resume 回读 + debugfs 节点")
    else:
        # fallback：在 primary_display_resume 里首次调用时自行创建节点
        fb_anchor = '\tif (s3pro_readid_on_resume) {\n'
        fb_new = (
            '\tif (s3pro_readid_on_resume) {\n'
            '\t\tstatic struct dentry *d;  /* S3PRO_READID_RESUME fallback */\n'
            '\t\tif (d == NULL)\n'
            '\t\t\td = debugfs_create_u32("s3pro_readid_on_resume", 0644,\n'
            '\t\t\t\t\t\t   NULL, (u32 *)&s3pro_readid_on_resume);\n'
        )
        t_pd = t_pd.replace(fb_anchor, fb_new, 1)
        print("  primary_display.c: 加 extern + 变量 + resume 回读 + 独立 debugfs 初始化")

    # ★ 必须限定在 primary_display_resume 函数体内搜索：
    #   全局 find() 会命中 suspend 或其他函数里的同名调用（实测 _cmdq_start_trigger_loop
    #   第一次出现在偏移 55813，属于别的函数），导致顺序判断误判。
    # 真实签名是 int primary_display_resume(void)（pgc 是文件级全局，不是参数）
    fn_start = t_pd.find("int primary_display_resume(void)")
    if fn_start < 0:
        fn_start = t_pd.find("primary_display_resume(void)")
    fn_body = t_pd[fn_start:] if fn_start >= 0 else ""
    # 截到下一个顶层函数定义（\n}\n 之后紧跟非缩进行）
    import re as _re
    m_next = _re.search(r'\n\}\n(?=[A-Za-z_#])', fn_body)
    if m_next:
        fn_body = fn_body[:m_next.end()]

    i_call = fn_body.find("mtk_lcm_s3pro_readback();")
    i_pon = fn_body.find("dpmgr_path_power_on(pgc->dpmgr_handle, CMDQ_DISABLE);")
    i_loop = fn_body.find("_cmdq_start_trigger_loop();")
    i_resume = fn_body.find("disp_lcm_resume(pgc->plcm);")
    i_start = fn_body.find("dpmgr_path_start(pgc->dpmgr_handle, CMDQ_DISABLE);")
    print("  (在 primary_display_resume 函数体内定位, 函数长 %d 字节)" % len(fn_body))

    checks = {
        "extern readback": "extern void mtk_lcm_s3pro_readback(void);" in t_pd,
        "变量定义": "static int s3pro_readid_on_resume = 1;" in t_pd,
        "★ MARK 在 pr_alert 里": 'pr_alert("[S3PRO_READID_RESUME]' in t_pd,
        "回读调用存在": i_call > 0,
        "★ 在 power_on 之后": i_call > i_pon > 0,
        "★ 在 trigger loop 之前": 0 < i_call < i_loop,
        "★ 在 disp_lcm_resume（推表）之前": 0 < i_call < i_resume,
        "★ 在 dpmgr_path_start（video 启动）之前": 0 < i_call < i_start,
        "debugfs 节点或独立初始化": 's3pro_readid_on_resume"' in t_pd,
        "花括号平衡": t_pd.count("{") == t_pd.count("}"),
    }
    print()
    ok = True
    for k, v in checks.items():
        print("  %-44s %s" % (k, "OK" if v else "FAIL"))
        if not v:
            ok = False

    print()
    print("  位置索引: power_on=%d  call=%d  trigger_loop=%d  lcm_resume=%d  path_start=%d"
          % (i_pon, i_call, i_loop, i_resume, i_start))

    if not ok:
        print("\n!! 自检未通过，不写文件")
        return 1
    if dry:
        print("\n  [dry-run] 未写文件")
        return 0

    open(pd, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t_pd)
    print("\n  %s 完成" % MARK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
