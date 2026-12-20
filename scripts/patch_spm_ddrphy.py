#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SPM suspend 实验：保留 DDRPHY 供电，验证显示管线能否在 CPU 深睡后存活。

背景：
  SKIP_TEARDOWN=1 时 primary_display_suspend 不拆管线，但系统一旦真的 suspend，
  显示会失去 VSYNC/MUTEX0（需要 wakelock 全程陪伴，功耗巨大）。
  MTK suspend 的 slp_spm_flags 默认关掉 DDRPHY（SPM_DDRPHY_PDN_DIS 未设置）；
  显示 RDMA/OVL 从 DRAM 取帧，DDRPHY 掉电后自然不能继续。本实验只增加这个标志，
  不改 skip/CMDQ/DSI 的现有逻辑。

本补丁：
  1) 把 mt_sleep.c 中 slp_spm_flags / slp_spm_deepidle_flags 的所有
     SPM_SCREEN_OFF 替换为 (SPM_SCREEN_OFF | SPM_DDRPHY_PDN_DIS)；
  2) 在 slp_suspend_ops_begin 打一条 S3PRO_SPM_KEEP_DDRPHY 标记日志，便于
     CI / dmesg 确认实验代码确实生效。

注意：
  - 只在 SKIP_TEARDOWN=1 时才有意义；它不会自己释放 wakelock。测试时需要
    单独释放 s3pro_skip_display（可用 /sys/power/wake_unlock）。
  - 这是实验性电源标志，不是已证明的省电方案。失败后 reboot 会恢复默认。

用法：
    python patch_spm_ddrphy.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "misc", "mediatek", "base", "power", "mt8173", "mt_sleep.c")
MARK = "S3PRO_SPM_KEEP_DDRPHY"
OLD = "SPM_SCREEN_OFF"
NEW = "(SPM_SCREEN_OFF | SPM_DDRPHY_PDN_DIS)"
BEGIN_ANCHOR = "static int slp_suspend_ops_begin(suspend_state_t state)\n{\n"
BEGIN_NEW = BEGIN_ANCHOR + '\tpr_alert("[S3PRO_SPM_KEEP_DDRPHY] suspend flags=0x%x (DDRPHY kept powered)\\n", slp_spm_flags);\n'


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv
    path = os.path.join(tree, TARGET)
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)
    src = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    if MARK in src:
        print("[ok] 已打过 %s，跳过" % MARK)
        return 0

    if src.count(OLD) != 4:
        raise SystemExit("SPM_SCREEN_OFF 出现 %d 次（预期4），结构不符" % src.count(OLD))
    if src.count(BEGIN_ANCHOR) != 1:
        raise SystemExit("slp_suspend_ops_begin 锚点不唯一")

    new = src.replace(OLD, NEW)
    new = new.replace(BEGIN_ANCHOR, BEGIN_NEW, 1)
    checks = {
        "MARK": MARK in new,
        "DDRPHY flag in flags": new.count("SPM_DDRPHY_PDN_DIS") >= 5,
        "no bare SCREEN_OFF missed": new.count("SPM_SCREEN_OFF") == 4,
        "braces": new.count("{") == new.count("}"),
    }
    for k, v in checks.items():
        print("  %-28s %s" % (k, "OK" if v else "FAIL"))
        if not v:
            raise SystemExit("自检失败: %s" % k)

    if dry:
        print("[dry] %d -> %d bytes" % (len(src), len(new)))
        return 0
    # write with UTF-8 surrogateescape and original newline behavior
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(new)
    print("[ok] %s 完成：suspend flags 保留 DDRPHY" % MARK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
