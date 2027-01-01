# systemfix/ —— 系统层修复的"事实来源"

这个目录是整个系统层修复的**唯一事实来源**。重刷 ROM 之后，
只要有这个目录，就能重新生成一模一样的修复包。

```
systemfix/
├── README.md        本文件（格式说明）
├── manifest.txt     要下发哪些文件（权限/大小/MD5/路径）
├── props.txt        要改哪些属性（文件/键/值）
└── files/           实际文件，按 /system 的目录结构存放
    ├── build.prop          ← 注意：这里不需要，属性走 props.txt
    ├── etc/timesync.sh
    └── vendor/lib/...
```

---

## manifest.txt 格式

一行一条，`#` 开头是注释：

```
<权限> <字节数> <MD5> <相对 /system 的路径>
```

示例：

```
755 944 bd18abc35b5ccb6b0aee44bdf68bec37 etc/timesync.sh
644 211452 <32 位 md5>  vendor/lib/libstagefrighthw.so
```

要点：

- **权限是八进制**：普通库 `644`，`bin/hw` 下的可执行服务 `755`。
  脚本按 `int(mode, 8)` 解析——如果当十进制会得到错误的 `chmod`。
- **MD5 必须是 32 位小写十六进制**。打包时会逐字节校验，不一致就拒绝打包。
- **路径相对 `/system`**：`vendor/lib/x.so` 表示 `/system/vendor/lib/x.so`。
  注意本机 `/vendor` 是 `/system/vendor` 的符号链接，两种写法等价，
  但清单统一用 `/system` 视角。
- 文件必须真实存在于 `files/<同样的路径>`，否则 `--pack` 报错。

## props.txt 格式

```
<属性文件相对 /system 的路径> <键> <值>
```

示例：

```
build.prop ro.build.fingerprint EEBBK/lineage_h3000s/h3000s:8.1.0/...:userdebug/test-keys
build.prop qemu.hw.mainkeys 1
```

要点：

- 第一列**不加** `system/` 前缀：`/system/build.prop` 就写 `build.prop`。
- 值里可以包含 `/` 和 `:`（安装脚本用 `|` 作 sed 分隔符），不能包含空格。
- 键已存在则替换全部同名行；不存在则追加。其余属性一律不动。

---

## 怎么维护

```bash
# 从设备重新采集清单里的文件（会覆盖 files/）
python scripts/pack_systemfix.py --stage --adb <adb路径>

# 校验 files/ 与 manifest 是否一致
python scripts/pack_systemfix.py --verify

# 生成 TWRP 可刷包
python scripts/pack_systemfix.py --pack
```

**纪律**：只把"已在设备上验证可用"的文件加进清单。
清单是唯一事实来源，多一个错文件就可能让下次刷机开不了机。

详见 `docs/固化成包.md`。

---

## QuickLogic 内置麦克风修复链（2026-12-30）

32 位 audio HAL 链路（与清单中原有的 64 位 `vendor/lib64/hw/audio.primary.mt8173.so` 不是同一文件）：

- `vendor/lib/hw/audio.primary.mt8173.so`：HAL wrapper（12848B，转发到原厂 HAL 并调用 `libqlvoicecontrol.so`）
- `vendor/lib/hw/audio.primary.mt8173_hw.so`：重命名保存的原厂 32 位 HAL
- `lib/libqlvoicecontrol.so`：wrapper 硬编码依赖的 QuickLogic 语音库
- `etc/init/audioserver.rc`：给 audioserver 增加 `input` 组
- `etc/init/qlvoice.rc` + `bin/qlvoice-fw.sh`（755，`root:shell`）：开机固件下载重试、`/dev/input/eventN` chown root:audio + chmod 0660（HAL 与 audioserver 主组均为 audio(1005)，无需再放宽到 0666）、重启 audioserver
- `audio_effects.conf`（`etc/` 与 `vendor/etc/`）：**已恢复原厂，不在 systemfix 内**；`pre_processing`/AEC/NS/AGC 未启用（尝试启用会触发 Android 8.1 `AudioPolicyEffects::loadInputEffectConfigurations` 空指针，非麦克风所需）。

