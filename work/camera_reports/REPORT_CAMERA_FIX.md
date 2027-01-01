# h3000s 相机修复报告（REPORT_CAMERA_FIX）

> 2027-01-01，工作区 `C:\Users\momei\Documents\deepseek-harness\default-workspace\s3pro-kernel`
> 结论：**相机已修复并可拍照**。主摄 S5K3L6（4208×3120）与前置 SP2509（1600×1200）均正常出图，冷启动复测通过（前置标准对齐见 `REPORT_CAMERA_FRONT_FIX.md`，commit `4519357b`）。
> 详细过程与未完成项见 `HANDOFF_CAMERA_FIX.md`（本报告为其收尾）。

## 1. 最终成果

| 项 | 结果 |
|---|---|
| 拍照验证 #1 | `IMG_20270101_142739.jpg`，2,248,574B，JPEG 4208×3120（旋转标记后显示为 3120×4208），画面真实清晰（证据：`work/camera_reports/evidence/IMG_20270101_142739.jpg`） |
| 冷启动复测 | `adb reboot` 后直接打开相机拍照成功（`IMG_20270101_142930.jpg`，2,262,589B），无任何 crash/tombstone |
| 崩溃清零 | `Fatal signal` = 0（本轮 logcat）；旧 tombstone 41/43 均为已修复问题 |
| dumpsys | `Number of camera devices: 1`（Back，4208×3120），无 error trace |

## 2. 三层修复内容

### 2.1 内核（前置，见 HANDOFF §2.1）
- S5K3L6/SP2509/GC2375/FP5510AF 驱动 + H3000S 上电表（`mt_cam_h3000s.c`，i2c 4/7）+ cam_cal 通用 EEPROM + EEBBK cam_cal 头文件；GitHub HEAD `579c3e89…`；boot.img SHA256 `9e724f1fd…`（`work/flash_cam2/`）。

### 2.2 HAL 包装库（本次核心修复 1）
- **根因**：8.1 `camera.device@1.0-impl.so` 的 `CameraDevice::sGetMemory/sNotifyCb/sDataCb` 把 `set_callbacks` 传入的 `user`（=CameraDevice*）解引用；7.0 MTK `libcam.client.so` 在 `PrvCbImgBuf::alloc+0xb8` 固定传 `user=NULL`（7.0 框架回调忽略 user）→ `startPreview` SIGSEGV（tombstone_41）。
- **方案**：32 位 ARM HAL 模块包装 `camera.mt8173.so`（源码 `work/camera_compat/build/camera_wrap.c`）：dlopen 原 7.0 HAL（改名 `camera.mt8173_real.so`），复制其 `HMI`/`camera_device_t.common`，转发全部 23 个 `camera_device_ops`；仅 `set_callbacks` 拦截——保存 8.1 传入的 4 个回调与 `user`，向 7.0 HAL 注册注入真实 `user` 的 wrapper 回调。

### 2.3 假 ANativeWindowBuffer（本次核心修复 2）
- **根因**：7.0 MTK `StreamImgBuf::StreamImgBuf` 对 `dequeue_buffer` 返回的 `buffer_handle_t*` 做 `container_of(pBufHndl, ANativeWindowBuffer, handle)` 并通过 `common.incRef/decRef` 做引用计数（7.0 布局：`handle@0x3c`、`incRef@0x18`）；8.1 `sDequeueBuffer` 返回的是 `std::map` 槽位指针，`incRef` 为 NULL → 预览线程空函数指针崩溃（tombstone_43）。
- **方案**：在包装库内拦截 `set_preview_window`：向 7.0 HAL 提供自建 `preview_stream_ops`（全部转发到 8.1 真窗口），仅 `dequeue/enqueue/cancel/lock_buffer` 做「7.0 形态 ANativeWindowBuffer ⇄ 8.1 map 槽位」翻译（16 个槽位池；width/height/stride/format 从 `set_buffers_geometry` 缓存回填；incRef/decRef 为空操作）。

