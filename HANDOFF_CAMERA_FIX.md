# h3000s 相机修复交接文档（给接手 AI）

> 状态时间：2027-01-01 19:02（GMT+8）—— **主摄 + 前置副摄均已修复并可拍照**（主摄 `REPORT_CAMERA_FIX.md`，前置 `REPORT_CAMERA_FRONT_FIX.md`，commit `4519357b`，2 个相机设备）。
> 历史阻塞（tombstone_41 sGetMemory / tombstone_43 StreamImgBuf / tombstone_45 SensorListener）均已修复；本文 §3 的分析保留作记录。
> 剩余：CAM_CAL/EEPROM 校准（ERR_NO_SHADING）、可选的画质微调。
>
> **阅读提示**：本文 §0-§8 是 2027-01-01 14:30 主摄修复时的历史交接快照，其中「当前崩溃 tombstone_43」「只有 1 个相机」「尚未完成」「main=579c3e89」等表述均为当时状态，**已过时**。最新双摄状态请以本页顶部、`work/camera_reports/REPORT_CAMERA_FRONT_FIX.md` 与 `HANDOFF_CAMERA_SUBCAM.md` 为准（GitHub main `9e67900b`，设备 boot sha256 `12f1324a…`）。

---

## 0. 一句话现状

- **内核**：已刷入自编译相机内核（`work/flash_cam2/boot.img`，SHA256 `9e724f1fd...`），主摄 **S5K3L6 已识别**（`dumpsys media.camera` 有 1 个 Back 相机，4208×3120，`u4SensorID=12486=0x30c6`，`CurrLensId=0x5510` 即 FP5510）。
- **用户层**：32 位 cam provider 需要 7.0 blobs + 若干兼容 shim；已部署并生效（见 §3）。
- **当前崩溃**：启动相机 App 预览时 provider 先在 `CameraDevice::sGetMemory(user=NULL)` 崩溃，已用 **HAL 包装库** `camera.mt8173.so` 修掉；随后在 `NSDisplayClient::StreamImgBuf::StreamImgBuf+104` **间接调用空函数指针（pc=0）** 崩溃（`tombstone_43`）。这是当前唯一主阻塞。
- **尚未完成**：拍出并验证第一张 JPG；副摄/第 2 个相机设备（目前只有 1 个）；CAM_CAL/EEPROM 校准读取报错（`ERR_NO_SHADING`）；把改动固化进 `systemfix/`、`--verify`/`--pack`、提交 GitHub、写报告。

---

## 1. 环境与工具

| 项 | 值 |
|---|---|
| 工作区（项目根） | `C:\Users\momei\Documents\deepseek-harness\default-workspace\s3pro-kernel` |
| 设备 | h3000s（adb serial `0123456789ABCDEF`），当前系统 LineageOS 15.1-20260918-UNOFFICIAL-h3000s，`adb root` 可用，SELinux permissive |
| adb | `C:\Program Files (x86)\搞机助手\adb.exe`（不在 PATH，用 Python `subprocess` 调最稳） |
| Python | `C:\Users\momei\.workbuddy\binaries\python\versions\3.13.12\python` |
| clang/lld | `/e/llvm/bin/clang.exe`、`/e/llvm/bin/ld.lld.exe`（32 位 ARM 编译过 `libcam_compat.so` 与 HAL 包装库） |
| GitHub 仓库 | `rainbow-popsicle/bbk_h3000s_fixed-kernel`（本地无 `.git`，通过 API 提交；helper 在 `work/ql_mic_common.py`（`gh_get`）、`work/ql_gh_commit.py`） |
| CI | `.github/workflows/build-kernel.yml`（手动 dispatch；helper：`work/camera_compat/gh_commit_files.py`、`dispatch_ci.py`、`ci_wait.py`、`get_artifact.py`） |
| 本地镜像/参考 | 原厂 7.0 内核源码 zip：`C:\Users\momei\Downloads\android_kernel_eebbk_mt8176-EEBBK-8176-android-N.zip`；完整 8.1 内核源码 zip：`C:\Users\momei\Downloads\android_kernel_bbk_h3000s-lineage-15.1-h3000s.zip`；7.0 相机库恢复包：`C:\Users\momei\Downloads\H3000S_camera_fix_recovery.zip` |
| 网络注意 | 访问 GitHub API 时若代理异常，用 `no_proxy='*' NO_PROXY='*' HTTPS_PROXY= HTTP_PROXY=` 前缀或 Python `urllib.request.ProxyHandler({})`。用户说可以挂代理加速下载 artifact。 |

