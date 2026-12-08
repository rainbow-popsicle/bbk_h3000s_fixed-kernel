#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""相机 sensor 探测诊断补丁：定位 kdSetDriver ERROR + I2C 读 ID=0 的根因。

=== 现象 ===
camera-provider 加载成功后（libui shim 已修符号），sensor 探测失败:
  S5K3L8 get_imgsensor_id: i2c 0x5a 读出 0x0 (应为 0x30c8)
  kdSetDriver ERROR (SensorInit == NULL)
  Number of camera devices: 0

=== 诊断点 ===
1. kdSetDriver(): 打印 HAL 传的 pDrvIndex 原始值、drvIdx、socketIdx、
   MAX_NUM_OF_SUPPORT_SENSOR、pSensorList[drvIdx].SensorInit 是否 NULL、
   sensor list 前 4 个条目的 sensor_id + drvname
2. s5k3l8 get_imgsensor_id(): 打印每个 I2C 地址尝试的读值、i2c_speed
3. s5k3l8 read_cmos_sensor_byte(): 打印 iReadRegI2C 返回值 + 读到的字节

所有日志前缀 [S3PRO-CAM-DIAG]，KERN_ERR 级别确保进 dmesg。

=== 用法 ===
    python patch_camera_diag.py <内核树根> [--dry-run] [--revert]
"""
import os
import sys

F_SENSORLIST = os.path.join("drivers", "misc", "mediatek", "imgsensor", "src",
    "mt8173", "kd_sensorlist.c")
F_S5K3L8 = os.path.join("drivers", "misc", "mediatek", "imgsensor", "src",
    "mt8173", "s5k3l8_mipi_raw", "s5k3l8mipiraw_Sensor.c")

# ---------- 1. kdSetDriver: 在 SensorInit NULL 检查前插入诊断 ----------
KD_OLD = r'''		/*  */
		if (MAX_NUM_OF_SUPPORT_SENSOR > drvIdx[i]) {
			if (NULL == pSensorList[drvIdx[i]].SensorInit) {
				PK_ERR("ERROR:kdSetDriver()\n");
				return -EIO;
			}
'''
KD_NEW = r'''		/*  */
		/* S3PRO-CAM-DIAG: dump HAL pDrvIndex decoding */
		printk(KERN_ERR "[S3PRO-CAM-DIAG] kdSetDriver i=%d pDrvIdx=0x%08x socket=%d drvIdx=%d MAX=%d\n",
			i, pDrvIndex[i], (int)g_invokeSocketIdx[i], drvIdx[i], MAX_NUM_OF_SUPPORT_SENSOR);
		{
			int s3pro_k;
			for (s3pro_k = 0; s3pro_k < 4; s3pro_k++)
				printk(KERN_ERR "[S3PRO-CAM-DIAG] sensorList[%d] id=0x%x init=%p name=%s\n",
					s3pro_k, pSensorList[s3pro_k].SensorId,
					pSensorList[s3pro_k].SensorInit,
					pSensorList[s3pro_k].drvname);
		}
		if (MAX_NUM_OF_SUPPORT_SENSOR > drvIdx[i]) {
			if (NULL == pSensorList[drvIdx[i]].SensorInit) {
				PK_ERR("ERROR:kdSetDriver()\n");
				printk(KERN_ERR "[S3PRO-CAM-DIAG] FAIL SensorInit NULL at drvIdx=%d\n", drvIdx[i]);
				return -EIO;
			}
'''

# ---------- 2. s5k3l8 get_imgsensor_id: 打印每次读 ID 结果 ----------
GI_OLD = r'''		do {
				*sensor_id = return_sensor_id();
				if (*sensor_id == imgsensor_info.sensor_id) {
'''
GI_NEW = r'''		do {
				*sensor_id = return_sensor_id();
				printk(KERN_ERR "[S3PRO-CAM-DIAG] s5k3l8 get_id i2c=0x%x read=0x%x expect=0x%x speed=%d\n",
					imgsensor.i2c_write_id, *sensor_id, imgsensor_info.sensor_id,
					imgsensor_info.i2c_speed);
				if (*sensor_id == imgsensor_info.sensor_id) {
'''

# ---------- 3. s5k3l8 read_cmos_sensor_byte: 打印 iReadRegI2C 返回值 ----------
RD_OLD = r'''static kal_uint16 read_cmos_sensor_byte(kal_uint16 addr)
{
	kal_uint16 get_byte = 0;
	char pu_send_cmd[2] = {(char)(addr >> 8) , (char)(addr & 0xFF) };

	kdSetI2CSpeed(imgsensor_info.i2c_speed);
	iReadRegI2C(pu_send_cmd , 2, (u8 *)&get_byte, 1, imgsensor.i2c_write_id);
	return get_byte;
}
'''
RD_NEW = r'''static kal_uint16 read_cmos_sensor_byte(kal_uint16 addr)
{
	kal_uint16 get_byte = 0;
	char pu_send_cmd[2] = {(char)(addr >> 8) , (char)(addr & 0xFF) };
	int s3pro_ret;

	kdSetI2CSpeed(imgsensor_info.i2c_speed);
	s3pro_ret = iReadRegI2C(pu_send_cmd , 2, (u8 *)&get_byte, 1, imgsensor.i2c_write_id);
	printk(KERN_ERR "[S3PRO-CAM-DIAG] s5k3l8 i2c_rd addr=0x%x val=0x%x ret=%d i2cid=0x%x\n",
		addr, get_byte, s3pro_ret, imgsensor.i2c_write_id);
	return get_byte;
}
'''


def patch_file(path, pairs, revert=False):
    if not os.path.exists(path):
        print("  [SKIP] missing:", path)
        return False
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        out = f.read()
    changed = False
    for old, new in pairs:
        if revert:
            if new in out:
                out = out.replace(new, old)
                changed = True
                print("  [REVERT]", old.strip().splitlines()[0][:60])
        else:
            n = out.count(old)
            if n == 0:
                print("  [WARN] anchor not found:", old.strip()[:70])
                continue
            if n > 1:
                print("  [WARN] anchor count=%d (expected 1):" % n, old.strip()[:60])
            if new in out:
                print("  [SKIP] already patched")
                continue
            out = out.replace(old, new, 1)
            changed = True
            print("  [PATCH]", old.strip().splitlines()[0][:60])
    if changed:
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(out)
    return changed


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__); sys.exit(1)
    root = args[0]
    revert = "--revert" in sys.argv
    dry = "--dry-run" in sys.argv
    p1 = os.path.join(root, F_SENSORLIST)
    p2 = os.path.join(root, F_S5K3L8)
    print("=== S3PRO camera diag ===")
    print("mode:", "REVERT" if revert else ("DRY-RUN" if dry else "APPLY"))
    print("p1 exists:", os.path.exists(p1), "p2 exists:", os.path.exists(p2))
    if dry:
        for p, tag in [(p1, "kdSetDriver"), (p2, "get_id")]:
            if os.path.exists(p):
                s = open(p, encoding="utf-8", errors="surrogateescape").read()
                print("  %s anchor count:" % tag,
                      s.count(KD_OLD if tag == "kdSetDriver" else GI_OLD),
                      "rd count:", s.count(RD_OLD) if tag == "get_id" else "-")
        return
    ch = patch_file(p1, [(KD_OLD, KD_NEW)], revert)
    ch |= patch_file(p2, [(GI_OLD, GI_NEW), (RD_OLD, RD_NEW)], revert)
    print("=== done:", "REVERTED" if revert else ("OK" if ch else "NO CHANGES"), "===")


if __name__ == "__main__":
    main()
