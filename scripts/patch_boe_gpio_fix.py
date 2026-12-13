#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_BOE_GPIO_FIX：修复 BOE 屏驱 GPIO 名字与 DTS 不匹配，导致
RESET/供电代码全部空操作的根因。

=== 根因（设备树 + 源码铁证）===
DTS xiaomi8176_tb_c9_n.dts 的 &lcm 节点定义：
    gpio_lcm_vsp_en     = <&pio 8 0>;
    gpio_lcm_vsn_en     = <&pio 13 0>;
    gpio_lcm_rst_en     = <&pio 127 0>;      -> GPIO 1016
    gpio_lcm_rst_en_new = <&pio6397 14 0>;   -> PMIC GPIO (第二复位脚)
    gpio_lcm_1v8_en     = <&pio 71 0>;

但当前 BOE 驱动 lcm_get_gpio_infor() 读的是：
    gpio_lcd_id / gpio_lcd_rst / gpio_lcd_enp / gpio_lcd_enn
—— DTS 里一个都不存在！of_get_named_gpio 全返回 -ENOENT(-2)，
gpio_request(-2) 全失败 → lcm_resume 里的 ENP/ENN/RST 脉冲全部作用在
无效负数上，面板 RESET 从未真正发出！

原厂 legacy 驱动(nt35523_wqxga_dsi_vdo_sharp.c) 的权威 resume 序列：
    VSP_EN=1 +2ms +tps65132 +12ms
    VSN_EN=1 +2ms +tps65132 +24ms
    RST_EN=1 且 RST_EN_NEW=1  +12ms
    RST_EN=0 且 RST_EN_NEW=0  +12ms
    RST_EN=1 且 RST_EN_NEW=1  +32ms
    push_table(...)
两个复位脚必须同步拉。我们只用一个(还是错的) → 面板 deep sleep 后醒不来
→ RX_LPDT=0(trig=0) → 黑屏。LK 冷启动用正确 GPIO → 能亮。

=== 本补丁做什么 ===
修正 nt35523_fhd_vdo_boe.c 的 GPIO 名字映射 + 加入 RST_EN_NEW 同步控制：
1. of_get_named_gpio 用 DTS 正确名字
2. 新增 GPIO_LCD_RST_NEW
3. lcm_resume: 按 LK 时序同步拉 RST/RST_NEW (up12/down12/up32)
4. lcm_suspend_power: 同步拉低两个复位脚

幂等、自检。改动 BOE 源码文件（patch_boe_lcm.py 会从这里复制）。