> 该机器上的“用户”要求：全程自主推进不打断；遇到难题先复盘；每次突破写报告；可用子 agent 交叉复核；最终只汇报结果。

---

## 2. 已完成的改动（按层）

### 2.1 内核（已完成，已刷机验证）

- GitHub `main` 当前 HEAD：`579c3e89abb2ea082a52c88c862e76c298032fea`（相机相关提交链见 `git log`/API；关键文件见下）。
- 相机驱动源码放在仓库 `kernel-patches/camera/`，由 `scripts/patch_camera.py` 在 `build.sh` 里安装到内核树（`CAMERA_FIX=1` 默认开启），再由 `olddefconfig` 与配置校验：
  - `imgsensor/s5k3l6_mipi_raw/`（Nokia ES2 3.18.119；含 PDAF/OTP，`s5k3l6mipiraw_Sensor.c/.h`、`pdaf`）
  - `imgsensor/sp2509_mipi_raw/`（DOOGEE 3.18.35）
  - `imgsensor/gc2375_mipi_raw/`（Karnak mt8163 3.18.48）
  - `lens/fp5510af/`（Nokia ES2；`SetI2Cclient` 改 `void`、`stAF_MotorInfo` typedef 修复）
  - `cam_cal_inc/cam_cal.h`、`cam_cal_define.h`（EEBBK 7.0 原生版，含 `sensorID/deviceID` + `COMPAT_CAM_CALIOC_S_WRITE`）
  - `camera_hw_inc/kd_camera_hw.h`（legacy 兼容头）
  - `mt_cam_h3000s.c`：H3000S 专用上电表 + I2C 总线号（main=i2c-4，sub=i2c-7），安装覆盖内核树里 cappu 的 `imgsensor/src/mt8173/camera_hw/mt_cam.c`
- 配置要点（`h3000s_defconfig` 经 patch 后）：
  - `CONFIG_CUSTOM_KERNEL_IMGSENSOR="s5k3l6_mipi_raw sp2509_mipi_raw gc2375_mipi_raw ..."`
  - `CONFIG_MTK_CAM_CAL=y`，`CONFIG_CUSTOM_KERNEL_CAM_CAL_DRV="GT24c32a cat24c16 BRCB032GWZ_3"`（原厂私有 `s5k3l6_eeprom` 无公开源码，用通用 EEPROM 驱动代替）
  - `CONFIG_MTK_LENS_FP5510AF_SUPPORT=y`，DW9714AF 原有
- 关键：驱动里的 `SENSOR_DRVNAME_*` 必须匹配 7.0 HAL 字符串：`s5k3l6mipiraw`、`sp2509mipiraw`、`gc2375mipi_raw`。
- 构建产物：`work/flash_cam2/{boot.img,Image.gz,build-info.txt,build.log,...}`；`boot.img` SHA256 `9e724f1dd442cc46db67d727dedb614d70e95174de63cfc208d7b1be576f982d`。
- 已刷入设备 boot 分区（`/dev/block/mmcblk0p7`，通过 `dd`）。旧内核备份：设备 `/data/local/tmp/boot_cam1.img`（相机驱动但旧 `mt_cam.c`）、`/data/local/tmp/boot_ql16.img`（更早基线）、`/data/local/tmp/boot_cam2.img`（当前）。
- 内核侧验证证据：
  - `dmesg`：`S5K3L6,MIPI 4LANE`；`CamCalCamCal: ver8900~ ... ioctl err / Read header ID fail / ERR_NO_SHADING`（见 §5 待修）；`[kd_sensorlist][kdSetDriver]ERROR:kdSetDriver()` 出现在传感器探测阶段（副摄/某些探测项失败，见 §5）。
  - logcat：`u4SensorID = 12486 (0x30c6)`、`LensMCU[CurrSensorId]0x30c6 [CurrLensId]0x5510`、`camera provider` 正常起来后 `dumpsys media.camera` 显示 `Number of camera devices: 1`（Back，4208×3120）。

### 2.2 用户层（32 位 HIDL provider + 7.0 blobs）

