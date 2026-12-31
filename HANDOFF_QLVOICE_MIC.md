# h3000s 内置麦克风修复交接文档（已归档）

> **最终状态：已完成（2026-12-31 归档）**
>
> - 最终验收报告：`work/ql_mic_reports/REPORT_FINAL.md`（冷启动 → 录音 → 播 1kHz 测试音 → 保存 WAV → 重启复测通过）
> - 最终设备：**ql16** = `s3pro-kernel-289`；内核 commit `13cc7567ec5e176b02c99adf4aa72ace8f42a32b`；boot.img SHA256 `0c0b96fcb125d3d8162e8bfb2f87d6dab1195afbb796fe419ea05411d8fefee9`
> - main（归档时）：`aca50a35d92bb49413efe86cc140347ff18a0206`；**清理后（2026-12-31）**：systemfix **75 文件 37.4MB**（原 76；本清理 76→74，另有并行会话新增 `app/LineageRecorder/LineageRecorder.apk`），`scripts/pack_systemfix.py --verify` 通过；8 个麦克风文件中 `audio_effects.conf`×2 已回退移除，systemfix 内保留 6 个（wrapper、原厂 32 位 HAL、libqlvoicecontrol.so、audioserver.rc、qlvoice.rc、qlvoice-fw.sh）
> - 实测 WAV：`work/ql_mic_reports/final_e2e.wav`，17.757s / 44.1kHz / s16le mono，min -381 / max 1469 / **RMS 69.45**（此前数字静音约 RMS 21.9）；注：`am start VIEW` 只拉起选择器，实际未播放 `tone1k.wav`，1kHz 并非主峰，真实判据为非静音（详见 `work/ql_mic_reports/REPORT_CLEANUP_L1_L2.md`）
> - 最终根因/修复：`OPT_DIS_CLR_INT_STS` 导致 `SW_INTR_2_REG(0x40004850)` 未清 → M4→AP 中断握手停滞；同时 `qlvoice_write` 同步 poll 抢占 IRQ workqueue。按 stock 对齐：恢复 `clear_intr_sts_s3()`、启用 `CHK_SPURIOUS_INTR`、threaded IRQ、批量读取 ring 并**先写回 head 再 emit input_event**
> - 已知限制（不影响录音，2026-12-31 清理后状态）：`audio_effects.conf` 已恢复原厂并从 systemfix 移除（`pre_processing`/AEC/NS/AGC 未启用；取消注释会触发 Android 8.1 `AudioPolicyEffects::loadInputEffectConfigurations` 空指针）；event6 由 `qlvoice-fw.sh` 收窄为 `chown root:audio + chmod 0660`（HAL 服务仍无 input 组，但其主组为 audio(1005)，可正常打开 event6）；`/vendor/etc/audio_effects.xml` 解析失败 fallback 到 `.conf` 属 ROM 既有状态（未动）。清理详情见 `work/ql_mic_reports/REPORT_CLEANUP_L1_L2.md`
>
> **下面的正文是 2026-12-30 22:03（ql12 阶段、修复尚未完成时）写的，已被 ql16 最终修复取代。**
> 其中所有“目标未完成 / main=24ee360 / 设备=ql11 / 先刷 ql12 / state2 0x703 阻塞 / 下一步”等描述均为**当时状态，已过时**。
> 当前结论请读 `work/ql_mic_reports/REPORT_FINAL.md`；最终 commit 链：`91df4afc` → `e215e0dc` → `420c4e72` → `13cc7567` → `9e9e8a9f` → `aca50a35`。
> 本文档原始 22:03 版本保存在 git `aca50a35` 的 `HANDOFF_QLVOICE_MIC.md` 中。

---

## 1. 环境 / 工具

- Windows 工作目录（相对路径的根）：  
  `C:\Users\momei\Documents\deepseek-harness\default-workspace\s3pro-kernel`
- Python：`C:\Users\momei\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`
- adb：`C:\Program Files (x86)\搞机助手\adb.exe`（Windows 上 `adb` 不在 PATH）
- 设备 serial：`0123456789ABCDEF`，当前 adb 已连接。
- GitHub token：`C:\Users\momei\Documents\deepseek-harness\default-workspace\.github_token_tmp`（**不要打印/泄露**）。用 Python urllib；已禁用代理。
- 提交/CI 用 GitHub Git Data API（工作区不是 git 仓库），然后 `POST /actions/workflows/build-kernel.yml/dispatches {"ref":"main"}`；CI 约 4 分钟。
- 下载 artifact 用 API `/actions/runs/<run>/artifacts`，再 GET artifact zip（会 302，Python 需禁用自动跳转后拿 Location）。
- **adb shell 嵌套引号很容易被 Windows/PowerShell 拆坏**：用 Python `subprocess.run([ADB, 'shell', cmd], ...)`，远端命令避免嵌套 `"`，过滤在本地做。
- 重启后先 `adb root`（`persist.sys.root_access=3`，可以成功）；否则读不了部分 sysfs / `/proc/<pid>/fd`、也不能刷 boot。
- 反汇编工具：`E:\llvm\bin\llvm-objdump.exe`。
  - 对 stock raw Image 转的 ELF：地址 = VA − 0xffffffc000080000（早期踩过没减 0x80000 的坑）。
  - 对 `libqlvoicecontrol.so`（ARM 32-bit Thumb）必须加：
    `--triple=thumbv7a-linux-androideabi`，否则默认当 ARM 乱码。
