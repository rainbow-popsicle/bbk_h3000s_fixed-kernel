# 电池温度单位 / 原厂 OCV 老化 / GitHub ID（2026-12-27）

本轮基于远端 `main`（起点 `85563080311b`）修改，只动与电池、版本有关的文件。

> **2026-12-27 21:15 后续调整（仅修改仓库，未重新编译/刷机）：**
> GitHub ID 只保留为“构建者”（`KBUILD_BUILD_USER/HOST`，`/proc/version` 里的
> `rainbow-popsicle@github.com/rainbow-popsicle`）；不再拼进 `CONFIG_LOCALVERSION`
> / `uname -r`，避免名字和版本号在一起重复。下面“实机验证”是当时 boot 264 的
> 记录（那版 uname 仍带 ID）；设备现在仍是 boot 264，未重刷。

## 根因与修改

### 1. 电池温度显示小 10 倍：power_supply 的 temp 单位是 0.1℃

`drivers/power/mt81xx/mt_battery_common.c` 的 `battery_update()` 里：

```c
bat_data->BAT_TEMP = BMT_status.temperature;
```

`BMT_status.temperature` 是 **℃ 整数**（dmesg `AvgT=(14),T=(14)`），而
`POWER_SUPPLY_PROP_TEMP` / Android healthd 约定单位是 **0.1℃**。于是真实的
14℃ 被 Android 当成 1.4℃。

修法（`scripts/patch_battery_temp_scale.py`）：

```c
bat_data->BAT_TEMP = BMT_status.temperature * 10;
```

只改对外属性；`BMT_status.temperature`、`gFG_temp`、JEITA、OCV/老化内部仍是 ℃。

### 2. 原厂 OCV 老化：把 `CONFIG_MTK_ENABLE_AGING_ALGORITHM` 开回来

- 原厂 7.0 h3000s defconfig：`CONFIG_MTK_ENABLE_AGING_ALGORITHM=y`、
  `CONFIG_SOC_BY_HW_FG=y`；`LIFETIME_DATA_SUPPORT` / `CUSTOM_BATTERY_CYCLE_AGING_DATA` 默认关。
- 社区移植 defconfig 把 aging 改成了 `is not set`。
- `build.sh` 现在显式 `enable CONFIG_MTK_ENABLE_AGING_ALGORITHM`、`enable CONFIG_SOC_BY_HW_FG`，
  并在 olddefconfig 后断言它们为 `y`。

**踩坑 1：.config 末尾没有换行。** 远端 `inputs/boot.img` 抽出的 `.config`
最后一行是 `CONFIG_MTK_LIS3DH=y` 且无换行。原 `enable()` 直接 `echo >> .config`
把 `CONFIG_MTK_ENABLE_AGING_ALGORITHM=y` 拼到了上一行，Kconfig 静默丢弃。
修复：`enable()` 追加前检测并以 `tail -c 1 | wc -l` 补换行。

**踩坑 2：aging 代码里缺 `reset_parameter_car()`。** 移植树只留下调用
（`battery_aging_check()` 里两处），没有定义；开了宏后编译到该函数才报
`-Werror=implicit-function-declaration`。`scripts/patch_battery_aging_helpers.py`
按 MTK 原版补回（位于同一个 `#if CONFIG_MTK_ENABLE_AGING_ALGORITHM` 区）：

```c
static void reset_parameter_car(void)
{
    battery_meter_ctrl(BATTERY_METER_CMD_HW_RESET, NULL);
    gFG_columb = 0;
}
```

### 3. 构建者显示 GitHub ID（不进入版本号）

- `KERNEL_GHID` 默认 `rainbow-popsicle`
- `export KBUILD_BUILD_USER="$KERNEL_GHID"`、`KBUILD_BUILD_HOST="github.com/$KERNEL_GHID"`
  → `/proc/version` 里出现 `rainbow-popsicle@github.com/rainbow-popsicle`
- `CONFIG_LOCALVERSION` 保持原厂值，**不再追加 GitHub ID**；`uname -r` 不包含名字，
  只保留版本号
- 之前为 uname 后缀准备的 `scripts/patch_vermagic_pin.py` 及其 `build.sh` 调用已移除
- 本轮最终 `.config` 里 `CONFIG_MODULES` 本来就是 `not set`（WLAN 等内建）

## 提交与构建

- `c367723fd9c5070e84fe6ed65f54836865b5c36b` 温度/aging config/GitHub ID 主改动
- `d1f170c1b4d595266eadfb2dff5173889252d331` 修 `.config` 无尾换行导致 enable() 追加失效
- `1273fdf90bf80237d33edd1de438b28c81ac7024` 补回 aging 的 `reset_parameter_car()`
- CI：run `52111285320` success，artifact `17977480929`（`s3pro-kernel-266`），产物 13,921,722 B
- `work/flash_264/boot.img` 7632896 B，
  SHA256 `de2fe3940924f91776e1ade275a18bae876ce6c00293507529b8404663f52390`
- 已刷 `/dev/block/mmcblk0p7`，读回前缀 SHA 一致，重启 26s 开机，boot=1

## 实机验证（boot 264，uptime ~53s）

```
uname -r: 3.18.119+-rainbow-popsicle+
uname -v: #1 SMP PREEMPT Sun Dec 27 12:55:30 UTC 2026
/proc/version: Linux version 3.18.119+-rainbow-popsicle+ (rainbow-popsicle@github.com/rainbow-popsicle) ...
```

```
/sys/class/power_supply/battery/temp = 180
dumpsys battery                      temperature: 180
dmesg healthd: battery ... t=18.0
dmesg S3PRO: car=... soc=61 qmax=7200 ; AvgT=(18),T=(18)
```

`/proc/config.gz`：

```
CONFIG_MTK_ENABLE_AGING_ALGORITHM=y
CONFIG_SOC_BY_HW_FG=y
# CONFIG_MTK_BATTERY_LIFETIME_DATA_SUPPORT is not set
# CONFIG_CUSTOM_BATTERY_CYCLE_AGING_DATA is not set
CONFIG_LOCALVERSION="+-rainbow-popsicle"
```

/proc/kallsyms 能看到 `battery_meter_resume`、`battery_meter_reset`；
`battery_aging_check` 是 static 且被内联进 resume，不再单独出现符号。

## 老化如何才会触发（运行时注意）

- `battery_meter_resume()` → 拔掉充电器（`bat_is_charger_exist()==false`）且
  休眠超过 `OCV_RECOVER_TIME=1800s` 时调用 `battery_aging_check()`
- 第一次 OCV 要求 DOD ≤30，下一次要求 DOD ≥70，两次 DOD 差 ≥60
- `qmax_aging = 100*(aging_car_1-car_2)/(aging_dod_2-aging_dod_1)`；
  相对 7200 老化超过 10%（低于约 6480mAh）才更新 `gFG_BATT_CAPACITY_aging`
- 日常要拔 USB、深度休眠 ≥30 分钟，并经历大的充放电区间；满足后看
  `dmesg | grep -i "aging check"` 的 `before apply aging / new qmax_aging`

刚刷机后 USB 还插着、也没有满足休眠/DOD 条件，所以此刻 dmesg 里还没有
`[aging check]` 触发日志是正常的；配置与编译链已确认到位。
