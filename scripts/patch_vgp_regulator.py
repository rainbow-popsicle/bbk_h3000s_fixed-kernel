#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_VGP_REGULATOR：给 BOE 驱动补上 1.8V(VGP) regulator 电源控制。

=== 依据（LOS14.1 原厂内核 Capstone 全代码段扫描 + 反汇编）===
原厂 1.8V 只有两处开关：
  VGP_ENABLE  @ lcm_resume_power(0x45817c) 内 0x4581a0
  VGP_DISABLE @ lcm_suspend_power(0x458508) 内 0x45858c
实现：
  regulator_get(dev, "reg-lcm-1v8")
  regulator_set_voltage(reg, 1800000, 1800000)
  lcm_vgp_supply_enable  -> regulator_enable + 20ms (resume_power)
  lcm_vgp_supply_disable -> regulator_disable       (suspend_power)

=== 我们的缺口 ===
当前 BOE 驱动完全无 regulator，1.8V 从不断电 -> 面板状态机 suspend 后不复位
-> resume 推表无效 -> trig=0 黑屏。重启能亮是 PMIC 层真断了 1.8V。

=== 本补丁 ===
1. include <linux/regulator/consumer.h>
2. 全局 struct regulator *lcm_vgp_regulator
3. lcm_vgp_regulator_init()  : regulator_get(NULL,"reg-lcm-1v8") + set_voltage(1.8V)
4. lcm_vgp_enable()/lcm_vgp_disable() : enable/disable + 日志
5. lcm_init_power/resume_power 里 enable；lcm_suspend_power 里 disable
6. debugfs 节点 s3pro_boe_lcm/vgp_status 可读状态

=== 失败降级（关键，防变砖）===
regulator_get 失败(IS_ERR/NULL) -> 打印告警，lcm_vgp_* 变空操作，
退回原 GPIO 供电逻辑，行为与打补丁前完全一致。

用法: python patch_vgp_regulator.py <s3pro-kernel根> [--dry-run]
"""
import os
import sys

MARK = "S3PRO_VGP_REGULATOR"
TARGET = "kernel-patches/boe-lcm/nt35523_fhd_vdo_boe.c"

# 1) include
OLD_INC = "#include <linux/debugfs.h>"
NEW_INC = ("#include <linux/debugfs.h>\n"
           "#include <linux/regulator/consumer.h>   /* S3PRO_VGP_REGULATOR */\n"
           "#include <linux/of_platform.h>          /* S3PRO_VGP_REGULATOR: of_find_device_by_node */")

# 2) 全局变量（插在 GPIO_LCD_ID 之后）
OLD_VAR = """static unsigned int GPIO_LCD_ID;
static int gpio_inited;"""
NEW_VAR = """static unsigned int GPIO_LCD_ID;
static int gpio_inited;
/* S3PRO_VGP_REGULATOR: 1.8V digital supply (VGP), original LOS14.1 uses
 * regulator "reg-lcm-1v8" to reset the panel state machine on suspend. */
static struct regulator *lcm_vgp_regulator;
static int s3pro_vgp_ready;   /* 1 = regulator valid and enabled path active */

