#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复 ever_100 锁失效：充电中充满时补置 bat_full。

=== 根因（2026-12-10 18:40 实测确认）===
实测: 充到UI_SOC=100%后拔电掉到99%,ever_100锁没生效。

代码追踪:
- ever_100 置位在 mt_battery_100Percent_tracking_check() 的
  `if (bat_full == true)` 分支内(行1566)
- bat_full = true 在移植树【只有一处】: do_chrdet_int_task() 行2589,
  条件是"插充电器瞬间 UI_SOC==100"
- 若插着充电器从82%慢慢充到100%(用户场景),插入瞬间UI_SOC≠100,
  bat_full 永远不置位 → ever_100 永远不置位 → 拔电掉99%

原厂也有类似结构,但原厂充电IC会上报CHR_BATFULL状态;
移植树缺"充电中充满"的运行时判定。

=== 修法 ===
在 battery_update() 的充电分支里,当 UI_SOC>=100 且 charger_exist 时,
补置 bat_full=true + bat_charging_state=CHR_BATFULL。
这样后续 100Percent_tracking 会走 bat_full 分支置 ever_100,锁生效。

纯源码补丁,幂等,可回退。

用法：
    python patch_ever100_fullfix.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_common.c")
MARK = "S3PRO: ever100 fullfix"

# 锚点: battery_update 充电分支里, 设置 BAT_STATUS=CHARGING 之后
ANCHOR = (
    "\t\t\tbat_data->BAT_STATUS = POWER_SUPPLY_STATUS_CHARGING;\n"
    "\t\t} else {\t/* No Battery, Only Charger */\n"
)
NEW = (
    "\t\t\tbat_data->BAT_STATUS = POWER_SUPPLY_STATUS_CHARGING;\n"
    "\t\t\t/* S3PRO: ever100 fullfix — 充电中充满时补置 bat_full,\n"
    "\t\t\t * 否则插着充电器充到100%时bat_full永远不置位,ever_100锁失效 */\n"
    "\t\t\tif (BMT_status.UI_SOC >= 100) {\n"
    "\t\t\t\tBMT_status.bat_charging_state = CHR_BATFULL;\n"
    "\t\t\t\tBMT_status.bat_full = true;\n"
    "\t\t\t\tg_charging_full_reset_bat_meter = true;\n"
    "\t\t\t}\n"
    "\t\t} else {\t/* No Battery, Only Charger */\n"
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
    print("[ok] ever100 fullfix 补丁完成：充电中满电补置 bat_full")


if __name__ == "__main__":
    main()
