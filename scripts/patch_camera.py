#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 H3000S 原厂相机驱动装进 Android 8.1 内核树（幂等）。

解决 8.1 移植内核只有 cappu 的 s5k3l8/s5k5e8yx 驱动、H3000S 相机起不来的问题。

来源（驱动代码在 kernel-patches/camera/，均为 MTK 3.18 同代旧接口）：
  - s5k3l6_mipi_raw : nokia-mt6750/android_kernel_nokia_mt6755 @ e1176d4c
                      (3.18.119, ES2 项目，含 PDAF/OTP)
  - sp2509_mipi_raw : SnowCat6/DOOGEE-kernel-3.18 @ d58aaff4
                      (mt6735m, 导出符号 SP2509_MIPI_RAW_SensorInit 与原厂一致)
  - gc2375_mipi_raw : carlitros900/karnak_3.18.48 @ 2dffd715 (mt8163)
  - fp5510af        : nokia-mt6750/android_kernel_nokia_mt6755 @ e1176d4c
  - cam_cal 头文件  : EEBBK Android N 3.18.35 原厂源码（补回 sensorID/deviceID 字段）
  原厂 H3000S Android N 内核源码（EEBBK-8176-android-N）的 imgsensor/lens/cam_cal
  框架与目标 8.1 内核逐字节相同，因此这套 7.0 驱动与 7.0 相机 HAL ioctl ABI 兼容。

做这些事：
  1. 复制驱动目录到 imgsensor/src/mt8173/ 与 lens/main/common/；
  2. 覆盖 cam_cal/inc/{cam_cal.h,cam_cal_define.h} 为原厂 7.0 版本；
  3. 给 kd_imgsensor.h 补 ID / DRVNAME（按 7.0 HAL 期望的字符串）；
  4. 给 kd_sensorlist.h 补声明与 kdSensorList 注册项；
  5. 给 lens Kconfig/Makefile/lens_info.h/lens_list.h/main_lens.c 接入 FP5510AF；
  6. 给 cam_cal_list.c 增加 S5K3L6(0xA0) 校准条目；
  7. 修改 .config：传感器列表、cam_cal 驱动、lens、CAM_CAL 开关。

用法：
    python3 scripts/patch_camera.py <kernel-tree> [--dry-run]
开关：CAMERA_FIX（build.sh 默认 1）
"""
import os
import re
import shutil
import sys

MARK = "S3PRO_CAMERA"
SRC_SUB = os.path.join("kernel-patches", "camera")

SENSOR_DIRS = ["s5k3l6_mipi_raw", "sp2509_mipi_raw", "gc2375_mipi_raw"]
LENS_DIR = "fp5510af"

CFG_WANTED = [
    ("CONFIG_CUSTOM_KERNEL_IMGSENSOR", 'CONFIG_CUSTOM_KERNEL_IMGSENSOR="s5k3l6_mipi_raw sp2509_mipi_raw gc2375_mipi_raw"'),
    ("CONFIG_CUSTOM_KERNEL_CAM_CAL_DRV", 'CONFIG_CUSTOM_KERNEL_CAM_CAL_DRV="GT24c32a cat24c16 BRCB032GWZ_3"'),
    ("CONFIG_MTK_IMGSENSOR", "CONFIG_MTK_IMGSENSOR=y"),
    ("CONFIG_MTK_CAM_CAL", "CONFIG_MTK_CAM_CAL=y"),
    ("CONFIG_MTK_LENS", "CONFIG_MTK_LENS=y"),
    ("CONFIG_MTK_LENS_DW9714AF_SUPPORT", "CONFIG_MTK_LENS_DW9714AF_SUPPORT=y"),
    ("CONFIG_MTK_LENS_FP5510AF_SUPPORT", "CONFIG_MTK_LENS_FP5510AF_SUPPORT=y"),
    ("CONFIG_MEDIA_CAMERA_SUPPORT", "CONFIG_MEDIA_CAMERA_SUPPORT=y"),
]


def fail(msg):
    print("!! " + msg, file=sys.stderr)
    return 1


def read_text(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def write_text(path, text):
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="\n") as f:
        f.write(text)


def insert_after_line(text, needle, block, path):
    """在包含 needle 的第一行后插入 block（幂等由调用方保证）。"""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if needle in line:
            if not line.endswith("\n"):
                line += "\n"
            lines[i] = line + block
            return "".join(lines)
    fail("找不到插入点 %r in %s" % (needle, path))
    raise SystemExit(1)


def insert_before_line(text, needle, block, path):
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if needle in line:
            lines[i:i] = [block]
            return "".join(lines)
    fail("找不到插入点 %r in %s" % (needle, path))
    raise SystemExit(1)


def set_config(cfg_text, key, line):
    out = []
    replaced = False
    for l in cfg_text.splitlines(keepends=True):
        if re.match(r"^(%s=|# %s is not set)" % (re.escape(key), re.escape(key)), l.strip()):
            if not replaced:
                out.append(line + "\n")
                replaced = True
            # 丢弃重复定义
        else:
            out.append(l)
    if not replaced:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.append(line + "\n")
    return "".join(out)


def patch_text_file(tree, rel, fn):
    path = os.path.join(tree, rel)
    if not os.path.isfile(path):
        fail("缺少目标文件 %s" % path)
        raise SystemExit(1)
    text = read_text(path)
    new = fn(text)
    if new != text:
        write_text(path, new)
        print("  patched %s" % rel)
    else:
        print("  unchanged %s" % rel)



def patch_kd_sensorlist_rawscan(tree):
    """S3PRO_CAMERA: raw i2c bus scan helper (bring-up diagnostics).

    Adds kd_cam_i2c_bus_debug_scan(socket) to kd_sensorlist.c. Sweeps
    addresses 0x08-0x77 on the camera i2c client and logs ACK status and raw
    bytes so we can tell whether anything answers on the front-camera bus.
    Called from mt_cam kdCISModulePowerOn after power-on.
    """
    path = os.path.join(tree, "drivers/misc/mediatek/imgsensor/src/mt8173/kd_sensorlist.c")
    text = read_text(path)
    if "kd_cam_i2c_bus_debug_scan" in text:
        print("  kd_sensorlist.c: raw i2c scan already present")
        return
    anchor = "static struct i2c_client *g_pstI2Cclient2;"
    assert anchor in text, "kd_sensorlist.c: g_pstI2Cclient2 anchor not found"
    block = anchor + r"""

