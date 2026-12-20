#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_ACCDET_EINT_LOW: fix ACCDET EINT initial polarity.

The board DTS says:
    accdet@/interrupts = <13 8>     # 8 == IRQ_TYPE_LEVEL_LOW
The upstream MT8173 GCC port forgot to read that field and hardcodes
IRQ_TYPE_LEVEL_HIGH. With the idle (unplugged) EINT line high, that fires a
spurious "plug-in" at boot, flips cur_eint_state and leaves the polarity /
state machine out of phase with physical insertion/removal.

Real logs on h3000s: at boot without headphones EINT fires with type=4,
sets cur_eint_state=1 and switches to type=8. The next real insertion then
fires EINT while cur_eint_state=1 -> treated as plug-out, clearing h2w;
the real removal fires EINT while state=0 -> treated as plug-in and leaves
h2w stuck at 2. DTS expects the initial type to be LEVEL_LOW.

This patch only fixes the initial type in accdet_setup_eint() and the
matching request_irq() trigger; the event-time toggling stays unchanged.
"""
import os
import sys

PATH = os.path.join("drivers", "misc", "mediatek", "accdet", "mt8173", "accdet.c")
MARK = "S3PRO_ACCDET_EINT_LOW"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv
    path = os.path.join(tree, PATH)
    if not os.path.isfile(path):
        raise SystemExit("missing %s" % path)
    src = open(path, "rb").read().decode("utf-8", "surrogateescape")
    if MARK in src:
        print("[ok] ACCDET EINT polarity already fixed")
        return
    old1 = ('\tnode = of_find_compatible_node(NULL, NULL, "mediatek,mt8173-accdet");\n'
            '\n'
            '\taccdet_eint_type = IRQ_TYPE_LEVEL_HIGH;\n')
    new1 = ('\tnode = of_find_compatible_node(NULL, NULL, "mediatek,mt8173-accdet");\n'
            '\n'
            '\t/* S3PRO_ACCDET_EINT_LOW: board DTS interrupts=<13 8> (LEVEL_LOW). */\n'
            '\taccdet_eint_type = IRQ_TYPE_LEVEL_LOW;\n')
    if old1 not in src:
        raise SystemExit("missing initial accdet_eint_type anchor")
    src = src.replace(old1, new1, 1)
    old2 = ('\t\tret = request_irq(accdet_irq, accdet_eint_func, IRQ_TYPE_LEVEL_HIGH, "ACCDET-eint", NULL);\n')
    new2 = ('\t\tret = request_irq(accdet_irq, accdet_eint_func, IRQ_TYPE_LEVEL_LOW, "ACCDET-eint", NULL);\n'
            '\t\t/* S3PRO_ACCDET_EINT_LOW: initial trigger must match DTS (8). */\n')
    if old2 not in src:
        raise SystemExit("missing request_irq trigger anchor")
    src = src.replace(old2, new2, 1)
    if dry:
        print("[dry] set initial EINT type / request_irq trigger to IRQ_TYPE_LEVEL_LOW")
        return
    open(path, "wb").write(src.encode("utf-8", "surrogateescape"))
    print("[ok] ACCDET EINT polarity fixed to LEVEL_LOW")


if __name__ == "__main__":
    main()
