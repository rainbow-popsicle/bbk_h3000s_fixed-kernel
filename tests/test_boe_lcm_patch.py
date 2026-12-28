#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证 patch_boe_lcm.py 能装原厂 BOE 驱动到 mock 内核树，且不碰 skip_teardown。"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "patch_boe_lcm.py")

HDR = """#ifndef __MT65XX_LCM_LIST_H__
#define __MT65XX_LCM_LIST_H__
#include <lcm_drv.h>
extern LCM_DRIVER nt35523_wqxga_dsi_vdo_sharp_lcm_drv;
#endif
"""

LST = """#include <lcm_drv.h>
LCM_DRIVER *lcm_driver_list[] = {
#if defined(NT35523_WQXGA_DSI_VDO_SHARP)
	&nt35523_wqxga_dsi_vdo_sharp_lcm_drv,
#endif
};
unsigned int lcm_count = sizeof(lcm_driver_list) / sizeof(LCM_DRIVER *);
"""

SKIP_MARK = "S3PRO_SKIP_TEARDOWN"


def main():
    tmp = tempfile.mkdtemp(prefix="boe-lcm-test-")
    try:
        lcm = os.path.join(tmp, "drivers", "misc", "mediatek", "lcm")
        os.makedirs(lcm)
        open(os.path.join(tmp, ".config"), "w").write(
            'CONFIG_CUSTOM_KERNEL_LCM="nt35523_wqxga_dsi_vdo_sharp"\n')
        open(os.path.join(lcm, "mt65xx_lcm_list.h"), "w").write(HDR)
        open(os.path.join(lcm, "mt65xx_lcm_list.c"), "w").write(LST)
        # 模拟已有兜底补丁留下的标记，确认本补丁不删它
        open(os.path.join(tmp, "primary_display.c"), "w").write("// " + SKIP_MARK + "\n")

        r = subprocess.run([sys.executable, SCRIPT, tmp], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        print(r.stdout.strip())
        if r.returncode != 0:
            print(r.stderr.strip(), file=sys.stderr)
            return 1

        cfg = open(os.path.join(tmp, ".config")).read()
        hdr = open(os.path.join(lcm, "mt65xx_lcm_list.h")).read()
        lst = open(os.path.join(lcm, "mt65xx_lcm_list.c")).read()
        drv = open(os.path.join(lcm, "nt35523_fhd_vdo_boe",
                                "nt35523_fhd_vdo_boe.c")).read()
        skip = open(os.path.join(tmp, "primary_display.c")).read()

        checks = {
            ".config 选中 BOE": 'CONFIG_CUSTOM_KERNEL_LCM="nt35523_fhd_vdo_boe"' in cfg,
            "extern 已插入": "extern LCM_DRIVER nt35523_fhd_vdo_boe_lcm_drv;" in hdr,
            "注册项已插入": "&nt35523_fhd_vdo_boe_lcm_drv," in lst,
              "原厂驱动已复制": len(drv) > 20000 and
                              "LCM_DRIVER nt35523_fhd_vdo_boe_lcm_drv" in drv,
              "双面板表在驱动里": ("lcm_init_gpio0_setting" in drv and
                                "lcm_init_gpio1_setting" in drv),
              "上下电与休眠回调": ("lcm_vgp_supply_enable" in drv and
                                "lcm_suspend_setting" in drv and
                                "lcm_resume" in drv),
              "platform probe": ("mediatek,nt35523_fhd" in drv and
                              "platform_driver_register" in drv),
              "Makefile 已复制": os.path.isfile(os.path.join(lcm, "nt35523_fhd_vdo_boe", "Makefile")),
            "skip_teardown 标记未删": SKIP_MARK in skip,
        }
        ok = True
        for k, v in checks.items():
            print(("  [ok]   " if v else "  [FAIL] ") + k)
            ok = ok and v
        # 幂等性：再跑一次不报错
        r2 = subprocess.run([sys.executable, SCRIPT, tmp], capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
        ok = ok and r2.returncode == 0
        print(("  [ok]   " if r2.returncode == 0 else "  [FAIL] ") + "二次运行幂等")
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
