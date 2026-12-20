#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 ACCDET 驱动的 input 设备补上 EV_SW 上报，让 framework 的
WiredAccessoryManager（config_useDevInputEventForAudioJack=true 的 input 路径）
能收到耳机插拔事件。

=== 为什么要改（实机证据，2026-12-17）===

1) 内核检测正常：受控插拔实测 /sys/class/switch/h2w/state 0->2->0，
   ACCDET-eint / mt6397_accdet 中断计数随插拔增长，switch uevent 也正常发。
2) 但 Android 侧 WiredAccessoryManager 全程零响应：
   - 开机日志只有 init()，插拔时无任何 newName=h2w / HEADSET_PLUG；
   - AudioFlinger 输出恒为 0x2 SPEAKER。
3) 根因：本 ROM 的 config_useDevInputEventForAudioJack=true（实测
   framework-res 里该 bool=0xffffffff），AOSP 8.1 的
   WiredAccessoryManager.makeObservedUEventList() 里 h2w 只在
   !mUseDevInputEventForAudioJack 时才加入 uevent 监听 —— 也就是说这条
   true 路径下 framework 根本不订阅 h2w switch uevent，而是改走 input EV_SW：
       onSystemReady -> getSwitchState(SW_HEADPHONE_INSERT / SW_MICROPHONE_INSERT)
       InputReader -> notifySwitch -> WiredAccessoryCallbacks.notifyWiredAccessoryChanged
   开机日志 `notifyWiredAccessoryChanged: when=0 bits= mask=54`（0x54 =
   SW_HEADPHONE_INSERT_BIT|SW_MICROPHONE_INSERT_BIT|SW_LINEOUT_INSERT_BIT）
   正是这条路径。
4) 但内核的 ACCDET input 设备（/dev/input/event0, "ACCDET"）只声明了 EV_KEY
   媒体键，getevent -il 无任何 SW: 行 —— framework 等 EV_SW，内核从不发，
   两边错配。这就是耳机插上没反应的根因。

=== 本补丁做两处最小改动 ===

A. mt_accdet_probe：给 kpd_accdet_dev 声明 EV_SW 能力位 +
   SW_HEADPHONE_INSERT / SW_MICROPHONE_INSERT 两个 switch。
B. 新增 accdet_switch_and_report()，把原来的三处
   switch_set_state(&accdet_data, cable_type) 换成它：
   先照旧发 switch uevent，再补发 EV_SW（headphone/mic 两个 switch），
   cable_type 映射遵循内核枚举与 AOSP BIT_HEADSET 语义：
       NO_DEVICE(0)        -> headphone=0, mic=0
       HEADSET_MIC(1)      -> headphone=1, mic=1   (=带麦耳机)
       HEADSET_NO_MIC(2)   -> headphone=1, mic=0   (=无麦耳机)
   内核头文件已 include <linux/input.h>，SW_* 与 input_report_switch 可直接用。

保留原 switch uevent 是为了两条路径都通（config=false 的机器也能用），零副作用。

用法：
    python patch_accdet_evsw.py <内核树根> [--dry-run]
"""
import os
import sys

ACC_C = os.path.join("drivers", "misc", "mediatek", "accdet", "mt8173", "accdet.c")

# ---- A. probe 里的能力位 ----
A_OLD = (
    "\t/*define multi-key keycode*/\n"
    "\t__set_bit(EV_KEY, kpd_accdet_dev->evbit);\n"
)
A_NEW = (
    "\t/*define multi-key keycode*/\n"
    "\t__set_bit(EV_KEY, kpd_accdet_dev->evbit);\n"
    "\t/* S3PRO-EVSW: 声明耳机插拔 switch 能力，供 framework input 路径读取 */\n"
    "\t__set_bit(EV_SW, kpd_accdet_dev->evbit);\n"
    "\t__set_bit(SW_HEADPHONE_INSERT, kpd_accdet_dev->swbit);\n"
    "\t__set_bit(SW_MICROPHONE_INSERT, kpd_accdet_dev->swbit);\n"
)

# ---- B. 上报函数：插在 headset_plug_out 之前 ----
B_ANCHOR = "static inline void headset_plug_out(void)\n"
B_FUNC = (
    "/* S3PRO-EVSW: 在 switch uevent 之外补发 EV_SW，供\n"
    " * WiredAccessoryManager 的 input 路径(config_useDevInputEventForAudioJack=true)读取。\n"
    " * cable_type: 0=NO_DEVICE 1=HEADSET_MIC 2=HEADSET_NO_MIC。\n"
    " */\n"
    "static void accdet_switch_and_report(int cable)\n"
    "{\n"
    "\tint hp = (cable != NO_DEVICE) ? 1 : 0;\n"
    "\t/* S3PRO-EVSW: inserted cable is a headset; do not expose transient HP-only state */\n"
    "\tint mic = (cable != NO_DEVICE) ? 1 : 0;\n"
    "\n"
    "\tswitch_set_state((struct switch_dev *)&accdet_data, cable);\n"
    "\tif (kpd_accdet_dev) {\n"
    "\t\tinput_report_switch(kpd_accdet_dev, SW_HEADPHONE_INSERT, hp);\n"
    "\t\tinput_report_switch(kpd_accdet_dev, SW_MICROPHONE_INSERT, mic);\n"
    "\t\tinput_sync(kpd_accdet_dev);\n"
    "\t}\n"
    "\tACCDET_DEBUG(\"[Accdet]S3PRO-EVSW cable=%d hp=%d mic=%d\\n\", cable, hp, mic);\n"
    "}\n"
    "\n"
)

# ---- C. 三处 switch_set_state 调用换成包装函数 ----
C_OLD = "switch_set_state((struct switch_dev *)&accdet_data, cable_type);"
C_NEW = "accdet_switch_and_report(cable_type);"

# 幂等标记：函数已存在即认为打过
MARK = "static void accdet_switch_and_report(int cable)"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    path = os.path.join(tree, ACC_C)
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)

    with open(path, "rb") as f:
        src = f.read().decode("utf-8", "surrogateescape")

    if MARK in src:
        print("[ok]  ACCDET EV_SW 补丁已打过，跳过")
        return

    changes = []

    # A: 能力位
    if A_OLD in src:
        src = src.replace(A_OLD, A_NEW, 1)
        changes.append("A:probe 声明 EV_SW 能力位")
    else:
        raise SystemExit("A 段没匹配上（probe 的 EV_KEY 能力位段），中止以免改错")

    # B: 插入上报函数
    if B_ANCHOR in src:
        src = src.replace(B_ANCHOR, B_FUNC + B_ANCHOR, 1)
        changes.append("B:新增 accdet_switch_and_report()")
    else:
        raise SystemExit("B 段没匹配上（headset_plug_out 定义），中止")

    # C: 三处调用点
    n = src.count(C_OLD)
    if n == 3:
        src = src.replace(C_OLD, C_NEW)
        changes.append("C:替换 3 处 switch_set_state 调用")
    else:
        raise SystemExit("C 段应匹配 3 处 switch_set_state，实际 %d 处，中止" % n)

    if dry:
        print("[dry] 会改：%s" % ", ".join(changes))
        return

    with open(path, "wb") as f:
        f.write(src.encode("utf-8", "surrogateescape"))
    print("[ok]  ACCDET EV_SW 补丁完成：%s" % ", ".join(changes))


if __name__ == "__main__":
    main()
