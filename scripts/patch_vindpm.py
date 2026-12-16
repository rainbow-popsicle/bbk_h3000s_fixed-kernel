#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复电脑USB口只能100mA充电：VINDPM 4.60V → 4.36V

=== 根因（2026-12-16 实时i2c实验实锤）===
bq24196.c:607 bq24196_set_vindpm(0x9) → VINDPM=4.60V。
电脑USB口带载后VBUS跌到~4.43V，低于4.60V阈值 → 充电IC触发DPM
动态降流保护VBUS → 输入电流被压到100mA，电量入不敷出。
VBUS实测稳定4611mV=4.60V+11mV，正是DPM调节的临界证据。

实时实验：i2c写CON0把VINDPM 9→6(4.36V)，电池电流从8mA暴涨到1193mA，
VBUS稳定在4434mV(>4.36V新阈值)。因果链完全证实。

=== 修法 ===
set_vindpm(0x9) → set_vindpm(0x6)，即4.60V→4.36V。
给电脑USB口留足线损余量，对齐合理输入电压容限。

纯源码单行改动，幂等，可回退。

用法: python patch_vindpm.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "bq24196.c")
MARK = "S3PRO-VINDPM"

ANCHOR = '\tbq24196_set_vindpm(0x9);\t/* VIN DPM check 4.60V */\n'
NEW = (
    '\t/* S3PRO-VINDPM: 4.60V→4.36V, 电脑USB口线损后VBUS~4.43V, '
    '4.60V阈值会触发DPM降流到100mA */\n'
    '\tbq24196_set_vindpm(0x6);\t/* VIN DPM check 4.36V (was 4.60V) */\n'
)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    root = sys.argv[1]
    dry = "--dry-run" in sys.argv
    path = os.path.join(root, TARGET)
    if not os.path.exists(path):
        raise SystemExit("找不到: %s" % path)
    src = open(path, encoding="utf-8", errors="replace").read()
    if dry:
        print("[dry] 锚点数=%d 已打=%s" % (src.count(ANCHOR), MARK in src))
        return
    if MARK in src:
        print("[ok] 已打过补丁")
        return
    if src.count(ANCHOR) != 1:
        raise SystemExit("锚点数=%d(应为1),中止" % src.count(ANCHOR))
    out = src.replace(ANCHOR, NEW, 1)
    open(path, "w", encoding="utf-8").write(out)
    print("[ok] VINDPM 4.60V→4.36V 补丁完成")


if __name__ == "__main__":
    main()
