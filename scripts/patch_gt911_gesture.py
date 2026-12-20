#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 GT911 触摸驱动加熄屏双击唤醒（doze gesture wake）。

背景：
  当前 LOS15.1 的 GT911/gt9xx_driver.c 在 tpd_suspend() 里直接
  disable_irq() + gtp_enter_sleep()（0x8040=0x05），触摸 IC 真正睡眠，
  所以熄屏后双击不会有任何事件。原厂 7.0 内核有 gtp_enter_doze /
  gesture_event_handler / gtp_gesture_* 等符号；本树同目录的
  GT9XX_hotknot 驱动也有完整的 doze/0x814B 双击实现，可作移植参考。

本补丁做（只在 GT911 驱动内追加，不改显示 skip）：
  1) 全局 doze 状态：DISABLED / ENABLED / WAKEUP；
  2) tpd_suspend 改为进入 doze（写 0x8046=0x08，0x8040=0x08），
     不再 disable_irq；tpd_halt=1 防止正常触摸处理；
  3) 触摸线程在 doze 状态下读 0x814B，识别 0xC0 == (v & 0xC0)
     的双击手势，上报 KEY_POWER（与 GT9XX_hotknot 一致），
     清 0x814B，并重新开启 IRQ；
  4) tpd_resume 从 doze 恢复时 reset guitar，重新初始化触摸；
  5) gtp_i2c_read/write 在 doze 状态下失败不要 reset guitar
     （否则会意外唤醒/复位触摸 IC）。

不碰 primary_display.c / skip_teardown / camera。

用法：
    python patch_gt911_gesture.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "input", "touchscreen", "mediatek", "GT911", "gt9xx_driver.c")
MARK = "S3PRO_GT911_GESTURE"

# ---------------------------------------------------------------------------
# 1. doze 状态 + 原型（放在 tpd 全局变量附近）
# ---------------------------------------------------------------------------
SLEEP_ANCHOR = "static s8 gtp_enter_sleep(struct i2c_client *client)\n{"
SLEEP_NEW = "static s8 __maybe_unused gtp_enter_sleep(struct i2c_client *client)\n{"

STATE_ANCHOR = "static int tpd_polling_time = 50;\n"
STATE_NEW = STATE_ANCHOR + r'''
/* S3PRO_GT911_GESTURE: doze / double-tap wake */
enum s3pro_gt911_doze_t {
	S3PRO_GT911_DOZE_DISABLED = 0,
	S3PRO_GT911_DOZE_ENABLED = 1,
	S3PRO_GT911_DOZE_WAKEUP = 2,
};
static enum s3pro_gt911_doze_t s3pro_gt911_doze_status =
	S3PRO_GT911_DOZE_DISABLED;
'''

# ---------------------------------------------------------------------------
# 2. i2c read/write 的 doze guard
# ---------------------------------------------------------------------------
I2C_READ_ANCHOR = '''\tif (!ret)
\t\treturn 2;

\tgtp_reset_guitar(client, 20);
\treturn ret;
}

int i2c_write_bytes'''
I2C_READ_NEW = '''\tif (!ret)
\t\treturn 2;

\t/* 先别 reset：doze 下 i2c 失败可能只是芯片忙，reset 会退出 doze。 */
\tif (s3pro_gt911_doze_status != S3PRO_GT911_DOZE_DISABLED)
\t\treturn ret;

\tgtp_reset_guitar(client, 20);
\treturn ret;
}

int i2c_write_bytes'''

I2C_WRITE_ANCHOR = '''\tif (!ret)
\t\treturn 1;

\tgtp_reset_guitar(client, 20);
\treturn ret;
}'''
I2C_WRITE_NEW = '''\tif (!ret)
\t\treturn 1;

\t/* 先别 reset：doze 下 i2c 失败可能只是芯片忙，reset 会退出 doze。 */
\tif (s3pro_gt911_doze_status != S3PRO_GT911_DOZE_DISABLED)
\t\treturn ret;

\tgtp_reset_guitar(client, 20);
\treturn ret;
}'''