- 8.1 的 `android.hardware.camera.provider@2.4-service` 是 **32 位**，加载 32 位 `camera.mt8173.so` → `libcam*.so`。7.0 相机库来自 `H3000S_camera_fix_recovery.zip`（与作者 8.1 vendor 仓库库一致）。
- 已部署且在 `systemfix/manifest.txt` 里登记的文件（上一阶段做的，都已生效）：
  - `vendor/etc/init/android.hardware.camera.provider@2.4-service.rc`：原版基础上加 `setenv LD_PRELOAD /vendor/lib/libui_shim.so:/vendor/lib/libcam_compat.so`（并取消 disabled）
  - `etc/init/cameraserver.rc`：启用 cameraserver
  - `vendor/lib/libcam_compat.so`：32 位 ARM 汇编符号 shim（已在 `systemfix/files` 与 manifest）——覆盖 8.1 缺失的 `ICameraServiceProxy::asInterface`、`SensorManager`、`SensorEventQueue` 等符号，修 7.0 库 dlopen 失败。
  - `vendor/lib/libui_shim.so`：旧有 shim（`GraphicBuffer` C1 等）——存在于 systemfix（检查 manifest 是否已登记）
  - `vendor/lib64/libimageio.so`、`libimageio_plat_drv.so`、`libmtkcam_fwkutils.so`：从 7.0 zip 补的 64 位库（可能给 64 位 media/其他进程用）
- **注意**：`libcam_compat.so` 源码/构建在 `work/camera_compat/build/`（汇编 `cam_compat.S` 曾生成 `libcam_compat.so`；manifest md5 以 systemfix 为准）。

### 2.3 本次新增的 HAL 包装库（已部署到设备，但**尚未同步进 systemfix/manifest**）

- 问题根因 1（已修）：8.1 `camera.device@1.0-impl.so` 的 `CameraDevice::sGetMemory(fd,size,handle,user)` 会 `static_cast<CameraDevice*>(user)` 并在 `user+0x8c` 读 `mDeviceCallback`；而 7.0 MTK 的 `libcam.client.so` `PrvCbImgBuf::alloc` 在 `0x19fa4` 固定传 `user=NULL`（7.0 框架的 `__get_memory` 忽略 user，8.1 不行）→ `startPreview` 时 SIGSEGV（`tombstone_41`，fault 0x8c，`CameraDevice::sGetMemory+23`）。notify/data/data_timestamp 回调在 8.1 也都用 user，MTK 同样可能传 NULL。
- 方案：**HAL 模块包装**，在 C ABI `camera_device_ops` 层拦截：
  - 把真正的 7.0 HAL 改名为 `/system/vendor/lib/hw/camera.mt8173_real.so`（46684B，md5 `7d1a50cae7e8e8403da4b242e0282872`）。
  - 用自编的 32 位 ARM 包装库放回 `/system/vendor/lib/hw/camera.mt8173.so`（7820B）。它 `dlopen(".../camera.mt8173_real.so")`，导出 `HMI`（从 real 的 HMI 拷贝后替换 `common.methods.open`），`w_open()` 调用 real open 后返回一个 `camera_device_t` 包装：
    - 复制 real 的 `common`，覆盖 `close=w_close`
    - 用转发 ops 表（23 个回调全部转发到 real ops，传入 real 设备指针）
    - `w_set_callbacks` 保存 8.1 传来的 `user`（= CameraDevice*）和 4 个回调，向 real 注册 `w_notify/w_data/w_data_ts/w_get_memory`，这些 wrapper 忽略 HAL 传的 `user`，统一传保存的真 `user` 调用原回调。
  - 源码：`work/camera_compat/build/camera_wrap.c`
  - 产物：`work/camera_compat/build/camera.mt8173.so`
  - 编译命令（必须带 `../device_syslib/libdl.so` 才会生成 `DT_NEEDED libdl.so`；否则 dlopen 找不到 `dlopen/dlsym`）：
    ```bash
    cd work/camera_compat/build
    /e/llvm/bin/clang.exe --target=armv7a-linux-androideabi -mfloat-abi=softfp -mfpu=neon \
      -O2 -fPIC -fno-stack-protector -ffreestanding -nostdinc -fno-builtin -Wall \
      -c camera_wrap.c -o camera_wrap.o
    /e/llvm/bin/ld.lld.exe -shared -soname camera.mt8173.so -o camera.mt8173.so \
      camera_wrap.o ../device_syslib/libdl.so
    ```
    （`work/camera_compat/device_syslib/libdl.so` 是从设备 `/system/lib/libdl.so` 拉取的）
  - 设备上已部署：`/system/vendor/lib/hw/camera.mt8173.so` = 包装库；`camera.mt8173_real.so` = 原 7.0 库；备份 `/data/local/tmp/camwrap_backup/camera.mt8173.so`。
  - 生效验证：provider 加载后 `dumpsys media.camera` 正常、无 `dlopen` 错误；启动相机 App 不再在 `sGetMemory` 崩，进入 `startPreview` 后出现 **新崩溃（当前阻塞）**。

