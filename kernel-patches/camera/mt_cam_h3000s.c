/*
 * Copyright (C) 2015 MediaTek Inc.
 * Copyright (C) 2018 XiaoMi, Inc.
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License version 2 as
 * published by the Free Software Foundation.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU General Public License for more details.
 */

#include <linux/videodev2.h>
#include <linux/i2c.h>
#include <linux/platform_device.h>
#include <linux/delay.h>
#include <linux/cdev.h>
#include <linux/uaccess.h>
#include <linux/fs.h>
#include <asm/atomic.h>
/*#include <linux/xlog.h>*/


#include "mt_cam.h"

#include "kd_imgsensor.h"
#include "kd_imgsensor_define.h"
#include "kd_camera_feature.h"

/* temp workaround */
/* belows are used to build pass , it should move to board-{PROJECT}.c */
/* Camera Custom Configs */
const int camera_i2c_bus_num1 = 4;  /* H3000S main cam: i2c-4 (kd_camera_hw1@36) */
const int camera_i2c_bus_num2 = 7;  /* H3000S sub cam: i2c-7 (kd_camera_hw2@30) */


PowerUp PowerOnList = {
	{
		{SENSOR_DRVNAME_S5K3L6_MIPI_RAW,
			{
				{RST, Vol_Low, 1},
				{LDO, Vol_High, 1},
				{AVDD, Vol_2800, 1},
				{DOVDD, Vol_1800, 1},
				{DVDD, Vol_1200, 10},
				{AFVDD, Vol_2800, 10},
				{SensorMCLK, Vol_High, 5},
				{RST, Vol_High, 10},
			},
		},
		{SENSOR_DRVNAME_SP2509_MIPI_RAW,
			{
				{PDN, Vol_Low, 1},
				{RST, Vol_Low, 1},
				{AVDD, Vol_2800, 1},
				{DOVDD, Vol_1800, 1},
				{DVDD, Vol_1200, 1},
				{AFVDD, Vol_2800, 1},
				{SensorMCLK, Vol_High, 5},
				{PDN, Vol_High, 1},
				{RST, Vol_High, 30},
			},
		},
		{SENSOR_DRVNAME_GC2375_MIPI_RAW,
			{
				{PDN, Vol_Low, 1},
				{RST, Vol_Low, 1},
				{AVDD, Vol_2800, 1},
				{DOVDD, Vol_1800, 1},
				{DVDD, Vol_1200, 1},
				{AFVDD, Vol_2800, 1},
				{SensorMCLK, Vol_High, 5},
				{PDN, Vol_High, 1},
				{RST, Vol_High, 10},
			},
		},
		/* add new sensor before this line */
		{NULL,},
	}
};
/* Camera Custom Configs */

/******************************************************************************
 * Debug configuration
******************************************************************************/
#define PFX "[mt_cam]"
#define PK_DBG_NONE(fmt, arg...)    do {} while (0)
#define PK_DBG_FUNC(fmt, arg...)    pr_debug(PFX "[%s]" fmt, __func__, ##arg)

#define DEBUG_CAMERA_HW_K
#ifdef DEBUG_CAMERA_HW_K
#define PK_DBG PK_DBG_FUNC
#define PK_INF(fmt, arg...)         pr_info(PFX "[%s]" fmt, __func__, ##arg)
#define PK_ERR(fmt, arg...)         pr_err(PFX "[%s]" fmt, __func__, ##arg)
#else
#define PK_DBG(a, ...)
#define PK_ERR(fmt, arg...)
#define PK_ERR(a, ...)
#endif


u32 pinSetIdx = 0;		/* default main sensor */

BOOL hwpoweron(PowerInformation pwInfo, char *mode_name)
{
	switch (pwInfo.PowerType) {
	/* Power pins */
	case AVDD:
	case DVDD:
	case DOVDD:
	case AFVDD:
	{
		PK_INF("Power Pin#:%d (%dV)\n", pwInfo.PowerType, pwInfo.Voltage);
		if (TRUE != CAMERA_Regulator_poweron(pinSetIdx, pwInfo.PowerType, pwInfo.Voltage)) {
			PK_DBG("[CAMERA SENSOR] Fail to enable cam(%d) power(%d) to %d\n",
					pinSetIdx, pwInfo.PowerType, pwInfo.Voltage);
				return FALSE;
		}
	}
	break;
	/* GPIO pins*/
	case RST:
	case PDN:
	case LDO:
	{
		PK_INF("Set GPIO pin(%d): %d\n", pwInfo.PowerType, pwInfo.Voltage);
		mtkcam_gpio_set(pinSetIdx, pwInfo.PowerType, pwInfo.Voltage);
	}
	break;

	/* MCLK */
	case SensorMCLK:
	{
		if (pinSetIdx == 0) {
			PK_INF("Sensor MCLK1 On");
			ISP_MCLK1_EN(TRUE);
		} else if (pinSetIdx == 1)	{
			PK_INF("Sensor MCLK2 On (also MCLK1 for shared-clock wiring test)");
			ISP_MCLK2_EN(TRUE);
			ISP_MCLK1_EN(TRUE);
		}
	}
	break;
	default:
		pr_err("Error: invalid Power type (%d)\n", pwInfo.PowerType);
	break;
	};

	if (pwInfo.Delay > 0)
		mdelay(pwInfo.Delay);

	return TRUE;
}



