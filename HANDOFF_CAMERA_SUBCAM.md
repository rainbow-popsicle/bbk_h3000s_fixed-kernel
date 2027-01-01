# h3000s 副摄（前置 SP2509）修复交接——**已修复完成**（2027-01-01 19:02）

> **当前状态：按原厂 3.18.35 标准对齐后，主摄 + 前置双摄全部正常出图，冷启动复测通过，commit `4519357b`，设备 boot sha256 `12f1324a…`。**
> 完整报告：`work/camera_reports/REPORT_CAMERA_FRONT_FIX.md`；主摄报告：`REPORT_CAMERA_FIX.md`；取证与方案：`HAL_SENSOR_TABLE.md`、`STOCK_BOOT_CAMERA.md`、`PLAN_FRONT_CAMERA_FIX.md`。
> 历史回滚记录（§0）与排查弯路（§3）保留作过程档案；副摄早期 WIP 仍在分支 `subcam-wip`(9935d663)，**无需使用**。
>
> **实际落地方案（与下文 §2「未来路线」的区别）**：最终采用**原厂标准对齐**——`kd_sensorlist.h` 按原厂 4 槽（idx1=0x30c9 NULL 占位、idx2=SP2509）+ `mt_cam_h3000s.c` 的 SP2509 用**原厂 `PowerOnList` #4**（PDN 脉冲/DOVDD/MCLK/AVDD，无 DVDD/AFVDD）+ sub 双开 MCLK1&2；**未**采用下文提到的 s5k3l6 式时序、200ms 间隔、`kdSetDriver` socket 过滤或列表置首等实验手段。GitHub main `9e67900b`（代码 `4519357b`）。§1/§2/§3/§4 仅作历史取证与弯路档案。

---

## 0. 回滚记录（18:05-18:08，已完成）

| 项 | 状态 |
|---|---|
| 设备内核 | 已刷回 `boot_cam2`（交付版，sha256 `9e724f1d…`，分区 `/dev/block/mmcblk0p7` 回读校验一致） |
| 主摄验证 | ✅ 快门 enabled=true，实拍 `IMG_20270101_180716.jpg`（1.5MB），无崩溃 |
| 仓库 main | 已指回 `25867fb9`（force update）——*18:08 历史状态；19:02 已前进至 `9e67900b`（含 `4519357b` 标准修复）* |
| 副摄 WIP | 分支 `subcam-wip` = `9935d663`（含 235305fa…9935d663 全部副摄实验） |
| 本地工作区 | 4 个改动文件已恢复到交付版本：`scripts/patch_camera.py`、`kernel-patches/camera/mt_cam_h3000s.c`、`sp2509mipi_Sensor.c`、`gc2375mipi_Sensor.c` |
| 用户层 | 副摄实验未动用户层，无需回滚 |

## 1. 已查明的硬件事实（实证，未来继续修时直接用）

| 项 | 值 | 证据 |
|---|---|---|
| 副摄型号 | **SP2509**，ID=0x2509 | raw I2C 深度转储 reg02/03 = 0x25/0x09 |
| 副摄 I2C | **写地址 0x7a（7-bit 0x3d）**，adapter 11（内核 bus 7） | raw 扫描 `[gpw-i2cscan][S] 0x3d ACK`；DOOGEE 的 0x7a 本来就对 |
| 主摄 bus | adapter 8（bus 4）：0x10=传感器(0x30c6)、0x0c=AF、0x50=EEPROM；S 总线 0x6b=bq24196 充电 IC（勿混淆） | raw 扫描 |
| SP2509 读协议 | 写 `0xfd=0x00` 选 bank，读 0x02/0x03=ID | 与 DOOGEE 驱动一致 |
| **前置时钟接在 MCLK1** | sub socket 必须同时开 MCLK1+MCLK2（MCLK2-only 永不 ACK） | cam6 双开成功 / cam7-9 仅 MCLK2 全失败 |
| **SP2509 用自己的上电时序起来不了** | 首个新鲜窗口也 NACK；而用 **s5k3l6 式时序**（RST low→LDO→AVDD→DOVDD→DVDD→AFVDD→MCLK→RST high）它 78ms 内就能读 ID | cam12 探针 vs cam14（sp2509 首位仍死） |
| **7.0 HAL 有固定的「内核索引→期望 ID」表** | HAL idx0=s5k3l6mipiraw(0x30C6)、idx1=s5k3l6mipiraw_litearray(**0x30C9**)、后续含 sp2509mipiraw/gc2375 等；HAL 按索引发内核，内核 kdSensorList 顺序必须与之对齐，否则永远 mismatch | cam13 主摄 idx0 巧合对齐找到 0x30c6；cam14 重排后主摄被 idx1(0x30c9) 错误绑定 → 快门 disabled |
| HAL 期望 ID 会"错位匹配" | 内核读到的原始 ID 会返回给 HAL 与其表匹配：57ms 窗口内传感器报过 0x30c9（非 0x30c6） | cam14 logcat `found <0x30c9/s5k3l6mipiraw_litearray>` |

