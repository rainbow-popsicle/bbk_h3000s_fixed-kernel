/*
 * NT35523 FHD+ BOE dual-DSI LCM driver
 *
 * Reconstructed at source level by cross-checking:
 *   - Android 7.0 boot.img kernel 3.18.35 (h3000s), LCM_DRIVER
 *     "nt35523_fhd_vdo_boe" @ 0xffffffc000458000 (file 0x3d8000)
 *   - LK image lk.bin (s3pro_crack_v2.1), 109-entry init table @ file 0x50200
 *   - Xiaomi cappu-n-oss NT35523 Sharp driver (framework reference)
 *   - TV097QXM-NW0(P0) panel specification
 *
 * ANCHOR CHECK (passed):
 *   get_params @ 0x458674 stores 0x600 -> [x19,#0x18] (width)
 *                         and 0x800 -> [x19,#0x1c] (height)
 *   LCM_DRIVER slot table @ 0xe90ea8 exactly matches reversed pointers.
 *
 * TABLE CROSS-CHECK (passed):
 *   kernel 109-entry table @ file 0xe8f000
 *   sha256 8c9fa0115ec42c71fbc470441a99aa94ab6cb0d88751bce17e7f083bdadb3da7
 *   is byte-identical to LK table @ file 0x50200.
 *
 * This driver targets the BOE panel only (vendor id 1 / 109-entry table B).
 */

#include <linux/string.h>
#include <linux/gpio.h>
#include <linux/of.h>
#include <linux/of_gpio.h>
#include <linux/debugfs.h>
#include "lcm_define.h"
#include "lcm_drv.h"
#include "lcm_common.h"
#include "lcm_i2c.h"
#include "ddp_irq.h"

#define LOG_TAG "LCM"

#ifdef BUILD_LK
#define LCM_LOGI(fmt, args...) dprintf(0, "[LK/" LOG_TAG "]" fmt, ##args)
#define LCM_LOGD(fmt, args...) dprintf(1, "[LK/" LOG_TAG "]" fmt, ##args)
#else
#define LCM_LOGI(fmt, args...) pr_info("[KERNEL/" LOG_TAG "]" fmt, ##args)
#define LCM_LOGD(fmt, args...) pr_debug("[KERNEL/" LOG_TAG "]" fmt, ##args)
#endif

#define FRAME_WIDTH  (1536)
#define FRAME_HEIGHT (2048)

#define GPIO_OUT_ONE 1
#define GPIO_OUT_ZERO 0

/* REGFLAG values used by this BOE driver (NOT the 0xFE/0xFF variant). */
#define REGFLAG_DELAY        0xFFFC
#define REGFLAG_UDELAY       0xFFFB
#define REGFLAG_END_OF_TABLE 0xFFFD

static LCM_UTIL_FUNCS lcm_util = {0};

#define SET_RESET_PIN(v) (lcm_util.set_reset_pin((v)))
#define MDELAY(n) (lcm_util.mdelay(n))
#define UDELAY(n) (lcm_util.udelay(n))
#define dsi_set_cmdq_V2(cmd, count, ppara, force_update) \
	lcm_util.dsi_set_cmdq_V2(cmd, count, ppara, force_update)

struct LCM_setting_table {
	unsigned int cmd;
	unsigned char count;
	unsigned char para_list[64];
};

#include "tables.inc"

static unsigned int GPIO_LCD_RST;
static unsigned int GPIO_LCD_ENP;
static unsigned int GPIO_LCD_ENN;
static unsigned int GPIO_LCD_ID;
static int gpio_inited;

/* Runtime probe (2026-12-09): bisect the sleep/wake failure without reflashing.
 *   bit0 (1): skip deep-sleep table in lcm_suspend()
 *   bit1 (2): skip panel power-down in lcm_suspend_power()
 *   bit2 (4): skip panel power-up in lcm_resume()
 *   bit3 (8): skip 109-entry init table in lcm_resume()
 * Default 0 = exact reversed sparse behaviour.  Node:
 *   /sys/kernel/debug/s3pro_boe_lcm/probe_mask
 */
static u32 s3pro_boe_probe_mask;

static void lcm_set_gpio_output(unsigned int gpio, unsigned int value)
{
	if (!gpio_is_valid(gpio))
		return;
	gpio_direction_output(gpio, value);
	gpio_set_value(gpio, value);
}