BOOL hwpowerdown(PowerInformation pwInfo, char *mode_name)
{
	switch (pwInfo.PowerType) {
	/* Power pins */
	case AVDD:
	case DVDD:
	case DOVDD:
	case AFVDD:
	{
		PK_DBG("Power Pin#:%d (%dV)\n", pwInfo.PowerType, pwInfo.Voltage);
		if (TRUE != CAMERA_Regulator_powerdown(pinSetIdx, pwInfo.PowerType)) {
			PK_DBG("[CAMERA SENSOR] Fail to disable cam(%d) power(%d) to %d\n",
					pinSetIdx, pwInfo.PowerType, pwInfo.Voltage);
				return FALSE;
		}
	}
	break;
	/* GPIO pins*/
	case RST:
	case PDN:
	case LDO:
	{
		PK_DBG("Set GPIO pin(%d): %d\n", pwInfo.PowerType, pwInfo.Voltage);
		mtkcam_gpio_set(pinSetIdx, pwInfo.PowerType, Vol_Low);
	}
	break;

	/* MCLK */
	case SensorMCLK:
	{
		if (pinSetIdx == 0) {
			PK_INF("Sensor MCLK1 OFF");
			ISP_MCLK1_EN(FALSE);
		} else if (pinSetIdx == 1)	{
			PK_INF("Sensor MCLK2 OFF");
			ISP_MCLK2_EN(FALSE);
		}
	}
	break;
	default:
		pr_err("Error: invalid Power type (%d)\n", pwInfo.PowerType);
	break;
	};

	return TRUE;
}



/* S3PRO_CAMERA bring-up diagnostics (kd_sensorlist.c, built-in link) */
extern void kd_cam_i2c_bus_debug_scan(int socket);
extern int iReadRegI2C(u8 *a_pSendData, u16 a_sizeSendData, u8 *a_pRecvData,
		       u16 a_sizeRecvData, u16 i2cId);

int kdCISModulePowerOn(CAMERA_DUAL_CAMERA_SENSOR_ENUM SensorIdx,
						char *currSensorName, BOOL On, char *mode_name)
{
	int pwListIdx;

	/* H3000S: socket decides regulator/GPIO bank; sensor name decides sequence */
	if (DUAL_CAMERA_MAIN_SENSOR == SensorIdx) {
		pinSetIdx = 0;
	} else if (DUAL_CAMERA_SUB_SENSOR == SensorIdx) {
		pinSetIdx = 1;
	} else {
		PK_DBG("Unknown SensorIdx = %d (%s)\n", SensorIdx, mode_name);
		return -ENODEV;
	}

	if (!currSensorName) {
		PK_DBG("NULL sensor name (%s)\n", mode_name);
		return -ENODEV;
	}

	if (On) {
		for (pwListIdx = 0; pwListIdx < 16; pwListIdx++) {
			if (PowerOnList.PowerSeq[pwListIdx].SensorName == NULL) {
				PK_ERR("No power sequence for %s\n", currSensorName);
				return -ENODEV;
			}
			if (0 == strcmp(PowerOnList.PowerSeq[pwListIdx].SensorName, currSensorName)) {
				int pwIdx;

				PK_INF("Power ON %s (pinSetIdx=%d, socket=%d)\n",
						currSensorName, pinSetIdx, SensorIdx);
				for (pwIdx = 0; pwIdx < 12; pwIdx++) {
					if (PowerOnList.PowerSeq[pwListIdx].PowerInfo[pwIdx].PowerType == VDD_None)
						break;
					if (hwpoweron(PowerOnList.PowerSeq[pwListIdx].PowerInfo[pwIdx], mode_name) == FALSE) {
						PK_ERR("Power ON Fail %s\n", currSensorName);
						return -EIO;
					}
				}
				/* S3PRO_CAMERA: raw bus scan, then a framework-path probe (goes
				 * through iReadRegI2C, same as the sensor drivers) so we can
				 * compare direct-client access vs the driver read path. */
				kd_cam_i2c_bus_debug_scan(pinSetIdx == 0 ? 1 : 2);
				{
					u8 cmd = 0x02;
					u8 val = 0;
					int ret2 = iReadRegI2C(&cmd, 1, &val, 1, 0x7a);
					pr_err("[gpw-i2cscan][%c] framework reg02@0x7a ret=%d val=%02x\n",
					       pinSetIdx == 0 ? 'M' : 'S', ret2, val);
				}
				return 0;
			}
		}
	} else {
		for (pwListIdx = 0; pwListIdx < 16; pwListIdx++) {
			if (PowerOnList.PowerSeq[pwListIdx].SensorName == NULL)
				break;
			if (0 == strcmp(PowerOnList.PowerSeq[pwListIdx].SensorName, currSensorName)) {
				int pwIdx;

				for (pwIdx = 11; pwIdx >= 0; pwIdx--) {
					if (PowerOnList.PowerSeq[pwListIdx].PowerInfo[pwIdx].PowerType != VDD_None) {
						if (hwpowerdown(PowerOnList.PowerSeq[pwListIdx].PowerInfo[pwIdx], mode_name) == FALSE)
							return -EIO;
						if (pwIdx > 0 &&
						    PowerOnList.PowerSeq[pwListIdx].PowerInfo[pwIdx - 1].Delay > 0)
							mdelay(PowerOnList.PowerSeq[pwListIdx].PowerInfo[pwIdx - 1].Delay);
					}
				}
				return 0;
			}
		}
	}
	return 0;
}
EXPORT_SYMBOL(kdCISModulePowerOn);


/* !-- */
/*  */

