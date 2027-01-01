# S3 Pro (h3000s) LineageOS 15.1 内核

> **设备**：步步高家教机 S3 Pro（h3000s / MT8173）
> **系统**：LineageOS 15.1（Android 8.1）
> **内核**：3.18.119+ · 非 Treble · boot 分区 16 MiB
> **上游**：基于 [Haoduo9/android_kernel_bbk_h3000s](https://github.com/Haoduo9/android_kernel_bbk_h3000s)（`lineage-15.1-h3000s`）移植树

---

## 这个内核是什么

S3 Pro 原厂只给到 Android 7.0 内核。社区移植树能把这台机器带到 LineageOS 15.1 并点亮，但屏幕、触摸、电池、传感器、音频、摄像头、视频硬解这些外设，要么没有驱动，要么拿的是别的机型的配置。

这棵树在做的事情很直接：把原厂 7.0 里属于这块板子的驱动和时序一项项找回来，让它们在 Android 8.1 上工作。内核这一半全走源码——`kernel-patches/` 是带进来的驱动源码，`scripts/patch_*.py` 在编译前把它们接到内核树上，`scripts/build.sh` 统一执行后再编译。HAL、闭源库和 init 里那些没法靠内核补丁解决的部分，单独放在 `systemfix/`。**刷机通常要把 `boot.img` 和 `s3pro-systemfix.zip` 两个都刷上**，只刷内核的话摄像头、麦克风、视频硬解不会工作。

## 现在的状态

| 部分 | 状态 | 说明 |
|---|---|---|
| 屏幕 | ✅ | 原厂 nt35523 双 DSI LCM 真驱；休眠唤醒、开机首屏都正常 |
| 触摸 / 按键 | ✅ | GT911 触摸、三大金刚键、熄屏双击唤醒、霍尔皮套 |
| 电池 / 充电 | ✅ | 电量显示、充电、关机充电整条链都修过了 |
| 传感器 | ✅ | LIS3DH 加速度计；AP3220 光感 / 距离传感器 |
| 摄像头 | ✅ 基本可用 | 后摄 S5K3L6 + 前摄 SP2509，拍照正常；CAM_CAL 校准未通 |
| 音频 | ✅ | 外放、耳机孔、耳机麦、QuickLogic EOS S3 内置麦克风 |
| 视频硬解 | ✅ | MT8173 VPU 硬解，4K H.264 能播 |
| 蓝牙 | ✅ | 能正常使用 |

还没收尾的只有两项：摄像头 CAM_CAL，以及没启用的通话降噪，放在文末。

---

## 修复记录

`scripts/` 下现在有 40 个 `patch_*.py`，`scripts/build.sh` 会按各开关调用它们，绝大多数默认开。下面按子系统过一遍每一项在修什么。不是只修了某几个“核心问题”——这些加在一起，才是现在能用的状态。

### 屏幕

现在用的是原厂真实的 **nt35523_fhd_vdo_boe** 双 DSI LCM 驱动：1536×2048、4-lane、video mode，带完整的上下电和 suspend/resume。以前为了绕黑屏搞过的那些临时方案（`skip_teardown` 之类）已经从构建里删掉，正常走回 LCM 自己的休眠唤醒。

另外还有一个只在冷启动时出现的问题：`primary_display_init()` 在 `disp_lcm_init()` 之前就把显示路径配好、发了 DSI_Start，这时面板还没初始化完，RDMA0 会持续 underflow，第一屏就花。补丁把 path config / CMDQ flush 和触发 loop 的启动顺序挪到 LCM init 之后；改完后两次冷启动实测都是 0 次 underflow。

| 补丁 | 作用 |
|---|---|
| `patch_boe_lcm.py` | 装原厂 NT35523 BOE 双 DSI LCM 驱动，替代之前逆向拼出来的那版 |
| `patch_display_boot_flicker.py` | 把显示路径配置和 CMDQ / DSI_Start 推迟到 `disp_lcm_init()` 之后，修开机首屏花屏 |

### 触摸、按键和霍尔皮套

GT911 一颗芯片同时管触摸和三个实体触摸键。原树里按键通道没配，系统还以为是虚拟导航键设备；另外触摸的 Y 坐标报成负数，被 Android 直接丢掉。几个补丁一起来了之后就都正常了。

| 补丁 | 作用 |
|---|---|
| `patch_gt911_touch.py` | 修 GT911 的分辨率和校准矩阵（原树 Y 轴负数，触摸事件被丢掉） |
| `patch_gt911_keys.py` | 配好 GT911 的返回 / 主页 / 多任务三个触摸键；配合 `qemu.hw.mainkeys=1` 不再显示虚拟导航栏 |
| `patch_gt911_gesture.py` | 熄屏双击唤醒（doze gesture） |
| `patch_kpd_hall.py` | 霍尔皮套：合盖熄屏、开盖亮屏 |

### 电池和充电

这块是补丁最多的，因为“电量不对”背后是好几条独立的问题：有的驱动没编进去，有的读错寄存器，有的重置函数被注释成了空函数。最后 Qmax、OCV 曲线、库仑计计算、满电锁、RTC 保存、截止电压一个个对上，电量显示和充电才算稳。

| 补丁 | 作用 |
|---|---|
| `patch_battery_fgadc.py` | 让 MT6397 FGADC 驱动参与编译，之前电量直接显示 0% |
| `patch_battery_soc.py` | 修 SOC 计算路径（原代码把库仑计的读数直接当成电量） |
| `patch_battery_qmax.py` | 电池容量 Qmax 改成真实值 7200mAh |
| `patch_battery_ocv.py` | OCV / R 曲线换回 S3 Pro 原厂数据（原树借的是 p1v1 的） |
| `patch_battery_meter_reset.py` | 恢复被注成空函数的 `battery_meter_reset()`，修满电卡 82% |
| `patch_battery_ever100.py` | 恢复原厂 ever_100 满电锁，修充到 99% 拔电掉到 70% |
| `patch_ever100_fullfix.py` | 充满时补置 `bat_full`，修 ever_100 锁失效 |
| `patch_battery_rtc.py` | 恢复 RTC 电量保存，修重启后电量跳变、充不满 |
| `patch_battery_temp_scale.py` | 电池温度按 power_supply 的 0.1°C 单位上报 |
| `patch_battery_aging_helpers.py` | 补回 `reset_parameter_car()`，把电池 aging 打开后能编译 |
| `patch_cv_4350.py` | 充电截止电压从 4.2V 调到 4.35V（按电池规格） |
| `patch_vindpm.py` | VINDPM 4.60V → 4.36V，修电脑 USB 口只能 100mA 充电 |
| `patch_cappu_kpoc.py` | 从 cappu 移植关机充电支持：`/proc/cmdline` 改成打开时再取值，battery 探针时加 wake_lock |
| `patch_offline_charge.py` | 修 boot ramdisk 的关机充电服务路径：`/sbin/healthd` → `/sbin/charger` |
| `patch_fg_current_debug.py` | 诊断用：把 FGADC 电流的原始寄存器（0x628）等中间值打进日志，只加日志 |
| `patch_dod_debug.py` | 诊断用：把 DOD 全参数打进日志，只加日志 |

### 光感、距离和加速度计

加速度计是 LIS3DH 驱动没注册。光感 / 距离这段就曲折得多：文档里原来写的是 CM36686，实际板上是 **AP3220**；DTS 的 I2C / 中断配置也对不上；好不容易 probe 起来之后，驱动还在用 EV_REL 上报，而 Android 的 HAL 只认 EV_ABS，每 250ms 报一次 `unknown event` 就把数据丢了，lux 一直是 0。所以下面六个补丁得一起上，自动亮度才真的能用。

| 补丁 | 作用 |
|---|---|
| `patch_sensors.py` | 在配置里打开 LIS3DH 加速度计和 CM36686 驱动 |
| `patch_cm36686_i2c.py` | 补 `I2C_MASK_FLAG` / `I2C_WR_FLAG` / `I2C_RS_FLAG` 的兼容定义，让 cm36686 能编过 |
| `patch_cm36686_dts.py` | DTS 里找不到 alsps 节点时保留静态配置，避免 probe 失败 |
| `patch_alsps_eint.py` | 修 EINT 配置，让光感 / 距离驱动能 probe 到并收到中断 |
| `patch_alsps_ap3220.py` | 按本机实际芯片 AP3220 改驱动（原厂内部名 ap3xx6） |
| `patch_alsps_abs.py` | 光感 status / value 的 input 上报从 EV_REL 改成 EV_ABS，HAL 才认得 |

### 音频：外放、耳机和内置麦克风

外放和耳机的问题基本出在 ACCDET（耳机检测）和功放控制上。这个 ROM 的 `WiredAccessoryManager` 走的是 input 的 EV_SW 路径，不是 h2w 的 switch uevent，而旧驱动只发了后者，所以插上耳机系统完全没反应；EINT 初始极性还跟 DTS 写反了。外放功放方面，原厂设计是插耳机时关掉外放，移植时这块逻辑丢了，结果插上耳机后扬声器和耳机一起响。

| 补丁 | 作用 |
|---|---|
| `patch_accdet_evsw.py` | ACCDET 补上 EV_SW 上报，耳机插拔能被 WiredAccessoryManager 收到 |
| `patch_accdet_eint_polarity.py` | 按 DTS 把 ACCDET 的 EINT 初始极性设成低有效（原树硬编码高有效） |
| `patch_accdet_mic_debounce.py` | 恢复原厂耳机麦克风的 debounce0 参数 |
| `patch_audio_extpa.py` | 恢复原厂外放功放控制：插耳机时关外放 |
| `patch_qlspi_eos3.py` | 装 QuickLogic EOS S3 的 QLSPI 驱动（Kyocera 那套），后面在同一驱动目录里补了 `ql_voice`，接通内置麦克风 |

**内置麦克风**是另一条线。它不只是 QLSPI 驱动：`systemfix/` 里还有 audio HAL wrapper、`libqlvoicecontrol.so`、`qlvoice.rc` / `qlvoice-fw.sh`（开机重试 S3 固件下载、设节点权限），还有给 audioserver 加 input 组的 `audioserver.rc`。这些都齐了之后，冷启动录到的才是真实声音，而不是数字静音。详细过程在 `HANDOFF_QLVOICE_MIC.md`。

### 摄像头（后置 + 前置）

后摄是 S5K3L6（4208×3120），前摄是 SP2509（1600×1200），对焦马达是 FP5510AF。社区树里相机只剩 MTK 的框架，sensor、镜头马达驱动和 H3000S 的上电表都没有，`mt_cam.c` 用的还是 cappu 的。相机这块，内核和 HAL 两边都动过。

内核侧主要是 `patch_camera.py` 在编译前铺进去的：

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

### 视频硬解

这块修了很久，最后能硬解靠三处一起对上：

- 内核：`patch_vcodec_irq.py` 在 `vcodec_probe()` 里重新映射 VDEC/VENC 中断（module_init 时中断控制器还没就绪，IRQ 会映射成 0）；`patch_vcodec_clk.py` 用 `of_clk_get_from_provider()` 把 vcodecpll / vdec_sel 的时钟打开（默认开，`VCODEC_CLK_FIX=0` 可关掉做对照）。
- 启动属性：`patch_ramdisk.py` 把 `ro.mtk_sec_video_path_support` 设成 0，不再走安全视频路径（这条路的 TEE/VPU 初始化在 8.1 上过不去）。
- 系统库：`systemfix/` 里有配套的 32 位 `libstagefrighthw.so`、`libgralloc_extra.so`、`libgui_ext.so` 等 OMX / gralloc 库。

修通后 VLC 走 VPU 硬解，4K H.264 有解码帧数，不再掉回 ffmpeg。中间被误判过好几次，完整调查和实测数据在 `docs/视频硬解调查全记录.md`。

### 蓝牙

8.1 的 HIDL HAL 在 H4 模式下会把一条 HCI 命令拆成两次 `write`，MT6630 的 STP 固件收到两个残缺包就 ASSERT、复位、HCI 超时，然后无限重启。`patch_bt_h4_merge.py` 在 `BT_write` 里把被拆开的包重新拼起来，现在默认的 MTK 私有帧模式就能正常用蓝牙。`patch_bt_bluez.py` 是当时把 STP 切到 BlueZ/H4 的实验，默认不启用，只有 `S3PRO_BT_BLUEZ=1` 时才编进去。

### Binder 和 ramdisk

`patch_binder_modern.py` 把 cappu 的现代 binder（binder_alloc）搬过来，Android 8.1 的 hwbinder / vndbinder 都要靠它。

`patch_ramdisk.py` 改 boot.img 里 ramdisk 的属性，不动内核：默认写 `ro.adb.secure=0`、`persist.adb.notify=0`（屏不亮的时候没法点“允许 USB 调试”，这样可以先抓日志），编译时还会用它写 `ro.mtk_sec_video_path_support=0`。

---

## 系统侧配套（不在内核里）

以下这些是 `systemfix/` 里的 HAL / 库 / init 改动，缺了它们摄像头、麦克风、视频硬解仍然不行。完整的清单在 `systemfix/manifest.txt`，用法看 `systemfix/README.md`。

| 模块 | 主要文件 | 作用 |
|---|---|---|
| 相机 | `vendor/lib/hw/camera.mt8173.so`、`camera.mt8173_real.so` | HAL 包装库：补回 8.1 要的 `user` 回调参数，预览 buffer 转成 7.0 的 `ANativeWindowBuffer` |
| 相机 | `vendor/lib/libcam_compat.so` | `SensorManager` 等 7.0 → 8.1 的符号 / 返回语义 shim |
| 传感器 | `lib64/libsensorservice.so` | SensorService 的 poll 被 EINTR 打断时不再 abort system_server |
| 麦克风 | `vendor/lib/hw/audio.primary.mt8173.so`（wrapper）、`audio.primary.mt8173_hw.so`（原厂 HAL）、`lib/libqlvoicecontrol.so` | audio HAL wrapper 和 QuickLogic 语音库，内置麦靠它连到 EOS S3 |
| 麦克风 | `etc/init/qlvoice.rc`、`bin/qlvoice-fw.sh`、`etc/init/audioserver.rc` | 开机重试 S3 固件下载、设置设备节点权限、给 audioserver 加 input 组 |
| 视频 | `libstagefrighthw.so`、`libgralloc_extra.so`、`libgui_ext.so` 等 | 配套的 32 位 OMX / gralloc / GUI 库 |

---

## 还没收尾的

| 项 | 状态 | 说明 |
|---|---|---|
| **摄像头 CAM_CAL** | ⚠️ 能用，校准未通 | 前后双摄出图正常；CAM_CAL/EEPROM 的模组校准数据读不出来（`ERR_NO_SHADING`），只影响 AWB / shading 的微调 |
| **通话降噪** | ⚠️ 未启用 | `audio_effects.conf` 里 AEC/NS/AGC 还留着注释：启用会在 Android 8.1 的 `AudioPolicyEffects` 里空指针崩溃。和录音本身无关 |

---

## 构建和校验

全部在 GitHub Actions 上编译，不在本地改二进制。到 Actions 页面手动触发 `build-s3pro-kernel`，保持默认输入即可（`kernel_repo=Haoduo9/android_kernel_bbk_h3000s`、`kernel_branch=lineage-15.1-h3000s`、`defconfig=h3000s_defconfig`、`toolchain=gcc49`）；`dry_run=true` 只检查源码和配置不编译，第一次接新树可以先跑这个。

编译成功后，artifact `s3pro-kernel-<run_number>` 里有 `boot.img`、`Image*`、`*.sha256`、`build-info.txt` 和 `build.log`。这个工作流只手动触发，不会因为改了文档就自动跑。

系统包在本地打：

```bash
python scripts/pack_systemfix.py --verify
python scripts/pack_systemfix.py --pack    # 生成 out/s3pro-systemfix.zip
```

校验别抄文档里的哈希：每次构建产物的 `boot.sha256` / `kernel.sha256` 才是当次的准确值，刷之前对一下就行。`scripts/build.sh` 里还有各类 `[verify]` 自检，改补丁的时候建议一起看。

---

## 贡献者

这棵树站了很多人的肩膀上。

- **[@Haoduo9](https://github.com/Haoduo9)** — `android_kernel_bbk_h3000s` 的作者。H3000S 的移植树是整个工作的地基：MT8173 的板级支持、defconfig、DTB、LineageOS 15.1 的设备树适配都来自他。没有这棵树，S3 Pro 根本进不了 8.1。
- **[@LINGJP](https://github.com/LINGJP)** — EEBBK MTK 平台源码仓库 [EEBBK_MTK_platforms](https://github.com/LINGJP/EEBBK_MTK_platforms) 的作者。H3000S 耳机孔的修复是从他仓库里找到的办法。
- **[@XJLS-PBHC](https://github.com/XJLS-PBHC)** — [android_kernel_eebbk_mt8176](https://github.com/XJLS-PBHC/android_kernel_eebbk_mt8176) 的作者。他放出了原厂 `nt35523_fhd_vdo_boe` 双 DSI LCM 驱动，屏幕才能按真驱动初始化，不用再靠 `skip_teardown` 兜底。
- **LineageOS 团队** — 15.1 的框架层、HAL 接口，以及 MT8173 相关的基础适配。

本仓库新增的主要是这些：

- 编译期补丁体系 `scripts/build.sh` + `kernel-patches/`，把硬件修复都做成可复现的源码补丁，不替换现成 boot.img。
- 40 个内核补丁脚本，以及 `systemfix/` 里的系统库 / HAL 配套。
- `docs/` 里的调查记录：蓝牙、视频硬解、自动亮度、屏幕、显示、电池等，什么可行、什么不可行、为什么，都在里面。

如果你也在折腾 MT8173 / H3000S 或类似的 MTK 老设备，欢迎提 Issue 或 PR：发现补丁有误，请附 `dmesg`；有新硬件适配，PR 到 `kernel-patches/`；有其它机型或固件的适配经验也可以来聊。

---

*内核 3.18.119+ · gcc 4.9 · 2027-01-01*