---

## 3. 当前阻塞：预览线程空函数指针崩溃（tombstone_43）

### 现象
`am start -a android.media.action.STILL_IMAGE_CAMERA` 启动 `com.android.camera2/com.android.camera.CameraActivity` 后约 0.2s：

```
logcat:
01-01 14:12:14.452  3461  3660 E iio/ifunc: ... isp_function.cpp, init, line1595 ERROR: NULL m_pRTBufTbl
01-01 14:12:14.452  3461  3660 F libc: Fatal signal 11 (SIGSEGV), code 1, fault addr 0x0 in tid 3660 (Camera@Display), pid 3461 (provider@2.4-se)
```
随后 cameraserver 因 provider 死亡 abort（`tombstone_44`，`DEAD_OBJECT`，`CameraHardwareInterface::startPreview`）。provider 被 init 重启（新 pid 3680）。

### tombstone_43 堆栈（已保存 `work/camera_compat/tombstone_43.txt`）
```
signal 11 (SIGSEGV), code 1 (SEGV_MAPERR), fault addr 0x0
Cause: null pointer dereference
pc 00000000  lr e0e1ccab
#00 pc 00000000  <unknown>
#01 pc 0001dca9  /system/vendor/lib/libcam.client.so (android::NSDisplayClient::StreamImgBuf::StreamImgBuf(...)+104)
#02 pc 0001cd17  libcam.client.so (NSDisplayClient::DisplayClient::dequePrvOps(...)+522)
#03 pc 0001c1ff  libcam.client.so (DisplayClient::prepareOneTodoBuffer+38)
#04 pc 0001c00f  libcam.client.so (DisplayClient::prepareAllTodoBuffers+38)
#05 pc 0001becd  libcam.client.so (DisplayClient::onThreadLoop+68)
#06 pc 0001c1d1  libcam.client.so (DisplayThread::threadLoop+48)
```
寄存器：`r0 e151510c r1 00000000 r2 00000000 r3 e22fffc0 r4 e1526c08 r5 e1515148 r6 e151510c r7 ddd20000 r8 eaefdc08`。
调用点（用 capstone 反汇编 `libcam.client.so`，Thumb，`StreamImgBufC1` 符号值 0x1dc41，代码起点 0x1dc40）：
```
1dc86: add.w r1, r4, #8
1dc8a: movs  r0, #0
1dc8c: stm.w r1, {r2, r12, lr}
1dc90: strd  r7, r5, [r4, #0x14]
1dc94: strd  r0, r6, [r4, #0x1c]
1dc98: sub.w r6, r5, #0x3c        ; r6 = arg5 - 0x3c
1dc9c: str   r0, [r4, #0x24]
1dc9e: strb.w r0, [r4, #0x28]
1dca2: mov   r0, r6
1dca4: ldr   r1, [r5, #-0x24]      ; 空函数指针来自这里
1dca8: blx   r1                   ; <-- 崩溃（pc=0，lr=0x1dca9）
```
`r5` 来自构造参数第 5 个（`native_handle const**`；调用方 `dequePrvOps` 从 0x1cd08 起把它放到栈参数 `arg5`）。崩溃前它刚调用过 `preview_stream_ops->dequeue_buffer(w, &buffer, &stride)`（`w` 是 8.1 impl 提供的 `preview_stream_ops`，MTK 通过 `set_preview_window` 收到）。随后在 `1ccaa` 还有一步 `ldr r0,[sp,#0x38]; ldr r0,[r0]; blx 0x13b88`（疑似对 handle 取 fd），再用 `0x1cd16 blx 0x13b94` 调 `StreamImgBuf` 构造。