# ---------------------------------------------------------------------------
# 3. doze 入口函数：放在 gtp_send_cfg 之前（gtp_i2c_write 定义之后）
# ---------------------------------------------------------------------------
SEND_CFG_ANCHOR = "s32 gtp_send_cfg(struct i2c_client *client)\n{"
SEND_CFG_NEW = r'''/* S3PRO_GT911_GESTURE: 进入 doze + double-click gesture 模式。
 * 从 GT9XX_hotknot/gt9xx_driver.c 的 gtp_enter_doze 移植；
 * Goodix GT911 官方编程指南：先向 0x8046 写命令 8，再向 0x8040 写 8，
 * 进入 Gesture mode（支持双击/滑动唤醒）。不要写 0x09（GT911 不认）。 */
static s8 s3pro_gt911_enter_doze(struct i2c_client *client)
{
	s8 ret = -1;
	u8 retry = 0;
	u8 buf[3];

	for (retry = 0; retry < 5; retry++) {
		buf[0] = 0x80;
		buf[1] = 0x46;
		buf[2] = 0x08;	/* enter Gesture mode: command 8 to 0x8046 */
		ret = gtp_i2c_write(client, buf, 3);
		if (ret < 0) {
			msleep(20);
			continue;
		}
		buf[0] = 0x80;
		buf[1] = 0x40;
		buf[2] = 0x08;	/* doze */
		ret = gtp_i2c_write(client, buf, 3);
		if (ret > 0) {
			s3pro_gt911_doze_status = S3PRO_GT911_DOZE_ENABLED;
			pr_alert("[S3PRO_GT911_GESTURE] enter doze ok\n");
			return ret;
		}
		msleep(20);
	}
	pr_alert("[S3PRO_GT911_GESTURE] enter doze failed ret=%d\n", ret);
	return ret;
}

''' + SEND_CFG_ANCHOR

# ---------------------------------------------------------------------------
# 4. 触摸线程：doze 分支（放在 disable_irq 之后、tpd_halt 判断之前）
# ---------------------------------------------------------------------------
THREAD_ANCHOR = '''\t\tmutex_lock(&i2c_access);
\t\tdisable_irq(touch_irq);

\t\tif (tpd_halt) {'''
THREAD_NEW = r'''		mutex_lock(&i2c_access);
		disable_irq(touch_irq);

		if (s3pro_gt911_doze_status == S3PRO_GT911_DOZE_ENABLED) {
			u8 doze_buf[3] = { 0x81, 0x4B, 0 };

			ret = gtp_i2c_read(i2c_client_point, doze_buf, 3);
			pr_alert("[S3PRO_GT911_GESTURE] doze irq 0x814B=0x%02X ret=%d\n",
				 doze_buf[2], ret);
			if (ret > 0 && 0xC0 == (doze_buf[2] & 0xC0)) {
				s3pro_gt911_doze_status = S3PRO_GT911_DOZE_WAKEUP;
				pr_alert("[S3PRO_GT911_GESTURE] double tap -> KEY_POWER\n");
				input_report_key(tpd->dev, KEY_POWER, 1);
				input_sync(tpd->dev);
				input_report_key(tpd->dev, KEY_POWER, 0);
				input_sync(tpd->dev);
				/* clear 0x814B */
				doze_buf[2] = 0;
				gtp_i2c_write(i2c_client_point, doze_buf, 3);
			}
			enable_irq(touch_irq);
			mutex_unlock(&i2c_access);
			continue;
		}

		if (tpd_halt) {'''

# ---------------------------------------------------------------------------
# 5. 输入设备声明 KEY_POWER（放 input_set_abs_params 之后）
# ---------------------------------------------------------------------------
CAP_ANCHOR = "\tinput_set_abs_params(tpd->dev, ABS_MT_TRACKING_ID, 0, (GTP_MAX_TOUCH-1), 0, 0);\n"
CAP_NEW = CAP_ANCHOR + "\tinput_set_capability(tpd->dev, EV_KEY, KEY_POWER);\n"

