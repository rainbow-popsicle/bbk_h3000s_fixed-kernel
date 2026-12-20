#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_EXT_PA: restore the BBK h3000s external speaker PA enable control.

The stock h3000s kernel had a BBK customization:
  - accdet.c kept a global bool ext_pa_enable (false while a wired headset
    was plugged in, true otherwise);
  - mt6391.c used it in mt6391_turn_on_headphone_amp(): only when no headset
    was plugged did it enable the external speaker PA GPIO (pio37); the
    headphone amp path itself is shared between speaker and headphone.

The lineage-15.1-h3000s branch lost this customization.  Without it the
external PA stays enabled when a headset is inserted, so both the speaker
and the headphones keep playing.

This patch ports the enable/disable part only.  It intentionally does NOT
port BBK's spk_ana_gain override/sysfs (that depended on another BBK-only
attribute and would drop the speaker gain to 0 by default).

GPIO lookup: the external input DTB has no "speaker_gpio" property, while
the h3000s stock DTS used <&pio 37 0>.  In this kernel the main pio
gpiochip is "GPIOs 889-1023, platform/1000b000.pinctrl", so pio37 is Linux
GPIO 889 + 37 = 926.  The patch records that number in S3PRO_EXT_PA_GPIO.
"""

import os
import sys

ACC_MARK = "S3PRO_EXT_PA"
ACC_PATH = os.path.join("drivers", "misc", "mediatek", "accdet", "mt8173", "accdet.c")
CODEC_PATH = os.path.join("sound", "soc", "codecs", "mt6391.c")
GPIO_NUMBER = 926


def _one(s, old, label):
    n = s.count(old)
    if n != 1:
        raise SystemExit("[S3PRO_EXT_PA] anchor %s count=%d (expected 1)" % (label, n))
    return s.index(old)


def patch_accdet(root):
    path = os.path.join(root, ACC_PATH)
    s = open(path, encoding="utf-8").read()
    if ACC_MARK in s:
        print("[S3PRO_EXT_PA] accdet.c already patched")
        return

    anchor = "static int call_status;\n"
    if s.count(anchor) != 1:
        raise SystemExit("[S3PRO_EXT_PA] accdet call_status anchor not unique")
    s = s.replace(
        anchor,
        anchor + "\n/* S3PRO_EXT_PA: true while no wired headset is connected (BBK stock behavior) */\n"
        "bool ext_pa_enable = true;\n",
        1,
    )

    # accdet_switch_and_report() is added by patch_accdet_evsw.py and is called
    # for every cable_type change (NO_DEVICE / HEADSET_NO_MIC / HEADSET_MIC).
    old = "\tswitch_set_state((struct switch_dev *)&accdet_data, cable);\n"
    if s.count(old) != 1:
        raise SystemExit("[S3PRO_EXT_PA] accdet_switch_and_report switch_set_state anchor count=%d" % s.count(old))
    new = (
        "\t/* S3PRO_EXT_PA: enable the external speaker PA only when no wired headset is connected */\n"
        "\text_pa_enable = (cable == NO_DEVICE);\n"
        "\n" + old
    )
    s = s.replace(old, new, 1)
    open(path, "w", encoding="utf-8", newline="").write(s)
    print("[S3PRO_EXT_PA] accdet.c: added ext_pa_enable and cable->flag update")


def _insert_before_func_end(s, sig, block, label):
    start = s.index(sig)
    end = s.index("\n}\n", start) + 1  # points at '\n' after body
    body = s[start:end]
    needle = '\tpr_debug("%s done\\n", __func__);\n'
    if body.count(needle) != 1:
        raise SystemExit("[S3PRO_EXT_PA] %s pr_debug done anchor count=%d" % (label, body.count(needle)))
    body = body.replace(needle, block + needle, 1)
    return s[:start] + body + s[end:]


def patch_codec(root):
    path = os.path.join(root, CODEC_PATH)
    s = open(path, encoding="utf-8").read()
    if ACC_MARK in s:
        print("[S3PRO_EXT_PA] mt6391.c already patched")
        return

    inc = "#include <linux/mfd/mt6397/registers.h>\n"
    if s.count(inc) != 1:
        raise SystemExit("[S3PRO_EXT_PA] mt6391 include anchor not unique")
    s = s.replace(
        inc,
        inc + "#include <linux/gpio.h> /* S3PRO_EXT_PA */\n"
        "#include <linux/of_gpio.h> /* S3PRO_EXT_PA */\n",
        1,
    )

    def_anchor = '#define MT6397_CODEC_NAME "mt6397-codec"\n'
    if s.count(def_anchor) != 1:
        raise SystemExit("[S3PRO_EXT_PA] mt6391 codec name anchor not unique")
    s = s.replace(
        def_anchor,
        def_anchor
        + "/* S3PRO_EXT_PA: main pio gpiochip base 889 + pio37 = Linux GPIO 926; external DTB lacks speaker_gpio */\n"
        + "#define S3PRO_EXT_PA_GPIO %d\n" % GPIO_NUMBER
        + "extern bool ext_pa_enable;\n"
        + "static int speaker_enable_gpio = -1;\n",
        1,
    )

    on_block = """
	/* S3PRO_EXT_PA: enable the external speaker PA only when no headset is plugged.
	 * GPIO sequence copied from the BBK h3000s mt6391.c (pio37 = speaker_enable_gpio). */
	if (ext_pa_enable && speaker_enable_gpio >= 0) {
		gpio_set_value(speaker_enable_gpio, 1);
		udelay(2);
		gpio_set_value(speaker_enable_gpio, 0);
		udelay(2);
		gpio_set_value(speaker_enable_gpio, 1);
		udelay(2);
		gpio_set_value(speaker_enable_gpio, 0);
		udelay(2);
		gpio_set_value(speaker_enable_gpio, 1);
		msleep(10);
	}

