#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把充电截止电压(CV)从 4.2V 提到 4.35V（按用户拆机确认的电池规格）。

=== 背景（2026-12-10）===
用户拆机确认电池截止电压 4.35V。原厂 CV 表支持到 4384mV（56项），
但移植树 bq24196.c 的 VBAT_CV_VTH 被砍到 4304mV（51项），
且配置 .battery_cv_voltage = 4200mV。

=== 修法（两处）===
1. bq24196.c: 补回 CV 表尾部 5 项（4320000..4384000），恢复原厂完整表
2. mt_battery_common.c: .battery_cv_voltage 4200mV → BATTERY_VOLT_04_350000_V(4350mV)

charging_set_cv_voltage() 有 fallback 会把 4350000 snap 到最接近的表值 4352000。
VREG 是 6 位(0x3F)，56 项在寄存器范围内，安全。

⚠️ 注意：这会让电池充到 4.35V（比原厂 4.2V 保守策略高），
   会加速电池老化。用户已明确确认要 4.35V。

纯源码补丁，不动 boot.img / ramdisk / dtb，可整块回退。

用法：
    python patch_cv_4350.py <内核树根> [--dry-run]
"""
import os
import sys

CV_FILE = os.path.join("drivers", "power", "mt81xx", "bq24196.c")
BAT_FILE = os.path.join("drivers", "power", "mt81xx", "mt_battery_common.c")
MARK = "S3PRO: CV 4.35V"

# CV 表尾部：4304000 之后补回原厂的 5 项
CV_TABLE_ANCHOR = "\t4272000, 4288000, 4304000\n};"
CV_TABLE_NEW = (
    "\t4272000, 4288000, 4304000,\n"
    "\t4320000, 4336000, 4352000, 4368000, 4384000\n"
    "\t/* S3PRO: CV 4.35V — 补回原厂被砍的表尾 */\n"
    "};"
)

# 配置值：4.2V → 4.35V（原厂浮动电压宏）
CV_VALUE_ANCHOR = "\t.battery_cv_voltage = BATTERY_VOLT_04_200000_V,"
CV_VALUE_NEW = "\t.battery_cv_voltage = BATTERY_VOLT_04_350000_V,  /* S3PRO: CV 4.35V */"

# JEITA 常温区间 CV：也必须改，否则充电时 JEITA 会用这俩覆盖 battery_cv_voltage
# 设备温度 20-26°C 正好落在 pos_15_to_pos_45 或 pos_0_to_pos_15 区间
# 高温区间(>45°C)保持 4.1V 安全保护，不动
JEITA_ANCHOR = (
    "\t.jeita_temp_pos_15_to_pos_45_cv_voltage = BATTERY_VOLT_04_200000_V,\n"
    "\t.jeita_temp_pos_0_to_pos_15_cv_voltage = BATTERY_VOLT_04_200000_V,"
)
JEITA_NEW = (
    "\t.jeita_temp_pos_15_to_pos_45_cv_voltage = BATTERY_VOLT_04_350000_V,  /* S3PRO: 4.35V */\n"
    "\t.jeita_temp_pos_0_to_pos_15_cv_voltage = BATTERY_VOLT_04_350000_V,  /* S3PRO: 4.35V */"
)


def patch_file(path, anchor, new, label, already_marker, changes):
    if not os.path.exists(path):
        raise SystemExit("找不到目标文件: %s" % path)
    src = open(path, encoding="utf-8", errors="replace").read()
    if already_marker in src:
        changes.append(label + "(已打过)")
        return
    if anchor not in src:
        raise SystemExit("锚点未找到: %s —— 源码结构不符，中止" % label)
    if src.count(anchor) != 1:
        raise SystemExit("锚点不唯一(%d处): %s，中止" % (src.count(anchor), label))
    out = src.replace(anchor, new, 1)
    open(path, "w", encoding="utf-8").write(out)
    changes.append(label)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(1)
    root = sys.argv[1]
    dry = "--dry-run" in sys.argv
    cv_path = os.path.join(root, CV_FILE)
    bat_path = os.path.join(root, BAT_FILE)

    if dry:
        # 只读检查锚点存在
        for path, anchor, label in [
            (cv_path, CV_TABLE_ANCHOR, "CV表补回原厂尾部"),
            (bat_path, CV_VALUE_ANCHOR, "CV配置4.2V→4.35V"),
            (bat_path, JEITA_ANCHOR, "JEITA常温CV→4.35V"),
        ]:
            if not os.path.exists(path):
                print("[dry] 缺失文件:", path)
                continue
            s = open(path, encoding="utf-8", errors="replace").read()
            print("[dry] %s: 锚点存在=%s" % (label, anchor in s))
        return

    changes = []
    patch_file(cv_path, CV_TABLE_ANCHOR, CV_TABLE_NEW, "CV表补回原厂尾部",
               "S3PRO: CV 4.35V", changes)
    patch_file(bat_path, CV_VALUE_ANCHOR, CV_VALUE_NEW, "CV配置4.2V→4.35V",
               "battery_cv_voltage = BATTERY_VOLT_04_350000_V", changes)
    patch_file(bat_path, JEITA_ANCHOR, JEITA_NEW, "JEITA常温CV→4.35V",
               "jeita_temp_pos_15_to_pos_45_cv_voltage = BATTERY_VOLT_04_350000_V", changes)
    print("[ok] CV 4.35V 补丁完成：%s" % ", ".join(changes))


if __name__ == "__main__":
    main()