static void lcm_get_gpio_infor(void)
{
	struct device_node *node;

	if (gpio_inited)
		return;

	node = of_find_compatible_node(NULL, NULL, "mediatek,mt8173-lcm");
	if (!node) {
		LCM_LOGI("%s: no mediatek,mt8173-lcm node\n", __func__);
		gpio_inited = 1;
		return;
	}

	GPIO_LCD_ID  = of_get_named_gpio(node, "gpio_lcd_id", 0);
	GPIO_LCD_RST = of_get_named_gpio(node, "gpio_lcd_rst", 0);
	GPIO_LCD_ENP = of_get_named_gpio(node, "gpio_lcd_enp", 0);
	GPIO_LCD_ENN = of_get_named_gpio(node, "gpio_lcd_enn", 0);

	gpio_request(GPIO_LCD_ID, "GPIO_LCD_ID");
	gpio_request(GPIO_LCD_RST, "GPIO_LCD_RST");
	gpio_request(GPIO_LCD_ENP, "GPIO_65132_ENP");
	gpio_request(GPIO_LCD_ENN, "GPIO_65132_ENN");

	LCM_LOGI("%s: id=%d rst=%d enp=%d enn=%d\n", __func__,
		 GPIO_LCD_ID, GPIO_LCD_RST, GPIO_LCD_ENP, GPIO_LCD_ENN);
	gpio_inited = 1;

	{
		struct dentry *d = debugfs_create_dir("s3pro_boe_lcm", NULL);

		if (!IS_ERR_OR_NULL(d))
			debugfs_create_u32("probe_mask", 0644, d,
					   &s3pro_boe_probe_mask);
	}
	LCM_LOGI("[S3PRO_BOE_LCM] probe_mask=0x%x, /sys/kernel/debug/s3pro_boe_lcm/probe_mask\n",
		 s3pro_boe_probe_mask);
}

static void push_table(struct LCM_setting_table *table, unsigned int count,
		       unsigned char force_update)
{
	unsigned int i;

	for (i = 0; i < count; i++) {
		unsigned int cmd = table[i].cmd;

		switch (cmd) {
		case REGFLAG_DELAY:
			MDELAY(table[i].count);
			break;
		case REGFLAG_UDELAY:
			UDELAY(table[i].count);
			break;
		case REGFLAG_END_OF_TABLE:
			return;
		default:
			dsi_set_cmdq_V2(cmd, table[i].count,
					table[i].para_list, force_update);
			break;
		}
	}
}

static void lcm_set_util_funcs(const LCM_UTIL_FUNCS *util)
{
	memcpy(&lcm_util, util, sizeof(LCM_UTIL_FUNCS));
}

static void lcm_get_params(LCM_PARAMS *params)
{
	memset(params, 0, sizeof(LCM_PARAMS));

	params->type = LCM_TYPE_DSI;
	params->width = FRAME_WIDTH;
	params->height = FRAME_HEIGHT;
	params->lcm_if = LCM_INTERFACE_DSI_DUAL;
	params->lcm_cmd_if = LCM_INTERFACE_DSI_DUAL;

	params->dsi.mode = BURST_VDO_MODE;
	params->dsi.LANE_NUM = LCM_FOUR_LANE;
	params->dsi.data_format.color_order = LCM_COLOR_ORDER_RGB;
	params->dsi.data_format.trans_seq = LCM_DSI_TRANS_SEQ_MSB_FIRST;
	params->dsi.data_format.padding = LCM_DSI_PADDING_ON_LSB;
	params->dsi.data_format.format = LCM_DSI_FORMAT_RGB888;
	params->dsi.packet_size = 256;
	params->dsi.PS = LCM_PACKED_PS_24BIT_RGB888;

	/* Exact BOE branch of the reversed 3.18.35 driver (get_params @
	 * 0x4587d0), verified against the panel spec:
	 *   HSA=4 / HBP=200 / HFP=200  -> H total 1940 @ 1536 active (spec 1940)
	 *   PLL_CLOCK=500 -> 1000 Mbps/lane.
	 * Do NOT substitute the cappu Sharp values: its HBP/HFP=55 contradict
	 * the NW0 spec and were never measured on this board.
	 */
	params->dsi.vertical_sync_active = 2;
	params->dsi.vertical_backporch = 40;
	params->dsi.vertical_frontporch = 40;
	params->dsi.vertical_active_line = FRAME_HEIGHT;
	params->dsi.horizontal_sync_active = 4;
	params->dsi.horizontal_backporch = 200;
	params->dsi.horizontal_frontporch = 200;
	params->dsi.horizontal_active_pixel = FRAME_WIDTH;

	params->dsi.ssc_disable = 1;
	params->dsi.cont_clock = 0;
	params->dsi.PLL_CLOCK = 500;
	params->dsi.HS_TRAIL = 1;
	params->dsi.CLK_TRAIL = 1;
	params->dsi.clk_lp_per_line_enable = 1;
	params->dsi.ufoe_enable = 1;
	params->dsi.ufoe_params.lr_mode_en = 1;

	/* Keep the panel alive across ESD / power cycles. */
	/* S3PRO_ROOTCAKE: 关掉面板 ESD 自检。
	 * 实测：video mode 下 DCS 回读短路，ESD 线程误判面板异常，
	 * 反复 esd_recovery（ddp_dsi_stop→start）把已点亮的显示打回黑屏
	 * （mutex0_en/dsi_start 被 stop 清 0）。作者内核 esd_recovery=0。
	 * 关掉这个坏掉的检测机制，切断 recovery 死循环。 */
	params->dsi.esd_check_enable = 0;
	params->dsi.customization_esd_check_enable = 0;
	params->dsi.lcm_esd_check_table[0].cmd = 0xB7;
	params->dsi.lcm_esd_check_table[0].count = 1;
	params->dsi.lcm_esd_check_table[0].para_list[0] = 0x00;
	params->dsi.lcm_esd_check_table[1].cmd = 0x0A;
	params->dsi.lcm_esd_check_table[1].count = 1;
	params->dsi.lcm_esd_check_table[1].para_list[0] = 0x9C;
}