# ---------------------------------------------------------------------------
# 6. suspend：不关 IRQ、不 enter_sleep，改 enter_doze
# ---------------------------------------------------------------------------
SUSPEND_ANCHOR = '''\tmutex_lock(&i2c_access);

\tdisable_irq(touch_irq);

\ttpd_halt = 1;
\tmutex_unlock(&i2c_access);

\tret = gtp_enter_sleep(i2c_client_point);
\tif (ret < 0)
\t\tGTP_ERROR("GTP early suspend failed.");
'''
SUSPEND_NEW = '''\tmutex_lock(&i2c_access);
\ttpd_halt = 1;

\t/* S3PRO_GT911_GESTURE: 保留 IRQ，进入 doze 而不是普通睡眠。 */
\tret = s3pro_gt911_enter_doze(i2c_client_point);
\tif (ret < 0)
\t\tGTP_ERROR("GTP enter doze failed.");
\tmutex_unlock(&i2c_access);
'''

# ---------------------------------------------------------------------------
# 7. resume：从 doze 恢复（reset guitar），普通路径仍走 gtp_wakeup_sleep
# ---------------------------------------------------------------------------
RESUME_ANCHOR = '''\ts32 ret = -1;

\tret = gtp_wakeup_sleep(i2c_client_point);

\tif (ret < 0)
\t\tGTP_ERROR("GTP later resume failed.");

\tGTP_INFO("GTP wakeup sleep.");
'''
RESUME_NEW = '''\ts32 ret = -1;

\tmutex_lock(&i2c_access);
\tif (s3pro_gt911_doze_status != S3PRO_GT911_DOZE_DISABLED) {
\t\tpr_alert("[S3PRO_GT911_GESTURE] resume from doze, reset guitar\\n");
\t\ts3pro_gt911_doze_status = S3PRO_GT911_DOZE_DISABLED;
\t\tgtp_reset_guitar(i2c_client_point, 20);
\t\tret = 0;
\t} else {
\t\tret = gtp_wakeup_sleep(i2c_client_point);
\t}
\tmutex_unlock(&i2c_access);

\tif (ret < 0)
\t\tGTP_ERROR("GTP later resume failed.");

\tGTP_INFO("GTP wakeup sleep.");
'''


def patch_text(src):
    if MARK in src:
        return src, [], True

    changes = []
    reps = [
        ("mark enter_sleep unused", SLEEP_ANCHOR, SLEEP_NEW),
        ("doze state", STATE_ANCHOR, STATE_NEW),
        ("i2c read guard", I2C_READ_ANCHOR, I2C_READ_NEW),
        ("i2c write guard", I2C_WRITE_ANCHOR, I2C_WRITE_NEW),
        ("enter_doze function", SEND_CFG_ANCHOR, SEND_CFG_NEW),
        ("thread doze branch", THREAD_ANCHOR, THREAD_NEW),
        ("KEY_POWER capability", CAP_ANCHOR, CAP_NEW),
        ("suspend -> doze", SUSPEND_ANCHOR, SUSPEND_NEW),
        ("resume from doze", RESUME_ANCHOR, RESUME_NEW),
    ]
    for name, old, new in reps:
        n = src.count(old)
        if n != 1:
            print("  anchor %-24s = %d (want 1)" % (name, n))
            raise SystemExit("锚点不唯一/找不到：%s" % name)
        src = src.replace(old, new, 1)
        changes.append(name)

    checks = {
        "MARK": MARK in src,
        "doze enum": "s3pro_gt911_doze_status" in src,
        "enter_doze": "s3pro_gt911_enter_doze" in src,
        "0x814B": "0x81, 0x4B" in src,
        "double tap": "0xC0 == (doze_buf[2] & 0xC0)" in src,
        "KEY_POWER": "input_report_key(tpd->dev, KEY_POWER, 1)" in src,
        "capability": "input_set_capability(tpd->dev, EV_KEY, KEY_POWER)" in src,
        "resume reset": "resume from doze, reset guitar" in src,
        "old sleep maybe_unused": "__maybe_unused gtp_enter_sleep" in src,
        "大括号平衡": src.count("{") == src.count("}"),
    }
    for k, v in checks.items():
        print("  %-20s %s" % (k, "OK" if v else "FAIL"))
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
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        src = f.read()
    new, changes, already = patch_text(src)
    if already:
        print("[ok] 已打过 %s，跳过" % MARK)
        return 0
    if dry:
        print("[dry] 会改：%s" % ", ".join(changes))
        print("[dry] %d -> %d 字节" % (len(src), len(new)))
        return 0
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(new)
    print("[ok] %s 完成：%s" % (MARK, ", ".join(changes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
