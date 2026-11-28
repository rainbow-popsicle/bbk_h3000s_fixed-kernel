#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断补丁：在 lcm_resume 推表前连续 20 次采样 D-PHY 状态（1ms 间隔），判定 video timing 是否在跑。

=== 目的（2026-11-28，终结"等 VFP"争论）===

单次采样无法区分：
    A. video timing 根本没跑（永远 LP-01）
    B. timing 在跑但采样恰好在 LP 相位（每次值随相位变化）
两者修法完全不同。本补丁连续 20 次读 DSI_STATE_DBG0/DBG1/DSI_START（间隔 1ms）：

判据（20 次 x 1ms = 20ms > 16.67ms 帧周期，必覆盖至少一次 VFP）：
    HS→LP→HS 跳变（含至少一次 4/8→1） → B: timing 在跑 → 查表内容/VM_CMD 写入路径
    20 次全 LP-01                       → A: timing 没跑 → 更晚推表(trigger loop 后 + 不切 CMD)
    20 次全 HS 无跳变                   → C: 卡在 HS → 查 burst 模式配置

缺陷修正（2026-11-28 用户指出）：
1. 原 8ms < 16.67ms 帧周期，拿不到 HS→LP→HS 跳变 → 改 20ms
2. 原读 DSI_INTSTA 有读清副作用，会清掉 CMD_DONE/VM_CMD_DONE 导致后续推表超时 → 改读 DSI_START(只读)
3. 观察者效应：20ms MDELAY 本身推迟推表，若刷机后亮了无法区分"采样证明timing在跑"vs"延迟让VFP出现"
   → 若亮，需另建"只有 MDELAY(20)、不采样"对照组才能归因

=== 技术前提（全部静态验证过）===
- DSI_STATE_DBG0: CTL_STATE_C:9(bit0-8) + HS_TX_STATE_C:5(bit16-20)
- DSI_STATE_DBG1: CTL_STATE_C:15 + HS_TX_STATE_0:5(bit16-20)
- 实测解码: 健康 dbg0=0x00040010(CTL=16,HS=4) / dbg1=0x01080010(HS0=8); 黑屏 dbg0=0x00010001(1,1)
- VM_CMD 由 TS_VFP_EN=1 硬件自动在 VFP 时隙发,不依赖 trigger loop（纠正了"VFP 由 loop 产生"的错误）
- DSI_REG/INREG32 只在 ddp_dsi.c 可见 → 采样函数定义在 ddp_dsi.c, primary_display.c extern 调用

=== 落点 ===
ddp_dsi.c: 在 s3pro_dsi_regs 函数前插入 s3pro_dphy_sample_20()
primary_display.c: 在 extern 段加声明 + 在 lcm_resume(3664) 前调用

注意：本补丁依赖 patch_disp_debug.py 先执行（提供 extern 锚点和 DISPFUNC 环境）。
若 disp_debug 未启用，本补丁自建 extern 声明。

用法：
    python patch_dphy_sample.py <内核树根> [--dry-run]
