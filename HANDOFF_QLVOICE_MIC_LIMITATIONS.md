# h3000s QL voice 麦克风：后续限制清理交接（2026-12-31）

> **状态更新（2026-12-31 13:03）：本清理已完成。**
> - L1 采用方案 A：`/dev/input/event6` = `crw-rw---- 1 root audio`（0660，不再有 0666）；HAL `Gid=1005(audio)`、`Groups` 无 1004（不需要）；HAL fd 12 成功打开 event6。`qlvoice-fw.sh` 仅改 1 行，MD5 `ebed83eda5ebb12a8aefc1496b2e89bf`。
> - L2 已回退原厂：`/system/etc/audio_effects.conf` MD5 `5cffe3b541c6f93c24ffa679cc697142`，`/system/vendor/etc/audio_effects.conf` MD5 `4d98c1b38bd1d9eaf929d9b616c0d118`（均 5491B）；两文件及 manifest 行已从 systemfix 删除。
> - systemfix 当前 **75 文件**（本清理 76→74；工作区并行会话另加了 `app/LineageRecorder/LineageRecorder.apk`），`--verify` 通过；`out/s3pro-systemfix.zip` 11,070,502B，MD5 `ef00e44e944a13501a0935b2f89f1817`。
> - 两次冷启动复测录音：RMS 740.08 / 95.95，min/max 明显非静音；日志 `QL ON`、ACK×6、`send cmd no ack`=0。
> - 完整证据与插曲记录：`work/ql_mic_reports/REPORT_CLEANUP_L1_L2.md`、`work/ql_mic_reports/cleanup_final_state.txt`。
> 下文保留为原始交接说明。

> 给下一位接手的 AI。本文只处理**已完成的麦克风修复的遗留权限/配置清理**。
> **不要重做内核修复、不要动 ql16 的 ql_voice/QLSPI 代码。**
> 目标：把「HAL 服务不在 input 组 + event6 0666 兜底」和「无效的 audio_effects.conf 追加块」清掉；AEC/NS 不是麦克风必需项，默认**不启用**。

---

## 0. 当前基线（先确认）

- 工作区：`C:\Users\momei\Documents\deepseek-harness\default-workspace\s3pro-kernel`
- 设备：adb serial `0123456789ABCDEF`，adb 路径 `C:\Program Files (x86)\搞机助手\adb.exe`（PATH 里没有 `adb`）。
- Python：`C:\Users\momei\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`
- 设备 boot：**ql16**，boot.img SHA256
  `0c0b96fcb125d3d8162e8bfb2f87d6dab1195afbb796fe419ea05411d8fefee9`
  （本地 `work/flash_ql16/boot.img`，device `/data/local/tmp/boot_ql16.img`）
- 内核 commit：`13cc7567ec5e176b02c99adf4aa72ace8f42a32b`（ql16）。
- 目前 main：`0c6535f9eb5dfa257041989dfe3c14caa841389a`（docs: archive historical qlvoice handoff）；**systemfix 为 76 文件 / 36.1MB**，`scripts/pack_systemfix.py --verify` 已通过。
- 已完成验证：`work/ql_mic_reports/REPORT_FINAL.md` 与 `final_e2e.wav`（17.757s / 44.1kHz / s16le / mono，min -381 / max 1469 / RMS 69.45）。已能用内置麦录到真实 1kHz 声音。
- 当前设备状态（2026-12-31 查）：
  - `/dev/input/event6`：`crw-rw-rw- 1 root audio`（由 `qlvoice-fw.sh` 设）
  - audio HAL PID 的 Groups：`1006 1013 1026 1031 3001 3002 3003 3007`（**无 1004 input**）
  - audioserver Groups：`1004 1006 ...`（有 input）
  - `/dev/qls3voice_cmd`：`root:audio 0660`；`fw_download*`: `root:audio 0660`
  - `ro.boot.selinux=permissive`、`persist.sys.root_access=3` 是长期状态，不是本文要改的东西。

