#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_MIC_DEB0: restore the stock h3000s ACCDET debounce0 value.

The stock h3000s H3000S.dts has:
  headset-mode-setting = <0x500 0x500 1 0x1F0 0x2000 0x800 0x20>;
                                           ^^^^^^ debounce0
with the comment "modified by lyq for misbase1 voltage".

The external boot.dtb currently shipped with the lineage tree has
0x1500 in that slot instead (the same as generic MT8173 DTS files).
debounce0 is used by the ACCDET MIC_BIAS / HOOK_SWITCH state machine.
This patch restores the stock h3000s value after accdet_get_dts_data()
has parsed the DT array.  It is intentionally a small, separate patch so
it can be dropped if the stock debounce0 is not related to the mic issue.
"""

import os
import sys

MARK = "S3PRO_MIC_DEB0"
ACC_PATH = os.path.join("drivers", "misc", "mediatek", "accdet", "mt8173", "accdet.c")


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: patch_accdet_mic_debounce.py <kernel-root>")
    path = os.path.join(sys.argv[1], ACC_PATH)
    if not os.path.isfile(path):
        raise SystemExit("[S3PRO_MIC_DEB0] %s not found" % path)
    s = open(path, encoding="utf-8").read()
    if MARK in s:
        print("[S3PRO_MIC_DEB0] already patched")
        return

    old = "\tmemcpy(&accdet_dts_data.headset_debounce, debounce, sizeof(debounce));\n"
    if s.count(old) != 1:
        raise SystemExit("[S3PRO_MIC_DEB0] memcpy anchor count=%d" % s.count(old))
    new = old + (
        "\n\t/* S3PRO_MIC_DEB0: stock h3000s H3000S.dts has debounce0=0x2000\n"
        "\t * (comment: modified by lyq for micbase1 voltage); the external\n"
        "\t * boot.dtb currently carries the generic 0x1500 value. */\n"
        "\taccdet_dts_data.headset_debounce.debounce0 = 0x2000;\n"
    )
    s = s.replace(old, new, 1)
    open(path, "w", encoding="utf-8", newline="").write(s)
    print("[S3PRO_MIC_DEB0] accdet debounce0 overridden to 0x2000 (stock h3000s)")


if __name__ == "__main__":
    main()
