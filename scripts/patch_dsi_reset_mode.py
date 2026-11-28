#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证「DPHY_RESET 紧跟 SleepOut」是否是唤醒后 D-PHY 卡在 LP-01 的原因。

=== 源码事实（已逐条核对 ddp_dsi.c）===
ddp_dsi_power_on 的顺序：
    DSI_PHY_clk_switch(true)      开 PLL
    DSI_RestoreRegisters          恢复寄存器
    DSI_SleepOut                  SLEEP_MODE=1 + ULPS_WAKEUP=0x22E09
    DSI_Wakeup                    SLEEPOUT_START 0→1→mdelay(1)→0, SLEEP_MODE=0
    DSI_EnableClk                 DSI_EN=1
    DSI_Reset                     ★ DSI_RESET + DPHY_RESET，紧跟 sleep-out，无延时

实测（141，同内核对照）：
    唤醒后 hs_tx=1（LP-01）、read_id ret=0、trig=0
    健康态  hs_tx=4（HS-0）、read_id ret=1、trig=0x440
    0x0A: 唤醒 0x00 / 健康 0x9C

旁证：MTK 自己在 ddp_dsi_config 里注释掉了 DSI_Reset（ddp_dsi.c:2999），
      说明「reset 时机」是敏感点。

=== 五种模式（debugfs /sys/kernel/debug/s3pro_reset_mode 在线切换）===
    0（默认）  原样：DSI_Reset 紧跟 sleep-out —— 刷机后先用它确认黑屏复现
    1          DSI_Reset 前 mdelay(10)
    2          跳过整个 DSI_Reset（DSI_RESET + DPHY_RESET 都不做）
    3          ★只跳过 DPHY_RESET，保留 DSI_RESET —— 区分两者责任
    4          DSI_Reset 前 mdelay(120)（规格书 t8 = 6 帧 ≈ 100ms）

=== 判据（以 read_id 为主，避免 hs_tx 的相位依赖）===
    主判据：read_id ret == 1 且回读 0x0A == 0x9C（面板真实状态，不受采样相位影响）
    辅判据：trig 持续 0x440
    参考值：hs_tx=4（141 的 20 次采样已证明单次 hs_tx 是相位依赖的，不可单独作结论）

    因果判定：
      mode1/4 有效                  -> 是「时序不够」
      mode3 有效、mode2 也有效      -> DPHY_RESET 确证
      mode3 无效、mode2 有效        -> 是 DSI_RESET 的锅，不是 DPHY_RESET
      全无效                        -> 排除 reset，回到供电/ULPS

=== 注意 ===
dpd_dsi.c 里只有小写 mdelay()（26 处），没有 MDELAY 宏（那是 LCM 层的），
用 MDELAY 会 -Werror=implicit-function-declaration 编译失败。

用法：
    python patch_dsi_reset_mode.py <内核树根> [--dry-run]