> 提醒：`work/`、`out/`、`*.log` 在 `.gitignore` 里；`systemfix/` 和 `HANDOFF_*.md` 是会被提交的。`work/ql_mic_reports/` 的日志只在本地，不是 git 内容。

---

## 1. 限制清单（本次要清的三项）

### L1. audio-hal-2-0 服务不在 `input` 组 → event6 被 chmod 0666

**事实**

- 改写 `/system/etc/init/audioserver.rc` 里 `group ... input` 只作用于 **audioserver**。
- 真正加载 `libqlvoicecontrol.so`、打开 `/dev/input/event6` 的是另一个进程：
  `android.hardware.audio@2.0-service`（init service 名 **`audio-hal-2-0`**）。
- 其定义在设备 `/vendor/etc/init/android.hardware.audio@2.0-service.rc`（`/vendor` → `/system/vendor`）：
  ```
  service audio-hal-2-0 /vendor/bin/hw/android.hardware.audio@2.0-service
      class hal
      user audioserver
      group audio camera drmrpc inet media mediadrm net_bt net_bt_admin net_bw_acct
      ...
  ```
  没有 `input`。两个进程都是 uid=1041、gid=1005，但补充组是按 service 的 `group` 行分别设置的，不能只改 audioserver 的 rc。

**当前 workaround**

`systemfix/files/bin/qlvoice-fw.sh` 在开机 on boot 时：
```
for d in /sys/class/input/event*; do
    if [ "$(cat $d/device/name 2>/dev/null)" = "qls3voice_event" ]; then
        dn=${d##*/}
        chown root:audio /dev/input/$dn
        chmod 0666 /dev/input/$dn
        ...
    fi
done
```
把 event6 变成 `root:audio 0666`，虽然能用，但过宽、也不符合“HAL 应有 input 组”的原始设计。

**修法（选一个，别两个都改）**

#### 方案 A（推荐：最小改动，收窄到 0660）

不需要改 vendor rc；audio-hal 和 audioserver 的 **primary GID 都是 1005 (audio)**，event6 已经是 `root:audio`，所以把 0666 收为 0660 就足够。

1. 在仓库改 `systemfix/files/bin/qlvoice-fw.sh`：
   - `chmod 0666 /dev/input/$dn` → `chmod 0660 /dev/input/$dn`
   - （可选）把日志 `chmod` 文案保留即可。
2. 更新 `systemfix/manifest.txt` 的 `bin/qlvoice-fw.sh` 行的 **MD5**（`0666`→`0660` 文件长度仍 927；当前旧行是
   `755 927 bdcb74e847bbaec9ad7940a709bb90b0 bin/qlvoice-fw.sh`，改后 MD5 肯定不同）。
3. 部署到设备：
   ```python
   A=r"C:\Program Files (x86)\搞机助手\adb.exe"
   # adb root（重启后可能需要）
   # adb push 改好的 qlvoice-fw.sh -> /system/bin/qlvoice-fw.sh
   # adb shell chown 0:2000 /system/bin/qlvoice-fw.sh
   # adb shell chmod 0755 /system/bin/qlvoice-fw.sh
   # adb shell restorecon /system/bin/qlvoice-fw.sh
   ```
   `owners.txt` 已有 `bin/qlvoice-fw.sh root:shell`（uid0/gid2000），部署/打包时按这个 owner。
4. `adb reboot`，等 `getprop sys.boot_completed == 1` 后再测。
5. 验证：
   - `adb shell ls -l /dev/input/event6` → 应为 `crw-rw---- 1 root audio`（或至少 mode 0660，group=audio）。
   - HAL 进程 `/proc/<pid>/status` 的 `Gid:` 主组=1005、`Groups:` 无 input 也可以；`Gid` 是 audio 就足够。
   - `logcat -d -s LibULPSHVoice AudioQLHAL` 里必须还有 `Voice event device FD=12`、`AudioQLHAL ... QL ON`、录音正常（见 §3）。
   - 若录音不工作，立即把 0666 改回并回滚（见 §5）。

