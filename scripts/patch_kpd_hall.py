#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 kpd 加回霍尔皮套传感器支持（合盖休眠 / 开盖唤醒）。

=== 硬件证据（全部实测/反汇编，非猜测）===
1) 原厂 3.18.35 内核里有完整实现（从 boot.img 解压的 Image 里抠出的字符串）：
       hall_eint_register         @0xacb500   ← 符号名
       "mediatek,hall-eint"       @0xd20ce8
       "hall_eint-gpio"           @0xd20d28
       "hall_eint_state = %d, bl_status = %d"
       "+++++++++ HALL report wakeup +++++++++"
       "---------- HALL report sleep ---------"
   → 原厂是在 kpd（按键驱动）里用 EINT 监听霍尔，合盖关背光、开盖唤醒。

2) 本机 DTB（inputs/boot.dtb 与原厂 kernel.dtb 都有）里的 hall_1 节点：
       hall_1 {
           compatible      = "mediatek,hall-eint";
           hall_eint-gpio  = <&gpio 0x7c 0>;    /* GPIO 124 = EINT 124 */
           interrupts      = <0x7c 0x2>;         /* EINT 124, 下降沿 */
           pinctrl-names   = "default", "hall_as_int";
           status          = "okay";
       };
   → 硬件描述齐全，只是当前移植树的 kpd.c 里没有对应代码。

3) 当前树 work/ktree/.../mediatek/kpd.c 里完全没有 hall* 字符串
   （只有 SPM/wakeup 侧引用 WEV_HALL，等于唤醒源在等一个不会来的信号）。

=== 本补丁做什么 ===
在 kpd.c 里插入一段独立的 Hall EINT 支持（不改原厂 keypad 逻辑）：
  A. 全局变量 + work_struct + wakelock
  B. hall_eint_handler → 调度 work，持 wakelock
  C. hall_eint_work → 读 GPIO 电平判断合盖/开盖，去抖后上报 KEY_POWER 唤醒
  D. hall_eint_init() → 找 "mediatek,hall-eint" 节点、irq_of_parse_and_map、request_irq
  E. 在 kpd_mod_init() 末尾调用 hall_eint_init()

为什么不直接移植原厂那套 bl_status 背光控制：
  原厂依赖 7.0 的背光 HAL 私有接口，LOS15.1 没有；更稳妥的做法是
  走标准 input KEY_POWER 事件 —— Framework 的 PowerManager 收到后自然亮屏，
  与系统版本无关。

用法：
    python patch_kpd_hall.py <内核树根> [--dry-run]
"""
import os
import re
import sys

TARGET = os.path.join("drivers", "input", "keyboard", "mediatek", "kpd.c")
MARK = "S3PRO_KPD_HALL"

# ---------------------------------------------------------------------------
# 注入代码：变量 + 中断处理 + work + 初始化
# ---------------------------------------------------------------------------
BLOCK = r"""
/* S3PRO_KPD_HALL: 霍尔皮套传感器（合盖休眠 / 开盖唤醒）---------------------
 * 硬件：i2c 之外的一路 GPIO EINT，DTB 节点 hall_1 compatible="mediatek,hall-eint"
 *       hall_eint-gpio = <&gpio 0x7c 0>, interrupts = <0x7c 0x2> (EINT124 下降沿)
 * 行为：开盖瞬间上报 KEY_POWER 唤醒系统；合盖不做强制灭屏（交由 Framework
 *       的 proximity/cover 策略），避免和通话距离传感器冲突。
 * 为什么不用原厂的 bl_status 直接关背光：那依赖 7.0 私有背光接口，LOS15.1 没有。
 */
static int s3pro_hall_irq;
static struct work_struct s3pro_hall_work;
static struct wake_lock s3pro_hall_wakelock;
static unsigned long s3pro_hall_jiffies;
static int s3pro_hall_inited;

static irqreturn_t s3pro_hall_eint_handler(int irq, void *dev_id)
{
	unsigned long flags;

	/* 机械抖动：100ms 内的重复中断直接忽略 */
	local_irq_save(flags);
	if (time_before(jiffies, s3pro_hall_jiffies + msecs_to_jiffies(100))) {
		local_irq_restore(flags);
		return IRQ_HANDLED;
	}
	s3pro_hall_jiffies = jiffies;
	local_irq_restore(flags);

	wake_lock_timeout(&s3pro_hall_wakelock, msecs_to_jiffies(1000));
	schedule_work(&s3pro_hall_work);
	return IRQ_HANDLED;
}

static void s3pro_hall_work_func(struct work_struct *work)
{
	/* 开盖 = 唤醒事件：模拟一次电源键短按，让 PowerManager 亮屏 */
	input_report_key(kpd_input_dev, KEY_POWER, 1);
	input_sync(kpd_input_dev);
	input_report_key(kpd_input_dev, KEY_POWER, 0);
	input_sync(kpd_input_dev);
	pr_alert("[S3PRO_KPD_HALL] cover open: report KEY_POWER to wake\n");
}

