#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时诊断补丁：扩展已确认会执行的 [S3PRO] car= 日志，追加 DOD 全参数。

背景：第一版在 fgauge_update_dod 里加 printk，但该函数的日志字符串
没进最终内核(BM_LOG_FULL被裁/fgauge_read_capacity可能未被调用)。
改到 s3pro_coulomb_soc() —— 它的 [S3PRO] car= 日志已证实每周期执行、
字符串确实在内核里。

输出：
    [S3PRO] car=-2142 base=0 soc0=74 -> soc=45 qmax=7200 | DOD dod1=xxx DOD0=xxx aging=xxx capH=xxx chg=x ui=xx

只加日志，不改算法。抓完数据可整块删除回退。

用法:
    python patch_dod_debug.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_meter.c")
MARK = "S3PRO-DOD"

# 锚点：patch_battery_soc 注入的日志行
ANCHOR = (
    '\tbm_print(BM_LOG_CRTI,\n'
    '\t\t "[S3PRO] car=%d base=%d soc0=%d -> soc=%d qmax=%d\\n",\n'
    '\t\t car, s3_car_base, s3_soc_base, soc, qmax);\n'
    '\treturn soc;\n'
)
NEW = (
    '\tbm_print(BM_LOG_CRTI,\n'
    '\t\t "[S3PRO] car=%d base=%d soc0=%d -> soc=%d qmax=%d\\n",\n'
    '\t\t car, s3_car_base, s3_soc_base, soc, qmax);\n'
    '\t/* S3PRO-DOD: 临时诊断(KERN_ERR),抓82%满电卡顿的真实参数 */\n'
    '\tprintk(KERN_ERR "[S3PRO-DOD] car=%d DOD0=%d aging=%d capH=%d "\n'
    '\t       "cap=%d dod1=%d chg=%d cv=%d ui=%d\\n",\n'
    '\t       gFG_columb, gFG_DOD0, gFG_BATT_CAPACITY_aging,\n'
    '\t       gFG_BATT_CAPACITY_init_high_current, gFG_BATT_CAPACITY,\n'
    '\t       (gFG_DOD0 - (gFG_columb * 100) / gFG_BATT_CAPACITY_aging),\n'
    '\t       (int)bat_is_charger_exist(), gFG_capacity_by_v,\n'
    '\t       (int)bat_get_ui_percentage());\n'
    '\treturn soc;\n'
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
    print("[ok] DOD诊断日志补丁完成(挪到s3pro_coulomb_soc)")


if __name__ == "__main__":
    main()