开关：DPHY_SAMPLE（build.sh 默认 1）
"""

import os
import sys

MARK = "S3PRO_DPHY_SAMPLE"

# 采样函数插入锚点：ddp_dsi.c 里 s3pro_dsi_regs 的定义开头
ANCHOR_DSI = "void s3pro_dsi_regs(const char *tag)\n{"

FUNC_DSI = '''/* S3PRO_DPHY_SAMPLE: 连续 20 次采样 D-PHY 状态，判定 video timing 是否在跑。
 * 20 次 x 1ms = 20ms > 16.67ms 帧周期 -> 一定覆盖至少一次 VFP（否则无法证明 timing 在跑）。
 * 判据: HS->LP->HS 跳变=timing在跑(B); 全LP-01=timing没跑(A); 全HS=卡在HS(新情况C)。
 * 注意: 读 DSI_START 而非 INTSTA —— INTSTA 含 CMD_DONE/VM_CMD_DONE 中断标志，
 *       在某些 MTK 平台是读清/写1清，反复读会清掉标志导致后续推表 DSI_WaitForNotBusy 超时。 */
void s3pro_dphy_sample_20(void)
{
	int k;

	for (k = 0; k < 20; k++) {
		pr_alert("[S3PRO_DPHY_SAMPLE] %d dbg0=%08x dbg1=%08x start=%08x\\n",
			 k, INREG32(&DSI_REG[0]->DSI_STATE_DBG0),
			 INREG32(&DSI_REG[0]->DSI_STATE_DBG1),
			 INREG32(&DSI_REG[0]->DSI_START));
		MDELAY(1);
	}
	pr_alert("[S3PRO_DPHY_SAMPLE] done (20 samples, 20ms > 1 frame)\\n");
}

void s3pro_dsi_regs(const char *tag)
{'''

# primary_display.c: extern 声明插在 s3pro_dsi_regs extern 后
ANCHOR_EXT = "extern void s3pro_dsi_regs(const char *tag);"
NEW_EXT = "extern void s3pro_dsi_regs(const char *tag);\nextern void s3pro_dphy_sample_20(void);  /* S3PRO_DPHY_SAMPLE */"

# 调用插在 lcm_resume 推表前（S3PRO_CMDMODE 注释块里的 disp_lcm_resume）
ANCHOR_CALL = "\tdisp_lcm_resume(pgc->plcm);\n\tif (s3pro_cmd_mode_init)"
NEW_CALL = ("\tpr_alert(\"[S3PRO_DPHY_SAMPLE] === before lcm_resume ===\\n\");\n"
            "\ts3pro_dphy_sample_20();\n"
            "\tdisp_lcm_resume(pgc->plcm);\n"
            "\tif (s3pro_cmd_mode_init)")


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

    if MARK in t_dsi or MARK in t_pd:
        print("  已打过 %s，跳过" % MARK)
        return 0

    # 校验三个锚点
    c_dsi = t_dsi.count(ANCHOR_DSI)
    c_ext = t_pd.count(ANCHOR_EXT)
    c_call = t_pd.count(ANCHOR_CALL)
    print("  锚点匹配: dsi函数=%d extern=%d 调用点=%d" % (c_dsi, c_ext, c_call))
    if c_dsi != 1 or c_ext < 1 or c_call < 1:
        print("!! 锚点异常，中止（disp_debug 补丁可能未先执行）")
        return 1

    t_dsi = t_dsi.replace(ANCHOR_DSI, FUNC_DSI, 1)
    # extern 只加一次（第一个匹配）
    t_pd = t_pd.replace(ANCHOR_EXT, NEW_EXT, 1)
    # 调用点：lcm_resume 前（第二个 disp_lcm_resume 段带 cmd_mode_init 的那个）
    t_pd = t_pd.replace(ANCHOR_CALL, NEW_CALL, 1)

    print("  已在 ddp_dsi.c 加采样函数、primary_display.c 加 extern + lcm_resume 前调用")

    if dry:
        print("\n  [dry-run] 未写文件")
        return 0

    open(dsi, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t_dsi)
    open(pd, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t_pd)

    c = open(dsi, encoding="utf-8", errors="surrogateescape").read()
    p = open(pd, encoding="utf-8", errors="surrogateescape").read()
    checks = {
        "采样函数在 ddp_dsi.c": "void s3pro_dphy_sample_20(void)" in c,
        "20 次循环": "k < 20" in c,
        "读 DBG0/DBG1": "DSI_STATE_DBG0" in c and "DSI_STATE_DBG1" in c,
        "pr_alert tag": "[S3PRO_DPHY_SAMPLE]" in c,
        "extern 声明": "extern void s3pro_dphy_sample_20(void)" in p,
        "调用在 lcm_resume 前": ("s3pro_dphy_sample_20();" in p and
                             p.find("s3pro_dphy_sample_20();") < p.find("disp_lcm_resume(pgc->plcm);\n\tif (s3pro_cmd_mode_init)")),
    }
    print()
    ok = True
    for k, v in checks.items():
        print("  %-26s %s" % (k, "OK" if v else "FAIL"))
        if not v:
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
