#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""恢复原厂 battery_meter_reset：修复满电卡82%的根因。

=== 根因（2026-12-15 实锤）===
移植树 mt81xx/mt_battery_meter.c 的 battery_meter_reset() 函数体整个被
/* */ 注释掉，只剩 return 0（空函数）。满电时本应清零 columb、重设 DOD0
归一到 100%，但什么都不做 → 真实电量卡 82%。

原厂 battery_meter_reset @0x77eebc（68条指令，B方+我双向验证）满电时做：
    battery_meter_ctrl(HW_RESET); gFG_columb=0; gFG_pre_columb_count=0;
    gFG_DOD0 = 100 - ui; gFG_DOD1 = gFG_DOD0;
满电 ui=100 → DOD0=DOD1=0 → 电量100%。

=== 修法 ===
恢复原厂逻辑，内联实现（不跨编译单元调 mediatek 版的 reset_parameter_*，
避免链接风险——那两个函数定义在 mediatek/battery_meter.c，头文件无声明）。

纯源码，幂等，可回退。

用法: python patch_battery_meter_reset.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_battery_meter.c")
MARK = "S3PRO: battery_meter_reset restored"

# 锚点：整个空函数体（从 /* 到 */ 再 return 0）
ANCHOR = """s32 battery_meter_reset(bool bUI_SOC)
{
#if defined(CONFIG_POWER_EXT)
\treturn 0;
#else
/*
\tu32 ui_percentage = bat_get_ui_percentage();

\tif (p_bat_meter_data->enable_ocv2cv_trans) {
\t\tif (false == bUI_SOC) {
\t\t\tui_percentage = battery_meter_get_battery_soc();
\t\t\t\tbm_print(BM_LOG_FULL, "[battery_meter_reset] use meter soc: %d\\n",
\t\t\t\t ui_percentage);
\t\t}
\t}

#if defined(CONFIG_QMAX_UPDATE_BY_CHARGED_CAPACITY)
\tif (bat_is_charging_full() == true) {
\t\tif (fg_qmax_update_for_aging_flag == 1) {
\t\t\tfg_qmax_update_for_aging();
\t\t\tfg_qmax_update_for_aging_flag = 0;
\t\t}
\t}
#endif

\treset_parameter_car();
\treset_parameter_dod_full(ui_percentage);
*/
\treturn 0;
#endif
}
"""

NEW = """s32 battery_meter_reset(bool bUI_SOC)
{
#if defined(CONFIG_POWER_EXT)
\treturn 0;
#else
\t/* S3PRO: battery_meter_reset restored - align stock 3.18.35 @0x77eebc.
\t * Original body was commented out to empty return 0, caused 82% cap.
\t * Inline stock actions (no cross-unit call to mediatek helpers). */
\tu32 ui_percentage = bat_get_ui_percentage();

\tbm_print(BM_LOG_FULL, "[S3PRO] meter_reset ui=%d bUI_SOC=%d\\n",
\t\t ui_percentage, (int)bUI_SOC);

\t/* 原厂 0x6feee4: bUI_SOC==0 且 enable_ocv2cv 时用 meter soc 覆盖 */
\tif (bUI_SOC == false && p_bat_meter_data->enable_ocv2cv_trans)
\t\tui_percentage = battery_meter_get_battery_soc();

\t/* 原厂内联 reset_parameter_car(): HW_RESET + 清零库仑基准 */
\tbattery_meter_ctrl(BATTERY_METER_CMD_HW_RESET, NULL);
\tgFG_columb = 0;
\t/* gFG_pre_columb_count 在 mt81xx 编译单元被 #ifdef 包住未声明，
\t * 只是辅助统计(原厂+0x220)，不影响 DOD 主逻辑，跳过 */

\t/* 原厂内联 reset_parameter_dod_full(): DOD0/DOD1 = 100 - ui
\t * 满电 ui=100 → DOD=0 → 电量归一到100% */
\tgFG_DOD0 = 100 - ui_percentage;
\tgFG_DOD1 = gFG_DOD0;

\treturn 0;
#endif
}
"""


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
    print("[ok] battery_meter_reset 恢复补丁完成")


if __name__ == "__main__":
    main()
