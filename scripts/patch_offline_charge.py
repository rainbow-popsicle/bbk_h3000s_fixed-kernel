#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_OFFLINE_CHARGE: fix the charger service path in the boot ramdisk.

Why:
  The h3000s boot ramdisk contains the Android 8.1 healthd-charger binary
  at /sbin/charger (854264 B) and the charger images under
  /res/images/charger/, but init.mt8173.rc says:

      service charger /sbin/healthd -c

  and there is NO /sbin/healthd in the ramdisk (only /system/bin/healthd,
  which is the normal-boot daemon, not the charger).  Android 8.1's
  /sbin/charger accepts "-c" (it is a no-op; see AOSP healthd/charger.cpp
  getopt(argc, argv, "cr")), so the offline-charge service fails only
  because of the stale binary path.

  This matters: `init.rc` has `on charger -> class_start charger` and the
  service is `critical`, so the missing file is not harmless.

What this script changes:
  - ramdisk file `init.mt8173.rc`:
        service charger /sbin/healthd -c
    becomes
        service charger /sbin/charger -c
  - ONLY the ramdisk is rebuilt.  Kernel bytes are preserved and the
    script asserts that before writing.
  - Sanity checks: a `sbin/charger` entry exists, charger images exist,
    service line is exactly one, old `/sbin/healthd` reference is gone.

Usage:
  python scripts/patch_offline_charge.py path/to/boot.img
  python scripts/patch_offline_charge.py path/to/boot.img --check
  python scripts/patch_offline_charge.py path/to/boot.img --out boot250.img
"""

from __future__ import annotations

import argparse
import gzip
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bootimg  # noqa: E402
import patch_ramdisk as pr  # noqa: E402

INIT = "init.mt8173.rc"
MARK = "S3PRO_OFFLINE_CHARGE"
OLD_LINE = "service charger /sbin/healthd -c"
NEW_LINE = "service charger /sbin/charger -c"


def _align(buf: bytes, page: int) -> bytes:
    return buf + b"\x00" * ((-len(buf)) % page)


def _parts(data: bytes):
    h = bootimg.parse_header(data)
    lay = bootimg.layout(data, h)
    page = h["page_size"]
    koff, ksize, _ = lay["kernel"]
    roff, rsize = lay["ramdisk"]
    return h, lay, page, koff, ksize, roff, rsize


def _get_entries(data: bytes):
    h, lay, page, koff, ksize, roff, rsize = _parts(data)
    cpio = pr.decompress_ramdisk(data[roff:roff + rsize])
    return pr.parse_cpio(cpio)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image")
    ap.add_argument("--check", action="store_true", help="only inspect, do not write")
    ap.add_argument("--out", default=None, help="output path (default: in-place)")
    args = ap.parse_args()

    data = open(args.image, "rb").read()
    h, lay, page, koff, ksize, roff, rsize = _parts(data)
    kernel = data[koff:koff + ksize]
    entries = _get_entries(data)
    names = [e[0] for e in entries]

    target = [e for e in entries if e[0] == INIT]
    if len(target) != 1:
        raise SystemExit("[%s] expected one %s entry, got %d" % (MARK, INIT, len(target)))
    txt = target[0][2].decode("utf-8", "replace")
    old_n = txt.count(OLD_LINE)
    new_n = txt.count(NEW_LINE)
    print("[%s] ramdisk: %s; old path x%d, new path x%d" % (MARK, INIT, old_n, new_n))
    print("[%s] sbin/charger entry=%s (size=%s)" % (
        MARK, "sbin/charger" in names,
        next((len(e[2]) for e in entries if e[0] == "sbin/charger"), 0)))
    for res in ("res/images/charger/battery_scale.png", "res/images/charger/battery_fail.png"):
        print("[%s] %s=%s" % (MARK, res, res in names))

    if args.check:
        return 0 if (new_n == 1 and old_n == 0) else 1

    if old_n == 1 and new_n == 0:
        txt = txt.replace(OLD_LINE, NEW_LINE, 1)
        target[0][2] = txt.encode("utf-8")
        changed = True
    elif old_n == 0 and new_n == 1:
        print("[%s] already patched" % MARK)
        changed = False
    else:
        raise SystemExit("[%s] unexpected init line count old=%d new=%d" % (MARK, old_n, new_n))

    if "sbin/charger" not in names:
        raise SystemExit("[%s] ramdisk has no sbin/charger" % MARK)
    for res in ("res/images/charger/battery_scale.png", "res/images/charger/battery_fail.png"):
        if res not in names:
            raise SystemExit("[%s] ramdisk missing %s" % (MARK, res))

    if not changed:
        if args.out and args.out != args.image:
            open(args.out, "wb").write(data)
        return 0

    new_cpio = pr.build_cpio(entries)
    new_rd = gzip.compress(new_cpio, 9, mtime=0)

    # Keep the v0 Android boot header exactly as patch_ramdisk.py does.
    # Field at offset 16 = ramdisk_size (little-endian uint32).
    hdr = bytearray(data[:1632] if len(data) >= 1632 else data[:page])
    struct.pack_into("<I", hdr, 16, len(new_rd))
    img = bytearray()
    img += _align(bytes(hdr), page)
    img += kernel
    img += b"\x00" * ((-len(img)) % page)
    img += new_rd
    img += b"\x00" * ((-len(img)) % page)

    out = args.out or args.image
    open(out, "wb").write(bytes(img))

    # ---- self checks ----
    chk = open(out, "rb").read()
    h2, lay2, page2, k2off, k2size, r2off, r2size = _parts(chk)
    if k2size != ksize or chk[k2off:k2off + k2size] != kernel:
        raise SystemExit("[%s] self-check failed: kernel bytes changed" % MARK)
    ents2 = _get_entries(chk)
    t2 = [e for e in ents2 if e[0] == INIT]
    if len(t2) != 1:
        raise SystemExit("[%s] self-check failed: init count" % MARK)
    txt2 = t2[0][2].decode("utf-8", "replace")
    if NEW_LINE not in txt2 or OLD_LINE in txt2:
        raise SystemExit("[%s] self-check failed: service line not patched" % MARK)
    if "sbin/charger" not in [e[0] for e in ents2]:
        raise SystemExit("[%s] self-check failed: sbin/charger missing" % MARK)
    if len(chk) != len(data):
        raise SystemExit("[%s] self-check failed: size %d != %d" % (MARK, len(chk), len(data)))

    print("[%s] patched: %s -> %s" % (MARK, OLD_LINE, NEW_LINE))
    print("[%s] out=%s size=%d (kernel unchanged, checks passed)" % (MARK, out, len(chk)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
