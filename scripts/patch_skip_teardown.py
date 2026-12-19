#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""唯一的显示兜底：熄屏时不拆显示管线（skip teardown），开机默认开启。

=== 为什么不走"完整拆卸+重建" ===
150+ 版本证明：内核 resume 重建 DSI/PHY 后 D-PHY 卡 LP(1/1)、面板纯黑，
而 skip teardown（不拆管线）时面板从不断电、一直正常。
在拿到匹配的完整内核源码之前，这是唯一能正常显示的方案。

=== 本补丁做三件事 ===
1. suspend 走正常前段直到 _cmdq_stop_trigger_loop()，只停 CMDQ trigger loop，
   然后 return/goto done：
   - 不调用 dpmgr_path_stop() / disp_lcm_suspend() / dpmgr_path_power_off()
   - DSI、面板、供电保持原状，pgc->state 仍是 DISP_ALIVE
   - 冻结 display_idle_detect（gSkipIdleDetect=1），避免熄屏后 idle 线程再操作显示
   - 关闭 ESD check 线程唤醒
   ★ 这一步是为了避免 system suspend 时 CMDQ 驱动看到活动任务
     Scenario 11（CMDQ_SCENARIO_TRIGGER_LOOP），把它 kill 掉后 resume 无法恢复。
2. resume 时若之前停过 trigger loop，则按正常 resume 顺序先
   dpmgr_path_trigger() + _cmdq_insert_wait_frame_done_token() 触发首帧，
   再重新 _cmdq_start_trigger_loop()，并恢复 idle detect / ESD check。
3. 开机默认 = 1（兜底生效），保留 debugfs 节点可临时改 0 做实验。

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

# 1) 变量定义
DECL = ('''/* S3PRO_SKIP_TEARDOWN: 熄屏不拆管线兜底。
 * 1 = skip teardown：停 CMDQ trigger loop，但保留 DSI/面板/供电 —— 默认
 * 0 = 完整拆卸（黑屏场景，仅供拿源码后调试用）
 */
static u32 s3pro_skip_teardown = 1;
/* 1 = skip suspend 已停掉 CMDQ trigger loop，等待 resume 重新启动 */
static u32 s3pro_skip_loop_stopped;

''')

# 2) debugfs 节点（primary_display_init 里调用一次）
NODE_FUNC = '''static void s3pro_skip_dbg_init(void)
{
	struct dentry *d;

	d = debugfs_create_dir("s3pro_skip", NULL);
	if (IS_ERR_OR_NULL(d))
		return;
	debugfs_create_u32("teardown", 0644, d, &s3pro_skip_teardown);
	debugfs_create_u32("loop_stopped", 0444, d, &s3pro_skip_loop_stopped);
	pr_alert("[S3PRO_SKIP_TEARDOWN] ready: /sys/kernel/debug/s3pro_skip/teardown (default=1)\\n");
}

'''

# 3) repeated suspend guard：已经停过 trigger loop 就不重复走拆管线前段
SUSPEND_GUARD_ANCHOR = "\tMMProfileLogEx(ddp_mmp_get_events()->primary_suspend, MMProfileFlagStart, 0, 0);"
SUSPEND_GUARD_NEW = '''\tif (s3pro_skip_teardown && s3pro_skip_loop_stopped) {
\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: trigger loop already stopped\\n");
\t\treturn DISP_STATUS_OK;
\t}
''' + SUSPEND_GUARD_ANCHOR

# 4) suspend：停在 _cmdq_stop_trigger_loop() 之后，保留管线
SUSPEND_STOP_ANCHOR = '''\tDISPCHECK("[POWER]display cmdq trigger loop stop[begin]\\n");
\t_cmdq_stop_trigger_loop();
\tDISPCHECK("[POWER]display cmdq trigger loop stop[end]\\n");
'''
SUSPEND_STOP_NEW = SUSPEND_STOP_ANCHOR + '''\tif (s3pro_skip_teardown) {
\t\tgSkipIdleDetect = 1;
\t\tprimary_display_esd_check_enable(0);
\t\ts3pro_skip_loop_stopped = 1;
\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: trigger loop stopped, keep DSI/panel powered\\n");
\t\tgoto done;
\t}
'''

