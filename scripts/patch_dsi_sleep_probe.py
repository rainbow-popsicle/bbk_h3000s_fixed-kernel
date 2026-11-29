#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证「ULPS 退出握手（SLEEPOUT_START）是否完成」。

=== 为什么查这个 ===
已排除（全部实测）：等VFP / cmd_mode / 参数 / tim4 / vgp4 / DPHY_RESET时序 /
dual_dsi_type / RST时序 / keep_power / power_off没执行 / TPS65132。
剩余唯一未观测的环节：面板是否真的退出了 ULPS。

=== 源码事实（ddp_dsi.c）===
DSI_Wakeup @597:
    DSI_START.SLEEPOUT_START = 0;
    DSI_START.SLEEPOUT_START = 1;    // 触发硬件 sleep-out
    mdelay(1);                        // ★ 只等 1ms
    DSI_START.SLEEPOUT_START = 0;
    DSI_MODE_CTRL.SLEEP_MODE = 0;

★ 科学修正（2026-11-28 审查）：
  规格书 t8 原文 = Min 6µs（电气等待），备注的 "6 frames (VS)" 是另一回事——
  display-on 后靠视频流持续 6 帧才开背光，靠的是 trigger loop 在跑，不是 mdelay 空等。
  本补丁的 mdelay 可调是验证「SLEEPOUT_START 硬件电气握手是否充分」（µs 级），
  不是为了凑 t8 的 6 帧；mdelay(100) 不产生视频帧，trigger loop 在 lcm_resume 之后才启动。

=== 位域（ddp_reg.h，已逐条核对）===
DSI_START_REG      : DSI_START=bit0, SLEEPOUT_START=bit2, VM_CMD_START=bit16
DSI_INT_STATUS_REG : VM_CMD_DONE=bit5, SLEEPOUT_DONE=bit6, BUSY=bit31
DSI_MODE_CTRL_REG  : MODE=bit0-1, SLEEP_MODE=bit20

注意：实测 dsi_start=0x00010001 里的 bit16 是 VM_CMD_START，不是 SLEEPOUT_START。
      SLEEPOUT_START(bit2) 从未被观测过。

=== 本补丁做两件事 ===
1. 打印三个关键位（tag [S3PRO_SLEEP_PROBE]）：
      mode_ctrl 的 SLEEP_MODE、intsta 的 SLEEPOUT_DONE、start 的 SLEEPOUT_START
   → 直接回答「面板退没退出 ULPS」
2. 把 DSI_Wakeup 里的 mdelay(1) 改成可调（默认 1，可用 debugfs 改 0/10/50/100/120）
   → 测试「等得不够久」

判据（修正版——观测的是【控制器侧】状态，不等于面板侧）：
    SLEEP_MODE 唤醒后=1（健康态=0）  → 控制器还在 sleep，硬证据，找到根因
    SLEEPOUT_DONE 唤醒后=0           → 参考（此位是中断状态位，可能读清；健康态稳定后
                                       也可能已被中断处理清成 0，不能单独当根因）
    SLEEPOUT_START after_wakeup=0    → 预期值！此位是脉冲（0→1→mdelay→0），
                                       函数返回时本就是 0，不能证明握手没发生
    主判据 = SLEEPOUT_DONE（握手回执）+ read_id ret/RD_RDY/CMD_DONE（面板侧响应）
    SLEEPOUT_DONE=1 但黑 → 硬件握手完成，问题在推表/骨架；=0 → 握手未完成
                    转 D-PHY/LK 初始化或骨架，但不要断言 ULPS 完全排除

注意：读 DSI_INTSTA.SLEEPOUT_DONE 可能有读清副作用，本探针只读一次、用于诊断。

用法：
    python patch_dsi_sleep_probe.py <内核树根> [--dry-run]
