#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_ULPS_WAKEUP_FIX：A/B 验证开关 —— 把 DSI_SleepOut 的 ULPS_WAKEUP
从 0x22E09 改成 0x23000（健康态实测值）。默认【关闭】，由 build.sh 开关控制。

=== 重要背景（2026-12-18 严肃核实，勿删）===
本补丁来自 2026-11-27 的"改值实验"。后续 12-18 的最终整合报告指出：
  - 原厂 LOS14.1 的 DSI_SleepOut 也写 0x22e09（Ghidra C 级反编译铁证：
    `*(dsi+0x120) = (*(dsi+0x120) & 0xfff00000) | 0x22e09`），
    所以"原厂没有 0x22e09"的说法是错的（旧结论用错立即数搜索方法）。
  - 我方源码 ddp_dsi.c 的写入路径【本就已对齐原厂】：
    `DSI_SleepOut(module, NULL)` 在 power_on 里调用，
    `DSI_OUTREGBIT(NULL,...)` 展开为 CPU 直写（mt_reg_sync_writel），
    与原厂 cpu 路径语义一致。
  - 因此【改值不是修复】，0x23000 只是"健康态实测值"，可能是果不是因。

=== 本补丁的定位 ===
按最终整合报告 §3.3-3 的要求，做成 A/B 开关、默认 0，仅用于受控实验：
  - 打开（ULPS_WAKEUP_FIX=1）：把值改成 0x23000，看 trig 是否变 0x440
  - 关闭（默认）：保持原厂 0x22e09
只有 CI 显式传 ULPS_WAKEUP_FIX=1 时 build.sh 才会调用本脚本。
任何把它当成"已确认修复"的说法都是错的——它是验证性 A/B。

用法: python patch_ulps_wakeup.py <内核树根> [--dry-run]
"""

import os
import sys

MARK = "S3PRO_ULPS_FIX"

OLD = ("\t\t/* cycle to 1ms for 520MHz */\n"
       "\t\tDSI_OUTREGBIT(cmdq, DSI_PHY_TIMCON4_REG, DSI_REG[i]->DSI_PHY_TIMECON4, ULPS_WAKEUP,\n"
       "\t\t\t      0x22E09);")

NEW = ("\t\t/* S3PRO_ULPS_FIX (A/B 验证, 默认关): 原厂同样写 0x22e09，\n"
       "\t\t * 源码路径本已对齐原厂；此改动仅为验证 0x23000 健康值是否为因。 */\n"
       "\t\tpr_alert(\"[S3PRO_ULPS_FIX] ULPS_WAKEUP -> 0x23000 (A/B test)\\n\");\n"
       "\t\tDSI_OUTREGBIT(cmdq, DSI_PHY_TIMCON4_REG, DSI_REG[i]->DSI_PHY_TIMECON4, ULPS_WAKEUP,\n"
       "\t\t\t      0x23000);")


def brace_balance(s):
    depth = 0
    in_str = False
    esc = False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
    return depth


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    path = os.path.join(tree, "drivers", "misc", "mediatek", "video", "mt8173",
                        "dispsys", "ddp_dsi.c")
    if not os.path.exists(path):
        raise SystemExit("找不到 ddp_dsi.c: %s" % path)
    print("  目标: %s" % os.path.relpath(path, tree))

    t = open(path, encoding="utf-8", errors="surrogateescape").read()

    if MARK in t:
        print("  已打过 %s，跳过" % MARK)
        return 0

    cnt = t.count(OLD)
    if cnt != 1:
        print("!! 锚点匹配 %d 次（应为 1），中止" % cnt)
        return 1

    t = t.replace(OLD, NEW, 1)
    print("  已把 DSI_SleepOut 的 ULPS_WAKEUP 0x22E09 -> 0x23000 (A/B)")

    if dry:
        print("\n  [dry-run] 未写文件")
        return 0

    open(path, "w", encoding="utf-8", errors="surrogateescape", newline="").write(t)

    c = open(path, encoding="utf-8", errors="surrogateescape").read()
    checks = {
        "标记存在": MARK in c,
        "标记是字符串常量(能进镜像)": 'pr_alert("[%s]' % MARK in c,
        "0x22E09 已移除": "0x22E09" not in c,
        "0x23000 已写入": "ULPS_WAKEUP,\n\t\t\t      0x23000);" in c,
        "在 DSI_SleepOut 函数体内": ("DSI_SleepOut" in c and
                                c.find(MARK) > c.find("DSI_STATUS DSI_SleepOut") and
                                c.find(MARK) < c.find("DSI_STATUS DSI_Wakeup")),
        "花括号配平": brace_balance(c) == 0,
    }
    print()
    ok = True
    for k, v in checks.items():
        print("  %-32s %s" % (k, "OK" if v else "FAIL"))
        if not v:
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
