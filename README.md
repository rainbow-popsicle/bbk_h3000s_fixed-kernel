# S3 Pro (h3000s) LineageOS 15.1 内核

> **设备**：步步高家教机 S3 Pro（h3000s / MT8173）
> **系统**：LineageOS 15.1（Android 8.1）
> **内核**：3.18.119+ · 非 Treble · boot 分区 16 MiB
> **上游**：基于 [Haoduo9/android_kernel_bbk_h3000s](https://github.com/Haoduo9/android_kernel_bbk_h3000s)（`lineage-15.1-h3000s`）移植树

---

## 关于这个内核

这棵内核是在社区 H3000S 移植树的基础上，补齐 **S3 Pro 这块板子在 Android 8.1 下跑不起来的硬件驱动**。

原厂只提供了 Android 7.0 的内核，社区移植树虽然能开机，但屏幕、触摸、电池、传感器、光感、摄像头、视频编解码等外设都不工作。本内核通过**编译期打补丁**（`scripts/build.sh` + `kernel-patches/`）逐项修复，全部可复现——不做二进制替换，每次从源码重新编译。

核心修复五项：

| # | 修复 | 用户可感知的效果 |
|---|---|---|
| 1 | 底部三大金刚键 | 返回 / 主页 / 多任务 三个触摸键可用 |
| 2 | 电量百分比 | 电量显示正确（不再减半 / 乱跳） |
| 3 | 加速度计 | 屏幕自动旋转 |
| 4 | 自动亮度 | 环境光可读，亮度能随光线变化 |
| 5 | 前后摄像头 | 后摄 S5K3L6、前摄 SP2509 都能打开拍照 |

---

## 核心修复详解

### 1. 底部三大金刚键

**问题**：S3 Pro 的三个触摸键走 GT911 触摸芯片的按键通道，社区内核没有配置按键映射，导致按下无反应、并且系统误判为"无导航键"而显示虚拟导航栏。

**修复**：

```
patch_gt911_keys.py     # GT911 按键节点 + 键值映射
patch_gt911_touch.py    # GT911 触摸主驱动（与按键共用）
```

配合 ramdisk 属性 `qemu.hw.mainkeys=1` 告知系统"有物理按键"，不再显示虚拟导航栏。

**效果**：三大金刚键正常工作，状态栏/导航栏布局回到设备原生形态。

---

### 2. 电量百分比

**问题**：MT8173 + MT6397 PMIC 的电池曲线参数在原厂 NVRAM 里，移植版内核没有正确读取，表现为电量显示约为实际的一半、或百分比乱跳。

**修复**：

```
patch_battery_qmax.py   # 电池容量 7200 mAh（原厂真实值，非猜测）
patch_battery_soc.py    # SOC 计算改用库仑计，而非固定 OCV 表
patch_battery_fgadc.py  # FGADC 日志级别（调试用）
```

关键点：`q_max = 7200 mAh` 是原厂给定的真实值；SOC 改为基于硬件库仑计（`fgauge_read_columb()`，单位 mAh，充电为正、放电为负）做增量累加，比查表更贴近真实电量。

**效果**：电量百分比与实际使用时长一致，充电/放电曲线平滑。

---

### 3. 加速度计（自动旋转）

**问题**：S3 Pro 使用 LIS3DH 加速度计，社区内核的传感器配置里没有注册该设备，导致自动旋转失效。

**修复**：

```
patch_sensors.py        # LIS3DH 注册 + 上报通道
```

**效果**：屏幕随设备方向自动旋转。

---

### 4. 自动亮度

**问题**：这是最曲折的一项。原厂 Android 7.0 使用 CM36686 光线传感器，但社区移植树里的传感器驱动与实际硬件不匹配，光感读数始终为 0。

**修复过程**（分三层）：

| 层 | 问题 | 修复 |
|---|---|---|
| DTS 配置 | I2C 地址 / 中断脚不对 | `patch_cm36686_dts.py` / `patch_cm36686_i2c.py` |
| 中断 | EINT 触发方式不对，永远收不到中断 | `patch_alsps_eint.py` |
| **驱动** | **实际硬件是 AP3220，不是 CM36686** | **`patch_alsps_ap3220.py`（根因修复）** |
| **驱动 / HAL 协议** | **驱动用 EV_REL 上报 status，HAL 只认 EV_ABS，每 250ms 报一次 unknown event 丢弃数据，lux 恒 0** | **改内核 alsps.c：status/value 均改为 input_report_abs()，capability 改 EV_ABS** |
最终确认：这块板子的光感芯片实际是 **AP3220**，与内核里写的 CM36686 不是同一颗。补丁新增了 AP3220 的驱动并关掉 CM36686 的误匹配，光感才真正开始出数。

---

### 5. 摄像头（前置 + 后置）

**问题**：社区树里相机只剩 MTK 的框架，板子上的 sensor、镜头马达驱动和上电表都没有，`mt_cam.c` 用的还是 cappu 的表。后摄是 S5K3L6，前摄是 SP2509，对焦马达 FP5510AF。

**修复**（主要由 `scripts/patch_camera.py` 在编译前铺进去）：

- `kernel-patches/camera/imgsensor/` 补了 `s5k3l6_mipi_raw`（后摄）、`sp2509_mipi_raw`（前摄）、`gc2375_mipi_raw` 三个 sensor 驱动，镜头马达 `lens/fp5510af/` 也一起补上。驱动名要和 7.0 HAL 对上：`s5k3l6mipiraw`、`sp2509mipiraw`、`gc2375mipi_raw`。
- `kernel-patches/camera/mt_cam_h3000s.c` 换成 H3000S 的上电时序和 I2C 号：主摄 i2c-4，前摄 i2c-7。前摄供电按原厂 3.18.35 的 `PowerOnList #4` 走，sub 口同时开 MCLK1、MCLK2（前摄时钟接在 MCLK1）。
- `kdSensorList` 按原厂顺序注册：0 = S5K3L6（0x30c6，SensorInit），1 = S5K3L6 litearray 空槽（0x30c9，SensorInit=NULL），2 = SP2509（0x2509），3 = GC2375（0x2375）。1 号空槽不能省：7.0 HAL 的传感器表是按位置找的，SP2509 放到前面会被当成 litearray，或者把主摄挤到错的位置。
- 补回原厂 `cam_cal` 头文件（`sensorID/deviceID` 字段和 compat ioctl），并在 `cam_cal_list.c` 给 S5K3L6 加了校准条目。
- 这几个驱动都是从别的机器搬来的，还顺手修了 3.18.119 / GCC 4.9 下的编译问题：SP2509 的 C90 声明顺序和 return、FP5510AF 的 `stAF_MotorInfo` 类型，以及 GC2375 里这个老内核头文件没有的 `SENSOR_FEATURE_GET_SENSOR_ID`。

**光改内核还不够**。ROM 自带的 32 位相机 HAL 还是 Android 7.0 的 blob，跟 8.1 的 `camera.device@1.0` 对接会崩。`systemfix/` 里也跟着改了几处：

- `vendor/lib/hw/camera.mt8173.so` 现在是个薄 wrapper，原来的 7.0 HAL 改名成 `camera.mt8173_real.so`。8.1 的 `CameraDevice` 会解引用回调里的 `user`，MTK 7.0 的 `libcam.client.so` 却传 NULL —— wrapper 负责把这个 user 换回去。预览这边还要把 `dequeue_buffer` 返回的 8.1 buffer 槽位，包成 7.0 `StreamImgBuf` 认得的 `ANativeWindowBuffer` 形状，不然会踩空函数指针。
- `vendor/lib/libcam_compat.so`：`SensorManager::getInstanceForPackage` 按 7.0 的返回引用语义实现（返回一个静态 dummy 指针），`getDefaultSensor` 直接返回 NULL，让 EIS 和激光辅助走“没有这个传感器”的分支。
- `lib64/libsensorservice.so` 也打了个小补丁：传感器 HAL 的 poll 偶尔被 EINTR 打断时，原版 SensorService 会直接 abort system_server（开哔哩哔哩能撞上），现在改成跳回主循环继续等。这是系统库，和内核无关。

**效果**：前后两个摄像头都能用，`dumpsys media.camera` 里有 2 个设备——Back 4208×3120、Front 1600×1200，实拍和冷启动复测都过了。详细过程见 `HANDOFF_CAMERA_FIX.md` 和 `HANDOFF_CAMERA_SUBCAM.md`。

**还没完全好**：CAM_CAL/EEPROM 里的模组校准数据读不出来（`ERR_NO_SHADING`），只影响 AWB / shading 的微调，不影响出图。FP5510AF 已经被 HAL 选中（`CurrLensId=0x5510`）。

---

## 其他内核修复（非用户直接感知，但必需）

| 修复 | 补丁 | 说明 |
|---|---|---|
| 屏幕点亮 | `patch_skip_teardown.py` | 跳过屏幕渲染管线拆解，关闭屏幕背光模拟熄屏 |
| 显示调试 | `patch_lcm_debug.py` / `patch_disp_debug.py` | 调试节点（保留） |
| binder | `patch_binder_modern.py` | 补齐 hwbinder / vndbinder，Android 8.1 必需 |
| 视频编解码 | `patch_vcodec_clk.py` / `patch_vcodec_irq.py` | VDEC/VENC 时钟 + 中断重映射 |
| ramdisk | `patch_ramdisk.py` | adb / 调试属性 / 启动参数 |

---

## 已知问题

| 项 | 状态 | 说明 |
|---|---|---|
| **蓝牙** | ✅可用 | 卡在内核 WMT 层 `mtk_wcn_wmt_func_off(WMTDRV_TYPE_BT)` 返回 FALSE，触发硬件复位死循环。需要 MT6630 芯片层资料。详见 `docs/蓝牙调查全记录.md` |
| **视频硬解** | ✅已修复 | MT8173 的 vcodec 与 Android 8.1 框架层不兼容。详见 `docs/视频硬解调查全记录.md` |
| **摄像头** | ✅可用 | 前后双摄正常出图；CAM_CAL/EEPROM 校准数据仍未读出（`ERR_NO_SHADING`），不影响出图 |
| **屏初始化** | ❌ 不可行 | 目前尚未清楚这块屏幕的初始化方式，只能依赖lk首次初始化并关闭背光模拟熄屏效果
---

## Contribution

这个内核不是我一个人从零写的，它站在两拨人的肩膀上：

### 上游

- **[@Haoduo9](https://github.com/Haoduo9)** — `android_kernel_bbk_h3000s` 的作者。
  这棵 H3000S 移植树是整个工作的地基：MT8173 的板级支持、defconfig、DTB、
  LineageOS 15.1 的设备树适配，都来自他的仓库。没有这个移植树，S3 Pro 根本进不了 8.1。

- **LineageOS 团队** — 15.1 的框架层、HAL 接口、以及 MT8173 相关的基础适配。

### 本仓库新增

- **编译期补丁体系** — `scripts/build.sh` + `kernel-patches/`，
  把上述所有硬件修复做成可复现的源码补丁（不替换二进制、不 port boot.img）。
- **22 个内核补丁** — 覆盖显示、触摸、电池、传感器、光感、摄像头、vcodec、binder、ramdisk。
- **调查记录** — `docs/` 下的蓝牙、视频硬解、自动亮度等完整排查过程，
  记录了什么可行、什么不可行、为什么。

### 如何贡献

如果你也在折腾 MT8173 / H3000S 或类似的 MTK 老设备：

- 发现补丁有误 → 提 Issue，附内核日志（`dmesg`）
- 有新硬件适配 → PR 到 `kernel-patches/`，每个补丁一个脚本
- 蓝牙有进展（尤其是 MT6630 的 WMT 协议）→ 非常欢迎，这是目前唯一的大坑

---

## 构建方式

全部在 GitHub Actions 上云编译，不做本地二进制修改：

```bash
# 触发 build-kernel workflow
# 输入 → 输出 boot.img + Image.gz + build-info.txt + build.log
```

关键环境变量：

| 变量 | 默认 | 作用 |
|---|---|---|
| `S3PRO_BT_BLUEZ` | `0` | 蓝牙 STP 模式（0=MTK 私有帧，1=BlueZ/H4） |

---

## 校验

| 文件 | SHA-256 |
|---|---|
| `boot.img` | `032d5214fe3bd202851335a908c6b86241bc37c318fdadc936c1935b113d5e46` |
| `Image.gz` | `32814045d6593aa95ccf47bef4fd335ae58d054c864039967ccf49d14954d59e` |

---

*内核 3.18.119+ · gcc 4.9 · 2027-01-01*
