#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""唯一的显示兜底：熄屏时不拆显示管线（skip teardown），开机默认开启。

=== 为什么不走"完整拆卸+重建" ===
150+ 版本证明：内核 resume 重建 DSI/PHY 后 D-PHY 卡 LP(1/1)、面板纯黑，
而 skip teardown（不拆管线）时面板从不断电、一直正常。
在拿到匹配的完整内核源码之前，这是唯一能正常显示的方案。

=== 本补丁做四件事 ===
1. primary_display_suspend 开头直接 return：
   不拆管线、不推 sleep 表、不动 DSI/面板/供电。
   ★ trigger loop 必须一直活着。2026-12-19 实测：先停 loop 再在 resume 重启
     并触发首帧，仍然等不到 MUTEX0_STREAM_EOF，wake 后 CMDQ SW timeout。
   ★ 实测只跳过 cmdqCoreSuspend 仍不够：只要系统真的进入 suspend，
     wake 后 VSYNC/MUTEX0 事件仍然消失。因此 skip 生效时用内核 wakelock
     阻止系统 suspend（否则显示硬件会被 suspend 停掉）。
2. skip 生效时冻结 display_idle_detect（gSkipIdleDetect=1）、关闭 ESD 唤醒，
   并持有 "s3pro_skip_display" 的 WAKE_LOCK_SUSPEND wakelock；resume 释放。
3. 给 CMDQ v2 的 cmdq_suspend() 加分支：skip 生效时直接 return 0，
   不执行 cmdqCoreSuspend()。否则 kernel suspend 会看到 Scenario 11
   (CMDQ_SCENARIO_TRIGGER_LOOP) 并把 trigger loop kill 掉；这是额外的防线。
4. resume 的 state==DISP_ALIVE 快速返回路径释放 wakelock，并恢复
   idle detect / ESD；trigger loop 没被停过，不需要重启。

=== 与已删除补丁的关系 ===
替代 patch_disp_debug.py（那个大杂烩含 20+ 诊断探针 + skip 逻辑）。
本补丁只保留 skip，剥离所有探针，避免污染仓库。

用法：
    python patch_skip_teardown.py <内核树根> [--dry-run]