#### 方案 B（真正让 HAL 加入 input 组）

1. 从设备拉原 rc：`adb pull /vendor/etc/init/android.hardware.audio@2.0-service.rc`
   （原 574B，md5 `ca1ba2d3090fc8ed865369c730dbaa3d`）。
2. 把 group 行末尾加 `input`，变成：
   ```
   group audio camera drmrpc inet media mediadrm net_bt net_bt_admin net_bw_acct input
   ```
   新文件约 580B，MD5 用下面命令算。
3. 在 systemfix 里添加：
   - 文件：`systemfix/files/vendor/etc/init/android.hardware.audio@2.0-service.rc`
   - `manifest.txt` 加一行（mode 644 + 新字节数 + 新 md5 + `vendor/etc/init/android.hardware.audio@2.0-service.rc`）。
   - 相对路径必须是 `vendor/...`，因为 systemfix 相对 `/system`，`/system/vendor/etc/init/...`。
   - 该文件 owner 默认 root:root（644）即可，无需 `owners.txt` 项。
4. 把 `qlvoice-fw.sh` 里给 event 节点 `chown/chmod` 的整个 `for d in ... done` 块删掉（然后更新 `manifest.txt` 的 `bin/qlvoice-fw.sh` 行）。开机 ueventd 会按默认给 `/dev/input/event6` `root:input 0660`。
5. 部署文件后 `adb reboot`（init rc 只在开机解析，`setprop ctl.restart audio-hal-2-0` 不能可靠加载新的 rc；boot 最稳）。
6. 验证：
   - `ps -A -o PID,NAME | grep 'android.hardware.audio@2.0-service'` 得到 pid。
   - `grep '^Groups' /proc/<pid>/status` 应包含 **1004**（input）。
   - `ls -l /dev/input/event6` 应为 `crw-rw---- 1 root input ...`。
   - `logcat -d -s LibULPSHVoice` 应出现 `Voice event device FD=12`；录音复测通过。
   - 设了 `ro.boot.selinux=permissive`，暂无 SELinux 阻断；如果以后 enforcing，要确认 input_device 访问规则。

> 推荐顺序：**先做方案 A**（一行 chmod，回到 0660），确认录音一次成功；若之后想追求 Android 8.1 的标准 group，再做 B。不要同时做 A/B 还保留 0666，否则无法判断是哪步起效。

**manifest 的更新方法（精确）**

`systemfix/manifest.txt` 每行格式：`<八进制权限> <字节数> <32位小写MD5> <相对 /system 的路径>`。
改完文件后，可以小脚本重算单行（不要盲跑 `--stage` 覆盖全部）：

```python
from pathlib import Path
import hashlib
root = Path("systemfix")
rel = "bin/qlvoice-fw.sh"            # 或 "vendor/etc/init/android.hardware.audio@2.0-service.rc"
f = root / "files" / rel
data = f.read_bytes()
newline = f"755 {len(data)} {hashlib.md5(data).hexdigest()} {rel}"  # 非脚本文件用 644
m = root / "manifest.txt"
lines = m.read_text(encoding="utf-8").splitlines()
lines = [newline if l.split()[-1] == rel else l for l in lines]
# 若是新增文件，直接 append；最后写回
m.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
```

改完做：

```powershell
& $py scripts\pack_systemfix.py --verify
& $py scripts\pack_systemfix.py --pack
```

`--verify` 必须通过；`--pack` 会重写 `out/s3pro-systemfix.zip`。

---

### L2. audio_effects.conf 的 `pre_processing` 是无效残留 → 回退到原厂

**之前为什么改它**

我们尝试启用软件 AEC/NS/AGC（借用 MIUI10 参考里的 aec/ns/agc UUID），但 Android 8.1 的
`AudioPolicyEffects::loadInputEffectConfigurations` 会在这种情况下空指针崩溃（tombstone），
最终只保留了一个**末尾追加但无效**的 `pre_processing` 块。麦克风录音**不依赖**它。