static void lcm_init(void)
{
	/* Reversed 3.18.35 driver: init() selects the panel table by ID and
	 * pushes it.  BOE == ID 1 == the 109-entry table. */
	LCM_LOGI("[S3PRO_BOE_LCM] %s enter (mask=0x%x)\n", __func__,
		 s3pro_boe_probe_mask);
	lcm_get_gpio_infor();
	if (!(s3pro_boe_probe_mask & 8))
		push_table(lcm_initialization_setting,
			   sizeof(lcm_initialization_setting) /
			   sizeof(struct LCM_setting_table), 1);
}

static void lcm_suspend(void)
{
	LCM_LOGI("[S3PRO_BOE_LCM] %s enter (mask=0x%x)\n", __func__,
		 s3pro_boe_probe_mask);
	if (s3pro_boe_probe_mask & 1) {
		LCM_LOGI("[S3PRO_BOE_LCM] suspend table SKIPPED by probe\n");
		return;
	}
	push_table(lcm_deep_sleep_mode_in_setting,
		   sizeof(lcm_deep_sleep_mode_in_setting) / sizeof(struct LCM_setting_table), 1);
}

static void lcm_resume(void)
{
	LCM_LOGI("[S3PRO_BOE_LCM] %s enter (mask=0x%x)\n", __func__,
		 s3pro_boe_probe_mask);
	lcm_get_gpio_infor();

	if (s3pro_boe_probe_mask & 4) {
		LCM_LOGI("[S3PRO_BOE_LCM] resume power/reset SKIPPED by probe\n");
	} else {
		/* 1V8 / VSP share one pin on this board (ENP). */
		lcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ONE);
		MDELAY(2);
		lcm_set_gpio_output(GPIO_LCD_ENN, GPIO_OUT_ONE);
		MDELAY(15);

		/* Reset: high -> low -> high (matches reversed 0x458420). */
		lcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
		MDELAY(5);
		lcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
		MDELAY(2);
		lcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ONE);
		MDELAY(15);
	}
	LCM_LOGI("[S3PRO_BOE_LCM] resume power done\n");

	if (s3pro_boe_probe_mask & 8) {
		LCM_LOGI("[S3PRO_BOE_LCM] resume table SKIPPED by probe\n");
		return;
	}
	push_table(lcm_initialization_setting,
		   sizeof(lcm_initialization_setting) / sizeof(struct LCM_setting_table), 1);
	LCM_LOGI("[S3PRO_BOE_LCM] resume table done\n");
}

static void lcm_init_power(void)
{
	lcm_get_gpio_infor();
	lcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ONE);
	MDELAY(20);
}

static void lcm_resume_power(void)
{
	lcm_init_power();
}