### 可能原因（待验证，按优先级）
1. **缓冲区句柄语义/布局差异**：7.0 `__dequeue_buffer` 返回 `*buffer = &anb->handle`（`ANativeWindowBuffer` 内字段地址）；8.1 `CameraDevice::sDequeueBuffer` 返回 `*buffer = &(object->mCirculatingBuffers[bufferId])`（`std::map` 槽位里的 `buffer_handle_t`）。两者都是 `buffer_handle_t*`，但 MTK 7.0 的 `StreamImgBuf` 可能对 `buffer_handle_t*` 做了超出 ABI 的假设（例如从 `handle` 反推 `private_handle_t` 偏移，或把指针当 `ANativeWindowBuffer`/`private_handle_t` 用）。注意 ctor 里 `arg5 - 0x3c` 与 `[arg5 - 0x24]` 这种负偏移很可疑，先弄清 `arg5` 实际应当是什么（见下）。
2. **`set_preview_window` 或回调集不完整导致某成员函数指针为 NULL**：8.1 `initHalPreviewWindow()` 赋值了 `cancel_buffer/lock_buffer/dequeue_buffer/enqueue_buffer/set_buffer_count/set_buffers_geometry/set_crop/set_timestamp/set_usage/set_swap_interval/get_min_undequeued_buffer_count`（齐全，见 `work/camera_compat/CameraDevice_8.1.ref` L565-583）。但 8.1 的 `preview_stream_ops` 与 7.0 的字段布局已核对逐项一致（`work/camera_compat/hw_camera.h` vs `hw_camera_7.0.h`）。
3. **`libcam_utils.so` / `libcam.client.so` 里的 `dequeue` 路径依赖 7.0 的 `private_handle_t`**：8.1 的 buffer 由 HIDL allocator/BufferQueue 生成，MTK 7.0 的 `StreamImgBuf` 可能读取旧 gralloc `private_handle_t` 字段；若 `[r5-0x24]` 是 private handle 的某个函数指针/字段，NULL 是因为 8.1 handle 布局不同。考虑在包装库里拦截 `set_preview_window`，给 MTK 一个自定义的 `preview_stream_ops`，或对 `dequeue_buffer` 返回的 handle 做事后修补/转接。
4. 也可能是 `r5` 并不是 preview buffer handle 而是 `void*`/`native_handle**` 的深层参数，需要继续反汇编 `dequePrvOps` 全貌 + 对照 `StreamImgBuf` 源码（MTK 闭源，需要动态调试或符号化）。建议用 `capstone` 按非截断方式从函数起点反汇编 `0x1cb0c` 之后（注意 Thumb 符号 bit0=1；之前用 `capstone.Cs(CS_ARCH_ARM, CS_MODE_THUMB)` 在 `0x1dc40` 对齐正确）。`llvm-objdump` 对这库会按 ARM 误判，不要用它；用 capstone 或 `llvm-objdump --triple=thumbv7...` 试。

### 调试建议（接手先做）
- 在设备上重复触发并保留现场：
  ```python
  # 以 Python + adb 调；先 adb root
  adb shell 'am force-stop com.android.camera2; input keyevent 224; input keyevent 82; input keyevent 3; logcat -c; am start -a android.media.action.STILL_IMAGE_CAMERA'
  # 等 5s 后：
  adb shell 'ls -lt /data/tombstones/ | head -3; cat /data/tombstones/tombstone_XX'
  adb shell 'logcat -d | grep -aE "MtkCam|StreamImgBuf|DisplayClient|dequeue|preview|Fatal signal|CAM_CAL|CamCal"'
  ```
- 需要验证的假设：在 `w_set_callbacks` 成功后，8.1 调 `set_preview_window` 传入的 `preview_stream_ops*` 是 `&CameraDevice::mHalPreviewWindow`，其所有函数指针非 NULL；在崩溃前 `dequeue_buffer` 是否返回成功（`sDequeueBuffer` 的 lambda 是否被调用、`buffer_handle_t` 是否 NULL/异常）。可以在 `camera_wrap.c` 里给 `w_set_preview_window` 包一层我们自己的 `preview_stream_ops`，打印/包装各回调，并截获 `dequeue_buffer` 的入参/出参（`__android_log_print` 需 liblog，或直接 `write(2, ...)`/写 `/dev/kmsg`）。
- 若确认是 `buffer_handle_t*` 指向对象不同：可让我们的 `preview_stream_ops.dequeue_buffer` 返回一个 **兼容 7.0 私有布局** 的 handle/buffer（例如复制 `native_handle_t` 数据或把 handle 包在自建结构中），同时包装 `enqueue_buffer/cancel_buffer` 把指针还原给 8.1。这是最可能的破局点。
- 另一个更直接的办法：用 `libcam.client.so` 中 `StreamImgBuf::StreamImgBuf` 的引用位置上下对照 `libcam_utils.so`/`libcam.camadapter.so` 中 7.0 `dequeue` 返回类型的用法；如果 7.0 HAL 期望 `*buffer = &(private_handle_t::handle)` 之类，我们需要让 8.1 返回的 buffer 放在对应偏移。

---

## 4. 其它已发现问题（后续要处理）

