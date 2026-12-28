# 集成说明（2026-12-28：原厂真源码）

本目录的 `nt35523_fhd_vdo_boe.c` 是 EEBBK Android 7.0 内核真源码：

- 来源：`XJLS-PBHC/android_kernel_eebbk_mt8176`，分支 `EEBBK-8176-android-N`，
  commit `91c4018f337709dae153c21bf23cea6f2bc6f8b2`（其 README 描述的 LCM 驱动）
- 792 行，21,889 字节；sha256
  `89952f092781c16da349625d1e4ccaf21aa70c6353aee371993bf07d525e4c36`
- 1536×2048，dual-DSI 4-lane，BURST_VDO，RGB888，UFOE
- 两套表：`lcm_init_gpio0_setting`（23 项）/ `lcm_init_gpio1_setting`（109 项）
  按 `lcm_vendor_id=` cmdline 或 `GPIO_LCD_ID`（pio89）选择
- `reg-lcm-1v8` regulator、TPS65132 ENP/ENN GPIO、LCD reset GPIO、
  完整 suspend/resume/power 回调

旧版本目录里的 `tables.inc` 是逆向重建版用的，真驱动已不需要；`BOE_TABLE23` 也停用。

## 接入方式

`scripts/patch_boe_lcm.py` 会：

1. 复制 `nt35523_fhd_vdo_boe.c`、`Makefile`、`INTEGRATION.md` 到内核树
   `drivers/misc/mediatek/lcm/nt35523_fhd_vdo_boe/`；
2. 把 `.config` 的 `CONFIG_CUSTOM_KERNEL_LCM` 设为 `nt35523_fhd_vdo_boe`；
3. 在 `mt65xx_lcm_list.h` 加 `extern LCM_DRIVER nt35523_fhd_vdo_boe_lcm_drv;`；
4. 在 `mt65xx_lcm_list.c` 加 `&nt35523_fhd_vdo_boe_lcm_drv` 注册项；
5. 自检驱动/双表/上下电/probe 字符串都在。

## 设备树依赖

节点 `compatible = "mediatek,nt35523_fhd"` 需要：

```dts
gpio_lcd_id  = <&pio 89 0>;
gpio_lcd_enp = <&pio 96 0>;
gpio_lcd_enn = <&pio 98 0>;
gpio_lcd_rst = <&pio 127 0>;
reg-lcm-1v8-supply = <&mt6397_vgp4_reg>;
```

`inputs/boot.dtb` 当前已包含这些属性（已静态确认）。

## 开关

- `BOE_LCM=1`（默认）：安装本真驱动
- `BOE_TABLE23`：已从 build.sh 移除；真驱动自己处理 23/109 两项表
- `SKIP_TEARDOWN=0`（默认）：不再绕过 suspend，让真驱动 suspend/resume 运行
- `LCMPATCH=0`（默认）：真驱动已使用 `mediatek,nt35523_fhd` 和 `gpio_lcd_*`，不需要旧 sed
