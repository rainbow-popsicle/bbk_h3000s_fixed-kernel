#!/usr/bin/env python3
"""Install the QuickLogic EOS S3 QLSPI driver (Kyocera 902KC, Linux 3.18.71).

The h3000s kernel tree used by the build has no QLSPI/ql_voice source at all,
while the stock h3000s 7.0 kernel has QLSPI built in and the DTB still carries
the `qlspi_eos_s3@0` node.  This patch copies the Kyocera 3.18.71 QL driver
into the tree and wires it into drivers/input/misc unconditionally.

It is intentionally a *build-side* patch: the h3000s DTS already has:
    compatible = "qlspi,qlspi_eoss3";
    qlspi,irq-gpio = <&pio 1 0>;
    qlspi,rst-gpio = <&pio 40 0>;
    spi-max-frequency = <6000000>;

Kyocera extra DT properties (spi-min-frequency, cs-gpio, irq-out-gpio,
fabrdy-gpio) are optional / behind compile-time switches that stay off here.
"""
import os
import re
import shutil
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: patch_qlspi_eos3.py <kernel-source-dir>")
        return 2
    ksrc = Path(sys.argv[1]).resolve()
    here = Path(__file__).resolve().parent.parent
    src = here / "kernel-patches" / "qlspi-kyocera"
    ql_src = src / "drivers" / "input" / "misc" / "micon" / "ql"
    hdr_src = src / "include" / "linux" / "ql"

    if not (ksrc / "drivers" / "input" / "misc").is_dir():
        print("not a kernel tree:", ksrc)
        return 1
    if not ql_src.is_dir() or not hdr_src.is_dir():
        print("missing kernel-patches/qlspi-kyocera payload:", src)
        return 1

    dst_ql = ksrc / "drivers" / "input" / "misc" / "micon" / "ql"
    dst_hdr = ksrc / "include" / "linux" / "ql"
    print("[qlspi] copying QL sources ->", dst_ql)
    if dst_ql.exists():
        shutil.rmtree(dst_ql)
    shutil.copytree(ql_src, dst_ql)
    if dst_hdr.exists():
        shutil.rmtree(dst_hdr)
    dst_hdr.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(hdr_src, dst_hdr)
    # qleos_common.h includes <linux/sensor_micon_common.h>, which lives one
    # directory above include/linux/ql in the Kyocera tree.
    for extra in (src / "include" / "linux").glob("*.h"):
        shutil.copy2(extra, ksrc / "include" / "linux" / extra.name)

    # qlpinctrl/qlpower are referenced unconditionally from qlspi_linux.c and
    # their headers have no config-off stubs.  Build them regardless of the
    # Kyocera Kconfig defaults (which were never present in the h3000s tree).
    qlmk = dst_ql / "Makefile"
    mk = qlmk.read_text(encoding="utf-8")
    mk = mk.replace("obj-$(CONFIG_QLPOWER)", "obj-y")
    mk = mk.replace("obj-$(CONFIG_QLPINCTRL)", "obj-y")
    if "CONFIG_QL_SPI_CTRL_FROMCLIENT" not in mk:
        mk += ("\n# h3000s is MediaTek: Kyocera's Kconfig says this must be y;\n"
               "# its Kconfig is not sourced here, so define it on the command line.\n"
               "ccflags-y += -DCONFIG_QL_SPI_CTRL_FROMCLIENT=1\n")
    qlmk.write_text(mk, encoding="utf-8")

    misc_mk = ksrc / "drivers" / "input" / "misc" / "Makefile"
    m = misc_mk.read_text(encoding="utf-8")
    if "micon/ql/" not in m:
        if not m.endswith("\n"):
            m += "\n"
        m += "\n# QuickLogic EOS S3 QLSPI (h3000s microphone path)\nobj-y += micon/ql/\n"
        misc_mk.write_text(m, encoding="utf-8")
        print("[qlspi] appended obj-y += micon/ql/ to", misc_mk)
    else:
        print("[qlspi] drivers/input/misc/Makefile already wired")

    # The MT8173 SPI host controller is required for the qlspi_eos_s3@0 child
    # node to be enumerated.  On this kernel CONFIG_SPI_MT65XX is not set and
    # olddefconfig kept dropping it in CI (despite ARCH_MEDIATEK=y), so wire
    # spi-mt65xx.o in unconditionally.  The C file does not use the CONFIG_*
    # macro at all; the Makefile hook is the only gate.
    spi_mk = ksrc / "drivers" / "spi" / "Makefile"
    sm = spi_mk.read_text(encoding="utf-8")
    if "obj-y += spi-mt65xx.o" in sm:
        print("[qlspi] drivers/spi/Makefile already forces spi-mt65xx.o")
    else:
        sm2, n = re.subn(
            r"(?m)^obj-\$\(CONFIG_SPI_MT65XX\)\s*\+=\s*spi-mt65xx\.o\s*$",
            "obj-y += spi-mt65xx.o", sm)
        if n != 1:
            print("[qlspi] could not find CONFIG_SPI_MT65XX Makefile hook (n=%d)" % n)
            return 1
        spi_mk.write_text(sm2, encoding="utf-8")
        print("[qlspi] forced obj-y += spi-mt65xx.o (MT8173 SPI host)")

    # sanity: all driver sources + headers are present
    missing = []
    for n in ("qlspi.c", "qlspi_linux.c", "qlspi_linux_plat.c", "qltrace_linux.c",
              "qlpinctrl.c", "qlpower.c", "qlmcu.c", "qleos_s3.c", "qleos_common.c"):
        if not (dst_ql / n).is_file():
            missing.append(n)
    for n in ("qlspi.h", "qlspi_linux.h", "qleos_s3.h", "qlpower_ext.h",
              "qlspi_linux_plat.h", "qltrace.h"):
        if not (dst_hdr / n).is_file():
            missing.append("include/linux/ql/" + n)
    if missing:
        print("[qlspi] missing files:", missing)
        return 1
    print("[qlspi] installed OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
