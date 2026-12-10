#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把非标准充电器的充电电流从 1.5A 提到 2A。

=== 背景（2026-12-10 定位）===
用户实测最大充电电流只有 1.6A。根因：
  mt_switch_charging.c 的 select_charging_curret()：
    NONSTANDARD_CHARGER 分支 → non_std_ac_charger_current = 150000 (1.5A)
  第三方充电器 D+/D- 不符合标准，被识别成 NONSTANDARD_CHARGER，
  于是限到 1.5A（实测 1.6A 是 1.5A + 波动）。
  而 STANDARD_CHARGER 分支本来就是 ac_charger_current = 200000 (2A)。

=== 安全性 ===
  - bq24196 CS_VTH 表最大 224000 (2.24A)，硬件支持
  - 电池 7200mAh，2A = 0.28C，远低于 1C 安全上限
  - input current 仍走充电 IC 的 D+/D- 硬件识别 + IINLIM 过流保护
  - 与原厂 STANDARD_CHARGER 的 2A 完全一致

=== 修法 ===
把 mt_battery_common.c 里 .non_std_ac_charger_current 的默认值
从 CHARGE_CURRENT_1500_00_MA 改为 CHARGE_CURRENT_2000_00_MA。
纯源码补丁，不动 boot.img / ramdisk / dtb。

注意：如果 DTB 里有 non_std_ac_charger_current 属性会覆盖此默认值。
实测 boot.dtb 里没有该属性（确认过），所以补丁有效。

用法：
    python patch_charge_current.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_common.c")
OLD = "\t.non_std_ac_charger_current = CHARGE_CURRENT_1500_00_MA,"
NEW = "\t.non_std_ac_charger_current = CHARGE_CURRENT_2000_00_MA,"
MARK = "S3PRO: non_std 充电电流 2A"


def patch_text(src):
    if NEW in src:
        return src, ["已打过补丁"]
    if OLD not in src:
        raise SystemExit("锚点未找到：non_std_ac_charger_current = 1500mA，源码结构不符")
    if src.count(OLD) != 1:
        raise SystemExit("锚点不唯一（%d 处），中止" % src.count(OLD))
    out = src.replace(OLD, NEW + "  /* S3PRO: 1.5A->2A */", 1)
    return out, ["non_std_ac_charger_current 1500->2000mA"]


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(1)
    root = sys.argv[1]
    dry = "--dry-run" in sys.argv
    path = os.path.join(root, TARGET)
    if not os.path.exists(path):
        raise SystemExit("找不到目标文件: %s" % path)
    src = open(path, encoding="utf-8", errors="replace").read()
    out, changes = patch_text(src)
    if changes == ["已打过补丁"]:
        print("[ok]  已打过补丁，跳过")
        return
    if dry:
        print("[dry] 会修改 %d 处：%s" % (len(changes), ", ".join(changes)))
        return
    open(path, "w", encoding="utf-8").write(out)
    print("[ok]  充电电流补丁完成：%s" % ", ".join(changes))


if __name__ == "__main__":
    main()
