# h3000s 前置摄像头修复完成报告（2027-01-01 19:02）

> **结果：主摄 + 前置双摄全部正常工作，冷启动复测通过，无崩溃。**
> 全程按原厂标准实现对齐，未修改内核框架、未加任何过滤/占位之外的规避代码、主摄上电时序与 HAL 绑定完全未动。

## 1. 根因

1. 7.0 相机 HAL 传感器表在 32 位 `libcameracustom.so`（`SensorList@0xe4f8c8`，7×0x38，构造 @`0xbfc5c`），`libcam.halsensor.so:impSearchSensor@0x147a0` 按 `(socket<<16)|i` 逐索引查内核，**HAL 不比对内核 ID**，只要该索引探测成功就用自己表里的 ID/驱动名报 found：
   - idx0 `0x30c6 / s5k3l6mipiraw`，idx1 `0x30c9 / s5k3l6mipiraw_litearray`，**idx2 `0x2509 / sp2509mipiraw`**，idx3 `0x2375 / gc2375mipi_raw`。
   - 原厂 3.18.35 内核 `kdSensorList@0xf180f8` 与之完全一致（idx1 与 idx0 共用 `S5K3L6_MIPI_RAW_SensorInit`，`0x30c9` 是 OTP `module_id==0x21` 的 LiteArray 模组变体）。
   - 此前故障：交付版把 SP2509 排在 idx1（HAL idx1 期望 litearray → 永远 mismatch）；重排实验把 SP2509 放 idx0 导致主摄被错绑 idx1 → 快门失效（已回滚）。
2. SP2509 上电时序错误：移植版用了 DOOGEE 自造序列，原厂 3.18.35 `PowerOnList@0xf186d0` #4 是独特的 PDN 脉冲 + DOVDD/MCLK/AVDD 交错时序；且硬件上前摄时钟接在 MCLK1。

## 2. 标准改动（仅 2 个文件，commit `4519357b`）

| 文件 | 改动 |
|---|---|
| `scripts/patch_camera.py` | `kd_imgsensor.h` 补 `S5K3L6_LITEARRAY_SENSOR_ID(0x30C9)` 与 `SENSOR_DRVNAME_S5K3L6_MIPI_RAW_LITEARRAY`；`kd_sensorlist.h` 按原厂/ HAL 顺序注册 4 槽：idx0 `s5k3l6mipiraw(0x30c6,SensorInit)`、idx1 `s5k3l6mipiraw_litearray(0x30c9,NULL)`（本机无此模组变体，标准 NULL 占位，单索引 -EIO 不影响其它索引）、idx2 `sp2509mipiraw(0x2509,SP2509_MIPI_RAW_SensorInit)`、idx3 `gc2375mipi_raw(0x2375,GC2375MIPI_RAW_SensorInit)` |
| `kernel-patches/camera/mt_cam_h3000s.c` | `PowerOnList` 中 SP2509 换成原厂 #4：`{PDN,0,5},{RST,0,10},{PDN,1,10},{DOVDD,1800,10},{SensorMCLK,1,10},{AVDD,2800,10},{PDN,0,20},{RST,1,20}`；GC2375 换原厂 #5；补 LiteArray 同名序列以完整对齐；sub socket `hwpoweron/hwpowerdown` 同时使能/关闭 MCLK1 与 MCLK2（板级时钟适配）；**主摄 s5k3l6 条目完全未动** |

驱动源码、I2C 总线（4/7）、用户层 blobs / `systemfix` / `manifest` 均未改动；未改 `kd_sensorlist.c` 等任何内核框架代码。

## 3. 编译与设备证据

- GitHub main：`25867fb9`（交付）→ **`4519357b4e8759663fa2a29208cc5707eda5c3ef`**（本次标准对齐）；CI run `53127746364` 成功。
- 设备 boot：`work/flash_cam_stock1/boot.img`，sha256 **`12f1324a97414d2dd1fef071d5d352c4999d640ff216d9244312942b5acfedfa`**（分区 `/dev/block/mmcblk0p7` 回读一致）。
- `dumpsys media.camera`：**Number of camera devices: 2**，`Facing: Back`(device 0)、`Facing: Front`(device 1)，`Camera error traces (0)`。
- 主摄不变量：主摄仍为 idx0 `0x30c6/s5k3l6mipiraw`，未出现 `0x30c9/litearray` 错绑；主摄上电时序未变。

## 4. 实拍验收

| 场景 | 文件 | 尺寸 | 大小 | 结果 |
|---|---|---|---|---|
| 主摄（本轮） | `work/camera_reports/evidence/IMG_20270101_185632.jpg` | 3120×4208（13MP S5K3L6） | 1,518,987 B | ✅ 正常 |
| 前置（本轮） | `work/camera_reports/evidence/IMG_20270101_185723.jpg` | 1200×1600（2MP SP2509） | 185,438 B | ✅ 真实清晰画面，非黑屏 |
| 冷启动后前置 | `work/camera_reports/evidence/IMG_20270101_185929.jpg` | 1200×1600 | 186,677 B | ✅ |
| 冷启动后主摄 | `work/camera_reports/evidence/IMG_20270101_185942.jpg` | 3120×4208 | 1,506,390 B | ✅ |

冷启动：`sys.boot_completed=1`，provider 与 cameraserver 均 running，2 个相机设备、0 error traces；`/data/tombstones/` 最新为 18:48（早于本次刷机），本次全程无新增 tombstone / `Fatal signal`。

## 5. 资料与交叉复核

- 离线取证：`work/camera_reports/HAL_SENSOR_TABLE.md`（Ghidra/ELF 反编译 7.0 HAL 表）、`STOCK_BOOT_CAMERA.md`（反汇编原厂 `boot_img_original_backup.img` 3.18.35 内核）、`PLAN_FRONT_CAMERA_FIX.md`（方案与子 agent 复核修正）。
- 3 个只读子 agent 协同：2 个取证 + 1 个方案审计；最终实现采纳了审计给出的「idx1 显式占位不可省略」「不采用 kdSetDriver 过滤邪修」两条关键结论。