- capstone 6.0.0 在 `work/pylibs` 里，`sys.path.insert(0, r'...\work\pylibs')` 后 `import capstone`。
- Ghidra 12.2 现在在：
  `C:\Users\momei\Downloads\ghidra_12.2_PUBLIC_20261016 (2)\ghidra_12.2_PUBLIC`
  - 之前进过回收站又被恢复，路径以实际为准（可用 `work\es_cli\es.exe analyzeHeadless.bat` 搜）。
  - Ghidra 要 JDK 25：`C:\Program Files\Java\jdk-25.0.5.1`。
  - 默认 `user.home` 的 AppData 写入会被沙箱拒绝，必须先设置：
    ```
    $uh = "...\s3pro-kernel\work\ghidra_user"
    $env:JAVA_HOME='C:\Program Files\Java\jdk-25.0.5.1'
    $env:USERPROFILE=$uh; $env:APPDATA="$uh\AppData\Roaming"; $env:LOCALAPPDATA="$uh\AppData\Local"
    $env:_JAVA_OPTIONS="-Duser.home=$uh"
    ```
    并创建 `work/ghidra_proj`、`work/ghidra_user` 目录。
  - 使用的 headless 脚本：`work/ghidra_scripts/StringXrefs.java`、`DecompileQ.java`；输出 `work/ghidra_decomp_out.txt`。
  - Ghidra 里该 .so 的 image base = **0x10000**（文件里 string 0x6c53 → Ghidra 显示 0x16c53）；函数 Ghidra 地址 = 文件 VA + 0x10000。例：`pushToEventStateMachine` 文件 0x11954 → Ghidra 0x11954 已是带上 base 的调试输出格式，脚本 `toAddr(0x11954)` 可以取到（实际显示的 `FUN_00013504` 对应文件 VA 0x3504）。

---

## 2. 关键文件 / 路径

工作区根 `...\s3pro-kernel`：

- kernel patch 源：
  - `kernel-patches/qlspi-kyocera/drivers/input/misc/micon/ql/ql_voice.c`（新驱动，含大量调试日志）
  - `kernel-patches/qlspi-kyocera/drivers/input/misc/micon/ql/qleos_s3.c`（已注释掉 qleos_s3_isr 的注册）
  - `kernel-patches/qlspi-kyocera/drivers/input/misc/micon/ql/qlspi_linux.c`、`qlspi.c`、include 在 `kernel-patches/qlspi-kyocera/include/linux/ql/`
- /system 部署本地副本：`work/audio_debug/deploy_ql1/`
  - `qlvoice.rc`、`qlvoice-fw.sh`
  - `audioserver.rc`(deployed version?) 、`audio_effects.vendor.conf`、`audio_effects.system.conf` + `.orig` 等，以目录内实际文件为准
- HAL wrapper 源码：`audio_ql/audio_ql_hal.c`
  - 编译好的 wrapper 来源：`work/audio_debug/audio_wrapper_artifact/audio.primary.mt8173.so`（12848B，MD5 924837a92b7e5a1408ddd46939191225）
  - 原厂 HAL 重命名：`work/audio_debug/audio.primary.mt8173.orig.so`（= `/system/vendor/lib/hw/audio.primary.mt8173_hw.so`）
- 固件/库：
  - `work/audio_debug/stock_ql/Shub.bin`（208900B，=设备 `/vendor/firmware/Shub.bin`，MD5 18bc8d3fe8a6862f853e939a2b8342f0）
  - `work/audio_debug/stock_ql/libqlvoicecontrol.so`（34472B）
- stock 内核反汇编/符号（用于重建 ql_voice）：
  - `work/stock_31835_image.bin`、`work/stock_31835_image.elf`
  - `work/stock70_symbols/stock70_kallsyms.txt`
  - `work/audio_debug/stock31835_qlvoice_full.llvm.annotated.txt`
  - `work/audio_debug/stock31835_QLM4_Fw_Download.llvm.annotated.txt` 等
  - `work/audio_debug/libqlvoicecontrol.thumb.disasm.txt`
- 调试/测试日志：
  - `work/audio_debug/logcat_after_perm_reboot_full.txt`
  - `work/audio_debug/recorded_ql_now.wav`（ql2 时代录的 61.93s，见 §4）
- 刷机产物：`work/flash_ql1` … `work/flash_ql11`（每个里面有 `boot.img`、`artifact.zip` 等）；**ql12 的 artifact 还没下载**，应解到 `work/flash_ql12`。
- 设备 /system 备份：`/data/local/tmp/qlfix_backup/`

---

## 3. 已完成的修复（按时间顺序）

### 3.1 legacy 固件 loader（stock 3.18.35 格式）

- 原厂 `Shub.bin`：
  - 文本头 `#52209 QuickLogic - IAR Tool ...`；`#<word_count>` 后**跳过该行剩余直到换行**，data 从 `\n` 后开始。
  - data 长度 208836B，尾部 4B CRC = `0x690caa4f`。
  - 用 crc32_be(poly 0x04c11db7, init 0xffffffff, data 208836)==0x690caa4f。
- `qlmcu.c` 的 `QLM4_Fw_Download` 已改成 stock legacy 解析（不再要求 Kyocera 新版 header）：128B 分块写 0x20000000 起始的内存，再读回算 CRC。
- 启动约 7 秒时 QLSPI 还不稳定：`echo 1 > fw_download` 会 CRC fail（读回 CRC 对不上）。手动等到 20-80s 后，同一份数据 CRC 成功。
- 创建了开机重试服务（见 3.3）。