1. **只有 1 个相机设备**：`dumpsys media.camera` 报 1 个 Back（4208×3120，S5K3L6），设备应有**主摄 S5K3L6 + 副摄 SP2509**（原厂 H3000S defconfig 有 `sp2509_mipi_raw`；更早分析还提到 GC2375）。启动时 dmesg 有多次 `[kd_sensorlist][kdSetDriver]ERROR:kdSetDriver()`，HAL 侧有 `ERROR:KDCAMERAHWIOC_X_SET_DRIVER` / `getInfo() fail`。需要排查：
   - `mt_cam_h3000s.c` 里 sub 的 I2C 总线号/上电时序/GPIO 是否正确（当前 sub=i2c-7，地址 0x30；main=i2c-4，0x36）。可对照 `work/camera_research/eebbk/arch/arm64/boot/dts/H3000S.dts` 与 `h3000s.dts` 的 `kd_camera_hw1@36` / `kd_camera_hw2@30` 节点。
   - SP2509 驱动（DOOGEE mt6735m 版）的 `SP2509_MIPI_RAW_SensorInit`/DRVNAME 是否与 HAL 期望名 `sp2509mipiraw` 一致（当前 patch_camera 应已改？确认 `kd_imgsensor.h`、`kd_sensorlist.h`）。
   - 是否 H3000S 实际只有单摄或第二摄为 GC2375（先确认硬件事实再改）。
2. **CAM_CAL/EEPROM 读取失败**：重启后 provider 日志：
   ```
   CamCalCamCal: ver8900~ ... ioctl err
   CamCalCamCal: Read header ID fail err = 0xffffffff
   CamCalCamCal: LayoutType=0x8 result=0x8fffffff
   CamCalCamCal: Err: 340: Return ERROR ERR_NO_SHADING
   lsc_mgr2: [importEEPromData] Error(ERR_NO_SHADING)
   ```
   即 `cam_cal_list.c` 里目前的匹配/EEPROM 驱动（GT24c32a 等）没读出 S5K3L6 的模组校准数据。可能需要在 `cam_cal_list.c` 给 `S5K3L6_SENSOR_ID` 加对项（参考 `work/camera_research/sources/nokia_es2/cam_cal_list.c` 的 `{0x30c6, 0xA0, CMD_AUTO, cam_cal_check_mtk_cid}` 或对应 EEPROM 地址/类型），或修 `CONFIG_CUSTOM_KERNEL_CAM_CAL_DRV`/驱动选择。对焦/画质会受影响，但不一定阻止出图。
3. **历史 tombstone**：`work/camera_compat/tombstone_41.txt`（sGetMemory 崩，已修）、`tombstone_42.txt`（cameraserver 连带 abort）、新 `tombstone_43.txt`（当前阻塞）、`tombstone_44.txt`（cameraserver DEAD_OBJECT）。
4. **systemfix 未同步**：包装库与 `camera.mt8173_real.so` 的改动目前只在设备上，`systemfix/` 还是旧 7.0 `camera.mt8173.so`（46684B）+ manifest 一行。修好相机后必须：
   - `systemfix/files/vendor/lib/hw/camera.mt8173_real.so` = 原 7.0 库（46684B md5 `7d1a50cae7e8e8403da4b242e0282872`）
   - `systemfix/files/vendor/lib/hw/camera.mt8173.so` = 包装库
   - 更新 `systemfix/manifest.txt` 对应两行（新增 real 行、改 wrapper 行 md5/size）
   - `python scripts/pack_systemfix.py --verify` 与 `--pack`
   - 提交 GitHub（用 `work/camera_compat/gh_commit_files.py <msgfile> <files...>`，注意它只支持新增/修改，不支持删除；参考 `work/ql_gh_commit.py` 里手工构建 tree 删除 blob 的方式）
5. **测试录像/APK 注意事项**：`com.android.camera2` 是 Snap camera，无 LAUNCHER activity；只能用 `am start -a android.media.action.STILL_IMAGE_CAMERA` 启动（Activity 是 `com.android.camera.CameraActivity`）。界面快门的 `content-desc="Shutter"`，尺寸 1536×2048，中心约 `(768,1868)`。拍照输出目录 `/data/media/0/DCIM/Camera/`（需 root 读；目前里面只有旧的 `P1170221.MP4`，还没有新 JPG）。

---

## 5. 关键文件索引