"""
    s = _insert_before_func_end(s, "static void mt6391_turn_on_headphone_amp(struct mt6391_priv *codec_data)", on_block, "turn_on_headphone_amp")

    off_sig = "static void mt6391_turn_off_headphone_amp(struct mt6391_priv *codec_data)"
    off_start = s.index(off_sig)
    off_end = s.index("\n}\n", off_start) + 1
    body = s[off_start:off_end]
    early_end_marker = "\t\treturn;\n\t}\n"
    if body.count(early_end_marker) != 1:
        raise SystemExit("[S3PRO_EXT_PA] turn_off early-return anchor count=%d" % body.count(early_end_marker))
    pos = body.index(early_end_marker) + len(early_end_marker)
    off_block = (
        "\n\t/* S3PRO_EXT_PA: cut the external speaker PA when the headphone amp turns off */\n"
        "\tif (speaker_enable_gpio >= 0) {\n"
        "\t\tgpio_set_value(speaker_enable_gpio, 0);\n"
        "\t\tmsleep(2);\n"
        "\t}\n"
    )
    body = body[:pos] + off_block + body[pos:]
    s = s[:off_start] + body + s[off_end:]

    probe_sig = "static int mt6391_dev_probe(struct platform_device *pdev)"
    probe_start = s.index(probe_sig)
    anchor = "\n\tdev_set_drvdata(dev, codec_data);\n"
    probe_pos = s.index(anchor, probe_start)
    probe_block = """
	/* S3PRO_EXT_PA: request the speaker PA GPIO (pio37 -> 926); the external DTB lacks speaker_gpio */
	speaker_enable_gpio = S3PRO_EXT_PA_GPIO;
	ret = gpio_request(speaker_enable_gpio, "speaker_enable");
	if (ret) {
		pr_err("%s request speaker_enable_gpio(%d) error: %d\\n", __func__, speaker_enable_gpio, ret);
		speaker_enable_gpio = -1;
	} else {
		gpio_direction_output(speaker_enable_gpio, 0);
	}

"""
    s = s[:probe_pos] + probe_block + s[probe_pos:]
    open(path, "w", encoding="utf-8", newline="").write(s)
    print("[S3PRO_EXT_PA] mt6391.c: added PA GPIO on/off, probe request (gpio %d)" % GPIO_NUMBER)


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: patch_audio_extpa.py <kernel-root>")
    root = sys.argv[1]
    if not os.path.isfile(os.path.join(root, ACC_PATH)):
        raise SystemExit("[S3PRO_EXT_PA] %s not found" % os.path.join(root, ACC_PATH))
    if not os.path.isfile(os.path.join(root, CODEC_PATH)):
        raise SystemExit("[S3PRO_EXT_PA] %s not found" % os.path.join(root, CODEC_PATH))
    patch_accdet(root)
    patch_codec(root)
    print("[S3PRO_EXT_PA] done")


if __name__ == "__main__":
    main()