# 5) resume：state==DISP_ALIVE 的快速返回路径里恢复 trigger loop
RESUME_ANCHOR = '''\t_primary_path_lock(__func__);
\tif (pgc->state == DISP_ALIVE) {
\t\tDISPCHECK("primary display path is already resume, skip\\n");
\t\tgoto done;
\t}
'''
RESUME_NEW = '''\t_primary_path_lock(__func__);
\tif (pgc->state == DISP_ALIVE) {
\t\tDISPCHECK("primary display path is already resume, skip\\n");
\t\tif (s3pro_skip_loop_stopped) {
\t\t\t/* 对齐正常 resume：先触发第一帧，否则新起的 trigger loop 会一直等
\t\t\t * MUTEX0_STREAM_EOF，导致 wake 后 CMDQ SW timeout。 */
\t\t\tif (primary_display_is_video_mode()) {
\t\t\t\tdpmgr_path_trigger(pgc->dpmgr_handle, NULL, CMDQ_DISABLE);
\t\t\t\t_cmdq_insert_wait_frame_done_token();
\t\t\t}
\t\t\t_cmdq_start_trigger_loop();
\t\t\ts3pro_skip_loop_stopped = 0;
\t\t\tprimary_display_esd_check_enable(1);
\t\t\tgSkipIdleDetect = 0;
\t\t\tDISPMSG("[S3PRO_SKIP_TEARDOWN] resume: trigger loop restarted\\n");
\t\t}
\t\tgoto done;
\t}
'''


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    pd = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                      "videox", "primary_display.c")
    if not os.path.exists(pd):
        raise SystemExit("找不到 %s" % pd)

    t = open(pd, encoding="utf-8", errors="surrogateescape").read()
    if MARK in t:
        print("  已打过 %s，跳过" % MARK)
        return 0

    must = {
        "suspend 入口锚点": t.count(SUSPEND_GUARD_ANCHOR),
        "suspend stop-loop 锚点": t.count(SUSPEND_STOP_ANCHOR),
        "resume skip 锚点": t.count(RESUME_ANCHOR),
        "include disp_drv_log.h": t.count('#include "disp_drv_log.h"'),
        "init 锚点 pregulator": t.count("	pregulator = dev;\n	dprec_init();"),
    }
    for k, v in must.items():
        print("  锚点 %-24s = %d" % (k, v))
        if v != 1:
            print("!! 锚点 %s 匹配 %d 次（应为1），中止" % (k, v))
            return 1

    # include debugfs/fs
    t = t.replace('#include "disp_drv_log.h"',
                  '#include "disp_drv_log.h"\n#include <linux/debugfs.h>\n#include <linux/fs.h>',
                  1)
    # 变量 + 节点函数（插在 include fs.h 之后）
    t = t.replace('#include <linux/fs.h>',
                  '#include <linux/fs.h>\n\n' + DECL + NODE_FUNC, 1)
    # init 里调用节点初始化
    t = t.replace("	pregulator = dev;\n	dprec_init();",
                  "	pregulator = dev;\n	dprec_init();\n	s3pro_skip_dbg_init();", 1)
    # suspend 重复入口保护
    t = t.replace(SUSPEND_GUARD_ANCHOR, SUSPEND_GUARD_NEW, 1)
    # suspend：停 trigger loop 后保留 DSI/面板/供电
    t = t.replace(SUSPEND_STOP_ANCHOR, SUSPEND_STOP_NEW, 1)
    # resume：重启 trigger loop
    t = t.replace(RESUME_ANCHOR, RESUME_NEW, 1)

    # -Werror=unused-variable 防护：本补丁注入的每个 static 变量都必须被引用
    # 超过 1 次（1 次 = 只有定义、没人用）。
    injected_statics = ["s3pro_skip_teardown", "s3pro_skip_loop_stopped"]
    unused = [v for v in injected_statics if t.count(v) < 2]

    checks = {
        "MARK 在 pr_alert": 'pr_alert("[S3PRO_SKIP_TEARDOWN]' in t,
        "默认值为 1": "static u32 s3pro_skip_teardown = 1;" in t,
        "suspend guard": "s3pro_skip_teardown && s3pro_skip_loop_stopped" in t,
        "suspend 保留管线": "suspend: trigger loop stopped, keep DSI/panel powered" in t,
        "suspend 停 loop 后 goto done": "s3pro_skip_loop_stopped = 1;" in t,
        "resume 重启 loop": "resume: trigger loop restarted" in t and "_cmdq_start_trigger_loop();" in t,
        "debugfs 节点": 'debugfs_create_u32("teardown"' in t,
        "loop_stopped 节点": 'debugfs_create_u32("loop_stopped"' in t,
        "无未使用 static 变量": not unused,
        "不再注入 s3pro_skip_dent": "s3pro_skip_dent" not in DECL,
        "花括号平衡": t.count("{") == t.count("}"),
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
    print("\n  %s 完成（默认开机兜底；suspend 停 loop，resume 重启）" % MARK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