### 2.4 SensorManager shim 修正（本次核心修复 3）
- **根因**：7.0 `SensorManager::getInstanceForPackage(String16 const&)` 返回 `SensorManager&`（r0 直接返回指针）；我们的 shim 按 8.1 的 sret（`sp<>` 返回）实现，把 r0 当返回槽写入 0 → 破坏了调用方的 `String16` 临时对象 → 其析构 `SharedBuffer::release(0)` 崩溃（tombstone_45，帧被误符号化为 `String8::~String8`）。
- **方案**：`getInstanceForPackage` 改为 C 实现（`work/camera_compat/build/sensor_stub.c`）返回静态 dummy 对象指针；`getDefaultSensor` 返回 NULL（MTK `enableSensor/disableSensor` 对 NULL 有「does not exist」降级路径，EIS/激光辅助自然关闭）；`createEventQueue` 保持 sret-null。已通过 GitHub 检索到 MTK 源码（`SensorListener.cpp`、`StreamImgBuf.cpp`）核实，未动 Ghidra。

## 3. 交付物

| 文件 | 说明 |
|---|---|
| `systemfix/files/vendor/lib/hw/camera.mt8173.so` | HAL 包装库（12,148B，md5 `3e75f55d…`） |
| `systemfix/files/vendor/lib/hw/camera.mt8173_real.so` | 原 7.0 HAL（46,684B，md5 `7d1a50ca…`） |
| `systemfix/files/vendor/lib/libcam_compat.so` | 修正后 shim（3,156B，md5 `643608bc…`） |
| `out/s3pro-systemfix.zip` | 82 文件 38.2MB，`--verify` 通过；11,367,358B，MD5 `53ecf79f54b8fb664409fd5121306ef8`，SHA256 `b0d263a4adcf26a588a1d2276682a2c5dc0c03464a566763c81d18da26c1e2cc`（含并行提交 `67a56c9` 的 `libsensorservice.so`） |
| `work/camera_compat/build/{camera_wrap.c,cam_compat.S,sensor_stub.c}` | 兼容层源码（clang/lld 编译，链接 `device_syslib/libdl.so`） |
| `work/camera_reports/evidence/IMG_20270101_142739.jpg` | 拍照证据 |

## 4. 遗留事项（不影响主摄出图）

1. ~~副摄 SP2509 未出第二个相机~~ **已修复（2027-01-01 19:02，commit `4519357b`）**：按原厂 3.18.35 `kdSensorList` 顺序（idx1 补 `0x30c9/litearray` 空槽、idx2 放 SP2509）与原厂 `PowerOnList` #4 对齐、sub 双开 MCLK1+2；`dumpsys media.camera` 现为 2 个设备（Back S5K3L6 4208×3120 + Front SP2509 1600×1200），双摄实拍与冷启动复测通过。详见 `REPORT_CAMERA_FRONT_FIX.md`。启动期 `kdSetDriver ERROR` 中 6 条为 NULL/空缺槽的预期返回，不影响双摄。
2. **CAM_CAL/EEPROM 校准读取失败**：`CamCalCamCal: ioctl err / Read header ID fail / ERR_NO_SHADING`，需要在 `cam_cal_list.c` 给 `S5K3L6_SENSOR_ID`（0x30C6）配对（Nokia ES2 参考写法 `{0x30c6, 0xA0, CMD_AUTO, cam_cal_check_mtk_cid}`，或换对应 EEPROM 驱动/地址）。影响画质/AWB 微调，不影响出图。
3. **AF**：`LensMCU CurrLensId=0x5510`（FP5510AF 已被 HAL 选中）；`m_pLaserDrv->init() fail` 为无激光对焦的预期失败。
4. MtkOmx 编解码器缺库（`libMtkOmxMp3Dec.so`、`libMtkOmxVenc.so` 的 `GraphicBufferC1` 符号）与相机无关，属录像/OMX 范畴，未处理。

## 5. 设备回滚锚点

- 内核备份：设备 `/data/local/tmp/boot_ql16.img`（旧基线）、`boot_cam1.img`、`boot_cam2.img`（当前）。
- HAL 备份：`/data/local/tmp/camwrap_backup/camera.mt8173.so`（原 7.0 库）。
- 刷内核分区：`/dev/block/mmcblk0p7`（dd + sync + reboot）。
