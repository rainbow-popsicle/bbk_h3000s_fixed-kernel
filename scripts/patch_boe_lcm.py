#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把逆向得到的 NT35523 BOE 屏驱装进内核树（幂等，不删任何现有补丁）。

用法：
    python3 scripts/patch_boe_lcm.py <kernel-tree> [--dry-run]

做四件事：
  1. 复制 kernel-patches/boe-lcm/ 到 drivers/misc/mediatek/lcm/nt35523_fhd_vdo_boe/
  2. 把 .config 的 CONFIG_CUSTOM_KERNEL_LCM 改成 nt35523_fhd_vdo_boe
  3. mt65xx_lcm_list.h 增加 extern
  4. mt65xx_lcm_list.c 增加注册项

不碰 patch_skip_teardown.py / primary_display.c 里的兜底逻辑。
开关：BOE_LCM（build.sh 默认 1）
"""
import os
import shutil
import sys

MARK = "S3PRO_BOE_LCM"
LCM = "nt35523_fhd_vdo_boe"
DRIVER = LCM + "_lcm_drv"

SRC_SUB = os.path.join("kernel-patches", "boe-lcm")
FILES = ["nt35523_fhd_vdo_boe.c", "tables.inc", "Makefile", "INTEGRATION.md"]


def fail(msg):
    print("!! " + msg, file=sys.stderr)
    return 1


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tree = os.path.abspath(sys.argv[1])
    dry = "--dry-run" in sys.argv
    src = os.path.join(repo, SRC_SUB)
    dst = os.path.join(tree, "drivers", "misc", "mediatek", "lcm", LCM)

    for f in FILES:
        if not os.path.isfile(os.path.join(src, f)):
            return fail("缺少补丁资源 %s" % os.path.join(src, f))

    print("--- BOE LCM 驱动安装 ---")
    print("  源: %s" % src)
    print("  目标: %s" % dst)
    if dry:
        print("  [dry-run] 不写文件")
        return 0

    os.makedirs(dst, exist_ok=True)
    for f in FILES:
        shutil.copyfile(os.path.join(src, f), os.path.join(dst, f))
    print("  已复制 %d 个驱动文件" % len(FILES))

    # 1) .config：必须指向新驱动目录名
    cfg = os.path.join(tree, ".config")
    if not os.path.isfile(cfg):
        return fail("找不到 .config，补丁必须在 olddefconfig 之后运行")
    text = open(cfg, encoding="utf-8", errors="surrogateescape").read()
    import re
    new, n = re.subn(r'^CONFIG_CUSTOM_KERNEL_LCM=.*$',
                     'CONFIG_CUSTOM_KERNEL_LCM="%s"' % LCM,
                     text, flags=re.M)
    if n == 0:
        new = text.rstrip("\n") + '\nCONFIG_CUSTOM_KERNEL_LCM="%s"\n' % LCM
    if new != text:
        open(cfg, "w", encoding="utf-8", errors="surrogateescape", newline="").write(new)
    print("  .config -> CONFIG_CUSTOM_KERNEL_LCM=\"%s\"" % LCM)

    # 2) mt65xx_lcm_list.h
    hdr = os.path.join(tree, "drivers", "misc", "mediatek", "lcm", "mt65xx_lcm_list.h")
    if not os.path.isfile(hdr):
        return fail("找不到 mt65xx_lcm_list.h")
    t = open(hdr, encoding="utf-8", errors="surrogateescape").read()
    decl = "extern LCM_DRIVER %s;\n" % DRIVER
    if decl not in t:
        anchor = "extern LCM_DRIVER nt35523_wqxga_dsi_vdo_sharp_lcm_drv;\n"
        if anchor in t:
            t = t.replace(anchor, anchor + decl, 1)
        else:
            # 兜底：插到最后一条 extern LCM_DRIVER 之后
            lines = t.splitlines(True)
            pos = max((i for i, l in enumerate(lines) if l.startswith("extern LCM_DRIVER")),
                      default=-1)
            lines.insert(pos + 1, decl)
            t = "".join(lines)
        open(hdr, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t)
    print("  mt65xx_lcm_list.h: extern 已就绪")

    # 3) mt65xx_lcm_list.c
    lst = os.path.join(tree, "drivers", "misc", "mediatek", "lcm", "mt65xx_lcm_list.c")
    if not os.path.isfile(lst):
        return fail("找不到 mt65xx_lcm_list.c")
    t = open(lst, encoding="utf-8", errors="surrogateescape").read()
    block = "#if defined(%s)\n\t&%s,\n#endif\n\n" % (LCM.upper(), DRIVER)
    if DRIVER not in t:
        sharp = ("#if defined(NT35523_WQXGA_DSI_VDO_SHARP)\n"
                 "\t&nt35523_wqxga_dsi_vdo_sharp_lcm_drv,\n"
                 "#endif\n\n")
        if sharp in t:
            t = t.replace(sharp, sharp + block, 1)
        else:
            anchor = "LCM_DRIVER *lcm_driver_list[] = {\n"
            if anchor not in t:
                return fail("找不到 lcm_driver_list 数组锚点")
            t = t.replace(anchor, anchor + block, 1)
        open(lst, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t)
    print("  mt65xx_lcm_list.c: 注册项已就绪")

    # 4) 自检
    c = open(os.path.join(dst, "nt35523_fhd_vdo_boe.c"), encoding="utf-8").read()
    checks = {
        "驱动标记进日志": 'pr_info' in c and MARK in c,
        "初始化表存在": (os.path.getsize(os.path.join(dst, "tables.inc")) > 1000 and
                     "REGFLAG_END_OF_TABLE" in open(os.path.join(dst, "tables.inc"), encoding="utf-8", errors="surrogateescape").read()),
        ".config 指向新驱动": 'CONFIG_CUSTOM_KERNEL_LCM="%s"' % LCM in open(cfg, encoding="utf-8", errors="surrogateescape").read(),
        "extern 存在": decl in open(hdr, encoding="utf-8", errors="surrogateescape").read(),
        "注册项存在": DRIVER in open(lst, encoding="utf-8", errors="surrogateescape").read(),
        "列表括号平衡": open(lst, encoding="utf-8", errors="surrogateescape").read().count("{") ==
                        open(lst, encoding="utf-8", errors="surrogateescape").read().count("}"),
    }
    ok = True
    for k, v in checks.items():
        print("  %-24s %s" % (k, "OK" if v else "FAIL"))
        ok = ok and v
    if not ok:
        return fail("自检失败")
    print("  BOE LCM 安装完成（skip_teardown 未改动）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