开关：DSI_RESET_MODE（build.sh 默认 1）
"""

import os
import sys

MARK = "S3PRO_RESET_MODE"

# ddp_dsi.c: power_on 里 DSI_Reset 那一行（唯一性由锚点上下文保证）
ANCHOR_CALL = (
    "\t\t/* enable clock */\n"
    "\t\tDSI_EnableClk(module, NULL);\n"
    "\n"
    "\t\tDSI_Reset(module, NULL);"
)

# 五种模式。mode 3 内联展开 DSI_Reset 的前半段（只做 DSI_RESET）。
NEW_CALL = (
    "\t\t/* enable clock */\n"
    "\t\tDSI_EnableClk(module, NULL);\n"
    "\n"
    "\t\t/* S3PRO_RESET_MODE: 验证 DSI_Reset（含 DPHY_RESET）紧跟 sleep-out\n"
    "\t\t * 是否打断 D-PHY 状态机（唤醒后 hs_tx=1/LP-01、read_id ret=0）。\n"
    "\t\t *   mode 0 = 原样（默认，用于复现基线）\n"
    "\t\t *   mode 1 = reset 前 mdelay(10)\n"
    "\t\t *   mode 2 = 跳过整个 reset（DSI_RESET + DPHY_RESET）\n"
    "\t\t *   mode 3 = 只跳过 DPHY_RESET，保留 DSI_RESET（区分两者责任）\n"
    "\t\t *   mode 4 = reset 前 mdelay(120)（规格书 t8 = 6 帧 ≈ 100ms）\n"
    "\t\t * debugfs: /sys/kernel/debug/s3pro_reset_mode\n"
    "\t\t * 注意: 本文件只有小写 mdelay()，没有 MDELAY 宏。 */\n"
    "\t\tif (s3pro_reset_mode == 2) {\n"
    "\t\t\tpr_alert(\"[S3PRO_RESET_MODE] mode=2 skip whole DSI_Reset\\n\");\n"
    "\t\t} else if (s3pro_reset_mode == 3) {\n"
    "\t\t\tint si;\n"
    "\t\t\tpr_alert(\"[S3PRO_RESET_MODE] mode=3 DSI_RESET only, skip DPHY_RESET\\n\");\n"
    "\t\t\tfor (si = DSI_MODULE_BEGIN(module); si <= DSI_MODULE_END(module); si++) {\n"
    "\t\t\t\tDSI_OUTREGBIT(NULL, DSI_COM_CTRL_REG, DSI_REG[si]->DSI_COM_CTRL,\n"
    "\t\t\t\t\t      DSI_RESET, 1);\n"
    "\t\t\t\tDSI_OUTREGBIT(NULL, DSI_COM_CTRL_REG, DSI_REG[si]->DSI_COM_CTRL,\n"
    "\t\t\t\t\t      DSI_RESET, 0);\n"
    "\t\t\t}\n"
    "\t\t} else {\n"
    "\t\t\tif (s3pro_reset_mode == 1) {\n"
    "\t\t\t\tmdelay(10);\n"
    "\t\t\t\tpr_alert(\"[S3PRO_RESET_MODE] mode=1 delay 10ms before DSI_Reset\\n\");\n"
    "\t\t\t} else if (s3pro_reset_mode == 4) {\n"
    "\t\t\t\tmdelay(120);\n"
    "\t\t\t\tpr_alert(\"[S3PRO_RESET_MODE] mode=4 delay 120ms before DSI_Reset\\n\");\n"
    "\t\t\t}\n"
    "\t\t\tDSI_Reset(module, NULL);\n"
    "\t\t}"
)

# 全局变量 + debugfs 节点：插在 ddp_dsi.c 的 s3pro_dsi_regs 之前（该函数已有）
ANCHOR_DSI_FN = "void s3pro_dsi_regs(const char *tag)\n{"

DECL = (
    "/* S3PRO_RESET_MODE: 0=原样(默认) 1=delay10 2=skip all 3=skip DPHY only 4=delay120。\n"
    " * 定义成非 static 供 debugfs 注册（在 s3pro_dbg_init_once 里）。\n"
    " * 若 DISP_DEBUG 关闭导致没有 debugfs 节点，则固定使用本默认值。 */\n"
    "int s3pro_reset_mode = 0;\n"
    "\n"
    "void s3pro_dsi_regs(const char *tag)\n"
    "{"
)

# primary_display.c 里注册 debugfs 节点（在 s3pro_dbg_init_once 里加）
ANCHOR_NODE = "\tif (s3pro_cmdmode_dent == NULL)"
NEW_NODE = (
    "\t/* S3PRO_RESET_MODE: 五种 reset 模式在线切换 */\n"
    "\tif (s3pro_resetmode_dent == NULL)\n"
    "\t\ts3pro_resetmode_dent = debugfs_create_u32(\"s3pro_reset_mode\", 0644,\n"
    "\t\t\t\t\t\t\t  NULL, (u32 *)&s3pro_reset_mode);\n"
    "\tif (s3pro_cmdmode_dent == NULL)"
)

# dentry 变量声明
ANCHOR_DENT = "static struct dentry *s3pro_cmdmode_dent;"
NEW_DENT = (
    "static struct dentry *s3pro_cmdmode_dent;\n"
    "static struct dentry *s3pro_resetmode_dent;  /* S3PRO_RESET_MODE */"
)

# extern 声明（primary_display.c 要用 s3pro_reset_mode）
ANCHOR_EXT = "extern int s3pro_cmd_mode_init;"
NEW_EXT = (
    "extern int s3pro_cmd_mode_init;\n"
    "extern int s3pro_reset_mode;  /* S3PRO_RESET_MODE */"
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

    # 锚点校验：ddp_dsi.c 必须精确匹配；primary_display.c 可缺失（DISP_DEBUG 关闭时）
    must = {
        "ddp_dsi.c power_on reset": t_dsi.count(ANCHOR_CALL),
        "ddp_dsi.c s3pro_dsi_regs": t_dsi.count(ANCHOR_DSI_FN),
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
        print("  !! primary_display.c 锚点不全 -> 不做 debugfs 节点（DISP_DEBUG 可能关闭）")
        print("     将固定使用默认 s3pro_reset_mode=0，无法在线切换")

    # 1) ddp_dsi.c: 全局变量 + power_on 里的 reset 改成五模式（必备）
    t_dsi = t_dsi.replace(ANCHOR_DSI_FN, DECL, 1)
    t_dsi = t_dsi.replace(ANCHOR_CALL, NEW_CALL, 1)
    print("  ddp_dsi.c: 加 s3pro_reset_mode + power_on 五模式分支")

    # 2) primary_display.c: dentry + extern + debugfs 节点（可选）
    if have_debugfs:
        t_pd = t_pd.replace(ANCHOR_DENT, NEW_DENT, 1)
        t_pd = t_pd.replace(ANCHOR_EXT, NEW_EXT, 1)
        t_pd = t_pd.replace(ANCHOR_NODE, NEW_NODE, 1)
        print("  primary_display.c: 加 dentry + extern + debugfs 节点（可在线切换）")
    else:
        print("  primary_display.c: 跳过（无锚点），固定使用默认 mode")

    must_checks = {
        "ddp_dsi.c 有 s3pro_reset_mode 定义": "int s3pro_reset_mode = 0;" in t_dsi,
        "mode==2 分支": "s3pro_reset_mode == 2" in t_dsi,
        "mode==3 分支": "s3pro_reset_mode == 3" in t_dsi,
        "mode==1 用 mdelay(10)": "mdelay(10);" in t_dsi,
        "mode==4 用 mdelay(120)": "mdelay(120);" in t_dsi,
        "只用小写 mdelay（无 MDELAY）": "MDELAY(" not in t_dsi,
        "power_on 仍有 DSI_Reset": "DSI_Reset(module, NULL);" in t_dsi,
        "mode3 内联 DSI_RESET": "DSI_RESET, 1" in t_dsi,
        "mode3 不写 DPHY_RESET（代码，排除注释）": (
            "DPHY_RESET, 1" not in t_dsi.split("s3pro_reset_mode == 3")[1].split("} else {")[0]
            if "s3pro_reset_mode == 3" in t_dsi else False),
        "pr_alert tag": "[S3PRO_RESET_MODE]" in t_dsi,
        "ddp_dsi.c 花括号平衡": t_dsi.count("{") == t_dsi.count("}"),
    }
    opt_checks = {
        "primary 有 extern": "extern int s3pro_reset_mode;" in t_pd,
        "primary 有 debugfs 节点": 'debugfs_create_u32("s3pro_reset_mode"' in t_pd,
        "primary 有 dentry": "s3pro_resetmode_dent" in t_pd,
        "primary_display.c 花括号平衡": t_pd.count("{") == t_pd.count("}"),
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
            print("  %-40s SKIP（无 debugfs）" % k)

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