/* S3PRO_CAMERA: raw i2c bus scan (bring-up diagnostics).
 * Sweeps 0x08-0x77 and logs ACK status + raw data. socket: 1=main, 2=sub. */
void kd_cam_i2c_bus_debug_scan(int socket)
{
	struct i2c_client *cli = (socket == 1) ? g_pstI2Cclient : g_pstI2Cclient2;
	int a, ret;
	u8 buf[2];
	u8 saved = cli->addr;
	char tag = (socket == 1) ? 'M' : 'S';

	if (!cli)
		return;
	for (a = 0x08; a <= 0x77; a++) {
		cli->addr = a;
		ret = i2c_master_send(cli, "\x00", 1);
		if (ret < 0) {
			pr_err("[gpw-i2cscan][%c] 0x%02x NACK send=%d\n", tag, a, ret);
			continue;
		}
		buf[0] = 0; buf[1] = 0;
		ret = i2c_master_recv(cli, buf, 2);
		pr_err("[gpw-i2cscan][%c] 0x%02x ACK recv=%d data %02x%02x\n",
		       tag, a, ret, buf[0], buf[1]);
	}
	/* deep dump: the only ACKing device on the sub bus (addr 0x3d) */
	if (socket == 2) {
		u8 reg, v;
		u8 w[2];

		cli->addr = 0x3d;
		pr_err("[gpw-i2cscan][S] deep dump 0x3d regs 0x00-0x1f:/n");
		for (reg = 0x00; ; reg++) {
			ret = i2c_master_send(cli, &reg, 1);
			if (ret < 0) {
				pr_err("[gpw-i2cscan][S] 0x3d reg %02x: ptr NACK\n", reg);
			} else {
				v = 0;
				ret = i2c_master_recv(cli, &v, 1);
				pr_err("[gpw-i2cscan][S] 0x3d reg %02x = %02x (recv=%d)\n",
				       reg, v, ret);
			}
			if (reg == 0x1f)
				break;
		}
		/* SP2509 protocol: bank select 0xfd=0x00 then read 0x00-0x0f */
		w[0] = 0xfd; w[1] = 0x00;
		ret = i2c_master_send(cli, w, 2);
		pr_err("[gpw-i2cscan][S] 0x3d bank wr ret=%d\n", ret);
		for (reg = 0x00; ; reg++) {
			ret = i2c_master_send(cli, &reg, 1);
			if (ret >= 0) {
				v = 0;
				ret = i2c_master_recv(cli, &v, 1);
				pr_err("[gpw-i2cscan][S] 0x3d bank0 reg %02x = %02x\n",
				       reg, v);
			}
			if (reg == 0x0f)
				break;
		}
	}
	cli->addr = saved;
}
EXPORT_SYMBOL(kd_cam_i2c_bus_debug_scan);"""
    write_text(path, text.replace(anchor, block, 1))
    print("  kd_sensorlist.c: added kd_cam_i2c_bus_debug_scan")



def patch_kd_sensorlist_iread_debug(tree):
    """S3PRO_CAMERA: instrument iReadRegI2C/iWriteRegI2C with bus/addr/ret logs."""
    path = os.path.join(tree, "drivers/misc/mediatek/imgsensor/src/mt8173/kd_sensorlist.c")
    text = read_text(path)
    if "[gpw-iread]" in text:
        print("  kd_sensorlist.c: iReadRegI2C debug already present")
        return
    old = """int iReadRegI2C(u8 *a_pSendData, u16 a_sizeSendData, u8 *a_pRecvData, u16 a_sizeRecvData,
		u16 i2cId)
{
	int i4RetValue = 0;
"""
    new = old + """	pr_err("[gpw-iread] i2cId=0x%x bus=%d\\n", i2cId, gI2CBusNum);
"""
    assert old in text, "iReadRegI2C entry anchor not found"
    text = text.replace(old, new, 1)
    # log send/recv ret in the client2 branch (sub bus) of iReadRegI2C
    old2 = """		i4RetValue = i2c_master_send(g_pstI2Cclient2, a_pSendData, a_sizeSendData);
		if (i4RetValue != a_sizeSendData) {
			PK_DBG("[CAMERA SENSOR] I2C send failed!!, Addr = 0x%x\\n", a_pSendData[0]);
			return -1;
		}

		i4RetValue = i2c_master_recv(g_pstI2Cclient2, (char *)a_pRecvData, a_sizeRecvData);
		if (i4RetValue != a_sizeRecvData) {
			PK_DBG("[CAMERA SENSOR] I2C read failed!!\\n");
			return -1;
		}
	}
	return 0;
}"""
    new2 = """		i4RetValue = i2c_master_send(g_pstI2Cclient2, a_pSendData, a_sizeSendData);
		pr_err("[gpw-iread] S send=%d\\n", i4RetValue);
		if (i4RetValue != a_sizeSendData) {
			pr_err("[gpw-iread] S SEND FAILED, Addr = 0x%x\\n", a_pSendData[0]);
			return -1;
		}

		i4RetValue = i2c_master_recv(g_pstI2Cclient2, (char *)a_pRecvData, a_sizeRecvData);
		pr_err("[gpw-iread] S recv=%d data=%02x\\n", i4RetValue, a_pRecvData[0]);
		if (i4RetValue != a_sizeRecvData) {
			pr_err("[gpw-iread] S RECV FAILED\\n");
			return -1;
		}
	}
	return 0;
}"""
    assert old2 in text, "client2 branch anchor not found"
    text = text.replace(old2, new2, 1)
    write_text(path, text)
    print("  kd_sensorlist.c: iReadRegI2C debug added")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args:
        print(__doc__)
        return 1
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tree = os.path.abspath(args[0])
    src = os.path.join(repo, SRC_SUB)
    print("--- H3000S 相机驱动安装（%s）---" % ("dry-run" if dry else "install"))
    print("  src=%s" % src)
    print("  tree=%s" % tree)

    for d in SENSOR_DIRS:
        if not os.path.isdir(os.path.join(src, "imgsensor", d)):
            return fail("缺少 %s/imgsensor/%s" % (src, d))
    for f in [os.path.join("lens", LENS_DIR, "FP5510AF.c"),
              os.path.join("cam_cal_inc", "cam_cal.h"),
              os.path.join("cam_cal_inc", "cam_cal_define.h"),
              os.path.join("camera_hw_inc", "kd_camera_hw.h"),
              "mt_cam_h3000s.c"]:
        if not os.path.isfile(os.path.join(src, f)):
            return fail("缺少 %s" % os.path.join(src, f))

    if dry:
        print("  [dry-run] 检查通过，不写文件")
        return 0

    # 1) 复制驱动
    img_dst = os.path.join(tree, "drivers/misc/mediatek/imgsensor/src/mt8173")
    for d in SENSOR_DIRS:
        s = os.path.join(src, "imgsensor", d)
        t = os.path.join(img_dst, d)
        os.makedirs(t, exist_ok=True)
        for f in sorted(os.listdir(s)):
            shutil.copyfile(os.path.join(s, f), os.path.join(t, f))
        print("  copied imgsensor/%s (%d files)" % (d, len(os.listdir(s))))

    lens_dst = os.path.join(tree, "drivers/misc/mediatek/lens/main/common", LENS_DIR)
    os.makedirs(lens_dst, exist_ok=True)
    for f in sorted(os.listdir(os.path.join(src, "lens", LENS_DIR))):
        shutil.copyfile(os.path.join(src, "lens", LENS_DIR, f), os.path.join(lens_dst, f))
    print("  copied lens/main/common/%s (%d files)" % (LENS_DIR, len(os.listdir(lens_dst))))

    # 2) cam_cal 头文件（EEBBK 7.0 原版，含 sensorID/deviceID 与 COMPAT_CAM_CALIOC_S_WRITE）
    cc_dst = os.path.join(tree, "drivers/misc/mediatek/cam_cal/inc")
    for f in ["cam_cal.h", "cam_cal_define.h"]:
        s = os.path.join(src, "cam_cal_inc", f)
        t = os.path.join(cc_dst, f)
        old = open(t, "rb").read() if os.path.exists(t) else b""
        new = open(s, "rb").read()
        if old != new:
            shutil.copyfile(s, t)
            print("  replaced cam_cal/inc/%s (%d -> %d bytes)" % (f, len(old), len(new)))
        else:
            print("  unchanged cam_cal/inc/%s" % f)

    # 2b) kd_camera_hw.h（legacy 驱动 include 的兼容头；8.1 树 DTS 化后缺失）
    chw_dst = os.path.join(img_dst, "camera_hw")
    os.makedirs(chw_dst, exist_ok=True)
    shutil.copyfile(os.path.join(src, "camera_hw_inc", "kd_camera_hw.h"),
                    os.path.join(chw_dst, "kd_camera_hw.h"))
    print("  copied imgsensor/src/mt8173/camera_hw/kd_camera_hw.h")
    patch_kd_sensorlist_rawscan(tree)
    patch_kd_sensorlist_iread_debug(tree)
    # 2c) mt_cam.c：8.1 树里是 cappu 的传感器上电表/总线号（3/3），H3000S 必须换掉
    shutil.copyfile(os.path.join(src, "mt_cam_h3000s.c"), os.path.join(chw_dst, "mt_cam.c"))
    print("  replaced imgsensor/src/mt8173/camera_hw/mt_cam.c (H3000S power sequences, i2c 4/7)")

    # 3) kd_imgsensor.h
    def patch_kd_h(t):
        if MARK in t:
            return t
        blk_id = (
            "\n/* %s: H3000S camera sensor IDs */\n"
            "#define S5K3L6_SENSOR_ID                        0x30C6\n"
            "#define SP2509_SENSOR_ID                        0x2509\n"
            "#define SP2509MIPI_SENSOR_ID                    0x2509\n"
            "#define GC2375_SENSOR_ID                        0x2375\n" % MARK
        )
        blk_name = (
            "/* %s: names must match the stock 7.0 camera HAL sensor list */\n"
            "#define SENSOR_DRVNAME_S5K3L6_MIPI_RAW          \"s5k3l6mipiraw\"\n"
            "#define SENSOR_DRVNAME_SP2509_MIPI_RAW          \"sp2509mipiraw\"\n"
            "#define SENSOR_DRVNAME_GC2375_MIPI_RAW          \"gc2375mipi_raw\"\n"
        )
        t = insert_after_line(t, "#define S5K3L8_SENSOR_ID", blk_id, "kd_imgsensor.h")
        # 第二个插入点不能用统一 MARK 判断（已含 MARK 会跳过），这里直接按行插入
        lines = t.splitlines(keepends=True)
        for i, line in enumerate(lines):
            if "#define SENSOR_DRVNAME_S5K3L8_MIPI_RAW" in line:
                if not line.endswith("\n"):
                    line += "\n"
                lines[i] = line + blk_name
                break
        else:
            fail("kd_imgsensor.h 找不到 SENSOR_DRVNAME_S5K3L8_MIPI_RAW")
            raise SystemExit(1)
        return "".join(lines)

    patch_text_file(tree, "drivers/misc/mediatek/imgsensor/inc/kd_imgsensor.h", patch_kd_h)

    # 4) kd_sensorlist.h
    def patch_sensorlist(t):
        if MARK in t:
            return t
        decl = (
            "/* %s: H3000S sensor inits */\n"
            "UINT32 S5K3L6_MIPI_RAW_SensorInit(PSENSOR_FUNCTION_STRUCT *pfFunc);\n"
            "UINT32 SP2509_MIPI_RAW_SensorInit(PSENSOR_FUNCTION_STRUCT *pfFunc);\n"
            "UINT32 GC2375MIPI_RAW_SensorInit(PSENSOR_FUNCTION_STRUCT *pfFunc);\n" % MARK
        )
        entries = (
            "/* %s: H3000S sensor list entries. SP2509 MUST be first: the search\n"
            " * powers each candidate socket up/down in list order and the SP2509\n"
            " * boot MCU does not survive a fast power cycle (bring-up evidence:\n"
            " * it only answers in the first, fresh power window). s5k3l6\n"
            " * tolerates cycles, so it goes after. */\n"
            "#if defined(SP2509_MIPI_RAW)\n"
            "\t{SP2509MIPI_SENSOR_ID, SENSOR_DRVNAME_SP2509_MIPI_RAW, SP2509_MIPI_RAW_SensorInit}\n"
            "\t,\n"
            "#endif\n"
            "#if defined(S5K3L6_MIPI_RAW)\n"
            "\t{S5K3L6_SENSOR_ID, SENSOR_DRVNAME_S5K3L6_MIPI_RAW, S5K3L6_MIPI_RAW_SensorInit}\n"
            "\t,\n"
            "#endif\n"
            "#if defined(GC2375_MIPI_RAW)\n"
            "\t{GC2375_SENSOR_ID, SENSOR_DRVNAME_GC2375_MIPI_RAW, GC2375MIPI_RAW_SensorInit}\n"
            "\t,\n"
            "#endif\n" % MARK
        )
        t = insert_after_line(t, "UINT32 S5K5E8YX_MIPI_RAW_SensorInit", decl, "kd_sensorlist.h")
        t = insert_before_line(t, "/*  ADD sensor driver before this line */", entries, "kd_sensorlist.h")
        return t

    patch_text_file(tree, "drivers/misc/mediatek/imgsensor/src/mt8173/kd_sensorlist.h", patch_sensorlist)

    # 5) lens Kconfig
    def patch_lens_kconfig(t):
        if MARK in t:
            return t
        blk = (
            "# %s: FP5510AF lens (H3000S)\n"
            "config MTK_LENS_FP5510AF_SUPPORT\n"
            "  bool \"FP5510AF Lens Driver\"\n"
            "  default n\n"
            "  help\n"
            "    FP5510AF Lens Driver\n"
            "    This config is used to enable the corresponding\n"
            "    lens driver for the camera sensor module\n"
            "    Set as y if the driver is used in this project\n\n" % MARK
        )
        return insert_before_line(t, "config MTK_LENS_DW9714A_SUPPORT", blk, "lens/Kconfig")

    patch_text_file(tree, "drivers/misc/mediatek/lens/Kconfig", patch_lens_kconfig)

    # 6) lens/main/Makefile
    def patch_lens_makefile(t):
        if MARK in t:
            return t
        # 模块分支
        needle_mod = "MAIN_CFILES += common/dw9714af/DW9714AF.c"
        lines = t.splitlines(keepends=True)
        done_mod = False
        for i, l in enumerate(lines):
            if needle_mod in l:
                # 找到该 ifeq 块的 endif
                j = i
                while j < len(lines) and "endif" not in lines[j]:
                    j += 1
                if j >= len(lines):
                    fail("lens/main/Makefile 找不到 DW9714AF module endif")
                    raise SystemExit(1)
                ins = ("ifeq ($(CONFIG_MTK_LENS_FP5510AF_SUPPORT),y)  # %s\n"
                       "MAIN_CFILES += common/fp5510af/FP5510AF.c\n"
                       "endif\n" % MARK)
                lines.insert(j + 1, ins)
                done_mod = True
                break
        if not done_mod:
            fail("lens/main/Makefile 找不到 MAIN_CFILES DW9714AF 行")
            raise SystemExit(1)
        t = "".join(lines)
        # 内建分支
        lines = t.splitlines(keepends=True)
        done_builtin = False
        for i, l in enumerate(lines):
            if l.startswith("obj-$(CONFIG_MTK_LENS_DW9714AF_SUPPORT)"):
                ins = "obj-$(CONFIG_MTK_LENS_FP5510AF_SUPPORT)    += common/fp5510af/\n"
                lines.insert(i + 1, ins)
                done_builtin = True
                break
        if not done_builtin:
            fail("lens/main/Makefile 找不到 obj-$(CONFIG_MTK_LENS_DW9714AF_SUPPORT) 行")
            raise SystemExit(1)
        return "".join(lines)

    patch_text_file(tree, "drivers/misc/mediatek/lens/main/Makefile", patch_lens_makefile)

    # 7) lens_info.h
    def patch_lens_info(t):
        if MARK in t:
            return t
        return insert_after_line(t, '#define AFDRV_DW9714AF "DW9714AF"',
                                 "#define AFDRV_FP5510AF \"FP5510AF\"  /* %s */\n" % MARK,
                                 "lens_info.h")

    patch_text_file(tree, "drivers/misc/mediatek/lens/main/inc/lens_info.h", patch_lens_info)

    # 8) lens_list.h
    def patch_lens_list(t):
        if MARK in t:
            return t
        key = "#ifdef CONFIG_MTK_LENS_DW9714AF_SUPPORT"
        idx = t.find(key)
        if idx < 0:
            fail("lens_list.h 找不到 DW9714AF 块")
            raise SystemExit(1)
        end = t.find("#endif", idx)
        if end < 0:
            fail("lens_list.h 找不到 DW9714AF 块 endif")
            raise SystemExit(1)
        end += len("#endif")
        blk = (
            "\n\n#ifdef CONFIG_MTK_LENS_FP5510AF_SUPPORT  /* %s */\n"
            "#define FP5510AF_SetI2Cclient FP5510AF_SetI2Cclient_Main\n"
            "#define FP5510AF_Ioctl FP5510AF_Ioctl_Main\n"
            "#define FP5510AF_Release FP5510AF_Release_Main\n"
            "extern void FP5510AF_SetI2Cclient(struct i2c_client *pstAF_I2Cclient, spinlock_t *pAF_SpinLock,\n"
            "\t\t\t\t  int *pAF_Opened);\n"
            "extern long FP5510AF_Ioctl(struct file *a_pstFile, unsigned int a_u4Command,\n"
            "\t\t\t   unsigned long a_u4Param);\n"
            "extern int FP5510AF_Release(struct inode *a_pstInode, struct file *a_pstFile);\n"
            "#endif" % MARK
        )
        return t[:end] + blk + t[end:]

    patch_text_file(tree, "drivers/misc/mediatek/lens/main/inc/lens_list.h", patch_lens_list)

    # 9) main_lens.c
    def patch_main_lens(t):
        if MARK in t:
            return t
        old = ("#ifdef CONFIG_MTK_LENS_DW9714AF_SUPPORT\n"
               "\t{1, AFDRV_DW9714AF, DW9714AF_SetI2Cclient, DW9714AF_Ioctl, DW9714AF_Release},\n"
               "#endif\n")
        if old not in t:
            fail("main_lens.c 找不到 DW9714AF 驱动表项")
            raise SystemExit(1)
        new = old + (
            "#ifdef CONFIG_MTK_LENS_FP5510AF_SUPPORT  /* %s */\n"
            "\t{1, AFDRV_FP5510AF, FP5510AF_SetI2Cclient, FP5510AF_Ioctl, FP5510AF_Release},\n"
            "#endif\n" % MARK
        )
        return t.replace(old, new, 1)

    patch_text_file(tree, "drivers/misc/mediatek/lens/main/main_lens.c", patch_main_lens)

    # 10) cam_cal_list.c
    def patch_cam_cal_list(t):
        if MARK in t:
            return t
        blk = ("\t{S5K3L6_SENSOR_ID, 0xA0, CMD_AUTO, cam_cal_check_mtk_cid},  /* %s */\n" % MARK)
        return insert_before_line(t, "/*  ADD before this line */", blk, "cam_cal_list.c")

    patch_text_file(tree, "drivers/misc/mediatek/cam_cal/src/cam_cal_list.c", patch_cam_cal_list)

    # 11) .config
    cfg_path = os.path.join(tree, ".config")
    if not os.path.isfile(cfg_path):
        return fail("找不到 .config（补丁必须在 olddefconfig 之前运行）")
    cfg = read_text(cfg_path)
    for key, line in CFG_WANTED:
        cfg = set_config(cfg, key, line)
    write_text(cfg_path, cfg)
    print("  updated .config (%d camera options)" % len(CFG_WANTED))
    print("--- 相机驱动安装完成 ---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
