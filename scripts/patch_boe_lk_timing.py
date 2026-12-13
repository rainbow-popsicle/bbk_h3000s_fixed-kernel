#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_BOE_LK_TIMING：把 BOE 驱动 resume 的上电/RESET 延时精确对齐 LK 原厂。

=== 依据 ===
原厂 legacy 驱动 nt35523_wqxga_dsi_vdo_sharp.c 的 lcm_resume 权威时序：
    VSP_EN=1  +2ms  (+tps65132 i2c)  +12ms
    VSN_EN=1  +2ms  (+tps65132 i2c)  +24ms
    RST_EN=1  +12ms
    RST_EN=0  +12ms       <- RESET 低脉宽 12ms
    RST_EN=1  +32ms       <- RESET 后稳定 32ms
    push_table(...)

当前 BOE 驱动：
    ENP=1  +2ms
    ENN=1  +15ms          <- LK 是 24ms
    RST=1  +5ms
    RST=0  +2ms           <- LK 是 12ms（低脉宽差 6 倍！）
    RST=1  +15ms          <- LK 是 32ms
    push_table(...)

RESET 低脉宽只有 LK 的 1/6，面板从 deep sleep 复位不充分
-> 内部状态机卡住 -> 不回应 DCS -> RX_LPDT=0(trig=0) -> 黑屏。
LK 冷启动用完整时序所以能亮。这是"冷启动复刻"的核心。

=== 本补丁 ===
把 resume 的上电/RESET 延时改成 LK 精确值：
    ENP +2ms, ENN +24ms, RST up +12ms, down +12ms, up +32ms
幂等、自检。

用法: python patch_boe_lk_timing.py <s3pro-kernel根> [--dry-run]
"""

import os
import sys

MARK = "S3PRO_BOE_LK_TIMING"
TARGET = "kernel-patches/boe-lcm/nt35523_fhd_vdo_boe.c"

# 精确匹配当前 resume 的上电+RESET 块
OLD = '''\t\t/* 1V8 / VSP share one pin on this board (ENP). */
\t\tlcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ONE);
\t\tMDELAY(2);
\t\tlcm_set_gpio_output(GPIO_LCD_ENN, GPIO_OUT_ONE);
\t\tMDELAY(15);

\t\t/* S3PRO_BOE_GPIO_FIX: 按原厂 legacy 驱动同步拉两个复位脚。
\t\t * 单拉一个复位脚无法让面板从 deep sleep 复位。 */
\t\tpr_alert("[S3PRO_BOE_GPIO_FIX] rst=%d rst_new=%d enp=%d enn=%d\\n",
\t\t\t GPIO_LCD_RST, GPIO_LCD_RST_NEW, GPIO_LCD_ENP, GPIO_LCD_ENN);
\t\tif (GPIO_LCD_RST > 0) {
\t\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\t\tif (GPIO_LCD_RST_NEW > 0)
\t\t\t\tlcm_set_gpio_output(GPIO_LCD_RST_NEW, GPIO_OUT_ONE);
\t\t\tMDELAY(12);
\t\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\t\t\tif (GPIO_LCD_RST_NEW > 0)
\t\t\t\tlcm_set_gpio_output(GPIO_LCD_RST_NEW, GPIO_OUT_ZERO);
\t\t\tMDELAY(12);
\t\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\t\tif (GPIO_LCD_RST_NEW > 0)
\t\t\t\tlcm_set_gpio_output(GPIO_LCD_RST_NEW, GPIO_OUT_ONE);
\t\t\tMDELAY(32);
\t\t}'''

NEW = '''\t\t/* S3PRO_BOE_LK_TIMING: 精确复刻 LK 原厂上电/RESET 时序。
\t\t * LK: VSP +2/+12, VSN +2/+24, RST up12/down12/up32。
\t\t * 原 RESET 低脉宽只有 2ms（LK 是 12ms），面板复位不充分。 */
\t\tpr_alert("[S3PRO_BOE_LK_TIMING] resume power-on sequence (LK timing)\\n");
\t\tlcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ONE);
\t\tMDELAY(14);  /* LK: 2+12 */
\t\tlcm_set_gpio_output(GPIO_LCD_ENN, GPIO_OUT_ONE);
\t\tMDELAY(26);  /* LK: 2+24 */
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\tMDELAY(12);  /* LK: rst up1 */
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\t\tMDELAY(12);  /* LK: rst down 12ms */
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\tMDELAY(32);  /* LK: rst up2 32ms */'''

# 兼容未打 GPIO_FIX 的版本（用旧锚点）
OLD2 = '''\t\t/* 1V8 / VSP share one pin on this board (ENP). */
\t\tlcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ONE);
\t\tMDELAY(2);
\t\tlcm_set_gpio_output(GPIO_LCD_ENN, GPIO_OUT_ONE);
\t\tMDELAY(15);

\t\t/* Reset: high -> low -> high (matches reversed 0x458420). */
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\tMDELAY(5);
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\t\tMDELAY(2);
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\tMDELAY(15);'''

NEW2 = '''\t\t/* S3PRO_BOE_LK_TIMING: 精确复刻 LK 原厂上电/RESET 时序。
\t\t * LK: VSP +2/+12, VSN +2/+24, RST up12/down12/up32。 */
\t\tpr_alert("[S3PRO_BOE_LK_TIMING] resume power-on sequence (LK timing)\\n");
\t\tlcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ONE);
\t\tMDELAY(14);
\t\tlcm_set_gpio_output(GPIO_LCD_ENN, GPIO_OUT_ONE);
\t\tMDELAY(26);
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\tMDELAY(12);
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\t\tMDELAY(12);
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\tMDELAY(32);'''


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args:
        print("usage: patch_boe_lk_timing.py <s3pro-kernel_root> [--dry-run]")
        return 2
    root = args[0]
    path = os.path.join(root, TARGET)
    if not os.path.isfile(path):
        print("!! 找不到:", path)
        return 1
    text = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    if MARK in text:
        print("== 已打过 S3PRO_BOE_LK_TIMING，跳过（幂等）")
        return 0
    old, new = (OLD, NEW) if text.count(OLD) == 1 else (OLD2, NEW2)
    if text.count(old) != 1:
        print("!! 锚点匹配 %d 次（应为1），中止" % text.count(old))
        return 1
    if dry:
        print("dry-run: 锚点唯一匹配（%s），可安全应用" % ("GPIO_FIX版" if old is OLD else "原版"))
        return 0
    text = text.replace(old, new, 1)
    text = "/* S3PRO_BOE_LK_TIMING: resume 上电/RESET 时序对齐 LK */\n" + text
    open(path, "w", encoding="utf-8", errors="surrogateescape").write(text)
    chk = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    checks = {
        "标记存在": MARK in chk,
        "MDELAY14": "MDELAY(14)" in chk,
        "MDELAY26": "MDELAY(26)" in chk,
        "RESET低12ms": chk.count("MDELAY(12)") >= 2,
        "RESET后32ms": "MDELAY(32)" in chk,
        "pr_alert": 'pr_alert("[S3PRO_BOE_LK_TIMING]' in chk,
    }
    for k, v in checks.items():
        print("  [%s] %s" % ("OK" if v else "FAIL", k))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
