#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""唯一的显示兜底：熄屏时不拆显示管线（skip teardown），开机默认开启。

=== 为什么不走"完整拆卸+重建" ===
150+ 版本证明：内核 resume 重建 DSI/PHY 后 D-PHY 卡 LP(1/1)、面板纯黑，
而 skip teardown（只关背光、不拆管线）时面板从不断电、一直正常。
在拿到匹配的完整内核源码之前，这是唯一能正常显示的方案。

=== 本补丁只做两件事 ===
1. primary_display_suspend 开头: if (s3pro_skip_teardown) return OK
   —— 不拆管线、不推 sleep 表、不断电，整个 suspend 提前返回
2. 开机默认 = 1（兜底生效），保留 debugfs 节点可临时改 0 做实验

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

# 1) 变量定义（u32 全局，默认值 1 = 开机即兜底）
DECL = ('''/* S3PRO_SKIP_TEARDOWN: 熄屏不拆管线兜底。
 * 1 = suspend 提前返回（只关背光，面板保持 LK 初始化状态）—— 默认
 * 0 = 完整拆卸（黑屏场景，仅供拿源码后调试用）
 */
static u32 s3pro_skip_teardown = 1;

''')

# 2) debugfs 节点（primary_display_init 里调用一次）
NODE_FUNC = '''static void s3pro_skip_dbg_init(void)
{
	struct dentry *d;

	d = debugfs_create_dir("s3pro_skip", NULL);
	if (IS_ERR_OR_NULL(d))
		return;
	debugfs_create_u32("teardown", 0644, d, &s3pro_skip_teardown);
	pr_alert("[S3PRO_SKIP_TEARDOWN] ready: /sys/kernel/debug/s3pro_skip/teardown (default=1)\\n");
}

'''

# 3) suspend 开头提前返回
SUSPEND_ANCHOR = "	MMProfileLogEx(ddp_mmp_get_events()->primary_suspend, MMProfileFlagStart, 0, 0);"
SUSPEND_NEW = ('''	if (s3pro_skip_teardown) {
		DISPMSG("[S3PRO_SKIP_TEARDOWN] suspend: skip teardown, keep panel powered\\n");
		return DISP_STATUS_OK;
	}
''' + SUSPEND_ANCHOR)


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
        "suspend 锚点": t.count(SUSPEND_ANCHOR),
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
    # suspend 提前返回
    t = t.replace(SUSPEND_ANCHOR, SUSPEND_NEW, 1)

    # -Werror=unused-variable 防护：本补丁注入的每个 static 变量都必须被引用
    # 超过 1 次（1 次 = 只有定义、没人用）。2026-12-05 就是 s3pro_skip_dent
    # 定义了没用导致 CI 编译挂在 primary_display.c:40。
    injected_statics = ["s3pro_skip_teardown"]
    unused = [v for v in injected_statics if t.count(v) < 2]

    checks = {
        "MARK 在 pr_alert": 'pr_alert("[S3PRO_SKIP_TEARDOWN]' in t,
        "默认值为 1": "static u32 s3pro_skip_teardown = 1;" in t,
        "suspend 提前返回": "if (s3pro_skip_teardown)" in t,
        "debugfs 节点": 'debugfs_create_u32("teardown"' in t,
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
    print("\n  %s 完成（默认开机兜底）" % MARK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
