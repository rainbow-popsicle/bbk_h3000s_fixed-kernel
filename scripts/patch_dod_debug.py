#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时诊断补丁：在 fgauge_update_dod 里用 KERN_ERR 输出 DOD 计算全参数。

目的：抓"充到82%卡住"那一刻的真实数值，定位82%根因。
只加日志，不改任何算法。抓完数据后可整块删除回退。

输出示例：
    [S3PRO-DOD] dod1=18 columb=-2142 DOD0=26 cap=7200 aging=7200 capH=7050 tune=100 chg=1 cap_by_v=82 ui=82

用法:
    python patch_dod_debug.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_meter.c")
MARK = "S3PRO-DOD"

# 锚点：FG_dod_1 计算完成后紧接着的 bm_print
ANCHOR = (
    "\tFG_dod_1 = gFG_DOD0 - ((gFG_columb * 100) / gFG_BATT_CAPACITY_aging);\n"
    "\n"
    "\tbm_print(BM_LOG_FULL,\n"
)
NEW = (
    "\tFG_dod_1 = gFG_DOD0 - ((gFG_columb * 100) / gFG_BATT_CAPACITY_aging);\n"
    "\n"
    "\t/* S3PRO-DOD: 临时诊断日志(KERN_ERR绕过console过滤),抓完数据可删 */\n"
    "\tprintk(KERN_ERR \"[S3PRO-DOD] dod1=%d columb=%d DOD0=%d cap=%d aging=%d \"\n"
    "\t       \"capH=%d tune=%d chg=%d cap_by_v=%d ui=%d\\n\",\n"
    "\t       FG_dod_1, gFG_columb, gFG_DOD0, gFG_BATT_CAPACITY,\n"
    "\t       gFG_BATT_CAPACITY_aging, gFG_BATT_CAPACITY_init_high_current,\n"
    "\t       adjust_coulomb_counter, (int)bat_is_charger_exist(),\n"
    "\t       gFG_capacity_by_v, bat_get_ui_percentage());\n"
    "\n"
    "\tbm_print(BM_LOG_FULL,\n"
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
    print("[ok] DOD诊断日志补丁完成")


if __name__ == "__main__":
    main()
