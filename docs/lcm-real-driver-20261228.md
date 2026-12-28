# 原厂真 LCM 驱动接入与休眠唤醒验证（2026-12-28）

> 2026-12-28 后续清理：原 `BOE_TABLE23`、`SKIP_TEARDOWN`、`DDRPHY_KEEP_ON` 与旧
> `LCMPATCH` sed 已从 build.sh / workflow / tests **整段删除**；旧脚本
> `patch_skip_teardown.py`、`patch_spm_ddrphy.py`、`patch_boe_table23.py`、
> `tests/test_lcm_patch.py`、旧 `kernel-patches/boe-lcm/tables.inc` 及所有仓库内
> `__pycache__/*.pyc` 也已删除。下文“默认关闭”是清理前的历史记录。

## 来源

`XJLS-PBHC/android_kernel_eebbk_mt8176` 的 `EEBBK-8176-android-N` 分支，
commit `91c4018f337709dae153c21bf23cea6f2bc6f8b2`（README 所述的 H3000S
nt35523_fhd_vdo_boe LCM 驱动）。

- 文件：`kernel-patches/boe-lcm/nt35523_fhd_vdo_boe.c`
- 792 行、原 21,889B，sha256
  `89952f092781c16da349625d1e4ccaf21aa70c6353aee371993bf07d525e4c36`
- 真源码含：双面板表 `lcm_init_gpio0_setting`(23项) / `lcm_init_gpio1_setting`(109项)、
  `lcm_vendor_id` cmdline（无则回退 GPIO_LCD_ID pio89）选择、
  `reg-lcm-1v8`/TPS65132 GPIO 上下电、完整 suspend/resume/power 回调
- 替换的是之前逆向重建的 398 行驱动（src 变为真源码后，`BOE_TABLE23` 只改旧
  tables.inc 的补丁被移除；`LCMPATCH` 旧 sed 默认关闭）

## 旧兜底关闭

- `SKIP_TEARDOWN` 默认从 1 改 0（build.sh 与 workflow_dispatch 输入默认都改了）。
  第一次 CI 失败后发现：即使 build.sh 默认是 0，workflow input 的默认 true 仍会
  传 `SKIP_TEARDOWN=1` 覆盖；现 workflow 默认 false。
- 正确切换后 Image 中 `S3PRO_SKIP_TEARDOWN` 出现次数 = 0，说明旧“熄屏不拆管线”
  兜底确实不再编入。真 `disp_lcm_suspend`/`disp_lcm_resume` 链路运行。

## 重要修复：vgp4 regulator 引用计数

第一次接入（boot266，commit cf244131）后亮屏和 suspend/resume 已正常，但第一次
suspend 出现：

```
WARNING: CPU: ... at drivers/regulator/core.c:1984 _regulator_disable
unbalanced disables for vgp4
```

原因：原礼物驱动 `lcm_vgp_supply_enable()` 在 `regulator_is_enabled(lcm_vgp)`
为真时直接 return（boot 时 VGP4 已开，没增加引用计数），
`lcm_vgp_supply_disable()` 又无条件 `regulator_disable()`，首次 suspend 就多减。
按 README 的 caveat 修复（commit ddc51bc）：

- enable 每次真正调用 `regulator_enable(lcm_vgp)` 取一次引用；
- disable 前检查 `if (!regulator_is_enabled(lcm_vgp)) return 0;` 防重复关闭。
- 驱动改后大小 22,260B，md5 `fea2b86283a5b3a7388b31d51d66f9b4`

## CI / 产物

| run | main commit | 结果 | artifact | 说明 |
|---|---|---|---|---|
| 52223552739 | 8cbdc793 | success | s3pro-kernel-268 | workflow skip 默认仍 true，**未刷** |
| 52224823340 | cf244131 | success | s3pro-kernel-270 | 真驱动 + skip=0，但 vgp warning，刷为 boot266 用于发现 bug |
| 52226360949 | ddc51bc4 | success | s3pro-kernel-271 | 含 vgp4 修复；**已刷，当前设备** |
| 52227082783 | d38f65a7 | success | s3pro-kernel-272 | uname 修复为 `3.18.119+`；**未刷** |

`boot266`（两个修复前）本地 `work/flash_266/`；`boot271` 来自用户提供的
`Downloads/s3pro-kernel-271.zip`，本地 `work/flash_271/`。

## 实机验证（boot271，ddc51bc，uname 3.18.119++）

- boot=1，uname -v `#1 SMP PREEMPT Mon Dec 28 04:49:19 UTC 2026`
- 驱动启动日志（boot271）：
  ```
  LCM: lcm_vgp_supply_enable pass
  probe id=978 rst=1016 enp=985 enn=987
  nt35523 lcm_init() id = 0 enter
  lcd_id val = 0
  ```
  没有 cmdline `lcm_vendor_id`（日志 failed...），按 GPIO_LCD_ID=0 走 23 项表。
- 自动熄屏：
  29.3s `disp_lcm_suspend` → `lcm_suspend() enter` → `lcm_suspend_power`
  33.1s `disp_lcm_resume_power` → `LCM: lcm_vgp_supply_enable pass` →
  `disp_lcm_resume` → `lcm_resume() enter` → `nt35523 lcm_init() id = 0`
- 手动电源键循环（57.8s sleep → 66.5s resume）也完整跑了 lcm suspend/resume/init。
- dmesg `unbalanced disables for vgp4` 计数：**0**（boot266 为 1）
- 熄屏期间 `mWakefulness=Asleep`、`mScreenState=OFF`；按电源键后
  `mWakefulness=Awake`、`mScreenState=ON`、`mBrightness=80`
- 唤醒后 `screencap` 两次均为真实画面（`work/flash_271/screen_after_boot.png`
  是设置/启动器画面；`screen_cycle2.png` 是锁屏），不是黑屏。

## 版本号修正（已构建，未刷）

之前 build.sh `CONFIG_LOCALVERSION="+"` 又在 git tree 里被
`scripts/setlocalversion` 自动追加一个 `+` → `3.18.119++`。commit d38f65a7
在 build.sh 里 `export LOCALVERSION=""`（显式定义、空值），使 setlocalversion
的 `if test "${LOCALVERSION+set}" != "set"` 不追加 scm plus，最终 UTS_RELEASE
正好恢复原厂 `3.18.119+`。此版 CI run 52227082783 已成功（artifact 18023271491,
s3pro-kernel-272），**尚未刷机**。

## 未做

- 未做长时间（数小时）深睡/多日稳定性；已完成两次短时 suspend→resume + 截图。
- 未在 boot271 上再验证 119+ 版本的运行（272 未刷）。
- 未合并礼物 commit 中与 LCM 无关的 mtk-scpsys/smi/ddp_pwm 等 bring-up 改动；
  实测真驱动在现有树上 suspend/resume 已正常，暂不需要。