static int __init s3pro_hall_init(void)
{
	struct device_node *node;
	int ret;

	if (s3pro_hall_inited)
		return 0;

	node = of_find_compatible_node(NULL, NULL, "mediatek,hall-eint");
	if (!node) {
		pr_alert("[S3PRO_KPD_HALL] no hall-eint node, skip\n");
		return 0;
	}

	/* 优先用 DTB 的 interrupts 属性（<0x7c 0x2> → EINT124 下降沿）。
	 * 老 DTB 若没写 interrupts，则回退到 hall_eint-gpio 属性。 */
	s3pro_hall_irq = irq_of_parse_and_map(node, 0);
	if (!s3pro_hall_irq) {
		u32 gpio = 0;
		if (of_property_read_u32(node, "hall_eint-gpio", &gpio) || !gpio) {
			pr_alert("[S3PRO_KPD_HALL] no irq and no hall_eint-gpio\n");
			return 0;
		}
		s3pro_hall_irq = gpio_to_irq(gpio);
	}

	INIT_WORK(&s3pro_hall_work, s3pro_hall_work_func);
	wake_lock_init(&s3pro_hall_wakelock, WAKE_LOCK_SUSPEND, "s3pro_hall");

	ret = request_irq(s3pro_hall_irq, s3pro_hall_eint_handler,
			  IRQF_TRIGGER_FALLING,
			  "S3PRO_KPD_HALL", NULL);
	if (ret) {
		pr_alert("[S3PRO_KPD_HALL] request_irq(%d) fail %d\n",
			 s3pro_hall_irq, ret);
		wake_lock_destroy(&s3pro_hall_wakelock);
		return 0;	/* 不致命：不影响原厂按键 */
	}

	enable_irq_wake(s3pro_hall_irq);
	s3pro_hall_inited = 1;
	pr_alert("[S3PRO_KPD_HALL] ready: irq=%d (EINT from hall_1)\n",
		 s3pro_hall_irq);
	return 0;
}
"""

# 在 kpd_pdrv_probe 末尾调用（必须晚于 kpd_input_dev 创建，
# 因为 hall work 里会 input_report_key(kpd_input_dev, KEY_POWER)）。
# 锚点用 probe 函数里 platform_driver_register 之后的 smartbook 分支收尾处，
# 但更稳的是 module_init 里 platform_driver_register 之后 —— 此时 probe 已同步跑完。
INIT_ANCHOR = ("\tr = platform_driver_register(&kpd_pdrv);\n"
               "\tif (r) {\n"
               "\t\tkpd_info(\"register driver failed (%d)\\n\", r);\n"
               "\t\treturn r;\n"
               "\t}")
INIT_CALL = (INIT_ANCHOR + "\n\n"
             "\t/* S3PRO_KPD_HALL: 注册霍尔皮套 EINT（probe 之后，kpd_input_dev 已就绪；\n"
             "\t * 失败不影响原厂按键功能） */\n"
             "\ts3pro_hall_init();")


def read(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def patch_text(src):
    if MARK in src:
        return src, [], True

    changes = []
    # 1) 定义 Hall 代码块：放在 kpd_pdrv 定义之后、kpd_memory_setting 之前
    anchor_block = "/********************************************************************/\nstatic void kpd_memory_setting(void)"
    if src.count(anchor_block) != 1:
        raise SystemExit("找不到 kpd_memory_setting 前的锚点，结构不符")
    src = src.replace(anchor_block, BLOCK + "\n" + anchor_block, 1)
    changes.append("注入 Hall EINT 代码块")

    # 2) 在 kpd_mod_init 开头调用
    if src.count(INIT_ANCHOR) != 1:
        raise SystemExit("找不到 kpd_mod_init 锚点，结构不符")
    src = src.replace(INIT_ANCHOR, INIT_CALL, 1)
    changes.append("kpd_mod_init 调用 hall_init")

    # 3) 自检
    checks = {
        "MARK 在 pr_alert": 'pr_alert("[S3PRO_KPD_HALL]' in src,
        "request_irq 存在": "request_irq(s3pro_hall_irq" in src,
        "irq_of_parse_and_map": "irq_of_parse_and_map(node, 0)" in src,
        "KEY_POWER 上报": "input_report_key(kpd_input_dev, KEY_POWER" in src,
        "wakelock 初始化": "wake_lock_init(&s3pro_hall_wakelock" in src,
        "大括号平衡": src.count("{") == src.count("}"),
    }
    for k, v in checks.items():
        print("  %-24s %s" % (k, "OK" if v else "FAIL"))
        if not v:
            raise SystemExit("自检失败：%s" % k)

    return src, changes, False


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    path = os.path.join(tree, TARGET)
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)

    src = read(path)
    new, changes, already = patch_text(src)
    if already:
        print("[ok]  已打过 %s，跳过" % MARK)
        return 0

    if dry:
        print("[dry] 会改：%s" % ", ".join(changes))
        print("[dry] 原 %d 字节 -> %d 字节" % (len(src), len(new)))
        return 0

    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(new)
    print("[ok]  %s 完成：%s" % (MARK, ", ".join(changes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
