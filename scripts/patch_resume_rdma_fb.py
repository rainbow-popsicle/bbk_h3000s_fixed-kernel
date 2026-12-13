#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""S3PRO_RESUME_RDMA_FB：修复 resume 时 RDMA 没配 framebuffer 地址导致黑屏。

=== 根因（运行时寄存器实锤 + 源码确认）===
健康态(skip=1): rdma0_memcon=0x110(MEMORY mode) rdma0_start=0x18400000(framebuffer MVA)
黑屏态(skip=0): rdma0_memcon=0x0(DIRECT_LINK)   rdma0_start=0x0

primary_display_resume() 里:
    data_config = dpmgr_path_get_last_config(...);   // 用缓存 config
    ... 设置 dst_w/dst_h/bpp/fps/dst_dirty ...
    // ★ 从未设置 rdma_config.address 和 rdma_dirty
    dpmgr_path_config(...);

rdma_config_l():
    mode = rdma_config_mode(r_config->address);  // address ? MEMORY : DIRECT_LINK
    if (direct_link) -> MEM_CON=0, 无 framebuffer -> 送黑帧/不送帧
且 rdma_dirty=0 时 rdma_config_l 直接跳过。

skip=1 从不走 resume 的这条渲染管线（LK 初始化的帧流一直在），所以从没暴露。
skip=0 每次唤醒都重建管线，但 framebuffer 地址没重新设 → RDMA 进 DIRECT_LINK → 黑屏。
这正是用户核心诉求：让渲染管线真正工作，而不是靠 skip 绕过。

=== 本补丁做什么 ===
在 resume 的 dpmgr_path_config 之前补充:
    data_config->rdma_config.address = primary_display_get_frame_buffer_mva_address();
    data_config->rdma_config.security = DISP_NORMAL_BUFFER;
    data_config->rdma_dirty = 1;
强制 RDMA 用当前 framebuffer MVA、进 MEMORY mode、重新配置。

幂等、自检、pr_alert 标记 S3PRO_RESUME_RDMA_FB（编进二进制可验证）。

用法: python patch_resume_rdma_fb.py <kernel_root> [--dry-run]
开关: RESUME_RDMA_FB=1 时由 build.sh 调用。依赖 DISP_DIAG（primary_display.c）。
"""
import os
import sys

PR_MARK = "S3PRO_RESUME_RDMA_FB"
TARGET_REL = "drivers/misc/mediatek/video/mt8173/videox/primary_display.c"

ANCHOR = '''		data_config->fps = pgc->lcm_fps;
		data_config->dst_dirty = 1;

		ret = dpmgr_path_config(pgc->dpmgr_handle, data_config, NULL);'''

REPL = '''		data_config->fps = pgc->lcm_fps;
		data_config->dst_dirty = 1;
		/* S3PRO_RESUME_RDMA_FB: resume 必须用当前 framebuffer MVA 重新配置
		 * RDMA，否则 rdma_config.address=0 -> DIRECT_LINK -> 黑屏。
		 * skip=1 从不走这条管线(LK 帧流一直在)，skip=0 每次唤醒都需重配。 */
		{
			unsigned long s3pro_fb_mva = primary_display_get_frame_buffer_mva_address();
			data_config->rdma_config.address = s3pro_fb_mva;
			data_config->rdma_config.security = DISP_NORMAL_BUFFER;
			data_config->rdma_dirty = 1;
			pr_alert("[S3PRO_RESUME_RDMA_FB] reset rdma address=0x%lx dirty=1\\n",
				 s3pro_fb_mva);
		}

		ret = dpmgr_path_config(pgc->dpmgr_handle, data_config, NULL);'''


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args:
        print("usage: patch_resume_rdma_fb.py <kernel_root> [--dry-run]")
        return 2
    root = args[0]
    path = os.path.join(root, TARGET_REL)
    if not os.path.isfile(path):
        print("!! 找不到目标文件:", path)
        return 1
    text = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    if PR_MARK in text:
        print("== 已打过 S3PRO_RESUME_RDMA_FB，跳过（幂等）")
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
    chk = open(path, "r", encoding="utf-8", errors="surrogateescape").read()
    checks = {
        "pr_alert标记": chk.count('pr_alert("[S3PRO_RESUME_RDMA_FB]') == 1,
        "address设置": "data_config->rdma_config.address = s3pro_fb_mva" in chk,
        "dirty设置": "data_config->rdma_dirty = 1" in chk,
        "getter调用": "primary_display_get_frame_buffer_mva_address()" in chk,
        "config保留": "ret = dpmgr_path_config(pgc->dpmgr_handle, data_config, NULL)" in chk,
    }
    for k, v in checks.items():
        print("  [%s] %s" % ("OK" if v else "FAIL", k))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
