#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO: show the GitHub ID in uname -r without breaking vendor .ko modules.

The build sets CONFIG_LOCALVERSION to the stock release plus the GitHub ID,
e.g. 3.18.119+-rainbow-popsicle.  That changes UTS_RELEASE, which is also
what VERMAGIC_STRING starts with.  Vendor prebuilt modules (WiFi, camera...)
were built for 3.18.119+ and the kernel would reject them.

Pin only VERMAGIC_STRING's release prefix to the stock release.  UTS_RELEASE
(uname -r) remains the custom string, while module vermagic stays fully
compatible with the vendor modules.

Usage: python patch_vermagic_pin.py <kernel-root> <stock-release> [--dry-run]
       stock-release example: 3.18.119+
"""
import os
import re
import sys

TARGET = os.path.join("include", "linux", "vermagic.h")
MARK = "S3PRO_VERMAGIC_RELEASE_PINNED"


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    root = sys.argv[1]
    pin = sys.argv[2]
    dry = "--dry-run" in sys.argv
    if not re.match(r"^[0-9A-Za-z.+_-]+$", pin):
        raise SystemExit("非法 stock-release: %r" % pin)
    path = os.path.join(root, TARGET)
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)
    src = open(path, "r", encoding="utf-8", errors="replace").read()

    if MARK in src:
        m = re.search(r'#define\s+%s\s+"([^"]+)"' % re.escape(MARK), src)
        if m and m.group(1) == pin:
            print("[ok] vermagic 已固定为 %s" % pin)
            return
        raise SystemExit("[err] 已存在 %s，但值不是 %s（现有=%s）"
                         % (MARK, pin, m.group(1) if m else "?"))

    anchor = "#define VERMAGIC_STRING"
    if src.count(anchor) != 1:
        raise SystemExit("[err] VERMAGIC_STRING 锚点出现 %d 次"
                         % src.count(anchor))
    if src.count('UTS_RELEASE " "') != 1:
        raise SystemExit("[err] UTS_RELEASE 锚点出现 %d 次"
                         % src.count('UTS_RELEASE " "'))
    if dry:
        print("[dry] 可打 vermagic pin 补丁 -> %s" % pin)
        return

    define = (
        "/* S3PRO: uname -r carries GitHub ID; keep vendor module ABI stamp "
        "at stock release */\n"
        "#define %s \"%s\"\n\n" % (MARK, pin)
    )
    src = src.replace(anchor, define + anchor, 1)
    src = src.replace('UTS_RELEASE " "', '%s " "' % MARK, 1)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(src)
    print("[ok] vermagic pin = %s（uname -r 仍用 UTS_RELEASE）" % pin)


if __name__ == "__main__":
    main()
