#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO: fix power_supply battery temperature unit.

The MTK battery driver keeps BMT_status.temperature in integer degrees C
(observed dmesg: AvgT=(14),T=(14) at ~15C room temperature).  However the
Linux power_supply ABI for POWER_SUPPLY_PROP_TEMP is 0.1 degrees C, and
Android healthd reads /sys/class/power_supply/battery/temp with that unit.

The ported driver assigns BAT_TEMP directly:

    bat_data->BAT_TEMP = BMT_status.temperature;

so a real 14 C is reported as 14 -> Android displays 1.4 C.  Fix only the
user-facing property by multiplying by 10; do NOT touch BMT_status.temperature
or gFG_temp (OCV lookup / JEITA / aging internally use degrees C).

Usage: python patch_battery_temp_scale.py <kernel-root> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_common.c")
MARK = "S3PRO temperature scale x10"
OLD = "bat_data->BAT_TEMP = BMT_status.temperature;"
NEW = "bat_data->BAT_TEMP = BMT_status.temperature * 10;"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    root = sys.argv[1]
    dry = "--dry-run" in sys.argv
    path = os.path.join(root, TARGET)
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)
    src = open(path, "r", encoding="utf-8", errors="replace").read()
    if NEW in src:
        print("[ok] battery temp scale 已修（或者已被打过）")
        return
    if src.count(OLD) != 1:
        raise SystemExit("[err] 锚点 %r 出现 %d 次（应为1）；请检查源码是否变化"
                         % (OLD, src.count(OLD)))
    if dry:
        print("[dry] 可打补丁（锚点1处）")
        return
    repl = ("/* %s: power_supply temp is 0.1C; BMT_status.temperature is C */\n"
            "\t%s" % (MARK, NEW))
    src = src.replace(OLD, repl, 1)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(src)
    print("[ok] battery temp scale x10 补丁完成")


if __name__ == "__main__":
    main()
