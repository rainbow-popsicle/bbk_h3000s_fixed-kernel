#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复相机 I2C bus 号：camera_i2c_bus_num1/2 = 3 不存在，改为 dts 实际 bus 4/7。

=== 决定性证据（s3pro-kernel-165 诊断日志）===
  S5K3L8 i2c_rd addr=0x0 val=0x0 ret=-1 i2cid=0x5a
  全部 8 次 I2C 读都返回 -1，sensor 上电正常（2.8V/1.8V/1.2V/2.8V）。

=== 根因 ===
  drivers/misc/mediatek/imgsensor/src/mt8173/camera_hw/mt_cam.c:
    const int camera_i2c_bus_num1 = 3;   <- "temp workaround" 从 cappu 搬来
    const int camera_i2c_bus_num2 = 3;
  内核启动日志：I2C adapter 只有 id = 4,5,6,7,8,9 —— **bus 3 不存在**。
  i2c_register_board_info(3, ...) 注册到不存在的 bus → CAMERA_HW_i2c_probe 不触发
  → g_pstI2Cclient 无效 → i2c_master_send/recv 返回 -1。

=== dts 实际连接（h3000s.dts）===
  kd_camera_hw1@36  on i2c@11007000  -> adapter 4 (主摄)
  kd_camera_hw2@30  on i2c@11010000  -> adapter 7 (副摄)
  camera_main_af@0c on i2c@11007000  -> adapter 4

=== 修复 ===
  camera_i2c_bus_num1 = 4, camera_i2c_bus_num2 = 7

用法: python patch_camera_i2c_bus.py <内核树根> [--dry-run] [--revert]
"""
import os
import sys

TARGET = os.path.join("drivers", "misc", "mediatek", "imgsensor", "src",
    "mt8173", "camera_hw", "mt_cam.c")

OLD = r'''const int camera_i2c_bus_num1 = 3;
const int camera_i2c_bus_num2 = 3;
'''
NEW = r'''/* S3PRO-CAM-FIX: S3 Pro 的 camera I2C 在 adapter 4/7（dts i2c@11007000 /
 * i2c@11010000），原 cappu 的 bus 3 在本机不存在，导致 sensor probe 失败。 */
const int camera_i2c_bus_num1 = 4;
const int camera_i2c_bus_num2 = 7;
'''


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__); sys.exit(1)
    root = args[0]
    revert = "--revert" in sys.argv
    dry = "--dry-run" in sys.argv
    p = os.path.join(root, TARGET)
    print("=== S3PRO camera I2C bus fix ===")
    print("mode:", "REVERT" if revert else ("DRY-RUN" if dry else "APPLY"))
    print("target exists:", os.path.exists(p))
    if dry:
        if os.path.exists(p):
            s = open(p, encoding="utf-8", errors="surrogateescape").read()
            print("  anchor count:", s.count(OLD))
        return
    if not os.path.exists(p):
        print("  [SKIP] missing"); return
    s = open(p, encoding="utf-8", errors="surrogateescape").read()
    if revert:
        if NEW in s:
            s = s.replace(NEW, OLD); print("  [REVERT]")
        else:
            print("  [SKIP] not patched"); return
    else:
        n = s.count(OLD)
        if n != 1:
            print("  [WARN] anchor count=%d (expected 1)" % n)
            if n == 0: return
        if NEW in s:
            print("  [SKIP] already patched"); return
        s = s.replace(OLD, NEW, 1)
        print("  [PATCH] bus 3 -> bus 4/7")
    open(p, "w", encoding="utf-8", errors="surrogateescape").write(s)
    print("=== done ===")


if __name__ == "__main__":
    main()