**当前差异（vs 原厂）**

两个文件原先都是 188 行 / 5491B：
- `/system/etc/audio_effects.conf`：原 MD5 `5cffe3b541c6f93c24ffa679cc697142`
- `/system/vendor/etc/audio_effects.conf`：原 MD5 `4d98c1b38bd1d9eaf929d9b616c0d118`

我们改成了 204 行 / 5643B，只在末尾追加：
```
pre_processing {
  voice_communication { aec {} ns {} agc {} }
  mic { aec {} ns {} }
  camcorder { aec {} ns {} }
}
```
但定义 `aec/ns/agc` 的段落和 `libraries { pre_processing }` 仍然保持注释，所以这些 effect
并没有定义/加载。systemfix 当前条目（应删除）：
```
644 5643 91d436a9e8458ff6bbdc6fb8a36e1eae vendor/etc/audio_effects.conf
644 5643 fad8fb0ccd2b69e8ce19503d5cf105d6 etc/audio_effects.conf
```

**推荐操作：完全回退（不再启用 AEC/NS）**

1. 备份好当前匹配的 ql16 状态（可选）：
   `work/ql_mic_reports/final_e2e.wav` 等已经在本地；systemfix 提交历史在 git。
2. 恢复设备原厂文件（源：`work/audio_debug/deploy_ql1/audio_effects.*.orig` 或 device `/data/local/tmp/qlfix_backup/audio_effects.*.orig`）：
   ```python
   # adb root; adb remount
   # push work/audio_debug/deploy_ql1/audio_effects.system.orig -> /system/etc/audio_effects.conf
   # push work/audio_debug/deploy_ql1/audio_effects.vendor.orig -> /system/vendor/etc/audio_effects.conf
   # shell: chown 0:0 both; chmod 0644 both; restorecon both
   ```
   然后核对：
   - `/system/etc/audio_effects.conf` md5 = `5cffe3b541c6f93c24ffa679cc697142`，5491B
   - `/system/vendor/etc/audio_effects.conf` md5 = `4d98c1b38bd1d9eaf929d9b616c0d118`，5491B
3. 从 systemfix 删除（在本地 git 工作区）：
   - `systemfix/files/vendor/etc/audio_effects.conf`
   - `systemfix/files/etc/audio_effects.conf`
   - `systemfix/manifest.txt` 里上面两行
4. 更新 `systemfix/README.md` 的 QuickLogic 段：不要再把 audio_effects.conf 当修复文件；
   改成“已恢复原厂，pre_processing/AEC/NS/AGC 未启用（尝试会触发 AudioPolicyEffects 空指针，非麦克风所需）”。
5. 可选但建议：更新 `HANDOFF_QLVOICE_MIC.md` 顶部“已知限制”措辞，标注 audio_effects 已回退。
6. 重新 `python scripts/pack_systemfix.py --verify`（文件数从 76 变 **74**；如果同时做了 L1-B 新增 HAL rc，就是 75）然后 `--pack`。
7. `adb reboot`，复测一次录音（见 §3）。**预期** logcat 不再出现 `no valid effects found in config voice_communication`；若仍出现，用 `dumpsys media.audio_flinger` / 全量 logcat 确认来源是不是别的配置路径，不要立刻认定回退失败（这条不是录音成功与否的判据，音频 WAV/RMS 才是）。

**如果将来确实要 AEC/NS（不属于麦克风修复范围）**

不能只保留 `pre_processing` 块；必须同时正确取消注释并配置：
- `libraries { pre_processing { path /system/vendor/lib/soundfx/libaudiopreprocessing.so } }`
- `effects { aec{library pre_processing; uuid bb392ec0-8d4d-11e0-a896-0002a5d5c51b}, ns{...c06c8400-8e06-11e0-9cb6...}, agc{...aa8130e0-66fc-11e0-bad0...} }`
这会导致 Android 8.1 audioserver 在 `loadInputEffectConfigurations` 空指针（之前已复现）。需要单独 debug AOSP
AudioPolicyService + tombstone，不是“清理善后”的一部分。**默认不做。**