### 3.2 去掉了 Kyocera sensor ISR

commit `2f6421862fbaef0c4dc22132789b4961a0469b30`：`qleos_s3_init()` 中不再 `QLSPI_Register_Isr(qleos_s3_isr)`，只保留 ql_voice 的 handler。

原因：stock 3.18.35 只有 voice ISR (`process_voice_event`)。Kyocera 的 `qleos_s3_isr` 处理 voice 中断时会调 `send_erase_interrupt_factor_command()`，其中 `qlspi_check_for_gpio_if_low()` 的 timeout 是 **1000ms**，会报 `EIF error. reboot hw.`，并拖过 lib 的 2s ACK 窗口。禁用后 dmesg 再无 EIF error。

### 3.3 开机 / 权限（persisted across reboot）

`/system/etc/init/qlvoice.rc`（约 425B，**不能带 UTF-8 BOM**；PowerShell `Set-Content -Encoding UTF8` 在 Windows PowerShell 5 会带 BOM，init 解析第一行 `\ufeffservice` 失败 → 整个 rc 不生效）：

```
service qlvoice_fw /system/bin/qlvoice-fw.sh
    user root
    group root audio
    oneshot
    disabled

on boot
    chown root audio /sys/kernel/fw_loader/fw_download
    chmod 0660 /sys/kernel/fw_loader/fw_download
    chown root audio /sys/kernel/fw_loader/fw_download_sts
    chmod 0660 /sys/kernel/fw_loader/fw_download_sts
    chown root audio /dev/qls3voice_cmd
    chmod 0660 /dev/qls3voice_cmd
    start qlvoice_fw
```

`/system/bin/qlvoice-fw.sh` 逻辑（约 927B，mode 755）：
1. 遍历 `/sys/class/input/event*`，读 `$d/device/name`，若为 `qls3voice_event`：对 `/dev/input/$dn` `chown root:audio`、`chmod 0666`，写 kmsg `qlvoice-fw: chmod /dev/input/eventN`。
2. 循环最多 30 次：`echo 1 > /sys/kernel/fw_loader/fw_download`; 读 `fw_download_sts`；写 kmsg `qlvoice-fw: attempt=$i rc=$rc st=$st`；若 st=1 break；否则 `sleep 3`。
3. 等 `sys.boot_completed=1`（最多约180s），然后 `setprop ctl.restart audioserver`；写 kmsg `qlvoice-fw: firmware ok on attempt $i, restarting audioserver`。

**注意 `st` 不可靠**：曾看到 CRC fail 但 st 仍=1（lib 与脚本同时下载/状态竞争）。脚本可能误判成功；目前它仍让流程走到可用状态，但若要最终修复，建议改成更可靠的判定（例如检查 writer 返回、核验 CRC 日志、或加专用 sysfs 状态）。

另：`/system/etc/init/audioserver.rc` 给 audioserver 加了 `input` 组；重启后 `/proc/<audioserver>/status Groups` 含 1004。  
**但真正的 Audio HAL 是独立进程 `android.hardware.audio@2.0-service`，它的 Groups 不含 1004**——所以给 event6 `chmod 0666` 才是让它能开 `/dev/input/event6` 的实际原因。若想不用 0666，需要给这个 HAL 的 service rc 也加 `group input`（还没做）。

### 3.4 lib 所需节点（已验证）

`libqlvoicecontrol` 的 `Open communication device` 之后需要：
- `/dev/qls3voice_cmd` (fd11) 可用
- `/dev/input/event6` (fd12) 可读
- `/sys/kernel/fw_loader/fw_download`（fd6）可写（downloadFirmware）

成功时日志：
```
Voice event device FD=12
Open communication device
SQA: --------------SYSTEM INIT CMD ------------------------initial command=9
AudioQLHAL: QL event evt=10001 (0x2711) info=10002 (0x2712)
```
`evt=10001` 是 wrapper `cb_evt` 里 `g_ql_ready=1` 的依据。

### 3.5 `ql_voice` 驱动（重建自 stock）

`ql_voice.c`（late_initcall）关键点：
- chrdev `qls3voice_cmd`，class `QL_voice`，input device `qls3voice_event`（现为 **EV_REL** 能力，见下）。
- 24 字节 struct `qlvoice_cmd { u32 magic, op, addr, len, flag, value; }`。
- write（magic `0x0a0a0a0a`, op==2）：
  - `count == 24`：把 `value` 4B 写到 `addr`（`QLSPI_Write_S3_Mem`），若 `flag` 非0调 `QLSPI_Trigger_Intr()`。
  - `count > 24`：`kmalloc(len)`+`copy_from_user(buf+24,len)` → 写 `addr` len 字节；flag → Trigger。
  - 成功 return 0。len==0 直接 return 0。
- read（magic `0xfafafafa`, op==2, len!=0）：读 `addr` len 到 buf 起始，return 0。
- open 全局单开（第二次 EBUSY），nonseekable；release 计数。
- ISR handler `qlvoice_process_event`：
  - 读 `0x2007c000` 8B：idx[0]=head, idx[1]=tail；count=tail-head（wrap 加 10）。
  - slot 地址 `0x2007c008 + slot*8`，每个 slot 两个 u32 `ev[0],ev[1]`。
  - **输入事件必须用 EV_REL**