## 2. 最重要的教训：**内核 kdSensorList 顺序必须对齐 7.0 HAL 的固定列表**

这是副摄没修通的**根本原因**（比 I2C 地址、MCLK、电源循环都更底层）：

- 7.0 HAL（libcam.halsensor.so）内部有一张编译死传感器表：`索引 → 驱动名 + 期望 ID`。搜索时 HAL 逐索引发 ioctl，内核按 `pDrvIndex & 0xFFFF` 查自己的 kdSensorList 并上电探测，把**读到的原始 ID** 返回给 HAL 与它的表匹配。
- cam13（内核列表 [s5k3l6, sp2509, gc2375]）：HAL idx0 期望 s5k3l6mipiraw/0x30C6，内核 idx0 恰好是 s5k3l6 → 主摄找到 ✓；但 HAL 表中 **sp2509mipiraw 不在 idx1**（idx1 期望 litearray/0x30C9），所以即使 SP2509 驱动读通，HAL 也判 mismatch——**永远找不到副摄**。
- cam14（重排 [sp2509, s5k3l6, …]）：主摄被错绑到 idx1(litearray) → 应用层快门 disabled、无法拍照 → **这是回滚的原因**。

### 未来继续修副摄的正确路线（按此顺序）

1. **提取 HAL 的固定表**：从 7.0 blob `libcam.halsensor.so`（本地 `work/camera_compat/device_vendor/libcam.halsensor.so`，或 7.0 zip）里解析传感器名指针数组顺序 + 各驱动期望 ID；或用 cam14 的 logcat 逐索引试探（每个 idx 的期望 ID 会在 `found <ID/name>` 或 mismatch 中暴露）。
2. **内核按 HAL 表顺序排 kdSensorList**：把 SP2509 放到 HAL 表中 `sp2509mipiraw` 的那个索引上（必要时用空条目/stock 驱动占位对齐索引），同时保证 s5k3l6 在 HAL idx0。
3. **SP2509 换用 s5k3l6 式上电时序**（改 `mt_cam_h3000s.c` PowerOnList 的 SP2509 条目），保留 MCLK1+2 双开、200ms 掉电间隔、3×150ms ID 轮询（均在 subcam-wip 分支）。
4. CI 编译刷机验证：`dumpsys media.camera` 应出现 2 个设备（Front）；冷启动复测。
5. 验证时注意主摄不能被 idx1 错绑——每次改列表后先确认 `found <0x30c6/s5k3l6mipiraw>`（而非 0x30c9/litearray）再测副摄。

## 3. 已尝试并确认的弯路（勿重试）

1. 地址表 0x7a→0x60 假设（0x7a 本来就对，cam3）。
2. kdSetI2CSpeed "破坏总线"（cam9-10，当时是 MCLK2-only 的叠加假象；驱动里该调用已删，保留无害）。
3. 加启动延时/轮询加码到 14×350ms（cam7-9，时钟没开/时序不对时无效）。
4. 200ms 掉电间隔（cam13，无效——不是电源循环问题，是时序本身 + HAL 索引错位）。
5. kdSensorList 全局重排 SP2509 置首（cam14，**弄坏主摄**——HAL 索引错位，已回滚）。

## 4. 证据文件

| 文件 | 内容 |
|---|---|
| `work/camera_compat/fwprobe_dmesg.txt` | 框架探针成功 vs 驱动 NACK 时间线（cam12） |
| `work/camera_compat/i2cscan_dmesg.txt` / `deepdump_dmesg.txt` | raw 总线扫描；0x3d 深度转储（SP2509 身份证据） |
| `work/camera_compat/reorder_logcat.txt` | cam14：HAL 索引→期望 ID 的实证（`found <0x30c9/…litearray>`） |
| `work/camera_compat/offgap_dmesg.txt` | cam13：200ms 间隔无效证据 |
| `work/camera_compat/device_vendor/libcam.halsensor.so` | **HAL 固定表所在地**（路线第 1 步的解析对象） |
| `scripts/patch_camera.py`（交付版） | 内核接线；raw 扫描/iread 诊断函数在 subcam-wip 分支版本里 |

## 5. 回滚锚点与工具

- 设备备份：`/data/local/tmp/boot_cam1.img`、`boot_cam2.img`（=当前内核）、`boot_ql16.img`；HAL 备份 `/data/local/tmp/camwrap_backup/`
- GitHub：main=`25867fb9`（交付），subcam-wip=`9935d663`（WIP）；提交/CI 工具 `work/camera_compat/{gh_commit_files,dispatch_ci,ci_wait,get_artifact}.py`（网络一律加 `no_proxy='*'`）
- 本地 boot 产物：`work/flash_cam2/`=交付版；`work/flash_cam3..14/`=副摄实验版（勿刷）
