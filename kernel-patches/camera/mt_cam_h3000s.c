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
		/* Main camera keeps the already-verified power sequence unchanged. */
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
		/* LiteArray OTP variant of s5k3l6: identical to the main sequence
		 * (stock 3.18.35 PowerOnList #2); kept for table completeness. */
		{SENSOR_DRVNAME_S5K3L6_MIPI_RAW_LITEARRAY,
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
		/* SP2509 front camera: stock 3.18.35 PowerOnList #4, recovered by
		 * disassembling boot_img_original_backup.img @ 0xf186d0. */
		{SENSOR_DRVNAME_SP2509_MIPI_RAW,
			{
				{PDN, Vol_Low, 5},
				{RST, Vol_Low, 10},
				{PDN, Vol_High, 10},
				{DOVDD, Vol_1800, 10},
				{SensorMCLK, Vol_High, 10},
				{AVDD, Vol_2800, 10},
				{PDN, Vol_Low, 20},
				{RST, Vol_High, 20},
			},
		},
		/* GC2375: stock 3.18.35 PowerOnList #5. */
		{SENSOR_DRVNAME_GC2375_MIPI_RAW,
			{
				{PDN, Vol_High, 0},
				{RST, Vol_Low, 2},
				{DOVDD, Vol_1800, 2},
				{AVDD, Vol_2800, 2},
				{SensorMCLK, Vol_High, 2},
				{PDN, Vol_Low, 2},
				{RST, Vol_High, 2},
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
		PK_DBG("Set GPIO pin(%d): %d\n", pwInfo.PowerType, pwInfo.Voltage);
		mtkcam_gpio_set(pinSetIdx, pwInfo.PowerType, pwInfo.Voltage);
	}
	break;

	/* MCLK */
	case SensorMCLK:
	{
		if (pinSetIdx == 0) {
			PK_DBG("Sensor MCLK1 On");
			ISP_MCLK1_EN(TRUE);
		} else if (pinSetIdx == 1)	{
			/* H3000S board quirk: the front sensor clock is routed to
			 * MCLK1 while the stock sequence selects MCLK2 by socket.
			 * Enable both clock outputs for the sub socket (refcounted in
			 * ISP_MCLK*_EN) so either wiring receives its clock. */
			PK_DBG("Sensor MCLK1+2 On (sub)");
			ISP_MCLK1_EN(TRUE);
			ISP_MCLK2_EN(TRUE);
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
			PK_DBG("Sensor MCLK1 OFF");
			ISP_MCLK1_EN(FALSE);
		} else if (pinSetIdx == 1)	{
			PK_DBG("Sensor MCLK1+2 OFF (sub)");
			ISP_MCLK1_EN(FALSE);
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
				PK_DBG("No power sequence for %s\n", currSensorName);
				return -ENODEV;
			}
			if (0 == strcmp(PowerOnList.PowerSeq[pwListIdx].SensorName, currSensorName)) {
				int pwIdx;

				PK_DBG("Power ON %s (pinSetIdx=%d, socket=%d)\n",
						currSensorName, pinSetIdx, SensorIdx);
				for (pwIdx = 0; pwIdx < 12; pwIdx++) {
					if (PowerOnList.PowerSeq[pwListIdx].PowerInfo[pwIdx].PowerType == VDD_None)
						break;
					if (hwpoweron(PowerOnList.PowerSeq[pwListIdx].PowerInfo[pwIdx], mode_name) == FALSE) {
						PK_ERR("Power ON Fail %s\n", currSensorName);
						return -EIO;
					}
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