用法: python patch_boe_gpio_fix.py <s3pro-kernel根> [--dry-run]
"""

import os
import sys

MARK = "S3PRO_BOE_GPIO_FIX"
TARGET = "kernel-patches/boe-lcm/nt35523_fhd_vdo_boe.c"

# 1) GPIO 变量名声明
OLD_DECL = """static unsigned int GPIO_LCD_RST;
static unsigned int GPIO_LCD_ENP;
static unsigned int GPIO_LCD_ENN;
static unsigned int GPIO_LCD_ID;"""
NEW_DECL = """static unsigned int GPIO_LCD_RST;
static unsigned int GPIO_LCD_RST_NEW;  /* S3PRO_BOE_GPIO_FIX: PMIC 第二复位脚 */
static unsigned int GPIO_LCD_ENP;
static unsigned int GPIO_LCD_ENN;
static unsigned int GPIO_LCD_ID;"""

# 2) of_get_named_gpio 名字修正
OLD_GET = '''\tGPIO_LCD_ID  = of_get_named_gpio(node, "gpio_lcd_id", 0);
\tGPIO_LCD_RST = of_get_named_gpio(node, "gpio_lcd_rst", 0);
\tGPIO_LCD_ENP = of_get_named_gpio(node, "gpio_lcd_enp", 0);
\tGPIO_LCD_ENN = of_get_named_gpio(node, "gpio_lcd_enn", 0);

\tgpio_request(GPIO_LCD_ID, "GPIO_LCD_ID");
\tgpio_request(GPIO_LCD_RST, "GPIO_LCD_RST");
\tgpio_request(GPIO_LCD_ENP, "GPIO_65132_ENP");
\tgpio_request(GPIO_LCD_ENN, "GPIO_65132_ENN");'''

NEW_GET = '''\t/* S3PRO_BOE_GPIO_FIX: 用 DTS xiaomi8176_tb_c9_n.dts &lcm 的正确名字。
\t * 旧名字 gpio_lcd_* 在 DTS 里根本不存在 -> of_get_named_gpio 返回 -ENOENT,
\t * 所有 RESET/供电操作作用在负数上完全无效 -> 面板睡死醒不来。 */
\tGPIO_LCD_ID     = of_get_named_gpio(node, "gpio_lcd_id", 0);
\tGPIO_LCD_RST    = of_get_named_gpio(node, "gpio_lcm_rst_en", 0);
\tGPIO_LCD_RST_NEW = of_get_named_gpio(node, "gpio_lcm_rst_en_new", 0);
\tGPIO_LCD_ENP    = of_get_named_gpio(node, "gpio_lcm_vsp_en", 0);
\tGPIO_LCD_ENN    = of_get_named_gpio(node, "gpio_lcm_vsn_en", 0);

\tif (GPIO_LCD_RST > 0)
\t\tgpio_request(GPIO_LCD_RST, "GPIO_LCD_RST");
\tif (GPIO_LCD_RST_NEW > 0)
\t\tgpio_request(GPIO_LCD_RST_NEW, "GPIO_LCD_RST_NEW");
\tif (GPIO_LCD_ENP > 0)
\t\tgpio_request(GPIO_LCD_ENP, "GPIO_65132_ENP");
\tif (GPIO_LCD_ENN > 0)
\t\tgpio_request(GPIO_LCD_ENN, "GPIO_65132_ENN");'''

# 3) resume 复位序列：加入 RST_NEW 同步
OLD_RST = '''\t\t/* Reset: high -> low -> high (matches reversed 0x458420). */
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\tMDELAY(5);
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\t\tMDELAY(2);
\t\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
\t\tMDELAY(15);'''
NEW_RST = '''\t\t/* S3PRO_BOE_GPIO_FIX: 按原厂 legacy 驱动同步拉两个复位脚。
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

# 4) suspend_power 同步拉低
OLD_SUS = '''\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\tMDELAY(5);
}'''
NEW_SUS = '''\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\tif (GPIO_LCD_RST_NEW > 0)
\t\tlcm_set_gpio_output(GPIO_LCD_RST_NEW, GPIO_OUT_ZERO);
\tMDELAY(5);
}'''

PATCHES = [
    ("GPIO声明", OLD_DECL, NEW_DECL),
    ("GPIO名字映射", OLD_GET, NEW_GET),
    ("resume双复位脚序列", OLD_RST, NEW_RST),
    ("suspend双复位脚", OLD_SUS, NEW_SUS),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args:
        print("usage: patch_boe_gpio_fix.py <s3pro-kernel_root> [--dry-run]")
        return 2
    root = args[0]
    path = os.path.join(root, TARGET)
    if not os.path.isfile(path):
        print("!! 找不到:", path)
        return 1
    text = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    if MARK in text:
        print("== 已打过 S3PRO_BOE_GPIO_FIX，跳过（幂等）")
        return 0
    for name, old, new in PATCHES:
        cnt = text.count(old)
        if cnt != 1:
            print("!! [%s] 锚点匹配 %d 次（应为1），中止" % (name, cnt))
            return 1
    if dry:
        print("dry-run: 4 处锚点全部唯一匹配，可安全应用")
        return 0
    for name, old, new in PATCHES:
        text = text.replace(old, new, 1)
    # 加标记注释到文件头
    text = "/* S3PRO_BOE_GPIO_FIX: 修正 GPIO 名字映射 + 双复位脚同步 */\n" + text
    open(path, "w", encoding="utf-8", errors="surrogateescape").write(text)
    chk = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    checks = {
        "标记存在": MARK in chk,
        "DTS正确名字gpio_lcm_rst_en": '"gpio_lcm_rst_en"' in chk,
        "第二复位脚gpio_lcm_rst_en_new": '"gpio_lcm_rst_en_new"' in chk,
        "RST_NEW声明": "GPIO_LCD_RST_NEW;" in chk,
        "resume双拉": chk.count("GPIO_LCD_RST_NEW, GPIO_OUT_ONE") >= 2,
        "suspend双拉低": "GPIO_LCD_RST_NEW, GPIO_OUT_ZERO" in chk,
        "gpio_request有保护": "if (GPIO_LCD_RST > 0)" in chk,
        "pr_alert标记": 'pr_alert("[S3PRO_BOE_GPIO_FIX]' in chk,
    }
    for k, v in checks.items():
        print("  [%s] %s" % ("OK" if v else "FAIL", k))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
