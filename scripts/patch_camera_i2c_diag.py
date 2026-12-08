#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""相机 I2C 决定性诊断：定位 iReadRegI2C 返回 -1 的确切环节。

=== 背景 ===
内核诊断显示 s5k3l8 i2c_rd ret=-1（8次全失败），但不知道：
  - gI2CBusNum 是多少 / camera_i2c_bus_num1 是多少
  - g_pstI2Cclient 是否为 NULL、绑定哪个 adapter (client->adapter->nr)
  - i2c_master_send 失败（NACK）还是 i2c_master_recv 失败
本补丁在 iReadRegI2C 里打印以上全部，一次定位。

=== 用法 ===
    python patch_camera_i2c_diag.py <内核树根> [--dry-run] [--revert]
"""
import os
import sys

TARGET = os.path.join("drivers", "misc", "mediatek", "imgsensor", "src",
    "mt8173", "kd_sensorlist.c")

OLD = r'''int iReadRegI2C(u8 *a_pSendData, u16 a_sizeSendData, u8 *a_pRecvData, u16 a_sizeRecvData,
		u16 i2cId)
{
	int i4RetValue = 0;

	if (gI2CBusNum == camera_i2c_bus_num1) {
		spin_lock(&kdsensor_drv_lock);
		g_pstI2Cclient->addr = (i2cId >> 1);

		spin_unlock(&kdsensor_drv_lock);
		/*  */
		i4RetValue = i2c_master_send(g_pstI2Cclient, a_pSendData, a_sizeSendData);
		if (i4RetValue != a_sizeSendData) {
			PK_DBG("[CAMERA SENSOR] I2C send failed!!, Addr = 0x%x\n", a_pSendData[0]);
			return -1;
		}

		i4RetValue = i2c_master_recv(g_pstI2Cclient, (char *)a_pRecvData, a_sizeRecvData);
		if (i4RetValue != a_sizeRecvData) {
			PK_DBG("[CAMERA SENSOR] I2C read failed!!\n");
			return -1;
		}
	} else {
'''
NEW = r'''int iReadRegI2C(u8 *a_pSendData, u16 a_sizeSendData, u8 *a_pRecvData, u16 a_sizeRecvData,
		u16 i2cId)
{
	int i4RetValue = 0;

	/* S3PRO-CAM-I2C-DIAG: dump bus/client/send/recv */
	printk(KERN_ERR "[S3PRO-CAM-I2C-DIAG] enter gI2CBusNum=%d bus1=%d bus2=%d client=%p client2=%p i2cId=0x%x\n",
		gI2CBusNum, camera_i2c_bus_num1, camera_i2c_bus_num2,
		g_pstI2Cclient, g_pstI2Cclient2, i2cId);
	if (gI2CBusNum == camera_i2c_bus_num1) {
		spin_lock(&kdsensor_drv_lock);
		g_pstI2Cclient->addr = (i2cId >> 1);

		spin_unlock(&kdsensor_drv_lock);
		/*  */
		i4RetValue = i2c_master_send(g_pstI2Cclient, a_pSendData, a_sizeSendData);
		printk(KERN_ERR "[S3PRO-CAM-I2C-DIAG] send ret=%d expect=%d adapter=%d addr=0x%x\n",
			i4RetValue, a_sizeSendData,
			g_pstI2Cclient->adapter ? g_pstI2Cclient->adapter->nr : -1,
			g_pstI2Cclient->addr);
		if (i4RetValue != a_sizeSendData) {
			PK_DBG("[CAMERA SENSOR] I2C send failed!!, Addr = 0x%x\n", a_pSendData[0]);
			return -1;
		}

		i4RetValue = i2c_master_recv(g_pstI2Cclient, (char *)a_pRecvData, a_sizeRecvData);
		printk(KERN_ERR "[S3PRO-CAM-I2C-DIAG] recv ret=%d expect=%d val=0x%x\n",
			i4RetValue, a_sizeRecvData, a_pRecvData[0]);
		if (i4RetValue != a_sizeRecvData) {
			PK_DBG("[CAMERA SENSOR] I2C read failed!!\n");
			return -1;
		}
	} else {
'''


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__); sys.exit(1)
    root = args[0]
    revert = "--revert" in sys.argv
    dry = "--dry-run" in sys.argv
    p = os.path.join(root, TARGET)
    print("=== S3PRO camera I2C diag ===")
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
        print("  [PATCH] iReadRegI2C diag")
    open(p, "w", encoding="utf-8", errors="surrogateescape").write(s)
    print("=== done ===")


if __name__ == "__main__":
    main()
