#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""恢复原厂的 RTC 电量保存（修复重启跳变 / 充不满 99%）。

=== 根因（2026-12-10 实机 + 原厂源码逆向确认）===
开机日志：
    dod_init: 3992, 67, 11, 69     HW_OCV=3992 HW_SOC=67 SW_SOC=11 RTC=69
    [S3PRO] soc base from dod_init: soc=68
开机前实际电量 51%，但 RTC 里存的是 69 —— 差 18 个点。

原因：原厂在 battery_update() 里【每次】把 UI_SOC 写回 RTC：
    drivers/power/mediatek/battery_common.c:1959-1961
        if (BMT_status.UI_SOC <= 1) set_rtc_spare_fg_value(1);
        else set_rtc_spare_fg_value(BMT_status.UI_SOC);
但移植树用的 mt81xx/mt_battery_common.c 里【完全没有这段】，
导致 RTC 永远停在开机时的虚高值，运行时 SOC 变化从不写回。

后果链：
    RTC 虚高 → 下次开机 dod_init 用它仲裁出偏高的 soc_base
    → 库仑计从错误起点累计 → 充电时到不了 100%（卡 99%）
    → 拔电后基准回归 → "快速掉电"
    → 这就是重启跳变 + 充不满 + 前段不耐用的共同根因。

RTC 实现可用性：
    mt81xx/mt_battery_meter.c 里的 set_rtc_spare_fg_value 是 weak 空桩，
    真正实现在 drivers/misc/mediatek/rtc/mtk_rtc_common.c:212（非 weak，
    CONFIG_MTK_RTC=y，设备开机能读到 RTC=69 证明读路径可用）。
    写路径同样可用，只是从来没被调用。

=== 修法 ===
在 mt81xx/mt_battery_common.c 的 battery_update() 里，
"UI_SOC=(%d)" 日志之后、mt_battery_update_EM() 之前插入原厂的 RTC 写入。
纯源码补丁，不动 boot.img / ramdisk / dtb，失败可整行删除回退。

用法：
    python patch_battery_rtc.py <内核树根> [--dry-run]
"""
import os
import re
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_common.c")

# 锚点：mt81xx battery_update() 里的 UI_SOC 日志 + 紧随的 EM 更新
ANCHOR = (
    '\tbattery_log(BAT_LOG_FULL, "UI_SOC=(%d), resetBatteryMeter=(%d)\\n",\n'
    '\t\t    BMT_status.UI_SOC, resetBatteryMeter);\n'
)
# 插入内容：原厂 RTC 写入逻辑
INSERT = ANCHOR + (
    '\n'
    '\t/* S3PRO: 恢复原厂 RTC 电量保存（drivers/power/mediatek/battery_common.c\n'
    '\t * 1959-1961）。移植树漏了这段，导致 RTC 永远停在开机虚高值，\n'
    '\t * 重启后 soc_base 偏高 → 库仑计从错起点算 → 充不满99%/重启跳变。\n'
    '\t * set_rtc_spare_fg_value 的 weak 空桩会被 mtk_rtc_common.c 的实现覆盖。 */\n'
    '\tif (BMT_status.UI_SOC <= 1)\n'
    '\t\tset_rtc_spare_fg_value(1);\n'
    '\telse\n'
    '\t\tset_rtc_spare_fg_value(BMT_status.UI_SOC);\n'
)
MARK = "S3PRO: 恢复原厂 RTC 电量保存"


def patch_text(src):
    if MARK in src:
        return src, ["已打过补丁"]
    changes = []
    if ANCHOR not in src:
        raise SystemExit("锚点未找到：UI_SOC 日志行，源码结构不符，中止")
    if src.count(ANCHOR) != 1:
        raise SystemExit("锚点不唯一（%d 处），中止" % src.count(ANCHOR))
    out = src.replace(ANCHOR, INSERT, 1)
    changes.append("battery_update(RTC 写入)")
    return out, changes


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
    print("[ok]  RTC 电量保存补丁完成：%s" % ", ".join(changes))


if __name__ == "__main__":
    main()
