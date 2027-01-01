/*
 * Minimal compatibility header for MTK 3.18 legacy imgsensor / cam_cal drivers.
 * Taken from carlitros900/karnak_3.18.48 (drivers/misc/mediatek/imgsensor/src/mt8163/
 * camera_hw/camera_project/karnak/kd_camera_hw.h). The 8.1 kernel tree's camera_hw
 * (mt_cam.c) is DTS-based and no longer ships this header, but legacy sensor and
 * cam_cal sources include it (mostly for kd_camera_typedef.h / legacy macros).
 */
#ifndef _KD_CAMERA_HW_H_
#define _KD_CAMERA_HW_H_

#include <linux/types.h>
#include "kd_camera_typedef.h"

#define CAMERA_CMRST_PIN            0
#define CAMERA_CMRST_PIN_M_GPIO     0
#define CAMERA_CMPDN_PIN            0
#define CAMERA_CMPDN_PIN_M_GPIO     0
#define CAMERA_CMRST1_PIN           0
#define CAMERA_CMRST1_PIN_M_GPIO    0
#define CAMERA_CMPDN1_PIN           0
#define CAMERA_CMPDN1_PIN_M_GPIO    0
#define GPIO_OUT_ONE 1
#define GPIO_OUT_ZERO 0

typedef enum KD_REGULATOR_TYPE_TAG {
	VCAMA,
	VCAMD,
	VCAMIO,
	VCAMAF,
	SUB_VCAMD,
	VCAMI2C,
} KD_REGULATOR_TYPE_T;

typedef enum {
	CAMPDN,
	CAMRST,
	CAM1PDN,
	CAM1RST,
	CAMLDO
} CAMPowerType;

extern bool _hwPowerDown(int PinIdx, KD_REGULATOR_TYPE_T PwrType);
extern bool _hwPowerOn(int PinIdx, KD_REGULATOR_TYPE_T PwrType, int Voltage);
extern void ISP_MCLK1_EN(BOOL En);
extern void ISP_MCLK2_EN(BOOL En);

#endif