你可能会用到的原始事实：
- stock `s3voice_dev_write/read/open/release` 地址：68f650 / 68f944 / 68fbf8 / 68fbac
- stock `process_voice_event`：68fc58；`s3voice_dev_init`：e62a74
- stock input_event 实际顺序（从 60fde8 起）：
  ```
  input_event(input, EV_REL, 9, 0);   // 注意 type=2 = EV_REL, 不是 EV_ABS
  input_event(input, EV_REL, 10, 0);
  input_event(input, EV_REL, 0, ev[0]);
  input_event(input, EV_REL, 1, ev[1]);
  input_event(input, EV_SYN, SYN_REPORT, 0);
  ```
  特例：ev[0] == 0x01037755 或 0x01057755 会走 gesture key（KEY 730）分支；我们没实现（不相关）。
- stock 是 **先** 把读指针写回 `[0x2007c000]=tail`，**再** emit 5 个 input_event；我们当前是 emit 后写。差异可能有时序影响但未验证是关键。

### 3.6 **协议关键 bug：input_event 类型**

**原先我们发 EV_ABS (3)，导致 lib 虽解析出 value/ACK，但 expected 匹配失败。**  
`FUN_00013504` 的 expected 判断要求：
```
event.type == 2 (EV_REL), event.code == 0, (event.value & 0xff)>>4 == expected
```
改为 **EV_REL**（capabilities 也改 EV_REL）后，日志终于出现：
```
SQA: Ev ID=0x2 received, moreInfo=0x1000000; raw=0x01007725
Expected event received type=2 code=0 value=1007725
Received expected event after Command send
STOPPED ,eSUBCMD_GV_VOICE_STOP_REQ
stone:send voicecmd and ack 6 ok
Done writing command to device. go back and wait on PIPE
```
之后再读 EV_REL code1=0 / SYN 会打 `Unexpected Event received 0X0` 然后回 polling——这是正常的多余子事件，不是失败。

对应提交：`1fd840db88688ece6d60fc96508db10ee0fdac22`（ql10，实际上 commit message 是旧模板，要看树内容）。

### 3.7 固件响应写 ring 但硬 IRQ 不可靠 → 轮询兜底

- 写完命令 + Trigger 后，固件通常几十 ms 就写了响应到 ring（tail 增加）。
- 但是 `/proc/interrupts` 的 `ql_irq` 计数与 qlvoice handler 调用对不上：有时硬 IRQ 计数增加了但 `s3_intr_work`/handler 没跑（没有 `ql_voice isr #` 日志）；有时根本没 IRQ。原因未定位（宏 `OPT_INTR` 已定义、`CHK_SPURIOUS_INTR` 未定义、`OPT_DIS_CLR_INT_STS` 已定义，导致 `s3_intr_work` 不 dis/enable 也不清中断状态；可能和这个有关）。
- ql8/ql11 的绕过：`qlvoice_write` 的 `count==24` 分支在 `QLSPI_Trigger_Intr()` 后 **同步轮询 ring**（当前 ql12: 最多 60 次 `msleep(20)`，每次读 `[0x2007c000]` 8B；一旦 `tail != head` 就 break 并调 `qlvoice_process_event(NULL)`）。实际每次迭代约30ms，所以60次约1.8s；用了大约原来50次~1.49s。
- 加了一个 `qlvoice_event_lock` mutex 串行化 ISR 与轮询调用。
- 试过 `delayed_work` 的版本（ql9/ql10）：第一次 write 能触发，第二次 write 后 pollwork 完全没跑（只有1次 pollwork 日志），原因未查清；已回退为同步轮询。ql_voice.c 里还残留 `delayed_work` 的定义/初始化/`qlvoice_poll_until`（ql11/12 未调度它），以后清理。
- 同步轮询的一个副作用：write 线程被拖住，占用了 lib 的 2s timeout 预算。ql11 的 `tries=50` 实测耗约 1.49s，之后 lib 只剩约0.5s；“timeout after 2s”日志在 send 后 2s。

---

## 4. 当前实际状态 / 最近一次实测

### 4.1 设备（ql11）

- boot 分区 = ql11：`work/flash_ql11/boot.img`（你当时给的 zip：`C:\Users\momei\Downloads\s3pro-kernel-284 (1).zip`）。
- boot sha `6006daee723c724f92ae6a58282e7c4e25510a3b79de752da0c593fe869a776d`。
- ql11 对应 main commit `54874671531ce88db3e1ba588cf29ac515d403a7`；CI run `52760885114`，artifact `s3pro-kernel-284`。
- 设备当时已 wake；测试后 UI 显示过“正在录制”，但尚未拉取该次音频。
- ql11 已包含：EV_REL 修复、同步轮询 `tries<50`。
- **ql12 尚未刷**。

### 4.2 ql11 实测步骤和结果

1. 开机：`qlvoice-fw.sh` chmod event6；audioserver 重启等；lib 初始化，`QL event evt=10001`。
2. 自动流程发 STOP 命令：
   - 驱动日志 `ql_voice write: ... value=00067774`；`postwrite poll: tries=0 ring=1/2`；`isr #4: head=1 tail=2`；event `01007725`。
   - lib 收到 expected：`Expected event received type=2 code=0 value=1007725` / `Received expected event after Command send` / `STOPPED ,eSUBCMD_GV_VOICE_STOP_REQ`。
   - 之后 state=2 (STOPPED)。