---

### L3. `/vendor/etc/audio_effects.xml` 解析失败 → fallback 到 .conf（ROM 既有，不建议动）

- `dumpsys media.audio_flinger` 之所以读 `.conf` 是因为 ROM 原有 `/vendor/etc/audio_effects.xml` 解析失败。
- 这与本次麦克风修复无关；是刷机包既有问题，换完整 Android 8.1 的正确 `audio_effects.xml` 才可能解决。
- **清理任务中不要改它。** 只记录在案，避免下游误以为麦克风依赖它。

---

## 2. 推荐顺序（低风险）

1. 先确认当前基线：`uname -r` = 3.18.119+，boot sha 前 7,634,944B =
   `0c0b96fc…`（device上 `dd if=/dev/block/mmcblk0p7 bs=4096 count=1864 | sha256sum`），
   `work/ql_mic_reports/final_e2e.wav` 还在。
2. 备份改动前：
   - `work/ql_mic_reports/final_e2e.wav`
   - `work/audio_debug/deploy_ql1/audio_effects.*.orig`
   - 当前 `systemfix/manifest.txt` 和 `systemfix/files/bin/qlvoice-fw.sh`
3. 先做 **L2 回退 audio_effects**（低风险，纯配置；验证一次录音）。
4. 再做 **L1-A**（`chmod 0666` → `0660`；验证一次录音）。如果 A 不可行再回滚 A 做 B。
5. 最后 `--verify` / `--pack` → 提交（可选）。
6. 如果任何一步后录音变成数字静音/RMS≈22、或 logcat 看不到 `Voice event device FD=12` →
   立刻回滚该步（§5），不要继续叠改动。

---

## 3. 每次改完的验收步骤（必须做）

设备连接（`adb devices` 显示 `0123456789ABCDEF device`）；重启后先 `adb root`。

1. 等 `getprop sys.boot_completed` = `1`，打开屏幕（`input keyevent 26`, `input keyevent 82`）。
2. 启动 Lineage Recorder：
   ```
   adb shell monkey -p org.lineageos.recorder 1
   ```
3. 初始界面底部橙色区麦克风按钮（1536x2048）中心约 **(768,1548)**：
   `adb shell input tap 768 1548` → UI 变“正在录制”。
4. 播放 `/data/media/0/tone1k.wav`（之前用 `work/ql_tone_test.py` 的方法，或
   `content://media/external/audio/media/2539`）→ 等 2~3 秒。
5. 点停止（录制中按钮中心约 **(1024,1164)**）。
6. 拉 WAV（在 `/data/media/0/Music/SoundRecords/SoundRecord-...wav`；`/sdcard` 是 symlink，
   `find` 要跟到 `/data/media/0` 或 `exec-out cat`）。
7. 指标（参考 `work/ql_e2e_verify.py` / 之前报告）：
   - 应有 `SoundRecord` WAV，44.1kHz 单声道 s16；
   - 非静音：`min` 可到负值、`max` 上千、RMS 远大于 21.9（ql16 的最终值是 RMS 69.45）；
   - 1kHz 频谱峰显著。
   如果只有 `0..22`/RMS≈22 → 麦克风链路失败（可能是权限/配置改动引起）。
8. 对照日志：
   ```
   adb logcat -d -s LibULPSHVoice AudioQLHAL | tail -100
   ```
   成功应可见 `Voice event device FD=12`、`Expected event received type=2 ...`、
   `Received expected event after Command send`、`QL ON`；不应有 `send cmd no ack`。
   `dmesg | grep -E 'ql_voice|ql_spi|ql_eos_s3'` 不应有 CRC/EIF error。
9. 再冷启动复测一次（最终报告要求）：重启后再录一次，确认持久化生效。

---

## 4. 可直接复用的文件 / 证据

