#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_BOE_TABLE23：把 BOE 驱动的初始化表从 109 项换成原厂 LOS14.1 的 23 项表。

=== 依据（用户逐指令反编译 LOS14.1 lcm_init @0x458344）===
原厂在这块板（vendor id=0, pio89 GPIO==0）走：
    458394 cbz w19, 0x4583e0  → 23 项表 @VA 0xffffffc000f0e988
表首项 FF{AA55A580}（BOE unlock），末段 11/DELAY120/29/DELAY40/END。
当前 CI 的 BOE 驱动推的是 109 项表（首项 F0{55AA520800}），
对应原厂 pio89==1 的另一张表——不是这块板实际用的。

23 项表从 LOS14.1 裸内核 fileoff 0xe8e988 导出（每项 0x48 字节，
cmd u32@+0, count u8@+4, para@+5, 0xFFFC=DELAY, 0xFFFD=END）。

幂等、自检。改 tables.inc 的 lcm_initialization_setting。

用法: python patch_boe_table23.py <s3pro-kernel根> [--dry-run]
"""
import os
import sys

MARK = "S3PRO_BOE_TABLE23"
TARGET = "kernel-patches/boe-lcm/tables.inc"
TABLE23 = r'''static struct LCM_setting_table lcm_initialization_setting[] = {
	{0xFF, 4, {0xAA, 0x55, 0xA5, 0x80}},
	{0x6F, 1, {0x0B}},
	{0xF7, 1, {0xE0}},
	{0xFF, 4, {0xAA, 0x55, 0xA5, 0x00}},
	{0xF0, 5, {0x55, 0xAA, 0x52, 0x08, 0x03}},
	{0xEF, 1, {0x03}},
	{0xF0, 5, {0x55, 0xAA, 0x52, 0x08, 0x04}},
	{0xEC, 1, {0x4C}},
	{0xF0, 5, {0x55, 0xAA, 0x52, 0x08, 0x00}},
	{0xB1, 1, {0xEE}},
	{0xC0, 3, {0x03, 0x02, 0x02}},
	{0xF0, 5, {0x55, 0xAA, 0x52, 0x00, 0x00}},
	{0x62, 1, {0x00}},
	{0x35, 1, {0x00}},
	{0xF0, 5, {0x55, 0xAA, 0x52, 0x08, 0x01}},
	{0xB3, 1, {0x28}},
	{0xB4, 1, {0x23}},
	{0xF0, 5, {0x55, 0xAA, 0x52, 0x08, 0x00}},
	{0x11, 1, {0x00}},
	{REGFLAG_DELAY, 120, {}},
	{0x29, 1, {0x00}},
	{REGFLAG_DELAY, 40, {}},
	{REGFLAG_END_OF_TABLE, 0x00, {}},
};
/* S3PRO_BOE_TABLE23 marker (rodata) */
static const char s3pro_table23_marker[] __attribute__((used)) = "S3PRO_BOE_TABLE23";'''


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args:
        print("usage: patch_boe_table23.py <s3pro-kernel_root> [--dry-run]")
        return 2
    root = args[0]
    path = os.path.join(root, TARGET)
    if not os.path.isfile(path):
        print("!! 找不到:", path)
        return 1
    text = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    if MARK in text:
        print("== 已打过 S3PRO_BOE_TABLE23，跳过（幂等）")
        return 0
    # 替换 lcm_initialization_setting[] = {...}; 第一个表
    marker = "static struct LCM_setting_table lcm_initialization_setting[] = {"
    start = text.find(marker)
    if start < 0:
        print("!! 找不到 lcm_initialization_setting 定义")
        return 1
    end = text.find("\n};", start)
    if end < 0:
        print("!! 找不到表结束")
        return 1
    end += len("\n};")
    old_table = text[start:end]
    n_old = old_table.count("\n\t{")
    if dry:
        print("dry-run: 旧表 %d 项 -> 新表 23 项，可安全替换" % n_old)
        return 0
    new_table = "/* %s: 原厂 LOS14.1 23 项 BOE 表 (pio89==0) */\n%s" % (MARK, TABLE23)
    text = text[:start] + new_table + text[end:]
    open(path, "w", encoding="utf-8", errors="surrogateescape").write(text)
    chk = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    t23 = chk[chk.find(marker):chk.find(marker)+1500]
    checks = {
        "标记存在": MARK in chk,
        "首项FF AA55A580": "{0xFF, 4, {0xAA, 0x55, 0xA5, 0x80}}" in chk,
        "末段DELAY120": "REGFLAG_DELAY, 120" in chk,
        "末段DELAY40": "REGFLAG_DELAY, 40" in chk,
        "23项表完整": "REGFLAG_END_OF_TABLE" in t23 and t23.count("\n\t{") >= 20,
    }
    for k, v in checks.items():
        print("  [%s] %s" % ("OK" if v else "FAIL", k))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
