#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""恢复原厂 ever_100 满电锁定机制（修复"充99%拔电掉70%"）。

=== 根因（2026-12-10 REA逆向 + 原厂源码逐段diff确认）===
REA izz 字符串 diff（硬证据）：
  原厂内核: [100percent-ever100] @0xd37858, [recharging] UI_SOC=%d SOC=%d
  我们内核: 两者都不存在
原厂源码 battsrc/.../mediatek/battery_common.c 有 is_uisoc_ever_100 状态机，
移植树 mt81xx/mt_battery_common.c 完全缺失。

原厂逻辑（5处，全部活跃、无#if0包裹）：
  1. static int is_uisoc_ever_100 = KAL_FALSE;         变量
  2. if (UI_SOC == 100) is_uisoc_ever_100 = TRUE;       满电置位
  3. if ((UI_SOC - SOC) > 10 && ever100) { ever100=FALSE; bat_full=FALSE; }  掉超10%解锁
  4. else if (ever100) { log... }                       满电后不跟踪下降
  5. battery_update: if(bat_full && ever100) UI_SOC=100; else Sync();  满电锁定

后果：移植树没有这层锁，拔电后 UI_SOC 直接跟随 SOC 掉到电压对应的 ~70%。
原厂靠 ever_100 在满电后锁住 UI_SOC=100，直到用户真用掉 >10%。

=== 本补丁做什么 ===
恢复上述 5 处，使用移植树自己的类型（bool/true/false），
保留移植树的改进（JEITA温度检查、bat_in_recharging_state判断）。
不碰被 #if 0 注释的死代码（reset_parameter_dod_change/battery_meter_reset 空桩）。
纯源码补丁，不动 boot.img / ramdisk / dtb，可整块删除回退。

用法：
    python patch_battery_ever100.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_common.c")
MARK = "S3PRO: ever_100"

# ---- 修改1: 变量声明 ----
VAR_ANCHOR = "bool g_charging_full_reset_bat_meter = false;"
VAR_NEW = VAR_ANCHOR + "\nstatic bool is_uisoc_ever_100 = false;  /* S3PRO: 原厂ever_100满电锁定 */"

# ---- 修改2: 100percent_tracking 里的置位+解锁 ----
# 锚点: "resetBatteryMeter = true;\n\t\t}\n\n\t\tbattery_log(BAT_LOG_FULL,\n\t\t\t    \"[Battery] mt_battery_100percent_tracking(), Charging full first"
TRACK_ANCHOR = (
    "\t\t\tresetBatteryMeter = true;\n"
    "\t\t}\n\n"
    "\t\tbattery_log(BAT_LOG_FULL,\n"
    "\t\t\t    \"[Battery] mt_battery_100percent_tracking(), Charging full first UI(%d), reset(%d) \\r\\n\",\n"
    "\t\t\t    BMT_status.UI_SOC, resetBatteryMeter);\n"
)
TRACK_NEW = (
    "\t\t\tresetBatteryMeter = true;\n"
    "\t\t}\n\n"
    "\t\t/* S3PRO: ever_100 — 恢复原厂满电状态机 */\n"
    "\t\tif (BMT_status.UI_SOC == 100)\n"
    "\t\t\tis_uisoc_ever_100 = true;\n"
    "\t\tif ((BMT_status.UI_SOC - BMT_status.SOC) > 10 && is_uisoc_ever_100 == true) {\n"
    "\t\t\tis_uisoc_ever_100 = false;\n"
    "\t\t\tBMT_status.bat_full = false;\n"
    "\t\t}\n\n"
    "\t\tbattery_log(BAT_LOG_FULL,\n"
    "\t\t\t    \"[Battery] mt_battery_100percent_tracking(), Charging full first UI(%d), reset(%d) \\r\\n\",\n"
    "\t\t\t    BMT_status.UI_SOC, resetBatteryMeter);\n"
)

# ---- 修改2b: else 分支改成 else-if(ever100) + else ----
ELSE_ANCHOR = (
    "\t} else {\n"
    "\t\t/* charging is not full,  UI keep 99% if reaching 100%, */\n"
)
ELSE_NEW = (
    "\t} else if (is_uisoc_ever_100 == true) {\n"
    "\t\t/* S3PRO: ever_100 — 满过电则不再跟踪下降（原厂） */\n"
    "\t\tbattery_log(BAT_LOG_FULL, \"[100percent-ever100],UI_SOC=%d SOC=%d\\n\",\n"
    "\t\t\t    BMT_status.UI_SOC, BMT_status.SOC);\n"
    "\t} else {\n"
    "\t\t/* charging is not full,  UI keep 99% if reaching 100%, */\n"
)

# ---- 修改3: battery_update 里的满电锁定 ----
UPDATE_ANCHOR = (
    "\tif (resetBatteryMeter == true)\n"
    "\t\tbattery_meter_reset(true);\n"
    "\telse\n"
    "\t\tmt_battery_Sync_UI_Percentage_to_Real();\n"
)
UPDATE_NEW = (
    "\tif (resetBatteryMeter == true)\n"
    "\t\tbattery_meter_reset(true);\n"
    "\t/* S3PRO: ever_100 — 满电后锁定 UI_SOC=100（原厂） */\n"
    "\telse if (BMT_status.bat_full == true && is_uisoc_ever_100 == true) {\n"
    "\t\tBMT_status.UI_SOC = 100;\n"
    "\t\tbattery_log(BAT_LOG_FULL, \"[recharging] UI_SOC=%d, SOC=%d\\n\",\n"
    "\t\t\t    BMT_status.UI_SOC, BMT_status.SOC);\n"
    "\t} else\n"
    "\t\tmt_battery_Sync_UI_Percentage_to_Real();\n"
)


def patch_text(src):
    if MARK in src:
        return src, ["已打过补丁"]
    changes = []
    out = src

    for label, anchor, new in [
        ("ever_100 变量声明", VAR_ANCHOR, VAR_NEW),
        ("100percent 置位+解锁", TRACK_ANCHOR, TRACK_NEW),
        ("100percent else-if 分支", ELSE_ANCHOR, ELSE_NEW),
        ("battery_update 满电锁定", UPDATE_ANCHOR, UPDATE_NEW),
    ]:
        if anchor not in out:
            raise SystemExit("锚点未找到: %s —— 源码结构不符，中止" % label)
        if out.count(anchor) != 1:
            raise SystemExit("锚点不唯一(%d处): %s，中止" % (out.count(anchor), label))
        out = out.replace(anchor, new, 1)
        changes.append(label)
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
    print("[ok] ever_100 补丁完成：%s" % ", ".join(changes))


if __name__ == "__main__":
    main()