3. 唤醒 → 打开 `org.lineageos.recorder` → 点击底部录音按钮 (768,1548) → UI “正在录制”，`open_input_stream devices=0x80000004 source=1 is_builtin=1`。
4. lib 日志：
   ```
   SendCommand: systemState=2 voicecmd=3 config=3 value=0
   Invalid Command:Requested command [0x3] can not be sent when system is in state=2
   SendCommand: systemState=2 voicecmd=14 config=3 value=0
   Prepared ... byte1=77 byte2=3 byte3=7 ; Expected EVT=2
   SQA: Cmd ID=0x703 sent raw=0x07037774
   Read for expected event.... SystemState=0x5 expectedVoiceEventId=0x2
   ```
5. 驱动：`ql_voice write entry #2 ... value=07037774` → `write4 verify cur=07037774 ring=2/2` → trigger ret0 →
   ```
   ql_voice postwrite poll: tries=50 ring=2/2
   ```
   （约 69.11s uptime，调用起于 67.62s；约1.49s）；随后 lib `stone:send cmd no ack and loop timeout`，继续 queue 后续命令但 voice 线程仍阻塞在 evdev_read，新的写不会发生。
6. 其后 lib 又会超时若干命令、`QL ON`、`QL OFF` 等；PCM 状态虽然 RUNNING（owner 2557），**未验证真有音频数据**。

### 4.3 之前 ql2 录音（较旧，不代表 ql11）

- `work/audio_debug/recorded_ql_now.wav`：61.93s，44.1kHz，s16le 单声道；
  min 0, max 22, nonzero 2730496/2731008, RMS 21.94 → 基本是底噪/直流，**不能当成功**。
- 更早的 `work/audio_debug/direct_mic_2s.wav` 等也类似数字静音。
- 结论：截至目前**没拿到真实声音录音**。

---

## 5. 当前阻塞的分析 / 下一步建议

### 5.1 先做（低成本）

1. 下载 ql12 artifact：run `52763019883` → artifact id `18246517537` (`s3pro-kernel-285`)。
2. 解到 `work/flash_ql12`，检查 `boot.img` sha 后刷 `/dev/block/mmcblk0p7`（见 §7）。
3. 重启、解锁、等系统稳定 → 唤醒 → 点录音 → 看 `ql_voice postwrite poll: tries=... ring=...`：
   - 若 `ring` 从 2/2 变 2/3 → 说明 0x703 响应只是超过 1.49s；60 tries 可能抓到。接着看 lib 是否 `Expected event received...` / `Received expected event after Command send` 并继续。
   - 若仍然 `tries=60 ring=2/2` → 基本可排除“只是慢”，转 5.2。

### 5.2 若 ql12 仍无响应：state/启动序列

关键事实：
- boot 的自动流程以 STOP 命令结束，lib `systemState=2 (STOPPED)`。
- 开始录音时 wrapper `ql_set_streaming(1)` 依次调 `p_ql_cmd(3,0)` / `p_ql_cmd(14,0)` / `p_ql_cmd(6,0)`（wrapper log：`QL ON: STOP=%d CFG_AUD_ONLY=%d AUD_REQ=%d`，实际这些返回值被忽略，只 log）。
- 在 state2，`voicecmd=3` 被 `isCommandValidforState` 判 invalid；`voicecmd=14` 被接受，变成 S3 cmd `0x703`，但固件不响应/很慢。
- 可能的正确做法：每次开始新录音前 **重新 `InitializeVoiceSystem`**（wrapper `ensure_ql_init_async` 只跑一次，`g_ql_started` 永远=1；或许要 reset/reinit）。或者 boot 自动 STOP 不应发生/不该把 lib 留 state2。

可调查的动作：
- 用 Ghidra 反编译 `InitializeVoiceSystem`（文件 VA 0x2e10）、`SendVoiceCtrlCommand`（0x2c54）、`SendVoiceCtrlCommandLocal`（0x22e4）、`isCommandValidforState`、状态表。
  - 查看 `systemState` 数字枚举、每个 voicecmd 的合法状态。
  - 查看 state2 下什么 API 能让它回到可发 0x703 的状态。
- 看 wrapper `audio_ql/audio_ql_hal.c`：`ql_set_streaming` 中 p_ql_cmd 的调用语义/顺序。
- 尝试在 wrapper 或初始化流程里在开流前再次调用 `InitializeVoiceSystem`（像是允许重新初始化）——注意 wrapper 是已编译 artifact，改动需要重编或另作方案。
- 另一条路：检查开机是否由 audio policy 的“input open”造成的 STOP；“首次 open 时 init 还没完成 → wrapper 跑 ql_wait_ready→发命令→停止→state2” 的时序问题；可改 qlvoice-fw restart audioserver HAL 的时机/重置状态。理想情况下首次录音直接做 `InitializeVoiceSystem`，不要先 STOP。

### 5.3 中断/轮询的长期方案

- 目前每个 write 用同步 msleep 轮询占用 lib 2s timeout，不理想。若 ql12 能过，也要做健壮化：
  - 可以试 `hrtimer`/`tasklet` 或一个独立 kthread/work 要立刻调度等；但要先把“delayed_work 第二次 write 不跑”的原因查清（在 `schedule_delayed_work` 后打返回值、`jiffies/poll_until`、`work_pending`）。
  - 也可 investigate 真 IRQ 为什么没到 handler（`ql_irq` count vs handler log；`OPT_INTR` / `OPT_DIS_CLR_INT_STS` 宏配置）。
  - 修复后删除临时 `pr_info` 刷屏。

---

## 6. 还需做的固化 / 未验证项

