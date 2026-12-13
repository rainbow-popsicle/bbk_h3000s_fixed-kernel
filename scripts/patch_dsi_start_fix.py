#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""根治：ddp_dsi_start 末尾补 DSI_Start()，打破 CMDQ 死锁。

=== 运行时实锤（2026-12-13 诊断内核实测）===
健康态 config 快照:  dsi_start=00000001 mutex0_en=00000001 sta=00000020 trig=00000440
黑屏态 start 快照:   dsi_start=00000000 mutex0_en=00000000 sta=00000000 trig=00000000
  而 com_ctrl/mode/phylc/timing 在 start 阶段全部恢复到健康值
  → power_on/config/start 都执行了，唯独 DSI_START 位没被置 1。

=== 源码根因 ===
ddp_dsi_start() 只做 DSI_START 清0 + DUAL_EN + SetMode + clk_HS_mode，
从不调用 DSI_Start()（置 bit0）。DSI_Start 只在 ddp_dsi_trigger() 里，
而 trigger 由 CMDQ trigger loop 驱动，loop 卡在等 MUTEX0_STREAM_EOF(事件53)
→ 事件53 需要 DSI 送帧 → DSI_START=0 不送帧 → 死锁闭环。

=== 为什么原厂反汇编"没有"这行也要补 ===
原厂靠 trigger loop 正常跑来拉起 DSI_START；我们的 loop 已死锁，
必须在 start 路径显式补上，打破"START=0 ↔ 等事件53"的互锁。

=== 修复 ===
在 ddp_dsi_start() 的 return 前加 DSI_Start(module, cmdq)。
start 之后不会再有代码清 0（config 在 start 之前），所以这次能保持。

用法：
    python patch_dsi_start_fix.py <内核树根> [--dry-run]
开关：DSI_START_FIX（build.sh 默认 1）
"""
import os
import sys

MARK = "S3PRO_DSI_START_FIX"

# 锚点：ddp_dsi_start 函数体末尾（return 0 后紧跟 ddp_dsi_stop 定义）
ANCHOR = "\treturn 0;\n}\n\nint ddp_dsi_stop(DISP_MODULE_ENUM module, void *cmdq_handle)"

NEW = (
    "\t/* " + MARK + ": 运行时实锤 —— 唤醒后 dsi_start 恒 0、mutex0_en 恒 0，\n"
    "\t * 但 com/mode/phylc/timing 全部恢复健康。DSI_Start 只在 ddp_dsi_trigger\n"
    "\t * 里调用，而 trigger loop 卡在等 MUTEX0_STREAM_EOF → START 永远 0（死锁）。\n"
    "\t * start 之后不会再被清 0（config 在 start 之前），这里显式拉起。 */\n"
    "\tDSI_Start(module, cmdq);\n\n"
    + ANCHOR
)


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    path = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                        "dispsys", "ddp_dsi.c")
    if not os.path.exists(path):
        raise SystemExit("找不到 ddp_dsi.c: %s" % path)

    t = open(path, encoding="utf-8", errors="surrogateescape").read()
    if MARK in t:
        print("  已打过 DSI_Start 根治补丁，跳过")
        return 0

    cnt = t.count(ANCHOR)
    if cnt != 1:
        print("!! 锚点匹配 %d 次（应为 1），中止" % cnt)
        return 1

    t = t.replace(ANCHOR, NEW, 1)
    print("  ddp_dsi_start: 已补 DSI_Start(module, cmdq)")

    if dry:
        print("  [dry-run] 未写文件")
        return 0

    open(path, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t)

    c = open(path, encoding="utf-8", errors="surrogateescape").read()
    checks = {
        "标记存在": MARK in c,
        "DSI_Start 调用存在": "DSI_Start(module, cmdq);" in c,
        "花括号配平": c.count("{") == c.count("}"),
    }
    print()
    bad = 0
    for k, v in checks.items():
        print("    %-24s %s" % (k, "OK" if v else "失败!"))
        if not v:
            bad += 1
    if bad:
        return 1
    print("\nDSI_Start 根治补丁完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
