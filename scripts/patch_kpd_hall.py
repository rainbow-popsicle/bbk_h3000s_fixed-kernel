#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 kpd 加回霍尔皮套传感器支持（合盖熄屏 / 开盖亮屏）。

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
           interrupts      = <0x7c 0x2>;
           pinctrl-names   = "default", "hall_as_int";
           status          = "okay";
       };
   → 硬件描述齐全，只是当前移植树的 kpd.c 里没有对应代码。

3) 当前树 work/ktree/.../mediatek/kpd.c 里完全没有 hall* 字符串
   （只有 SPM/wakeup 侧引用 WEV_HALL，等于唤醒源在等一个不会来的信号）。

=== 本补丁做什么 ===
在 kpd.c 里插入一段独立的 Hall EINT 支持（不改原厂 keypad 逻辑）：
  A. 霍尔 EINT 注册双边沿（rising + falling），100ms 去抖后读 GPIO 实际电平；
  B. 用 fb_notifier 跟踪屏幕亮灭（FB_EVENT_BLANK）；
  C. 只在屏幕状态不符合盖状态时发一次 KEY_POWER：
       合盖（closed）且屏幕亮 -> 熄屏
       开盖（open）且屏幕熄 -> 亮屏
     其它情况不发，避免无条件 toggling / 错位反相；
  D. 在 kpd_mod_init() 末尾调用 s3pro_hall_init()。

为什么不用 Android 原生 SW_LID：
  当前 ROM 的 PhoneWindowManager 是 mLidControlsSleep=false；实测 RRO override
  config_lidControlsSleep 在 system_server 中不生效（Overlay enabled + idmap 映射
  仍 false）。所以先采用状态感知 KEY_POWER 方案，不依赖 framework 配置。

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
/* S3PRO_KPD_HALL: 霍尔皮套传感器（合盖熄屏 / 开盖亮屏）---------------------
 * 硬件：EINT124 / GPIO124，DTB hall_1 compatible="mediatek,hall-eint"。
 *      hall_eint-gpio = <&gpio 0x7c 0>，interrupts = <0x7c 0x2>。
 * 实测极性：磁体靠近（合盖）是下降沿/低电平；远离（开盖）是上升沿/高电平。
 * 不能无条件模拟 KEY_POWER toggle；只在屏幕状态不符合盖状态时发一次：
 *   合盖且屏幕亮 -> 熄屏；开盖且屏幕熄 -> 亮屏。
 * 屏幕亮灭由 fb_notifier 的 FB_EVENT_BLANK 跟踪。
 */
static int s3pro_hall_irq;
static struct work_struct s3pro_hall_work;
static struct wake_lock s3pro_hall_wakelock;
static struct notifier_block s3pro_hall_fb_nb;
static unsigned long s3pro_hall_jiffies;
static int s3pro_hall_gpio = -1;
static int s3pro_hall_closed = -1;	/* -1=unknown, 0=open, 1=closed */
static int s3pro_hall_screen_off;	/* 1=screen off */
static int s3pro_hall_inited;

static int s3pro_hall_fb_notify(struct notifier_block *nb,
				unsigned long event, void *data)
{
	struct fb_event *evdata = data;
	int blank;

	if (event != FB_EVENT_BLANK || evdata == NULL || evdata->data == NULL)
		return NOTIFY_OK;
	blank = *(int *)evdata->data;
	s3pro_hall_screen_off = (blank != FB_BLANK_UNBLANK);
	return NOTIFY_OK;
}

static void s3pro_hall_report_power(void)
{
	input_report_key(kpd_input_dev, KEY_POWER, 1);
	input_sync(kpd_input_dev);
	input_report_key(kpd_input_dev, KEY_POWER, 0);
	input_sync(kpd_input_dev);
}

static void s3pro_hall_work_func(struct work_struct *work)
{
	int closed;
	int screen_off;
	int need_power = 0;

	/* 中断 handler 已过滤 100ms 内的重复边沿；这里再等 20ms 读稳定电平。 */
	msleep(20);
	if (s3pro_hall_gpio >= 0)
		closed = !gpio_get_value(s3pro_hall_gpio);
	else
		closed = s3pro_hall_closed;	/* 兜底：无 GPIO 时保持上次状态 */
	if (closed < 0) {
		pr_alert("[S3PRO_KPD_HALL] no valid level, skip\n");
		return;
	}
	if (closed == s3pro_hall_closed)
		return;

	s3pro_hall_closed = closed;
	screen_off = s3pro_hall_screen_off;

	if (closed && !screen_off)
		need_power = 1;		/* cover closed while screen on -> off */
	else if (!closed && screen_off)
		need_power = 1;		/* cover open while screen off -> on */

	pr_alert("[S3PRO_KPD_HALL] lid=%s screen_off=%d -> %s\n",
		 closed ? "closed" : "open", screen_off,
		 need_power ? "report KEY_POWER" : "no action");
	if (need_power)
		s3pro_hall_report_power();
}

