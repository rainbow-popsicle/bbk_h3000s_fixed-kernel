#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 primary_display_init 的 CMDQ trigger loop 启动推迟到 LCM 初始化之后。

=== 为什么要改（实机证据 2027-01-01，h3000s / mt8173 3.18.119）===
- 开机第一屏花屏，dmesg 在 0.756s~2.897s 连续 67 次
  `[DDP/IRQ]IRQ: RDMA0 underflow! cnt=0..66`（每 32.4ms 一次）。
- 首次 underflow 发生在 `disp_lcm_init`（0.7306s 开始，0.891s `SODI enabled!`）
  执行期间：RDMA0 在 NT35523 LCM 还没完成 DSI 初始化时已经开始推帧，
  帧缓冲未就绪 → 输出乱码；Android 接管重配显示后恢复。
- 这是 MTK 驱动的固有竞态（原厂 7.0 primary_display.c 顺序相同），
  相机修复改变内核镜像大小/时序后由偶发变为几乎必现。
- ql16 的 4 次开机中也有 2 次出现同样的 67 次 underflow，说明问题非相机驱动引入。

=== 改动（单处移动，不改任何寄存器/时钟/电源配置）===
把 `_cmdq_start_trigger_loop();` 从 `dpmgr_path_init()` 之后（2948 行）
移到 `disp_lcm_init(dev, pgc->plcm, 0);`（2997 行）之后。
- `_cmdq_build_trigger_loop()` 仍在原位（`dpmgr_path_init` 之后），
  `dpmgr_path_config` + `_cmdq_flush_config_handle` 仍在 `disp_lcm_init` 之前，
  因此 DSI 时序配置不变、LCM 初始化命令照常发出；
- `disp_lcm.c` 中 `disp_lcm_init()` 仅调用 `lcm_drv->init_power()` 与
  `lcm_drv->init()`，无 CMDQ 依赖；
- CMDQ 触发循环（持续推 RDMA0 帧）只在 LCM 就绪后才启动。

用法：
    python patch_display_boot_flicker.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "misc", "mediatek", "video", "mt8173",
                      "videox", "primary_display.c")

OLD = (
    "#ifdef DISP_SUPPORT_CMDQ\n"
    "\t/* need after dpmgr_path_init for dual-dsi command mode panel */\n"
    "\t_cmdq_build_trigger_loop();\n"
    "\t_cmdq_start_trigger_loop();\n"
    "#endif\n"
)
NEW = (
    "#ifdef DISP_SUPPORT_CMDQ\n"
    "\t/* need after dpmgr_path_init for dual-dsi command mode panel */\n"
    "\t_cmdq_build_trigger_loop();\n"
    "#endif\n"
)

LCM_CALL = "\tret = disp_lcm_init(dev, pgc->plcm, 0);\n"
LCM_WITH_START = (
    LCM_CALL +
    "\n"
    "#ifdef DISP_SUPPORT_CMDQ\n"
    "\t/* h3000s: start CMDQ trigger loop only after LCM is initialized,\n"
    "\t * otherwise RDMA0 underflows and the first boot screen is garbled. */\n"
    "\t_cmdq_start_trigger_loop();\n"
    "#endif\n"
)

MARK = "start CMDQ trigger loop only after LCM is initialized"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv
    path = os.path.join(tree, TARGET)
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)

    with open(path, "rb") as f:
        src = f.read().decode("utf-8", "surrogateescape")

    if MARK in src:
        print("[ok] 开机花屏时序补丁已打过，跳过")
        return
    if src.count(OLD) != 1:
        raise SystemExit("OLD 段匹配数=%d（应为 1），中止以免改错" % src.count(OLD))
    if src.count(LCM_CALL) != 1:
        raise SystemExit("LCM_CALL 匹配数=%d（应为 1），中止" % src.count(LCM_CALL))

    out = src.replace(OLD, NEW, 1).replace(LCM_CALL, LCM_WITH_START, 1)
    # 确保仍只有一次 _cmdq_start_trigger_loop() 调用（函数定义除外）
    if out.count("_cmdq_start_trigger_loop();") != src.count("_cmdq_start_trigger_loop();"):
        raise SystemExit("trigger loop 调用数变化，中止")

    if dry:
        print("[dry] 会移动 _cmdq_start_trigger_loop() 到 disp_lcm_init() 之后")
        return
    with open(path, "wb") as f:
        f.write(out.encode("utf-8", "surrogateescape"))
    print("[ok] 开机花屏时序补丁完成")


if __name__ == "__main__":
    main()