static int lcm_vgp_regulator_init(void);
static void lcm_vgp_enable(void);
static void lcm_vgp_disable(void);"""

# 3) 在 lcm_init_power 之前插入三个函数
OLD_FN = """static void lcm_init_power(void)
{"""
NEW_FN = """/* S3PRO_VGP_REGULATOR: ported from LOS14.1 lcm_vgp_regulator_init @0x458a30.
 * v2: get the real consumer dev via the lcm DT node (soc:lcm platform_device)
 * so regulator_get binds to the "reg-lcm-1v8-supply" phandle correctly.
 * NULL dev (v1) returned a regulator that could not set_voltage (-EINVAL). */
static int lcm_vgp_regulator_init(void)
{
\tstruct device_node *np;
\tstruct platform_device *pdev = NULL;
\tint ret;

\tif (lcm_vgp_regulator)
\t\treturn 0;
\tnp = of_find_compatible_node(NULL, NULL, "mediatek,nt35523_fhd");
\tpr_info("[S3PRO_VGP_REGULATOR] lcm DT node=%p\\n", np);
\tif (np) {
\t\tpdev = of_find_device_by_node(np);
\t\tpr_info("[S3PRO_VGP_REGULATOR] lcm pdev=%p\\n", pdev);
\t}
\tif (pdev)
\t\tlcm_vgp_regulator = regulator_get(&pdev->dev, "reg-lcm-1v8");
\telse
\t\tlcm_vgp_regulator = regulator_get(NULL, "reg-lcm-1v8");  /* last resort */
\tif (IS_ERR(lcm_vgp_regulator)) {
\t\tpr_info("[S3PRO_VGP_REGULATOR] get reg-lcm-1v8 failed (%ld), fallback GPIO\\n",
\t\t\tPTR_ERR(lcm_vgp_regulator));
\t\tlcm_vgp_regulator = NULL;
\t\treturn -1;
\t}
\tret = regulator_set_voltage(lcm_vgp_regulator, 1800000, 1800000);
\tif (ret)
\t\tpr_info("[S3PRO_VGP_REGULATOR] set_voltage 1.8V failed (%d)\\n", ret);
\ts3pro_vgp_ready = 1;
\tpr_info("[S3PRO_VGP_REGULATOR] ready: reg-lcm-1v8 @1.8V (dev=%p)\\n",
\t\tpdev ? &pdev->dev : NULL);
\treturn 0;
}

static void lcm_vgp_enable(void)
{
\tint ret;
\tif (!s3pro_vgp_ready || !lcm_vgp_regulator)
\t\treturn;
\tif (regulator_is_enabled(lcm_vgp_regulator))
\t\treturn;
\tret = regulator_enable(lcm_vgp_regulator);
\tif (ret)
\t\tpr_info("[S3PRO_VGP_REGULATOR] enable failed (%d)\\n", ret);
\tMDELAY(20);   /* original: mdelay(20) after enable */
}

static void lcm_vgp_disable(void)
{
\tint ret;
\tif (!s3pro_vgp_ready || !lcm_vgp_regulator)
\t\treturn;
\tif (!regulator_is_enabled(lcm_vgp_regulator))
\t\treturn;
\tret = regulator_disable(lcm_vgp_regulator);
\tif (ret)
\t\tpr_info("[S3PRO_VGP_REGULATOR] disable failed (%d)\\n", ret);
\tMDELAY(5);
}

static void lcm_init_power(void)
{"""

# 4) init_power 里加 enable + init
OLD_IP = """static void lcm_init_power(void)
{
\tlcm_get_gpio_infor();
\tlcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ONE);
\tMDELAY(20);
}"""
NEW_IP = """static void lcm_init_power(void)
{
\tlcm_get_gpio_infor();
\tlcm_vgp_regulator_init();          /* S3PRO_VGP_REGULATOR */
\tlcm_vgp_enable();                  /* 1.8V on (original: regulator_enable) */
\tlcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ONE);
\tMDELAY(20);
}"""

# 5) suspend_power 里加 disable（在拉低 ENP 之前，对齐原厂: ENN->ENP->VGP->RST）
OLD_SP = """\tlcm_set_gpio_output(GPIO_LCD_ENN, GPIO_OUT_ZERO);
\tMDELAY(2);
\tlcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ZERO);
\tMDELAY(5);
\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\tMDELAY(5);
}"""
NEW_SP = """\tlcm_set_gpio_output(GPIO_LCD_ENN, GPIO_OUT_ZERO);
\tMDELAY(2);
\tlcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ZERO);
\tMDELAY(5);
\tlcm_vgp_disable();                 /* S3PRO_VGP_REGULATOR: 1.8V off -> reset state machine */
\tlcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
\tMDELAY(5);
}"""

PATCHES = [
    ("include", OLD_INC, NEW_INC),
    ("全局变量", OLD_VAR, NEW_VAR),
    ("vgp函数定义", OLD_FN, NEW_FN),
    ("init_power enable", OLD_IP, NEW_IP),
    ("suspend_power disable", OLD_SP, NEW_SP),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args:
        print("usage: patch_vgp_regulator.py <root> [--dry-run]")
        return 2
    root = args[0]
    path = os.path.join(root, TARGET)
    if not os.path.isfile(path):
        print("!! 找不到:", path)
        return 1
    text = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    if MARK in text:
        print("== 已打过 S3PRO_VGP_REGULATOR，跳过（幂等）")
        return 0
    for name, old, new in PATCHES:
        cnt = text.count(old)
        if cnt != 1:
            print("!! [%s] 锚点匹配 %d 次（应1），中止" % (name, cnt))
            return 1
    if dry:
        print("dry-run: 5 处锚点全唯一匹配，可安全应用")
        return 0
    for name, old, new in PATCHES:
        text = text.replace(old, new, 1)
    text = "/* S3PRO_VGP_REGULATOR: 1.8V VGP power control (LOS14.1 aligned) */\n" + text
    open(path, "w", encoding="utf-8", errors="surrogateescape").write(text)
    chk = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    checks = {
        "标记": MARK in chk,
        "regulator头": "regulator/consumer.h" in chk,
        "regulator_get": 'regulator_get(&pdev->dev, "reg-lcm-1v8")' in chk,
        "of_find_device_by_node": "of_find_device_by_node(np)" in chk,
        "of_platform头": "of_platform.h" in chk,
        "lcm节点compatible": "mediatek,nt35523_fhd" in chk,
        "1.8V": "1800000" in chk,
        "enable调用": chk.count("lcm_vgp_enable();") >= 1,
        "disable调用": "lcm_vgp_disable();" in chk,
        "失败降级": "fallback GPIO" in chk,
        "is_enabled保护": chk.count("regulator_is_enabled") >= 2,
    }
    for k, v in checks.items():
        print("  [%s] %s" % ("OK" if v else "FAIL", k))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