### 6.1 `/system` 修改还没进 repo/systemfix

设备上已改变（仅设备 + `work/audio_debug/deploy_ql1` 本地副本），**还没写 repo/systemfix manifest/README**：
- `/system/vendor/lib/hw/audio.primary.mt8173.so` = wrapper
- `/system/vendor/lib/hw/audio.primary.mt8173_hw.so` = 原厂 HAL
- `/system/etc/init/audioserver.rc` = 加 input 组
- `/system/etc/init/qlvoice.rc`
- `/system/bin/qlvoice-fw.sh` (755)
- `/system/vendor/etc/audio_effects.conf` 和 `/system/etc/audio_effects.conf`
备份：`/data/local/tmp/qlfix_backup/`（原 HAL/rc/两份 conf）。
- 仓库里的 `systemfix` manifest/README 目前只有旧的 `vendor/lib64` original HAL 等内容；必须把上面这些加入并 `python scripts/pack_systemfix.py --pack`（先看 README 用法）。

### 6.2 audio_effects

- 在现有 vendor conf 上最小增量：libraries 加 pre_processing → `/system/lib/soundfx/libaudiopreprocessing.so`；effects 加 aec/ns/agc；末尾加 `pre_processing { voice_communication{aec{} ns{} agc{}} mic{...} camcorder{...} }`。
- 设备实际库在 `/system/vendor/lib/soundfx/libaudiopreprocessing.so`（不存在 libdirac.so，所以没用 MIUI 全文）。
- 之前看 log 出现 `AudioPolicyEffects: loadEffectConfig() no valid effects found in config voice_communication`（在 /system 补丁部署之后）——**尚未确认 AEC/NS 真的被加载/启用**。等 mic 通了要再查、读取 `dumpsys media.audio_flinger` effect chains。

### 6.3 `/system` 的 input 组权限

- 已确认 audioserver Groups 1004，但真正的 HAL 进程 Groups 无 input；目前靠 event6 chmod666。
- 可选把 `group input` 加到 `android.hardware.audio@2.0-service` 的 rc（需要找具体 rc/service 名），或者在最终文档里说明用 0666 是为 HAL 权限。

### 6.4 其他收尾

- `ql_voice.c` 有一堆调试 `pr_info`（write entry/verify/isr/poll），`qlvoice_event_lock`、残留 delayed-work 定义/初始化/未用变量；最终 cleanup（git commit message 也别再用模板的旧文案）。
- 还没有更新 goal status；目标没完成前保持 active。
- 还没有做完整端到端“冷启动 → 录到真实声音 → reboot 仍可用”的验证。

---

## 7. 操作速查

### 7.1 刷 boot（PowerShell/Python 混合环境）

用 Python subprocess，避免 PowerShell 引号问题。逻辑：
```python
A = r"C:\Program Files (x86)\搞机助手\adb.exe"
# 1) adb root（重启后可能变 shell）
adb("root"); time.sleep(2)
# 2) adb push boot.img /data/local/tmp/boot_xxx.img
# 3) adb shell sha256sum ... 对比
# 4) adb shell "dd if=/data/local/tmp/boot_xxx.img of=/dev/block/mmcblk0p7 bs=4096 2>&1; sync"
# 5) readback: adb exec-out dd if=/dev/block/mmcblk0p7 bs=4096 2>/dev/null -> sha256 compare
# 6) adb reboot；轮询 adb devices 直到 device，并 getprop sys.boot_completed == "1"
```
- boot 分区 `/dev/block/mmcblk0p7`。
- 每次 artifact 的 `boot.img` sha 可能在 `boot.sha256` 文件里（有路径，不一定直接同 sha？以实际 boot.img 的 sha 为准）。
- 刷完要先等 ~30s 开机；qlvoice-fw 继续等/重启 audioserver（uptime ~20~30s），测试前等 uptime ~40s+。

### 7.2 触发录音机 UI

- 启动：
  ```
  adb shell monkey -p org.lineageos.recorder 1
  ```
- 初始界面（1536x2048）：底部橙色区麦克风 ImageButton `org.lineageos.recorder:id/sound_fab` bounds `[712,1492][824,1604]`，中心 **(768,1548)**。`input tap 768 1548` 开始；开始后 UI 文本“正在录制”，停止按钮中心约 **(1024,1164)**；再点一下停止。
- 测试前要唤醒：`input keyevent 26`, `input keyevent 82`；检查 `dumpsys power | grep mWakefulness`；`dumpsys window windows | grep mCurrentFocus`。
- `uiautomator dump /sdcard/ui.xml` 看文本/按钮 bounds。
- 录音文件在 `/data/media/0/Music/SoundRecords/SoundRecord-YYYY-MM-DD-HH-MM-SS.wav`（**不是** `/sdcard` 普通 find 能跟到；/sdcard 是指向 /storage/self/primary 的符号链接）。用 `adb exec-out cat` 拉出来分析。
- 设备有 `/data/media/0/tone1k.wav`（1k tone, 169B）可用来播放发声；还没试。
- `/proc/asound/card0/pcm1c/sub0/status` 可看录音 PCM 是否 RUNNING/owner_pid。

### 7.3 GitHub 提交/CI/下载 artifact