static void lcm_suspend_power(void)
{
	LCM_LOGI("[S3PRO_BOE_LCM] %s enter (mask=0x%x)\n", __func__,
		 s3pro_boe_probe_mask);
	lcm_get_gpio_infor();
	if (s3pro_boe_probe_mask & 2) {
		LCM_LOGI("[S3PRO_BOE_LCM] suspend power-down SKIPPED by probe\n");
		return;
	}
	lcm_set_gpio_output(GPIO_LCD_ENN, GPIO_OUT_ZERO);
	MDELAY(2);
	lcm_set_gpio_output(GPIO_LCD_ENP, GPIO_OUT_ZERO);
	MDELAY(5);
	lcm_set_gpio_output(GPIO_LCD_RST, GPIO_OUT_ZERO);
	MDELAY(5);
}

/* S3PRO_BOE_PANEL_OFF: 只切 panel display off/on，不动 DSI/供电/reset。
 * display off = 0x28；display on = 0x29（不发送 sleep-in 0x10）。
 * 供 skip 管线在 trigger loop 已停时做低功耗实验；正常 suspend 不调用。 */
static struct LCM_setting_table lcm_s3pro_display_off_setting[] = {
	{0x28, 0, {}},
	{REGFLAG_DELAY, 20, {}},
	{REGFLAG_END_OF_TABLE, 0x00, {}},
};

static struct LCM_setting_table lcm_s3pro_display_on_setting[] = {
	{0x29, 0, {}},
	{REGFLAG_DELAY, 40, {}},
	{REGFLAG_END_OF_TABLE, 0x00, {}},
};

void s3pro_boe_display_off(void)
{
	LCM_LOGI("[S3PRO_BOE_PANEL_OFF] display off 0x28 (DSI/power kept)\n");
	push_table(lcm_s3pro_display_off_setting,
		   sizeof(lcm_s3pro_display_off_setting) /
		   sizeof(struct LCM_setting_table), 1);
}

void s3pro_boe_display_on(void)
{
	LCM_LOGI("[S3PRO_BOE_PANEL_OFF] display on 0x29\n");
	push_table(lcm_s3pro_display_on_setting,
		   sizeof(lcm_s3pro_display_on_setting) /
		   sizeof(struct LCM_setting_table), 1);
}

/* S3PRO_BOE_PANEL_SLEEP: sleep-in 0x10，唤醒时 sleep-out 0x11 + 0x29。
 * 仍不碰 DSI/供电/reset。供实验2在 stop_loop 的路径里使用。 */
static struct LCM_setting_table lcm_s3pro_deep_sleep_in_setting[] = {
	{0x28, 0, {}},
	{0x10, 0, {}},
	{REGFLAG_DELAY, 120, {}},
	{REGFLAG_END_OF_TABLE, 0x00, {}},
};

static struct LCM_setting_table lcm_s3pro_wake_from_deep_setting[] = {
	{0x11, 1, {0x00}},
	{REGFLAG_DELAY, 120, {}},
	{0x29, 1, {0x00}},
	{REGFLAG_DELAY, 40, {}},
	{REGFLAG_END_OF_TABLE, 0x00, {}},
};

void s3pro_boe_panel_deep_sleep(void)
{
	LCM_LOGI("[S3PRO_BOE_PANEL_SLEEP] sleep-in 0x28 + 0x10 (DSI/power kept)\n");
	push_table(lcm_s3pro_deep_sleep_in_setting,
		   sizeof(lcm_s3pro_deep_sleep_in_setting) /
		   sizeof(struct LCM_setting_table), 1);
}

void s3pro_boe_panel_wake(void)
{
	LCM_LOGI("[S3PRO_BOE_PANEL_SLEEP] sleep-out 0x11 + display-on 0x29\n");
	push_table(lcm_s3pro_wake_from_deep_setting,
		   sizeof(lcm_s3pro_wake_from_deep_setting) /
		   sizeof(struct LCM_setting_table), 1);
}

static unsigned int lcm_compare_id(void)
{
	/*
	 * Dedicated BOE driver: do not reject the panel on a misread ID.
	 * The reversed driver only used the ID to select one of several tables;
	 * here the BOE table is compiled in unconditionally.
	 */
	return 1;
}

LCM_DRIVER nt35523_fhd_vdo_boe_lcm_drv = {
	.name = "nt35523_fhd_vdo_boe",
	.set_util_funcs = lcm_set_util_funcs,
	.get_params = lcm_get_params,
	.init = lcm_init,
	.suspend = lcm_suspend,
	.resume = lcm_resume,
	.init_power = lcm_init_power,
	.suspend_power = lcm_suspend_power,
	.resume_power = lcm_resume_power,
	.compare_id = lcm_compare_id,
};
