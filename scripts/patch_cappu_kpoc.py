#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_CAPPU_KPOC: port cappu's off-mode (kernel power-off) charging fix.

Source:
  https://github.com/iiowoii3389/android_kernel_xiaomi_cappu
  branch lineage-15.1-test, commit cab11f9bb8db2a28b0aea894b4431c6e4c4c53b2
  ("Fix black screen after resume from sleep caused by CameraISP clock leak"
   whose message body says: "Add off-mode charging support (not perfect, but
   usable lol)").

What h3000s already has (kernel side):
  - CONFIG_MTK_KERNEL_POWER_OFF_CHARGING=y (running /proc/config.gz)
  - drivers/power/mt81xx/mt_battery_meter.c mt_battery_meter_probe():
        if (get_boot_mode() == LOW_POWER_OFF_CHARGING_BOOT ||
            get_boot_mode() == KERNEL_POWER_OFF_CHARGING_BOOT)
                appends " androidboot.mode=charger" to saved_command_line.
  - battery_common.c has KPOC unplug -> orderly_poweroff.

What h3000s lacks (ported here):
  1. fs/proc/cmdline.c snapshots saved_command_line at fs_initcall (before
     battery_meter_probe appends mode=charger); init reads /proc/cmdline and
     never sees androidboot.mode=charger -> ro.bootmode stays "unknown".
     cappu's fixed cmdline.c snapshots saved_command_line at /proc/cmdline
     OPEN time and strips the safetynet flags there instead.

  2. battery_probe did not wake_lock battery_suspend_lock when KPOC boot
     mode + charger present.  This is needed to stay awake/charging in
     off-mode charging.

Not ported from cappu (not applicable / unrelated):
  - of_update_property("/firmware/android", "mode", "charger"): h3000s DTB
    has NO /firmware/android node (we checked live DT).  AOSP 8.1 init maps
    ro.boot.mode -> ro.bootmode (default unknown); our /proc/cmdline is the
    boot property source, so the open-time cmdline fix is the applicable one.
  - JEITA voltage constants (4.2V -> 4.36V): would change battery charging
    behaviour; not part of KPOC fix.
  - POWER_SUPPLY_PROP_batt_vol getter, PSTORE, UART force console, camera
    patches: unrelated.

Usage:
  python scripts/patch_cappu_kpoc.py <kernel-root>
"""

from __future__ import annotations

import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MARK = "S3PRO_CAPPU_KPOC"
SRC_CMDLINE = os.path.join(HERE, "kpoc_patch", "cmdline.c")
SRC_CMDLINE_TEXT = (
    "# S3PRO_CAPPU_KPOC: /proc/cmdline is now snapshotted at open time\n"
    "/* S3PRO_CAPPU_KPOC (cappu cab11f9bb8): open-time cmdline snapshot so\n"
    " * androidboot.mode=charger appended by battery_meter_probe is visible to init. */\n"
)


def patch_cmdline(root: str) -> None:
    dst = os.path.join(root, "fs", "proc", "cmdline.c")
    with open(SRC_CMDLINE, "rb") as f:
        want = f.read()
    with open(dst, "rb") as f:
        cur = f.read()
    if cur == want:
        print("[%s] fs/proc/cmdline.c already patched" % MARK)
        return
    old = b"strcpy(new_command_line, saved_command_line);"
    if old not in cur:
        raise SystemExit("[%s] fs/proc/cmdline.c unexpected content" % MARK)
    # Keep a marker comment so the diff is obvious.
    patched = want
    first = patched.find(b"\n")
    patched = patched[:first + 1] + SRC_CMDLINE_TEXT.encode() + patched[first + 1:]
    with open(dst, "wb") as f:
        f.write(patched)
    print("[%s] patched fs/proc/cmdline.c (open-time snapshot)" % MARK)


def patch_common(root: str) -> None:
    path = os.path.join(root, "drivers", "power", "mt81xx", "mt_battery_common.c")
    s = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    if MARK in s:
        print("[%s] mt_battery_common.c already patched" % MARK)
        return
    anchor = "\t/* Integrate with Android Battery Service */\n"
    if s.count(anchor) != 1:
        raise SystemExit("[%s] mt_battery_common.c anchor count=%d" % (MARK, s.count(anchor)))
    block = (
        "\n"
        "\t/* S3PRO_CAPPU_KPOC (cappu cab11f9bb8): keep awake while charging in\n"
        "\t * kernel power-off charging mode. */\n"
        "#if defined(CONFIG_MTK_KERNEL_POWER_OFF_CHARGING)\n"
        "\tif ((get_boot_mode() == KERNEL_POWER_OFF_CHARGING_BOOT)\n"
        "\t    || (get_boot_mode() == LOW_POWER_OFF_CHARGING_BOOT)) {\n"
        "\t\tif (upmu_is_chr_det() == true)\n"
        "\t\t\twake_lock(&battery_suspend_lock);\n"
        "\t}\n"
        "#endif\n"
        "\n"
    )
    if "wake_lock_init(&battery_suspend_lock" not in s:
        raise SystemExit("[%s] battery_suspend_lock init not found" % MARK)
    s = s.replace(anchor, block + anchor, 1)
    open(path, "w", encoding="utf-8", errors="surrogateescape", newline="\n").write(s)
    print("[%s] patched drivers/power/mt81xx/mt_battery_common.c (KPOC wake_lock)" % MARK)


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: patch_cappu_kpoc.py <kernel-root>")
    root = sys.argv[1]
    if not os.path.isdir(os.path.join(root, "drivers", "power", "mt81xx")):
        raise SystemExit("[%s] not a kernel root: %s" % (MARK, root))
    patch_cmdline(root)
    patch_common(root)
    print("[%s] done (KPOC offline-charging source patch)" % MARK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