```
s3pro-kernel/
├─ HANDOFF_CAMERA_FIX.md              ← 本文档
├─ HANDOFF_QLVOICE_MIC.md / HANDOFF_QLVOICE_MIC_LIMITATIONS.md   （旧任务交接，勿动）
├─ scripts/
│  ├─ build.sh                         （已有 CAMERA_FIX 接入；查 patch_camera 调用与配置校验）
│  ├─ patch_camera.py                  （安装相机驱动/头文件/覆盖 mt_cam.c/改 .config）
├─ kernel-patches/camera/              （s5k3l6/sp2509/gc2375/fp5510af/cam_cal_inc/mt_cam_h3000s.c）
├─ systemfix/
│  ├─ manifest.txt                     （已含 provider rc/libcam_compat/libimageio 等；含旧 camera.mt8173.so）
│  ├─ files/vendor/lib/hw/camera.mt8173.so   （旧 7.0 库，尚未替换为包装库）
│  ├─ files/vendor/lib/libcam_compat.so       （shim，已部署）
│  └─ files/vendor/etc/init/android.hardware.camera.provider@2.4-service.rc
└─ work/
   ├─ flash_cam2/                      （当前已刷内核构建产物 boot.img / Image.gz / build.log）
   ├─ camera_compat/
   │  ├─ build/camera_wrap.c           （HAL 包装库源码，已能编译）
   │  ├─ build/camera.mt8173.so        （当前部署的包装库，7820B）
   │  ├─ device_syslib/libdl.so,libc.so（从设备拉的系统库，链接用）
   │  ├─ device_vendor/                （从设备拉的所有 32 位相机库，含 libcam.client.so 等）
   │  ├─ device_lib/, device_lib64/    （设备系统库副本/分析用）
   │  ├─ tombstone_41/42/43/44.txt     （崩溃证据）
   │  ├─ device_capture1_logcat.txt / device_camlog1.txt / device_camlog2.txt / device_dmesg1.txt / device_dmesg2.txt
   │  ├─ hw_camera.h / hw_camera_common.h / hw_hardware.h / hw_camera_7.0.h（解析所用头文件）
   │  ├─ CameraDevice_8.1.ref / CameraHardwareInterface_7.0.ref（AOSP 源码参考）
   │  ├─ ci_commit.txt / ci_run.txt / gh_commit_files.py / dispatch_ci.py / ci_wait.py / get_artifact.py / elf_analyze.py
   ├─ camera_research/                 （7.0 原厂源码、各 donor 驱动源码、EEBBK 头文件/参考 DTS）
   ├─ camera_reports/RESEARCH_CAMERA_KERNEL_DRIVERS.md
   ├─ camera_reports/COMPAT_ANDROID81.md
   └─ camera_fix_700/                  （用户提供的 7.0 相机恢复包解压）
```

设备当前关键路径：
- 当前内核：已刷 `work/flash_cam2/boot.img`
- `/system/vendor/lib/hw/camera.mt8173.so`（包装库，7820B）
- `/system/vendor/lib/hw/camera.mt8173_real.so`（原 7.0 库，46684B）
- 备份：`/data/local/tmp/camwrap_backup/camera.mt8173.so`、`/data/local/tmp/boot_cam1.img`、`/data/local/tmp/boot_cam2.img`、`/data/local/tmp/boot_ql16.img`
- 相机库来源 zip：`C:\Users\momei\Downloads\H3000S_camera_fix_recovery.zip`

---

## 6. 常用操作（可直接复制）

### 6.1 adb 辅助（Python）
```python
import subprocess, time
adb = r'C:\Program Files (x86)\搞机助手\adb.exe'
def run(*a, t=90):
    r = subprocess.run([adb]+list(a), capture_output=True, text=True, timeout=t)
    return (r.stdout+r.stderr).strip()
def sh(c, t=90): return run('shell', c, t=t)
run('root'); time.sleep(1); run('wait-for-device')
```

### 6.2 部署包装库到设备（当前已部署；重刷/迭代时用）
```python
sh('mount -o rw,remount /system')
run('push', r'systemfix/files/vendor/lib/hw/camera.mt8173.so', '/system/vendor/lib/hw/camera.mt8173_real.so')  # 仅首次/回滚后
run('push', r'work/camera_compat/build/camera.mt8173.so', '/system/vendor/lib/hw/camera.mt8173.so')
sh('chown 0:0 /system/vendor/lib/hw/camera.mt8173.so /system/vendor/lib/hw/camera.mt8173_real.so; chmod 644 /system/vendor/lib/hw/camera.mt8173*.so; restorecon /system/vendor/lib/hw/camera.mt8173*.so')
sh('setprop ctl.stop camera-provider-2-4; setprop ctl.stop cameraserver; sleep 1; logcat -c; setprop ctl.start camera-provider-2-4; sleep 2; setprop ctl.start cameraserver; sleep 3')
sh('getprop init.svc.camera-provider-2-4; getprop init.svc.cameraserver')
sh('dumpsys media.camera | head -15')
```
> 注意：`mount -o ro,remount /system` 在这台设备上会报 busy 且保持 rw，无需处理；改完文件后 `sync` 即可。

