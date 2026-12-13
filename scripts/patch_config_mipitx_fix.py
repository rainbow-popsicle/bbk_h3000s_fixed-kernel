#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_CONFIG_MIPITX_FIX：修复 resume 时 ddp_dsi_config 因 MIPITX-on 跳过
DSI mode/DSI_EN 恢复，导致黑屏的根因。

=== 根因（运行时寄存器实锤）===
健康态 trigger:  COM_CTRL=0x12 (DSI_EN=1) MODE_CTRL=0x3 (BURST_VDO) DSI_START=1
黑屏态 config:   COM_CTRL=0x02 (DSI_EN=0) MODE_CTRL=0x0 (CMD mode)  DSI_START=0

ddp_dsi_config() 里:
    if ((MIPITX_IsEnabled(module, cmdq)) && (atomic_read(&PMaster_enable) == 0)) {
        DISPCHECK("mipitx is already init\n");
        goto done;                       <-- 跳过了 DSI_SetMode(video) + clk_HS
    }
stop 之后 MIPITX 仍是 enabled，resume 的 config 走这条分支 goto done，
结果 MODE_CTRL/COM_CTRL 停留在 stop 设置的 CMD mode + DSI_EN=0，
尽管后面的 ddp_dsi_start 会 SetMode(video)，但 ddp_dsi_stop 之后又被 ESD 清掉，
最终稳定黑屏。

=== 本补丁做什么 ===
在该 goto done 之前，显式恢复 DSI 到 video mode 工作状态（幂等）:
    DSI_SetMode(module, cmdq, BURST_VDO_MODE)   -> MODE_CTRL=3
    DSI_clk_HS_mode(module, cmdq, true)          -> LC_HS_TX_EN=1
    DSI_EN=1 (COM_CTRL bit1)                     -> COM_CTRL |= 0x2
这样即使 MIPITX 已初始化，config 也能保证 DSI 处于可送流的 video 状态。

幂等、自检、-Werror 防护。用 pr_alert 打标记 S3PRO_CONFIG_MIPITX_FIX（可编进二进制验证）。

用法: python patch_config_mipitx_fix.py <内核树根> [--dry-run]
开关: CONFIG_MIPITX_FIX=1 时由 build.sh 调用。
"""
import os
import sys

MARK = "S3PRO_CONFIG_MIPITX_FIX"
PR_MARK = "S3PRO_CONFIG_MIPITX_FIX"  # pr_alert 里的字符串，会编进二进制

# 锚点：goto done 分支。用整段唯一匹配。
ANCHOR = '''\tif ((MIPITX_IsEnabled(module, cmdq)) && (atomic_read(&PMaster_enable) == 0)) {
\t\tDISPCHECK("mipitx is already init\\n");
\t\tgoto done;
\t} else {'''

REPL = '''\tif ((MIPITX_IsEnabled(module, cmdq)) && (atomic_read(&PMaster_enable) == 0)) {
\t\tDISPCHECK("mipitx is already init\\n");
\t\t/* S3PRO_CONFIG_MIPITX_FIX: MIPITX already on 时 stop 已把 DSI 打成
\t\t * CMD mode + DSI_EN=0；这里必须在 goto done 前恢复 video 送流态，
\t\t * 否则 config 跳过 SetMode/clk_HS，后续 start 无法送出帧 -> 黑屏。
\t\t * 幂等：开机态这些位本就正确，重复写无害。 */
\t\t{
\t\t\tunsigned s3pro_i = 0;
\t\t\tfor (s3pro_i = DSI_MODULE_BEGIN(module);
\t\t\t     s3pro_i <= DSI_MODULE_END(module); s3pro_i++) {
\t\t\t\tDSI_OUTREGBIT(cmdq, DSI_MODE_CTRL_REG,
\t\t\t\t\t      DSI_REG[s3pro_i]->DSI_MODE_CTRL,
\t\t\t\t\t      MODE, BURST_VDO_MODE);
\t\t\t\tDSI_OUTREGBIT(cmdq, DSI_COM_CTRL_REG,
\t\t\t\t\t      DSI_REG[s3pro_i]->DSI_COM_CTRL,
\t\t\t\t\t      DSI_EN, 1);
\t\t\t\tDSI_OUTREGBIT(cmdq, DSI_PHY_LCCON_REG,
\t\t\t\t\t      DSI_REG[s3pro_i]->DSI_PHY_LCCON,
\t\t\t\t\t      LC_HS_TX_EN, 1);
\t\t\t}
\t\t\tpr_alert("[S3PRO_CONFIG_MIPITX_FIX] restore video mode + DSI_EN + HS\\n");
\t\t}
\t\tgoto done;
\t} else {'''

TARGET_REL = "drivers/misc/mediatek/video/mt8173/dispsys/ddp_dsi.c"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args:
        print("usage: patch_config_mipitx_fix.py <kernel_root> [--dry-run]")
        return 2
    root = args[0]
    path = os.path.join(root, TARGET_REL)
    if not os.path.isfile(path):
        print("!! 找不到目标文件:", path)
        return 1
    text = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    if PR_MARK in text:
        print("== 已打过 S3PRO_CONFIG_MIPITX_FIX，跳过（幂等）")
        return 0
    cnt = text.count(ANCHOR)
    if cnt != 1:
        print("!! 锚点匹配 %d 次（应为 1）" % cnt)
        return 1
    if dry:
        print("dry-run: 锚点匹配 1 次，可安全应用")
        return 0
    new = text.replace(ANCHOR, REPL, 1)
    open(path, "w", encoding="utf-8", errors="surrogateescape").write(new)
    # 自检
    chk = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    checks = {
        "标记存在": PR_MARK in chk,
        "幂等(pr_alert仅1处)": chk.count('pr_alert("[S3PRO_CONFIG_MIPITX_FIX]') == 1,
        "MODE恢复": "MODE, BURST_VDO_MODE" in chk,
        "DSI_EN恢复": "DSI_EN, 1" in chk,
        "HS恢复": "LC_HS_TX_EN, 1" in chk,
        "goto保留": "goto done;" in chk,
        "pr_alert": 'pr_alert("[S3PRO_CONFIG_MIPITX_FIX]' in chk,
    }
    for k, v in checks.items():
        print("  [%s] %s" % ("OK" if v else "FAIL", k))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
