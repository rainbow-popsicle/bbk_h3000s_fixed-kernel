#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""强制 VDEC 中断注册：去掉 bSecureInst 条件，让 request_irq 无条件执行。

=== 根因（2026-12-06 反汇编 + 实机确认）===
视频硬解本轮已突破 nSize/nVersion 兼容（库补丁），解码器首次走到
InitVideoDecodeHW，但失败 30 次（Cannot init driver）。

决定性证据：
  内核 [S3PRO-DIAG] VDEC_IRQ=101（irq_of_parse_and_map 成功）
  但 /proc/interrupts 无 101 行 → request_irq 从未调用
  内核日志无 "success/error to request dec irq" → 根本没进 request_irq 分支

代码路径 videocodec_kernel_driver.c:943:
  #ifdef CONFIG_MTK_SEC_VIDEO_PATH_SUPPORT
      if (rHWLock.bSecureInst == VAL_FALSE) {   ← 库传 bSecureInst=1，跳过！
          request_irq(VDEC_IRQ_ID, video_intr_dlr, ...);
      }
  #else
      enable_irq(VDEC_IRQ_ID);
  #endif

虽然 ro.mtk_sec_video_path_support=0（ramdisk + build.prop 都正确），
但库仍传 bSecureInst=1，导致跳过 request_irq → VPU 无中断 → 等中断超时。

=== 补丁内容 ===
把 DEC 的 request_irq(944) 和 free_irq(1280) 的
  if (rHWLock.bSecureInst == VAL_FALSE)
改成
  if (1)  /* S3PRO-FORCE-DEC-IRQ */
让中断无条件注册（非安全实例路径），与属性=0 的语义一致。

ENC 的 2619/2647 不动（编码本来就是坏的，避免影响）。
"""
import os
import sys

TARGET = os.path.join(
    "drivers", "misc", "mediatek", "videocodec", "mt8173",
    "videocodec_kernel_driver.c")

MARKER = "S3PRO-FORCE-DEC-IRQ"

# DEC request_irq @944
OLD_REQ = "\t\t\t\t\t\tif (rHWLock.bSecureInst == VAL_FALSE) {"
NEW_REQ = "\t\t\t\t\t\tif (1) /* %s */ {" % MARKER

# DEC free_irq @1280
OLD_FREE = "\t\t\t\t\tif (rHWLock.bSecureInst == VAL_FALSE) {"
NEW_FREE = "\t\t\t\t\tif (1) /* %s */ {" % MARKER


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    dry = "--dry-run" in sys.argv
    path = os.path.join(root, TARGET)

    if not os.path.exists(path):
        print("[skip] 找不到 %s" % TARGET)
        return

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()

    if MARKER in src:
        print("[ok]  已打过 FORCE-DEC-IRQ 补丁，跳过")
        return

    n_req = src.count(OLD_REQ)
    n_free = src.count(OLD_FREE)
    print("[info] request 条件匹配 %d 处, free 条件匹配 %d 处" % (n_req, n_free))

    out = src.replace(OLD_REQ, NEW_REQ).replace(OLD_FREE, NEW_FREE)
    changed = (out != src)

    if not changed:
        print("[warn] 没匹配到目标代码，源码结构可能变了")
        return

    if dry:
        print("[dry] 会改 request %d 处 + free %d 处" % (n_req, n_free))
        return

    with open(path, "w", encoding="utf-8") as f:
        f.write(out)
    print("[ok]  FORCE-DEC-IRQ 补丁完成：request %d 处 + free %d 处" % (n_req, n_free))


if __name__ == "__main__":
    main()