开关：SKIP_TEARDOWN（build.sh 默认 1）
"""
import os
import sys

MARK = "S3PRO_SKIP_TEARDOWN"

# 1) 变量定义（非 static：cmdq_driver.c 的 cmdq_suspend() 也要读取）
DECL = ('''/* S3PRO_SKIP_TEARDOWN: 熄屏不拆管线兜底。
 * 1 = skip teardown（只关背光；CMDQ trigger loop / DSI / 面板保持）—— 默认
 * 0 = 完整拆卸（黑屏场景，仅供拿源码后调试用）
 */
u32 s3pro_skip_teardown = 1;
/* 1=熄屏时持有 wakelock（当前稳定默认）；0=不持有，允许系统真正 suspend（DDRPHY 实验） */
static u32 s3pro_skip_hold_awake = 1;
/* 1=熄屏时只停 CMDQ trigger loop（236 实测可恢复，默认）；0=loop 常驻 */
static u32 s3pro_skip_stop_loop = 1;
/* 1=在 stop_loop 基础上再发 panel display off/on（239 实测正常，默认1） */
static u32 s3pro_skip_panel_off = 1;
/* 1=panel_off 时使用 sleep-in 0x10/ sleep-out 0x11 路径（239 实测正常，默认1） */
static u32 s3pro_skip_panel_sleep = 1;
/* 1=sleep-in 后再关 DSI PHY/engine/digital 时钟（实验3，默认0） */
static u32 s3pro_skip_dsi_clk_off;
/* 1=当前 DSI 时钟已关，等待 resume 用 ddp_dsi_clk_on 恢复 */
static u32 s3pro_skip_dsi_clk_off_state;
/* 1=当前已向面板发过 display off，等待 resume 发 display on */
static u32 s3pro_skip_panel_asleep;
/* 1=skip 已停掉 trigger loop，等待 resume 重新启动 */
static u32 s3pro_skip_loop_stopped;
/* skip 生效时阻止系统 suspend；否则显示硬件会在 suspend 后失去 VSYNC/MUTEX0 事件 */
static struct wake_lock s3pro_skip_wakelock;

/* BOE helper；未编入 BOE 驱动时用空实现兜底，避免链接失败 */
extern void s3pro_boe_display_off(void);
extern void s3pro_boe_display_on(void);
extern void s3pro_boe_panel_deep_sleep(void);
extern void s3pro_boe_panel_wake(void);
extern int ddp_dsi_clk_off(DISP_MODULE_ENUM module, void *cmdq_handle, unsigned int level);
extern int ddp_dsi_clk_on(DISP_MODULE_ENUM module, void *cmdq_handle, unsigned int level);
void __attribute__((weak)) s3pro_boe_display_off(void) {}
void __attribute__((weak)) s3pro_boe_display_on(void) {}
void __attribute__((weak)) s3pro_boe_panel_deep_sleep(void) {}
void __attribute__((weak)) s3pro_boe_panel_wake(void) {}

''')

# 2) debugfs 节点（primary_display_init 里调用一次）
NODE_FUNC = '''static void s3pro_skip_dbg_init(void)
{
	struct dentry *d;

	wake_lock_init(&s3pro_skip_wakelock, WAKE_LOCK_SUSPEND, "s3pro_skip_display");
	d = debugfs_create_dir("s3pro_skip", NULL);
	if (IS_ERR_OR_NULL(d))
		return;
	debugfs_create_u32("teardown", 0644, d, &s3pro_skip_teardown);
	debugfs_create_u32("hold_awake", 0644, d, &s3pro_skip_hold_awake);
	debugfs_create_u32("stop_loop", 0644, d, &s3pro_skip_stop_loop);
	debugfs_create_u32("panel_off", 0644, d, &s3pro_skip_panel_off);
	debugfs_create_u32("panel_sleep", 0644, d, &s3pro_skip_panel_sleep);
	debugfs_create_u32("dsi_clk_off", 0644, d, &s3pro_skip_dsi_clk_off);
	debugfs_create_u32("dsi_clk_off_state", 0444, d, &s3pro_skip_dsi_clk_off_state);
	debugfs_create_u32("panel_asleep", 0444, d, &s3pro_skip_panel_asleep);
	debugfs_create_u32("loop_stopped", 0444, d, &s3pro_skip_loop_stopped);
	pr_alert("[S3PRO_SKIP_TEARDOWN] ready: /sys/kernel/debug/s3pro_skip/teardown (default=1)\\n");
}

'''

# 3) suspend 开头直接返回，保持 trigger loop 一直运行
SUSPEND_ANCHOR = "\tMMProfileLogEx(ddp_mmp_get_events()->primary_suspend, MMProfileFlagStart, 0, 0);"
SUSPEND_NEW = '''\tif (s3pro_skip_teardown) {
\t\tif (s3pro_skip_hold_awake) {
\t\t\tif (!wake_lock_active(&s3pro_skip_wakelock))
\t\t\t\twake_lock(&s3pro_skip_wakelock);
\t\t}
\t\tif (s3pro_skip_loop_stopped) {
\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: trigger loop already stopped\\n");
\t\t\treturn DISP_STATUS_OK;
\t\t}
\t\tif (!s3pro_skip_stop_loop) {
\t\t\tgSkipIdleDetect = 1;
\t\t\tprimary_display_esd_check_enable(0);
\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: skip teardown, hold wake lock, keep trigger loop/DSI/panel powered\\n");
\t\t\treturn DISP_STATUS_OK;
\t\t}
\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: stop trigger loop experiment, wakelock held\\n");
\t}
''' + SUSPEND_ANCHOR

# 3b) stop only the CMDQ trigger loop; keep DSI/panel power and wakelock
SUSPEND_STOP_ANCHOR = '''\tDISPCHECK("[POWER]display cmdq trigger loop stop[begin]\\n");
\t_cmdq_stop_trigger_loop();
\tDISPCHECK("[POWER]display cmdq trigger loop stop[end]\\n");
'''
SUSPEND_STOP_NEW = SUSPEND_STOP_ANCHOR + '''\tif (s3pro_skip_teardown) {
\t\tgSkipIdleDetect = 1;
\t\tprimary_display_esd_check_enable(0);
\t\ts3pro_skip_loop_stopped = 1;
\t\tif (s3pro_skip_panel_off) {
\t\t\tif (s3pro_skip_panel_sleep) {
\t\t\t\ts3pro_boe_panel_deep_sleep();
\t\t\t\ts3pro_skip_panel_asleep = 2;
\t\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: panel sleep-in sent (DSI/power kept)\\n");
\t\t\t} else {
\t\t\t\ts3pro_boe_display_off();
\t\t\t\ts3pro_skip_panel_asleep = 1;
\t\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: panel display-off sent (DSI/power kept)\\n");
\t\t\t}
\t\t\tif (s3pro_skip_dsi_clk_off && s3pro_skip_panel_asleep == 2) {
\t\t\t\tddp_dsi_clk_off(_get_dst_module_by_lcm(pgc->plcm), NULL, 1);
\t\t\t\ts3pro_skip_dsi_clk_off_state = 1;
\t\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: DSI PHY/clocks off\\n");
\t\t\t}
\t\t}
\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: trigger loop stopped, keep DSI/panel powered, wakelock held\\n");
\t\tgoto done;
\t}
'''

# 4) resume 的 state==DISP_ALIVE 快速返回路径：恢复 idle / ESD
RESUME_ANCHOR = '''\t_primary_path_lock(__func__);
\tif (pgc->state == DISP_ALIVE) {
\t\tDISPCHECK("primary display path is already resume, skip\\n");
\t\tgoto done;
\t}
'''
RESUME_NEW = '''\t_primary_path_lock(__func__);
\tif (pgc->state == DISP_ALIVE) {
\t\tDISPCHECK("primary display path is already resume, skip\\n");
\t\tif (s3pro_skip_teardown) {
\t\t\tif (s3pro_skip_dsi_clk_off_state) {
\t\t\t\tddp_dsi_clk_on(_get_dst_module_by_lcm(pgc->plcm), NULL, 1);
\t\t\t\ts3pro_skip_dsi_clk_off_state = 0;
\t\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] resume: DSI PHY/clocks on\\n");
\t\t\t}
\t\t\tif (s3pro_skip_panel_asleep) {
\t\t\t\tif (s3pro_skip_panel_asleep == 2) {
\t\t\t\t\ts3pro_boe_panel_wake();
\t\t\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] resume: panel sleep-out + display-on sent\\n");
\t\t\t\t} else {
\t\t\t\t\ts3pro_boe_display_on();
\t\t\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] resume: panel display-on sent\\n");
\t\t\t\t}
\t\t\t\ts3pro_skip_panel_asleep = 0;
\t\t\t}
\t\t\tif (s3pro_skip_loop_stopped) {
\t\t\t\tif (primary_display_is_video_mode()) {
\t\t\t\t\tdpmgr_path_trigger(pgc->dpmgr_handle, NULL, CMDQ_DISABLE);
\t\t\t\t\t_cmdq_insert_wait_frame_done_token();
\t\t\t\t}
\t\t\t\t_cmdq_start_trigger_loop();
\t\t\t\ts3pro_skip_loop_stopped = 0;
\t\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] resume: trigger loop restarted\\n");
\t\t\t}
\t\t\tif (wake_lock_active(&s3pro_skip_wakelock))
\t\t\t\twake_unlock(&s3pro_skip_wakelock);
\t\t\tprimary_display_esd_check_enable(1);
\t\t\tgSkipIdleDetect = 0;
\t\t}
\t\tgoto done;
\t}
'''

# 5) CMDQ v2 driver suspend：skip teardown 时不要杀 display trigger loop
CMDQ_ANCHOR = '''static int cmdq_suspend(struct device *pDevice)
{
\treturn cmdqCoreSuspend();
}
'''
CMDQ_NEW = '''extern u32 s3pro_skip_teardown;

static int cmdq_suspend(struct device *pDevice)
{
\tif (s3pro_skip_teardown) {
\t\tpr_info("[S3PRO_SKIP_TEARDOWN] cmdq_suspend skipped (keep trigger loop alive)\\n");
\t\treturn 0;
\t}
\treturn cmdqCoreSuspend();
}
'''


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    pd = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                      "videox", "primary_display.c")
    cd = os.path.join(tree, "drivers", "misc", "mediatek", "cmdq", "v2", "cmdq_driver.c")
    if not os.path.exists(pd):
        raise SystemExit("找不到 %s" % pd)
    if not os.path.exists(cd):
        raise SystemExit("找不到 %s" % cd)

    t = open(pd, encoding="utf-8", errors="surrogateescape").read()
    c = open(cd, encoding="utf-8", errors="surrogateescape").read()
    if MARK in t or MARK in c:
        if ("skip teardown, keep trigger loop/DSI/panel powered" in t
                and "cmdq_suspend skipped (keep trigger loop alive)" in c):
            print("  已打过新版 %s，跳过" % MARK)
            return 0
        print("!! 内核树里已有旧版/不完整的 S3PRO_SKIP_TEARDOWN，缺少 CMDQ suspend 修复；请用干净内核树")
        return 1

    must = {
        "suspend 锚点": t.count(SUSPEND_ANCHOR),
        "resume skip 锚点": t.count(RESUME_ANCHOR),
        "suspend stop-loop 锚点": t.count(SUSPEND_STOP_ANCHOR),
        "cmdq_suspend 锚点": c.count(CMDQ_ANCHOR),
        "include disp_drv_log.h": t.count('#include "disp_drv_log.h"'),
        "init 锚点 pregulator": t.count("	pregulator = dev;\n	dprec_init();"),
    }
    for k, v in must.items():
        print("  锚点 %-24s = %d" % (k, v))
        if v != 1:
            print("!! 锚点 %s 匹配 %d 次（应为1），中止" % (k, v))
            return 1

    # --- primary_display.c ---
    t = t.replace('#include "disp_drv_log.h"',
                  '#include "disp_drv_log.h"\n#include <linux/debugfs.h>\n#include <linux/wakelock.h>\n#include <linux/fs.h>',
                  1)
    t = t.replace('#include <linux/fs.h>',
                  '#include <linux/fs.h>\n\n' + DECL + NODE_FUNC, 1)
    t = t.replace("	pregulator = dev;\n	dprec_init();",
                  "	pregulator = dev;\n	dprec_init();\n	s3pro_skip_dbg_init();", 1)
    t = t.replace(SUSPEND_ANCHOR, SUSPEND_NEW, 1)
    t = t.replace(SUSPEND_STOP_ANCHOR, SUSPEND_STOP_NEW, 1)
    t = t.replace(RESUME_ANCHOR, RESUME_NEW, 1)

    # --- cmdq/v2/cmdq_driver.c ---
    c = c.replace(CMDQ_ANCHOR, CMDQ_NEW, 1)

    checks = {
        "MARK 在 pr_alert": 'pr_alert("[S3PRO_SKIP_TEARDOWN]' in t,
        "默认值为 1": "u32 s3pro_skip_teardown = 1;" in t,
        "非 static（cmdq 可见）": "static u32 s3pro_skip_teardown" not in t,
        "suspend 提前返回": "suspend: skip teardown, hold wake lock, keep trigger loop/DSI/panel powered" in t,
        "wakelock 初始化": 'wake_lock_init(&s3pro_skip_wakelock, WAKE_LOCK_SUSPEND, "s3pro_skip_display")' in t,
        "wakelock 头文件": "#include <linux/wakelock.h>" in t,
        "resume 释放 wakelock/idle/ESD": ("if (wake_lock_active(&s3pro_skip_wakelock))" in t
                                          and "wake_unlock(&s3pro_skip_wakelock);" in t),
        "stop loop 开关": "s3pro_skip_stop_loop" in t and "s3pro_skip_loop_stopped" in t,
        "stop loop 调用": "_cmdq_stop_trigger_loop();" in t and "s3pro_skip_loop_stopped = 1;" in t,
        "resume 重启 loop": "_cmdq_start_trigger_loop();" in t and "s3pro_skip_loop_stopped = 0;" in t,
        "panel_off 开关": "s3pro_skip_panel_off" in t and "s3pro_skip_panel_asleep" in t,
        "panel off/on 调用": "s3pro_boe_display_off();" in t and "s3pro_boe_display_on();" in t,
        "panel sleep 开关": "s3pro_skip_panel_sleep" in t and "s3pro_boe_panel_deep_sleep();" in t and "s3pro_boe_panel_wake();" in t,
        "dsi clk 开关": "s3pro_skip_dsi_clk_off" in t and "ddp_dsi_clk_off(" in t and "ddp_dsi_clk_on(" in t,
        "cmdq suspend skip 消息": "cmdq_suspend skipped (keep trigger loop alive)" in c,
        "cmdq suspend skip 分支": "if (s3pro_skip_teardown) {" in c,
        "debugfs 节点": 'debugfs_create_u32("teardown"' in t,
        "hold_awake 节点": 'debugfs_create_u32("hold_awake"' in t and "s3pro_skip_hold_awake" in t,
        "不再注入 s3pro_skip_dent": "s3pro_skip_dent" not in DECL,
        "花括号平衡 t": t.count("{") == t.count("}"),
        "花括号平衡 c": c.count("{") == c.count("}"),
    }
    print()
    ok = True
    for k, v in checks.items():
        print("  %-24s %s" % (k, "OK" if v else "FAIL"))
        if not v:
            ok = False
    if not ok:
        print("\n!! 自检失败，不写文件")
        return 1
    if dry:
        print("\n  [dry-run] 未写文件")
        return 0

    open(pd, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t)
    open(cd, "w", encoding="utf-8", errors="surrogateescape", newline="").write(c)
    print("\n  %s 完成（常驻 trigger loop + 跳过 CMDQ suspend；默认开机兜底）" % MARK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