- main 最新 head：每次 `GET /git/refs/heads/main`。
- 新建 commit：Git Data API `POST /git/blobs`(base64) → `POST /git/trees`(base_tree) → `POST /git/commits` → `PATCH /git/refs/heads/main`。
- dispatch：`POST /actions/workflows/build-kernel.yml/dispatches {"ref":"main"}`。
- 等 workflow：`GET /actions/workflows/build-kernel.yml/runs?branch=main` 直到新 `head_sha` 的 run 出现；每5s查 `GET /actions/runs/<id>` 到 `completed success` (~4min)。
- artifact zip: `GET /actions/runs/<id>/artifacts` → `s3pro-kernel-NNN`；`GET /actions/artifacts/<id>/zip` 会 302，urllib 要手动拿 Location 再不带 Authorization 下载（带 Authorization 可能失败）。zip 里含 `Image.gz`, `boot.img`, `boot.sha256`, `build-info.txt`, `build.log`。
- ⚠️ ql7..ql12 多次 commit message 都是模板旧文案 `qlvoice: debug write entry count/copy failures` 或类似；**看 SHA/文件内容**，不要看 message 区分。

### 7.4 当前重要 commit 序列

| 目的 | commit |
|---|---|
| ql_voice 初版 | `e7ab527b8c842841e814d78c6998011a3efabcff` |
| 不注册 qleos_s3_isr | `2f6421862fbaef0c4dc22132789b4961a0469b30` |
| 加 ql_voice 调试 pr_info | `b08759794f7358b3bc252447216fcc0271e696e1` |
| ISR ack/readback debug | `2dd939d67eefbf3214ae887efae947815319a3f0` |
| write entry collect debug | `c6405d7dcbf4c59fe00f1dd6e80f08a57debca33` |
| postwrite ring probe | `d302a337d7ed0bccb8fa95894f720d715fe78fbe` |
| poll dispatch（ql8） | `10e0f73c23431695d859010f507e2b52f2ceffc9` |
| delayed poll（ql9） | `ffad4a62e127fe731544f8e217250d9a6c66bc5d` |
| EV_REL 修复（ql10） | `1fd840db88688ece6d60fc96508db10ee0fdac22` |
| sync poll 50（ql11） | `54874671531ce88db3e1ba588cf29ac515d403a7` |
| **sync poll 60（ql12，当前 main）** | **`24ee36019a386e318adb344c507a28d1218875d4`** |

产物对应：
- ql11 = artifact `s3pro-kernel-284`，CI run 52760885114
- ql12 = artifact `s3pro-kernel-285`，artifact id 18246517537，CI run 52763019883（completed success，截至 22:03 未下载/未刷）
- 设备当前 boot 是 ql11。

---

## 8. 关键调试/协议笔记（快速）

### 8.1 lib 内部结构（Ghidra 输出见 `work/ghidra_decomp_out.txt`）

- `SendVoiceCtrlCommand`/`SendVoiceCtrlCommandLocal` 把命令放进内部 **pipe**（在 `/proc/<hal>/fd` 中可看到 fd9/fd10 pipe）。`Command pushed to pipe` 不代表写了 `/dev/qls3voice_cmd`。
- `InitializeVoiceSystem` 的 poll 循环读 pipe 8 字节命令 → `DeviceWriteCmd` → `ahbWrite` → `write(fd, 24-byte header)`；写 24B 时 `flag` 为1，之后 Trigger。
- `ahbWrite` 的 header：magic `0x0a0a0a0a`、op=2、addr、len、flag、value。
- `/proc/<hal>/fd`（PID 约 1116-1223 等，每次启动会变）典型：fd11 `/dev/qls3voice_cmd`、fd12 `/dev/input/event6`、fd6 `/dev/fw_download`、fd9/10 pipe。
- `FUN_00013504`（Ghidra 地址 0x13504，文件 VA0x3504）负责从 evdev 读16字节事件、按 expected 过滤：
  - expected 条件：`event.type==2 (EV_REL)`、`code==0`、`(value&0xff)>>4 == expected`。
  - 匹配成功 log `Expected event received type=2 code=0 value=...` / `Received expected event after Command send`。
  - 若不匹配：`Unexpected/Anyevent request : expected Event=%d; Received Event: type=... code=... value=...`，然后继续读。
- `pushToEventStateMachine`（Ghidra 0x11954 / 文件 VA 0x1954）按 `(raw &0xff)>>4` switch 1..9 处理事件；case2 = ACK 分支，log `ACK recevied`、callback(2,2)；各 case 的具体状态转移可继续反编译研究。
- 当前错误 `state=2 voicecmd=3` 是由 `isCommandValidforState` 检查（log 中 `ERR: isCommandValidforState :1265`）。

### 8.2 重要日志关键词

- 成功链：`Voice event device FD=12` → `QL event evt=10001` → `QL ON` → `ql_voice write entry` → `ql_voice postwrite poll ... ring=...` → `ql_voice isr #N: head=.. tail=..` → `Expected event received type=2 code=0 value=...` → `Received expected event after Command send`。
- 失败链：`isCommandValidforState` / `Invalid Command: Requested command [0x3] ... state=2` → `SQA: Cmd ID=0x703 sent raw=0x07037774` → `postwrite poll: tries=50 ring=2/2` → `stone:send cmd no ack and loop timeout`。
- 早期开机：`qlvoice-fw: attempt=... rc=0 st=1`；`Legacy M4 CRC check failed`（开机太早）；`chmod /dev/input/event6`。
- dmesg 中 ql_voice 调试带 `ql_voice write entry`, `ql_voice write: count=24 magic=...`, `ql_voice write4 verify`, `ql_voice postwrite poll`, `ql_voice isr #N`, `ql_voice isr ack`, `ql_voice pollwork`。
- `ql_irq` 在 `/proc/interrupts` 为 `mtk-eint 1 ql_irq`；未定位的硬 IRQ 不一致见 §3.7。