- 最终报告：`work/ql_mic_reports/REPORT_FINAL.md`
- 最终证据：`work/ql_mic_reports/final_e2e.wav`、`final_e2e_logcat.txt`、`final_e2e_dmesg.txt`
- 历史根因报告：
  - `work/ql_mic_reports/REPORT_BREAKTHROUGH_INTR_ACK.md`（OPT_DIS_CLR_INT_STS/SW_INTR_2_REG）
  - `work/ql_mic_reports/REPORT_QL14_0x703_ACK_AND_POLL_RACE.md`
  - `work/ql_mic_reports/REPORT_BREAKTHROUGH_REAL_AUDIO.md`
- 原厂 audio_effects 备份：
  - `work/audio_debug/deploy_ql1/audio_effects.vendor.orig`（MD5 4d98c1…）
  - `work/audio_debug/deploy_ql1/audio_effects.system.orig`（MD5 5cffe3…）
- 设备上的 ql 备份/回滚：`/data/local/tmp/qlfix_backup/`、`/data/local/tmp/boot_ql16.img`
- 之前写的总交接（已归档）：`HANDOFF_QLVOICE_MIC.md`
- 仓库/systemfix 说明：`systemfix/README.md`
- 测试脚本（本地）：`work/ql_e2e_verify.py`、`work/ql_tone_test.py`、`work/ql_record_test.py`

注意：`work/` 和 `out/` 在 `.gitignore` 里，`REPORT_FINAL.md`/证据只在本地。要长期归档应复制进 `HANDOFF...`/docs 或提交到 git。

---

## 5. 回滚

- **系统文件回滚**：`/data/local/tmp/qlfix_backup/` 有原始 `audio.primary.mt8173.so.orig`、
  `audioserver.rc.orig`、`audio_effects.system.orig`、`audio_effects.vendor.orig`。
  可用 `adb push` 回 `/system` 对应位置并 `chmod/chown/restorecon`。
- **boot 回滚**：设备 `/data/local/tmp/boot_ql16.img` 或本地 `work/flash_ql16/boot.img`
  sha `0c0b96fc…`；刷 `/dev/block/mmcblk0p7`。不过本次只改 system，一般不需要重刷 boot。
- **systemfix 回滚**：本清理前 main `0c6535f9eb5dfa257041989dfe3c14caa841389a` 的 manifest（76 文件）和
  `systemfix/files` 可从 git 读取；改动前先备份到 `work/ql_mic_reports/` 也可。
- 如果 `qlvoice-fw.sh` 改坏但 boot 还能上：直接在设备 `adb push` 原版 `qlvoice-fw.sh` 并 chmod755。
  若改坏到无法开机，用 ql16 boot.img 回滚。

---

## 6. 不要做的事

- 不要去改/重新编译 kernel 的 ql_voice/QLSPI；ql16 的 `13cc7567` 已验证可录音。
- 不要把 audio_effects 的 `pre_processing` 取消注释来“顺便启用 AEC”；会触发 audioserver 崩溃。
- 不要把 `/dev/input/event6` 改回 0660 后又保留旧的 chown 到 audio 但组名想 input；先确认 group：
  注意当前脚本是 `chown root:audio`，方案 A 依赖 audio 组（HAL 主组 1005）。
- 不要直接 `--stage` 覆盖整个 manifest（会重新拉 76 文件，可能覆盖其它修复）；只改本文件条目。
- `ro.boot.selinux=permissive` 是原 boot cmdline，不要试图在清理里切换 enforcing。

---

## 7. 做完后要报告的结论

- L1 采用 A 还是 B？最终 `/dev/input/event6` 的 owner/group/mode 是什么？HAL Groups 是否包含 1004？是否还保留 0666？
- L2 是否已恢复原厂？两个文件 MD5 是否等于原厂；systemfix 文件数（74/75）与 `--verify` 结果。
- 新 `out/s3pro-systemfix.zip` 是否生成、大小/hash（可选）。
- 冷启动后录音 WAV 的 RMS/min/max、logcat 的 FD/ACK 证据。
- 如果没做完，明确停在哪个步骤和对应回滚状态。
