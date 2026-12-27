#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO: restore reset_parameter_car(), needed when stock OCV aging is enabled.

The h3000s lineage port left three calls to reset_parameter_car() (one in
commented reset code, two inside battery_aging_check) but removed its
definition.  With CONFIG_MTK_ENABLE_AGING_ALGORITHM=y the compiler finally
reaches the calls and fails with -Werror=implicit-function-declaration.

Restore the stock MTK helper before battery_aging_check():

    HW_RESET -> gFG_columb = 0

This is the same action already inlined in patch_battery_meter_reset.py.

Usage: python patch_battery_aging_helpers.py <kernel-root> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_meter.c")
MARK = "S3PRO reset_parameter_car restored for OCV aging"
ANCHOR = "static void battery_aging_check(void)\n{"

HELPER = """/* %s
 * The port removed this function while leaving calls in battery_aging_check.
 * Stock MTK implementation: hardware fuel-gauge reset + clear coulomb count.
 */
static void reset_parameter_car(void)
{
#if defined(CONFIG_SOC_BY_HW_FG)
\tbattery_meter_ctrl(BATTERY_METER_CMD_HW_RESET, NULL);
\tgFG_columb = 0;
#endif
}

""" % MARK


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    root = sys.argv[1]
    dry = "--dry-run" in sys.argv
    path = os.path.join(root, TARGET)
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)
    src = open(path, "r", encoding="utf-8", errors="replace").read()
    if MARK in src:
        print("[ok] reset_parameter_car helper 已存在")
        return
    if src.count(ANCHOR) != 1:
        raise SystemExit("[err] battery_aging_check 锚点出现 %d 次（应为1）"
                         % src.count(ANCHOR))
    if dry:
        print("[dry] 可插入 reset_parameter_car")
        return
    src = src.replace(ANCHOR, HELPER + ANCHOR, 1)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(src)
    print("[ok] 已补回 reset_parameter_car（aging helper）")


if __name__ == "__main__":
    main()