依赖内核侧 `ql_voice` + QLSPI 中断确认修复（`OPT_DIS_CLR_INT_STS` 取消、`clear_intr_sts_s3()` 恢复、threaded IRQ），见 `HANDOFF_QLVOICE_MIC.md` 与 `work/ql_mic_reports/`。

## WebView 系统化为系统 app（2027-01-01）

- 设备路径：`/system/app/webview/webview.apk`（644 root:root，`com.google.android.webview` 131.0.6778.200，237775323B，MD5 `d0eddcef2f76e8d9dbabcf9a6eb37e4c`）；对齐小米平板3 cappu LOS 15.1 参考 ROM 的 `/system/app/webview/webview.apk` 布局。
- 所需库（均已在 `/system`，**不能放 `/vendor`**，Android 8.1 VNDK 禁止 framework 加载 vendor 非 SP-HAL 库）：
  - `/system/lib/libwebviewchromium_loader.so`、`/system/lib64/libwebviewchromium_loader.so`（framework 地址预留 + RELRO）
  - `/system/lib/libwebviewchromium_plat_support.so`、`/system/lib64/libwebviewchromium_plat_support.so`（provider glue 层）
  - `libwebviewchromium.so`（32/64 两套）内嵌在 APK `lib/armeabi-v7a/` 与 `lib/arm64-v8a/`，`extractNativeLibs=false` 直接从 APK 加载；RELRO 由 `shared_relro` 域生成于 `/data/misc/shared_relro/`。
  - `/system/etc/permissions/android.software.webview.xml` 已存在。
- manifest 行：`644 237775323 d0eddcef2f76e8d9dbabcf9a6eb37e4c app/webview/webview.apk`。
- **仓库限制**：APK 237,775,323 B 超过 GitHub Git Data API 100MB blob 上限，因此该 APK 未提交进 git 树，远端 `manifest.txt` 也未加入此行（保证远端树 `--verify` 仍通过）；本地 `systemfix/files/app/webview/webview.apk` 与本地 `manifest.txt` 已包含它，`out/s3pro-systemfix.zip`（111.2MB）自检通过。重刷 ROM 后从设备旧 `/data/app/com.google.android.webview-*/base.apk` 或参考 ROM 提取同 MD5 APK 放回 `systemfix/files/app/webview/webview.apk` 并追加该 manifest 行即可。详见 `work/webview/ANALYSIS_WEBVIEW_SYSTEM.md`。

## SensorService 偶发 poll 错误防崩溃补丁（2027-01-01）

`lib64/libsensorservice.so`：把 `SensorService::threadLoop` @`0x1e380` 的 `bl abort@plt` 改为 `b 0x1dc84`（跳回 poll 循环）。MTK 传感器 HAL 在 wake pipe 被信号打断时会返回 `-EINTR`，Android 8.1 原生 SensorService 会因此 abort 整个 system_server（哔哩哔哩等 App 启动订阅传感器时触发）；此补丁让它只记录错误并重试，传感器与相机功能不变。详见 `work/camera_reports/REPORT_BILIBILI_SENSOR_CRASH_FIX.md`。

---

## LineageOS Recorder（2026-12-31 系统化）

- `app/LineageRecorder/LineageRecorder.apk`：LineageOS Recorder 8.1.0（`org.lineageos.recorder`，versionCode 27，1,336,469B，MD5 `4d64762d1346ffc5bc43c7bb41622378`）。
- 原来以用户应用装在 `/data/app/org.lineageos.recorder-.../base.apk`；从设备原样拉取后放进 systemfix 作为 `/system/app/LineageRecorder/LineageRecorder.apk`（644，root:root）预装。
- 固化后 `pm path org.lineageos.recorder` 应显示 `/system/app/LineageRecorder/LineageRecorder.apk`，`dumpsys package` 的 pkgFlags 应含 `SYSTEM`。
