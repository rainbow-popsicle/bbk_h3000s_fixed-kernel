#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时诊断：打印 FGADC 电流原始寄存器值(0x628)与换算中间量。

目的：验证 27 倍差异是否来自 raw 本身(2700mA↔raw≈837 vs 100mA↔raw≈31)。
把 fgauge_read_current 里的 pr_debug(FG_CURRENT) 改成 KERN_ERR，
并追加符号标志/换算结果。只加日志不改算法。

用法: python patch_fg_current_debug.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt6397_fgadc.c")
MARK = "S3PRO-FGCUR"

ANCHOR = (
    '\tuvalue16 = upmu_get_fg_current_out();\n'
    '\tpr_debug("[fgauge_read_current] : FG_CURRENT = %x\\r\\n", uvalue16);\n'
)
NEW = (
    '\tuvalue16 = upmu_get_fg_current_out();\n'
    '\t/* S3PRO-FGCUR: 临时诊断(KERN_ERR),打印0x628原始值 */\n'
    '\tprintk(KERN_ERR "[S3PRO-FGCUR] raw=0x%x(%d)\\r\\n", uvalue16, uvalue16);\n'
    '\tpr_debug("[fgauge_read_current] : FG_CURRENT = %x\\r\\n", uvalue16);\n'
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
    print("[ok] FG电流raw日志补丁完成")


if __name__ == "__main__":
    main()