### 6.3 启动相机并取快门
```python
sh('am force-stop com.android.camera2; input keyevent 224; input keyevent 82; sleep 1; input keyevent 3; sleep 1; logcat -c')
sh('am start -a android.media.action.STILL_IMAGE_CAMERA')
time.sleep(5)
# 若 UI 有 "Shutter" 节点：
sh('uiautomator dump /sdcard/ui.xml >/dev/null 2>&1; cat /sdcard/ui.xml')  # 找 content-desc="Shutter"
sh('input tap 768 1868')
time.sleep(4)
sh('ls -lt /data/media/0/DCIM/Camera/ | head -5')
```

### 6.4 抓证据
```python
sh('ls -lt /data/tombstones/ | head -4')
open('work/camera_compat/device_camlogN.txt','w',encoding='utf-8').write(sh('logcat -d'))
open('work/camera_compat/device_dmesgN.txt','w',encoding='utf-8').write(sh('dmesg'))
```

### 6.5 提交仓库（本地无 .git）
```bash
PY=/c/Users/momei/.workbuddy/binaries/python/versions/3.13.12/python
# 写 msg 到文件，然后：
"$PY" work/camera_compat/gh_commit_files.py work/camera_compat/msgX.txt <相对路径...>
# 触发构建/等待/取产物：
no_proxy='*' "$PY" work/camera_compat/dispatch_ci.py
no_proxy='*' "$PY" work/camera_compat/ci_wait.py ci_buildN.log
no_proxy='*' "$PY" work/camera_compat/get_artifact.py work/flash_cam3
# 注意 dispatch_ci.py 会写入 work/camera_compat/ci_commit.txt（由 gh_commit_files.py 更新）
```

### 6.6 回滚
- 回滚内核：`dd if=/data/local/tmp/boot_cam1.img of=/dev/block/mmcblk0p7 bs=4096`（或 `boot_ql16.img` 回旧无相机内核），`sync` 后 `reboot`。
- 回滚 HAL：把 `/data/local/tmp/camwrap_backup/camera.mt8173.so` 推回 `/system/vendor/lib/hw/camera.mt8173.so`，删除 `camera.mt8173_real.so`，`restorecon`，重启 provider。注意把 `systemfix` 也恢复同步。

---

## 7. 最近的实验步骤（接手可直接从第 3 步开始）

1. 内核驱动编译通过并刷机：主摄识别成功（见 §2.1）。
2. 首次启动相机 App → `tombstone_41`（`sGetMemory user=NULL`）。
3. 分析根因 → 编写并部署 HAL 包装库 → 服务正常加载 → 再次启动相机 App → 进入 `startPreview` 后 `tombstone_43`（`StreamImgBuf` 空函数指针）。
4. **下一步（你现在的位置）**：定位 `StreamImgBuf::StreamImgBuf+104` 调用 `[r5-0x24]` 为空的根因并修复；可能需要包装/替换 `preview_stream_ops` 的 `dequeue_buffer` 返回的 buffer handle 形态，或修正 `env`/对象布局。

---

## 8. 验收清单（修好后必须做）

- [ ] 打开 `com.android.camera2` 预览不崩溃，`dumpsys media.camera` 无 error trace；logcat 无 `sGetMemory`/`StreamImgBuf` Fatal signal。
- [ ] 实际按下快门生成 JPG 到 `/data/media/0/DCIM/Camera/`，拉回本地用 Python 检查非空、分辨率（应约 4208×3120）、亮度/非纯黑（可检查 JPEG 尺寸 + 均值）。
- [ ] 冷重启（`adb reboot`）后再复测一次。
- [ ] 检查副摄/第二相机（SP2509）是否应出现；如应出现则修 `kdSetDriver` 探测失败。
- [ ] CAM_CAL/EEPROM 校准读取成功（无 `ERR_NO_SHADING`），对焦可用（AF 日志）。
- [ ] `systemfix/manifest.txt` 与 `out/s3pro-systemfix.zip` 重新打包、`--verify` 通过；提交 GitHub；写 `work/camera_reports/REPORT_CAMERA_FIX.md` 并更新本交接文档状态。