开关：DSI_SLEEP_PROBE（build.sh 默认 1）
"""

import os
import sys

MARK = "S3PRO_SLEEP_PROBE"

# 1) DSI_Wakeup 里的 mdelay(1) → 可调
ANCHOR_WAKEUP = (
    "\t\tDSI_OUTREGBIT(cmdq, DSI_START_REG, DSI_REG[i]->DSI_START, SLEEPOUT_START, 1);\n"
    "\t\tmdelay(1);\n"
)
NEW_WAKEUP = (
    "\t\tDSI_OUTREGBIT(cmdq, DSI_START_REG, DSI_REG[i]->DSI_START, SLEEPOUT_START, 1);\n"
    "\t\t/* S3PRO_SLEEP_PROBE: ★ 唯一硬件回执 = DSI_INTSTAT.SLEEPOUT_DONE(bit6)。\n"
    "\t\t * 必须在本行（SLEEPOUT_START=1）之后、等够硬件握手时间内读取；\n"
    "\t\t * 函数返回后再读或读 SLEEP_MODE 都是循环论证（后者是 CPU 自己写的影子值）。\n"
    "\t\t * SLEEPOUT_DONE 是硬件置位（INTEN=0 也会置位），但可能读清，故只读一次。\n"
    "\t\t * 采到 1 -> 握手完成；采到 0 -> 未完成（或窗口不够）。 */\n"
    "\t\t{\n"
    "\t\t\tunsigned int hs_st, hs_is;\n"
    "\t\t\tudelay(500);\n"
    "\t\t\ths_is = INREG32(&DSI_REG[i]->DSI_INTSTA);\n"
    "\t\t\ths_st = INREG32(&DSI_REG[i]->DSI_START);\n"
    "\t\t\tpr_alert(\"[S3PRO_SLEEP_PROBE] handshake dsi%d intsta=%08x SLEEPOUT_DONE=%u "
    "start=%08x SLEEPOUT_START=%u (sampled 500us after trigger)\\n\",\n"
    "\t\t\t\t i, hs_is, (hs_is >> 6) & 0x1, hs_st, (hs_st >> 2) & 0x1);\n"
    "\t\t}\n"
    "\t\tif (s3pro_wakeup_delay > 1)\n"
    "\t\t\tmdelay(s3pro_wakeup_delay);\n"
    "\t\telse\n"
    "\t\t\tmdelay(1);\n"
)

# 1b) 在 DSI_Wakeup 调用之后插入探针调用（power_on 里唯一一处）
ANCHOR_CALL_WAKEUP = "\t\tDSI_Wakeup(module, NULL);\n"
NEW_CALL_WAKEUP = (
    "\t\tDSI_Wakeup(module, NULL);\n"
    "\t\ts3pro_sleep_probe(\"after_wakeup\");  /* S3PRO_SLEEP_PROBE: 握手刚结束 */\n"
)

# 1c) extern 声明（ddp_dsi.c 里 s3pro_sleep_probe 定义在 s3pro_dsi_regs 之前，
#     但 power_on 在更前面，所以要前向声明）
ANCHOR_FWD = "DSI_STATUS DSI_SleepOut(DISP_MODULE_ENUM module, cmdqRecHandle cmdq)"
NEW_FWD = (
    "/* S3PRO_SLEEP_PROBE 前向声明：DSI_Wakeup 在变量定义之前使用，\n"
    " * 少一个声明就是 -Werror=undeclared 编译失败（CI 实测踩过）。\n"
    " * 锚点用 DSI_SleepOut 定义（在 DSI_Wakeup 之前），不能用 MIPITX_IsEnabled（在其后）。 */\n"
    "extern int s3pro_wakeup_delay;\n"
    "void s3pro_sleep_probe(const char *tag);\n"
    "\n"
    "DSI_STATUS DSI_SleepOut(DISP_MODULE_ENUM module, cmdqRecHandle cmdq)"
)

# 2) 全局变量 + 打印函数，插在 s3pro_dsi_regs 之前
ANCHOR_DSI_FN = "void s3pro_dsi_regs(const char *tag)\n{"

DECL = (
    "/* S3PRO_SLEEP_PROBE: SLEEPOUT_START 电气握手延时（ms）。默认 1 = 原行为。\n"
    " * 验证 µs 级电气握手是否充分，可试 0/10/50。不是规格书 t8 的 6 帧——\n"
    " * 那靠视频流持续运行(trigger loop)，mdelay 空等不产生帧。 */\n"
    "int s3pro_wakeup_delay = 1;\n"
    "\n"
    "/* S3PRO_SLEEP_PROBE: 打印 ULPS 退出的关键位（【控制器侧】状态，非面板侧）。\n"
    " *   DSI_MODE_CTRL.SLEEP_MODE(bit20)  = ⚠️ CPU 自己写的影子值，**不能**当硬件回执\n"
    " *   DSI_INTSTA.SLEEPOUT_DONE(bit6)   = 中断状态位，可能读清；健康态稳定后\n"
    " *                                      也可能已被清 0，仅作参考，需配合 INTEN\n"
    " *   DSI_START.SLEEPOUT_START(bit2)   = 脉冲位(0→1→mdelay→0)，after_wakeup\n"
    " *                                      读到 0 是【预期】，不能证明握手没发生\n"
    " * 位域来自 ddp_reg.h（已逐条核对）；dsi_start 的 bit16 是 VM_CMD_START，\n"
    " * 不是 SLEEPOUT_START。面板侧是否退出 ULPS 需 read_id/trig(BTA) 验证。 */\n"
    "void s3pro_sleep_probe(const char *tag)\n"
    "{\n"
    "\tint i;\n"
    "\n"
    "\tfor (i = 0; i < 2; i++) {\n"
    "\t\tunsigned int mc = INREG32(&DSI_REG[i]->DSI_MODE_CTRL);\n"
    "\t\tunsigned int is = INREG32(&DSI_REG[i]->DSI_INTSTA);\n"
    "\t\tunsigned int ie = INREG32(&DSI_REG[i]->DSI_INTEN);\n"
    "\t\tunsigned int st = INREG32(&DSI_REG[i]->DSI_START);\n"
    "\n"
    "\t\t/* SLEEPOUT_DONE 是中断状态位(可能读清)，配合 INTEN 判读；\n"
    "\t\t * SLEEPOUT_START 是脉冲位，after_wakeup=0 为预期，不作判据。 */\n"
    "\t\tpr_alert(\"[S3PRO_SLEEP_PROBE] %s dsi%d mode_ctrl=%08x MODE=%u SLEEP_MODE=%u | "
    "intsta=%08x SLEEPOUT_DONE=%u inten=%08x DONE_EN=%u | "
    "start=%08x SLEEPOUT_START=%u(pulse)\\n\",\n"
    "\t\t\t tag, i, mc, (mc >> 0) & 0x3, (mc >> 20) & 0x1,\n"
    "\t\t\t is, (is >> 6) & 0x1, ie, (ie >> 6) & 0x1,\n"
    "\t\t\t st, (st >> 2) & 0x1);\n"
    "\t}\n"
    "}\n"
    "\n"
    "void s3pro_dsi_regs(const char *tag)\n"
    "{"
)

# 3) primary_display.c: extern + debugfs 节点
ANCHOR_EXT = "extern int s3pro_cmd_mode_init;"
NEW_EXT = (
    "extern int s3pro_cmd_mode_init;\n"
    "extern int s3pro_wakeup_delay;        /* S3PRO_SLEEP_PROBE */\n"
    "extern void s3pro_sleep_probe(const char *tag);  /* S3PRO_SLEEP_PROBE */"
)

ANCHOR_DENT = "static struct dentry *s3pro_cmdmode_dent;"
NEW_DENT = (
    "static struct dentry *s3pro_cmdmode_dent;\n"
    "static struct dentry *s3pro_wakeupdent;  /* S3PRO_SLEEP_PROBE */"
)

ANCHOR_NODE = "\tif (s3pro_cmdmode_dent == NULL)"
NEW_NODE = (
    "\t/* S3PRO_SLEEP_PROBE: sleep-out 握手延时(ms) */\n"
    "\tif (s3pro_wakeupdent == NULL)\n"
    "\t\ts3pro_wakeupdent = debugfs_create_u32(\"s3pro_wakeup_delay\", 0644,\n"
    "\t\t\t\t\t\t      NULL, (u32 *)&s3pro_wakeup_delay);\n"
    "\tif (s3pro_cmdmode_dent == NULL)"
)


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    dsi = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                       "dispsys", "ddp_dsi.c")
    pd = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                      "videox", "primary_display.c")
    for p in (dsi, pd):
        if not os.path.exists(p):
            raise SystemExit("找不到文件: %s" % p)

    t_dsi = open(dsi, encoding="utf-8", errors="surrogateescape").read()
    t_pd = open(pd, encoding="utf-8", errors="surrogateescape").read()

    if MARK in t_dsi:
        print("  已打过 %s，跳过" % MARK)
        return 0

    must = {
        "ddp_dsi.c DSI_Wakeup mdelay(1)": t_dsi.count(ANCHOR_WAKEUP),
        "ddp_dsi.c s3pro_dsi_regs": t_dsi.count(ANCHOR_DSI_FN),
        "ddp_dsi.c DSI_Wakeup 调用点": t_dsi.count(ANCHOR_CALL_WAKEUP),
        "ddp_dsi.c 前向声明锚点": t_dsi.count(ANCHOR_FWD),
    }
    optional = {
        "primary dentry": t_pd.count(ANCHOR_DENT),
        "primary extern": t_pd.count(ANCHOR_EXT),
        "primary node": t_pd.count(ANCHOR_NODE),
    }
    print("  必备锚点: %s" % ", ".join("%s=%d" % (k, v) for k, v in must.items()))
    print("  可选锚点: %s" % ", ".join("%s=%d" % (k, v) for k, v in optional.items()))
    for k, v in must.items():
        if v != 1:
            print("!! 必备锚点 %s 匹配 %d 次（应为 1），中止" % (k, v))
            return 1
    have_debugfs = all(v == 1 for v in optional.values())
    if not have_debugfs:
        print("  !! primary 锚点不全 -> 不做 debugfs 节点，固定 mdelay(1)（原行为）")

    t_dsi = t_dsi.replace(ANCHOR_DSI_FN, DECL, 1)
    t_dsi = t_dsi.replace(ANCHOR_WAKEUP, NEW_WAKEUP, 1)
    t_dsi = t_dsi.replace(ANCHOR_CALL_WAKEUP, NEW_CALL_WAKEUP, 1)
    t_dsi = t_dsi.replace(ANCHOR_FWD, NEW_FWD, 1)
    print("  ddp_dsi.c: 加变量 + 探针函数 + Wakeup 可调延时 + 探针调用点 + 前向声明")

    if have_debugfs:
        t_pd = t_pd.replace(ANCHOR_DENT, NEW_DENT, 1)
        t_pd = t_pd.replace(ANCHOR_EXT, NEW_EXT, 1)
        t_pd = t_pd.replace(ANCHOR_NODE, NEW_NODE, 1)
        print("  primary_display.c: 加 debugfs 节点 s3pro_wakeup_delay")

    must_checks = {
        "s3pro_wakeup_delay 定义": "int s3pro_wakeup_delay = 1;" in t_dsi,
        "s3pro_sleep_probe 定义": "void s3pro_sleep_probe(const char *tag)" in t_dsi,
        "打印 SLEEP_MODE": "SLEEP_MODE=%u" in t_dsi,
        "打印 SLEEPOUT_DONE": "SLEEPOUT_DONE=%u" in t_dsi,
        "打印 SLEEPOUT_START": "SLEEPOUT_START=%u" in t_dsi,
        "Wakeup 里用了变量": "s3pro_wakeup_delay > 1" in t_dsi,
        "保留原 mdelay(1) 分支": "mdelay(1);" in t_dsi,
        "pr_alert tag": "[S3PRO_SLEEP_PROBE]" in t_dsi,
        "★ 探针有调用点": 's3pro_sleep_probe("after_wakeup")' in t_dsi,
        "★ MARK 在 pr_alert 里（保证进镜像）": 'pr_alert("[S3PRO_SLEEP_PROBE]' in t_dsi,
        "★ 有前向声明(函数)": "void s3pro_sleep_probe(const char *tag);" in t_dsi,
        "★ 有前向声明(变量)": "extern int s3pro_wakeup_delay;" in t_dsi,
        "★ 变量声明在Wakeup之前": (t_dsi.find("extern int s3pro_wakeup_delay;") > 0 and
                              t_dsi.find("extern int s3pro_wakeup_delay;") < t_dsi.find("DSI_STATUS DSI_Wakeup(")),
        "只用小写 mdelay": "MDELAY(" not in t_dsi,
        "ddp_dsi.c 花括号": t_dsi.count("{") == t_dsi.count("}"),
    }
    opt_checks = {
        "primary extern": "extern int s3pro_wakeup_delay;" in t_pd,
        "primary debugfs": 'debugfs_create_u32("s3pro_wakeup_delay"' in t_pd,
        "primary 花括号": t_pd.count("{") == t_pd.count("}"),
    }
    print()
    ok = True
    for k, v in must_checks.items():
        print("  %-40s %s" % (k, "OK" if v else "FAIL"))
        if not v:
            ok = False
    if have_debugfs:
        for k, v in opt_checks.items():
            print("  %-40s %s" % (k, "OK" if v else "FAIL"))
            if not v:
                ok = False
    else:
        for k in opt_checks:
            print("  %-40s SKIP" % k)

    if not ok:
        print("\n!! 自检未通过，不写文件")
        return 1

    if dry:
        print("\n  [dry-run] 未写文件")
        return 0

    open(dsi, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t_dsi)
    open(pd, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t_pd)
    print("\n  %s 完成" % MARK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
