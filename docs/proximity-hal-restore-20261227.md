# 距离传感器 HAL 修复（2026-12-27，二次固化）

## 现象

- 设备上的距离/光感数值不进入 Android sensorservice；
- 09:00 左右检查时，设备上的 `/vendor/lib64/sensors.mt8173.so` 又是 237848B
  的 GSI/LOS14 版（md5 96b9b4ef75f40c6c184cf13802c4551b），
  会去读本机不存在的 `/dev/m_ps_misc` / `/dev/m_als_misc`；
- 原厂 HAL 是 149356B（md5 a87243aa392cf1cd14791b506b95e75b），
  读 `/dev/hwmsensor` / `/dev/input/event*` / `m_alsps_input`。

本地和远端 `systemfix` 的 manifest 与二进制也都还是 237848B 的错版，
说明之前文档里写的修复并没有真正提交/保留下来。

## 设备修复

1. 备份现有 `/vendor/lib64/sensors.mt8173.so` 到
   `/data/local/tmp/sensors.mt8173.so.bad_gsi`；
2. 换回原厂 `sensors.mt8173.so`（149356B, md5 a87243aa...），
   chown root:root, chmod 644；
3. SELinux `restorecon` 后特别设回 `u:object_r:vendor_file:s0`
   （原厂标签；否则是 system_file:s0）；
4. 重启一次。

## 验证

- 文件 md5 在重启后仍是 `a87243aa392cf1cd14791b506b95e75b`；
- `dumpsys sensorservice` 的 Recent Sensor events 修复前为空，修复后出现
  LIGHT / ACCELEROMETER 实时事件；
- 打开 AIDA64 (`com.finalwire.aida64.HHMainActivity`) 后：
  - active connections 有 PROXIMITY (handle=0x8)；
  - `PROXIMITY: last 10 events` 出现 9.00 数值；
  - 用户手挡/移开观察到 9cm ↔ 0cm 跳变。
- **9 ↔ 0 是正常的**：MTK HAL 把接近传感器做成 FAR/NEAR 二值，
  不是连续测距。手遮挡时为 0，移开为约 9cm。
- 没有改 kernel 驱动或 DTB。

## 同步到 systemfix

- `systemfix/files/vendor/lib64/sensors.mt8173.so` 替换为原厂 149356B 文件；
- `systemfix/manifest.txt` 对应行从
  `644 237848 96b9b4ef... vendor/lib64/sensors.mt8173.so`
  改为
  `644 149356 a87243aa... vendor/lib64/sensors.mt8173.so`。