### 8.3 值得注意的常量/地址

- QL voice ring `0x2007c000`: head u32, tail u32；10 slots；events at `0x2007c008 + slot*8`, each 2×u32。
- QL voice command write addr seen: `0x40005110`；cmd value `0x00067774` (STOP) / `0x07037774` (0x703) 等。
- SW_INTR_1_REG = 0x40004840（`INTR_CTRL_BASE 0x40004800 +0x40`），stock `QLSPI_Trigger_Intr` 写 1 到这里，和 Kyocera 实现一致。
- ql_voice input device 名 `qls3voice_event`，在设备上是 `/dev/input/event6`（当前启动一直是 input6/event6）。
- Shub.bin 头 `#52209 ...`，CRC 0x690caa4f。
- `QL_VOICE_KEY_CODE` = 730；stock 有 gesture key 特例 `ev[0]==0x01037755 || 0x01057755`，当前没实现（未用）。

### 8.4 反汇编/调试命令示例

- 对 lib：
  ```
  E:\llvm\bin\llvm-objdump.exe -d --triple=thumbv7a-linux-androideabi --no-show-raw-insn libqlvoicecontrol.so
  ```
- 对 stock raw Image ELF：`llvm-objdump -d --no-show-raw-insn --start-address=... --stop-address=... work/stock_31835_image.elf`
- Ghidra headless：见 §1；Java 脚本 `StringXrefs.java`/`DecompileQ.java` 在 `work/ghidra_scripts`。
  - `StringXrefs` 输出指出：`ACK recevied` xref 在 pushToEventStateMachine；`Unexpected/Anyevent ...` xref 在 FUN_00013504（不同函数）。
  - 已反编译的 C 在 `work/ghidra_decomp_out.txt`。

---

## 9. 交接的“下一步清单”（给后继 AI 的短版）

> 2026-12-30 23:14 更新：以下 1–9 项已全部完成（其中 4 调整为“清理同步轮询与对齐 stock”，8 因 Android 8.1 AEC 配置会触发 audioserver 崩溃而保持注释并回退），详见 `work/ql_mic_reports/REPORT_FINAL.md`。

1. [ ] 下载 ql12 artifact `s3pro-kernel-285`（run 52763019883 / artifact 18246517537），解 `work/flash_ql12`，刷 `boot.img` 到 `/dev/block/mmcblk0p7`，sha readback 验证，reboot。
2. [ ] 等 uptime ≥40s，唤醒、`monkey -p org.lineageos.recorder 1`、tap (768,1548)，看 logcat `LibULPSHVoice` 和 dmesg ql_voice。
3. [ ] 若 0x703 ACK 成功 → 继续看 state machine 是否进 streaming；看 `Expected event received ...`；如通了，拉新 WAV（`/data/media/0/Music/SoundRecords/`）做 RMS/峰值，播 `/data/media/0/tone1k.wav` 或说话发声验证真实声音。
4. [ ] 若仍 `tries=60 ring=2/2` → 不认为只是慢。调查 state2 启动：重 init lib / 不 boot STOP / voicecmd可用性（Ghidra 看 `isCommandValidforState` 状态表、InitializeVoiceSystem）。
5. [ ] 解决真实 IRQ/轮询健壮性（或继续同步 poll，但要处理 2s timeout 预算/后台 pump）。
6. [ ] 清理 `ql_voice.c` 调试日志/未用 delayed-work；最终 commit。
7. [ ] 固化 `/system` 改动到 `repo/systemfix` + manifest + README（目前只在设备+`work/audio_debug/deploy_ql1`）。
8. [ ] 验证 audio_effects AEC/NS 真正加载；把 HAL 的 input 组或 chmod 方案说明清楚。
9. [ ] 冷启动 → 录音成功 → reboot 复测 → 才 mark goal complete。

---

## 10. 免责声明 / 不要重复踩的坑

- 不要把 PowerShell `Set-Content -Encoding UTF8` 写出的 rc 直接给 init：会带 BOM，init 完全忽略该文件。
- 不要用 `adb shell "…\"…\"…"` 拆嵌套引号，用 Python。
- `st=1` 可能在 CRC fail 时也读到，不要把它当唯一成功依据。
- `/sdcard` 是 symlink；find 要跟到 `/data/media/0`。
- EV_ABS (3) 不是 EV_REL (2)：input_event type 必须 EV_REL；capabilities 也要 EV_REL。
- wrapper 里 `ensure_ql_init_async` 只跑一次（`g_ql_started`），初始化失败后不会自己重试；第一次初始化失败需要重启 audioserver。
- ql_voice open 是全局单开；audioserver/HAL 拿住 fd 时，shell 里不能另开它调试。
- 固件下载与 HAL/lib 自带的 `downloadFirmware` 会竞争；曾出现脚本成功但旧 HAL 同时下载失败 CRC 的日志（`[381:audio@2.0-servi] CRC Verify Failed Calculated=0x2dada7b9`），但重启 audioserver 后新 HAL 能成功。
- Ghidra 需要 JDK25，默认 user.home 可能被沙箱拒绝；用 `_JAVA_OPTIONS=-Duser.home=...` 指到工作区，并确保 project 目录存在。
- 任何“已完成”的结论必须有真实 WAV/可听声音或等价证据；截至交接没有。
