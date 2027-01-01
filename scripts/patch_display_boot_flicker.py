#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 primary_display_init 的显示路径配置与 CMDQ 启动推迟到 LCM 初始化之后。

=== 为什么要改（实机证据 2027-01-01，h3000s / mt8173 3.18.119）===
- 开机第一屏花屏，dmesg 在 0.756s~2.897s 连续 67 次
  `[DDP/IRQ]IRQ: RDMA0 underflow! cnt=0..66`（每 32.4ms 一次），
  首帧转储 `rdma0: en=1, w=1536, h=2048, pitch=0, addr=0x0, fifo_min=0`，
  `rdma_end_time=730558924ns`（紧随 `ddp_dsi_config`）早于 `disp_lcm_init`。
- 根因：`primary_display_init()` 先调用 `dpmgr_path_config` +
  `_cmdq_flush_config_handle`（触发 `ddp_dsi_config` 的 DSI_Start / RDMA0 推帧），
  直到 160ms 后才 `disp_lcm_init()` 初始化 NT35523 面板；
  RDMA0 在面板/首帧未就绪时持续向 DSI 输出无效像素 → 开机第一屏花屏。
- 这是 MTK 驱动固有竞态（原厂 7.0 primary_display.c 顺序相同），
  相机修复改变内核镜像大小/时序后由偶发变为几乎必现（ql16 也有 2/4 复现）。
- 实测仅推迟 `_cmdq_start_trigger_loop()` 无效（仍 67 次 underflow）：
  video 模式下它只等 MUTEX0_STREAM_EOF，不产生 DSI_START；
  必须推迟真正触发 `ddp_dsi_config` 的 `dpmgr_path_config` + flush。

=== 改动（仅移动初始化顺序，不改任何寄存器/时钟/电源配置）===
1. 保留 `dpmgr_path_init()` 与 `_cmdq_build_trigger_loop()` 原位（打开 DSI/MIPITX 时钟、
   构建 trigger loop 命令；`disp_lcm_init` 依赖前者）。
2. 把 `if (primary_display_use_cmdq == CMDQ_ENABLE) { dpmgr_path_config(...);
   _cmdq_flush_config_handle(...); ... } else { ... }`（2980-2993 行）
   和 `_cmdq_start_trigger_loop();`（2948 行）一并移到
   `disp_lcm_init(dev, pgc->plcm, 0);`（2997 行）之后。
3. `data_config` 只依赖先前已取得的 `lcm_param`，无前移/后移数据依赖问题。

用法：
    python patch_display_boot_flicker.py <内核树根> [--dry-run]
"""
import os
import sys

TARGET = os.path.join("drivers", "misc", "mediatek", "video", "mt8173",
                      "videox", "primary_display.c")

OLD_TRIGGER = (
    "#ifdef DISP_SUPPORT_CMDQ\n"
    "\t/* need after dpmgr_path_init for dual-dsi command mode panel */\n"
    "\t_cmdq_build_trigger_loop();\n"
    "\t_cmdq_start_trigger_loop();\n"
    "#endif\n"
)
NEW_TRIGGER = (
    "#ifdef DISP_SUPPORT_CMDQ\n"
    "\t/* need after dpmgr_path_init for dual-dsi command mode panel */\n"
    "\t_cmdq_build_trigger_loop();\n"
    "#endif\n"
)

OLD_CONFIG = (
    "\tif (primary_display_use_cmdq == CMDQ_ENABLE) {\n"
    "\t\t/*Use cmdq to update config at kernel firstly */\n"
    "\t\tdpmgr_path_config(pgc->dpmgr_handle, data_config, pgc->cmdq_handle_config);\n"
    "\t\t_cmdq_flush_config_handle(1, NULL, 0);\n"
    "\n"
    "\t\t/*For next config */\n"
    "\t\t_cmdq_reset_config_handle();\n"
    "\t\t_cmdq_insert_wait_frame_done_token();\n"
    "\t} else {\n"
    "\t\t/*For bringup */\n"
    "\t\tret = dpmgr_path_config(pgc->dpmgr_handle, data_config, NULL);\n"
    "\t\tret = dpmgr_path_start(pgc->dpmgr_handle, 0);\n"
    "\t\tret = dpmgr_path_flush(pgc->dpmgr_handle, 0);\n"
    "\t}\n"
)

LCM_CALL = "\tret = disp_lcm_init(dev, pgc->plcm, 0);\n"
LCM_WITH_CONFIG = (
    LCM_CALL +
    "\n"
    "\t/* h3000s: configure display path and start CMDQ trigger loop only after\n"
    "\t * LCM is initialized; otherwise ddp_dsi_config's DSI_Start makes RDMA0\n"
    "\t * stream invalid pixels before the panel is ready (first boot screen flicker). */\n" +
    OLD_CONFIG +
    "#ifdef DISP_SUPPORT_CMDQ\n"
    "\t_cmdq_start_trigger_loop();\n"
    "#endif\n"
)

MARK = "configure display path and start CMDQ trigger loop only after"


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
    if src.count(OLD_TRIGGER) != 1:
        raise SystemExit("OLD_TRIGGER 匹配数=%d（应为 1），中止" % src.count(OLD_TRIGGER))
    if src.count(OLD_CONFIG) != 1:
        raise SystemExit("OLD_CONFIG 匹配数=%d（应为 1），中止" % src.count(OLD_CONFIG))
    if src.count(LCM_CALL) != 1:
        raise SystemExit("LCM_CALL 匹配数=%d（应为 1），中止" % src.count(LCM_CALL))

    out = src.replace(OLD_TRIGGER, NEW_TRIGGER, 1)
    out = out.replace(OLD_CONFIG, "", 1)
    out = out.replace(LCM_CALL, LCM_WITH_CONFIG, 1)
    # 调用次数守恒
    for sym in ("_cmdq_start_trigger_loop();", "dpmgr_path_config("):
        if out.count(sym) != src.count(sym):
            raise SystemExit("%s 调用数变化，中止" % sym)

    if dry:
        print("[dry] 会移动 dpmgr_path_config+flush 与 _cmdq_start_trigger_loop() 到 disp_lcm_init() 之后")
        return
    with open(path, "wb") as f:
        f.write(out.encode("utf-8", "surrogateescape"))
    print("[ok] 开机花屏时序补丁完成")


if __name__ == "__main__":
    main()
