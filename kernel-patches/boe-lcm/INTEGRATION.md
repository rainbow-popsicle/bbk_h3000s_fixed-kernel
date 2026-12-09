# 集成步骤

1. 将本目录复制到内核源码树：
   `drivers/misc/mediatek/lcm/nt35523_fhd_vdo_boe/`

2. `drivers/misc/mediatek/lcm/mt65xx_lcm_list.h` 增加：
   ```c
   extern LCM_DRIVER nt35523_fhd_vdo_boe_lcm_drv;
   ```

3. `drivers/misc/mediatek/lcm/mt65xx_lcm_list.c` 增加：
   ```c
   #if defined(NT35523_FHD_VDO_BOE)
       &nt35523_fhd_vdo_boe_lcm_drv,
   #endif
   ```

4. 在 defconfig（debug/normal 两份）里把驱动加入编译列表：
   ```
   CONFIG_CUSTOM_KERNEL_LCM="nt35523_fhd_vdo_boe"
   CONFIG_LCM_WIDTH=1536
   CONFIG_LCM_HEIGHT=2048
   ```
   如需保留原有驱动，用空格分隔多个名字即可。

5. 设备树 `mediatek,mt8173-lcm` 节点需提供以下 GPIO（名称来自原厂内核日志字符串）：
   ```dts
   gpio_lcd_id  = <&gpio ...>;
   gpio_lcd_rst = <&gpio ...>;
   gpio_lcd_enp = <&gpio ...>;
   gpio_lcd_enn = <&gpio ...>;
   ```

6. LK 侧现有 `lk.bin` 已经包含同一张 109 项表（file offset 0x50200，
   SHA256 前 16 位 `8c9fa0115ec42c71`），与内核表逐字节一致，
   因此 LK 首次点亮无需修改；若需同步更新 LK，直接复制 `tables.inc`
   中的 `lcm_initialization_setting` 即可。

# 关键验证结果

- 锚点：`0x600 -> [x19,#0x18]`、`0x800 -> [x19,#0x1c]` 在内核 get_params 中成立。
- LCM_DRIVER 31 槽位指针与原报告完全吻合（0x4581e4 / 0x458674 / 0x458344 / ...）。
- 表 B（109 项）在 boot.img 内核与 lk.bin 中逐字节一致。
- `lcm_resume()` 末尾调用 `lcm_init()`，即每次唤醒都会完整重推初始化表；
  二次推表来自框架 `force init + resume`，不是双路 DSI 各推一次。
- BOE 参数分支：`VBP=40 / VFP=40 / HSA=4 / HBP=200 / HFP=200 / PLL=500`，
  ESD 检查项 `{0xB7,1,{0x00}}` 与 `{0x0A,1,{0x9C}}`。