static irqreturn_t s3pro_hall_eint_handler(int irq, void *dev_id)
{
	unsigned long flags;

	/* 机械抖动：100ms 内的重复中断直接忽略 (rising/falling 都会进来)。 */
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

	s3pro_hall_irq = irq_of_parse_and_map(node, 0);
	if (!s3pro_hall_irq) {
		pr_alert("[S3PRO_KPD_HALL] no irq\n");
		return 0;
	}

	/* <&pio 0x7c 0> -> GPIO124；必须真正请求 GPIO 才能稳定读电平。 */
	s3pro_hall_gpio = of_get_named_gpio(node, "hall_eint-gpio", 0);
	if (s3pro_hall_gpio < 0) {
		pr_alert("[S3PRO_KPD_HALL] no hall_eint-gpio (%d)\n",
			 s3pro_hall_gpio);
		return 0;
	}
	ret = gpio_request(s3pro_hall_gpio, "s3pro_hall");
	if (ret) {
		pr_alert("[S3PRO_KPD_HALL] gpio_request(%d) fail %d\n",
			 s3pro_hall_gpio, ret);
		s3pro_hall_gpio = -1;
	} else {
		s3pro_hall_closed = !gpio_get_value(s3pro_hall_gpio);
		pr_alert("[S3PRO_KPD_HALL] initial gpio=%d closed=%d\n",
			 s3pro_hall_gpio, s3pro_hall_closed);
	}

	INIT_WORK(&s3pro_hall_work, s3pro_hall_work_func);
	wake_lock_init(&s3pro_hall_wakelock, WAKE_LOCK_SUSPEND, "s3pro_hall");

	/* 跟踪屏幕状态：FB_BLANK_UNBLANK=亮，其它 blank=灭。 */
	s3pro_hall_fb_nb.notifier_call = s3pro_hall_fb_notify;
	s3pro_hall_fb_nb.next = NULL;
	s3pro_hall_fb_nb.priority = 0;
	ret = fb_register_client(&s3pro_hall_fb_nb);
	if (ret)
		pr_alert("[S3PRO_KPD_HALL] fb_register_client fail %d\n", ret);

	ret = request_irq(s3pro_hall_irq, s3pro_hall_eint_handler,
			  IRQF_TRIGGER_RISING | IRQF_TRIGGER_FALLING,
			  "S3PRO_KPD_HALL", NULL);
	if (ret) {
		pr_alert("[S3PRO_KPD_HALL] request_irq(%d) fail %d\n",
			 s3pro_hall_irq, ret);
		wake_lock_destroy(&s3pro_hall_wakelock);
		return 0;	/* 不致命：不影响原厂按键 */
	}

	/* skip+wakelock 方案下系统不会真正 suspend；无需 enable_irq_wake。 */
	s3pro_hall_inited = 1;
	pr_alert("[S3PRO_KPD_HALL] ready: irq=%d gpio=%d\n",
		 s3pro_hall_irq, s3pro_hall_gpio);
	return 0;
}
"""

# 在 kpd_pdrv_probe 末尾调用（必须晚于 kpd_input_dev 创建，
# 因为 hall work 里会 input_report_key(kpd_input_dev, KEY_POWER)）。
INIT_ANCHOR = ("\tr = platform_driver_register(&kpd_pdrv);\n"
               "\tif (r) {\n"
               "\t\tkpd_info(\"register driver failed (%d)\\n\", r);\n"
               "\t\treturn r;\n"
               "\t}")
INIT_CALL = (INIT_ANCHOR + "\n\n"
             "\t/* S3PRO_KPD_HALL: 注册霍尔皮套 EINT（probe 之后，kpd_input_dev 已就绪；\n"
             "\t * 失败不影响原厂按键功能） */\n"
             "\ts3pro_hall_init();")

INC_ANCHOR = "#include <linux/wakelock.h>"
INC_LINE = "#include <linux/wakelock.h>\n#include <linux/fb.h>\n#include <linux/of_gpio.h>"


def read(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def patch_text(src):
    if MARK in src:
        return src, [], True

    changes = []
    # 0) include fb.h（fb_register_client / struct fb_event）
    if src.count(INC_ANCHOR) != 1:
        raise SystemExit("找不到 #include <linux/wakelock.h> 锚点")
    src = src.replace(INC_ANCHOR, INC_LINE, 1)
    changes.append("加入 linux/fb.h include")

    # 1) 定义 Hall 代码块：放在 kpd_memory_setting 之前
    anchor_block = "/********************************************************************/\nstatic void kpd_memory_setting(void)"
    if src.count(anchor_block) != 1:
        raise SystemExit("找不到 kpd_memory_setting 前的锚点，结构不符")
    src = src.replace(anchor_block, BLOCK + "\n" + anchor_block, 1)
    changes.append("注入 Hall EINT 代码块")

    # 2) 在 kpd_mod_init 里调用（probe 后）
    if src.count(INIT_ANCHOR) != 1:
        raise SystemExit("找不到 kpd_mod_init 锚点，结构不符")
    src = src.replace(INIT_ANCHOR, INIT_CALL, 1)
    changes.append("kpd_mod_init 调用 hall_init")

    # 3) 自检
    checks = {
        "MARK 在 pr_alert": 'pr_alert("[S3PRO_KPD_HALL]' in src,
        "fb.h include": "#include <linux/fb.h>" in src,
        "of_gpio.h include": "#include <linux/of_gpio.h>" in src,
        "双边沿 IRQ": "IRQF_TRIGGER_RISING | IRQF_TRIGGER_FALLING" in src,
        "GPIO 读取": "gpio_get_value(s3pro_hall_gpio)" in src,
        "fb_notifier": "fb_register_client(&s3pro_hall_fb_nb)" in src,
        "合盖条件": "if (closed && !screen_off)" in src,
        "开盖条件": "else if (!closed && screen_off)" in src,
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
