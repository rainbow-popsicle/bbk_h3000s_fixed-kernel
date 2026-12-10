#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MT6630 蓝牙 H4 分包修复（无诊断日志版）。

=== 来源 ===
从 patch_bt_stp_diag.py 提取 H4 合并逻辑，去掉所有 printk/print_hex_dump。
原始诊断脚本路径: C:/Users/momei/WorkBuddy/2026-11-21-13-09-04/bt_diag/patch_bt_stp_diag.py

根因（S3PRO-BT-DIAG 铁证）: HAL 把 HCI 命令拆两次 write:
    write(1B H4头) + write(命令体)
内核每次封装成独立 STP 包 → 固件 ASSERT hcit_mtk_stp.c #2452。
修复: 在 BT_write 里缓存单字节 H4 头，下次 write 合并后再发。

用户选择: 只要 H4 修复，不要诊断日志（避免 KERN_ERR 刷屏/性能损耗）。

用法:
    python patch_bt_h4_merge.py <内核树根> [--dry-run] [--revert]
"""
import os
import sys

TARGET_BT = os.path.join("drivers", "misc", "mediatek", "connectivity",
    "common", "common_main", "linux", "stp_chrdev_bt.c")

# 锚点：原厂 BT_write 里的 send_data 调用
OLD_WRITE = r'''		written = mtk_wcn_stp_send_data(&o_buf[0], write_size, BT_TASK_INDX);
'''
# 替换：H4 缓存合并（无日志）
NEW_WRITE = r'''		/* S3PRO-BT-H4-MERGE: 合并 HAL 拆分的单字节 H4 头 */
		{
			static UINT8 s3pro_h4_pending;
			static int s3pro_h4_pending_valid;
			if (write_size == 1 && !s3pro_h4_pending_valid &&
			    ((*o_buf >= 0x01) && (*o_buf <= 0x04))) {
				s3pro_h4_pending = *o_buf;
				s3pro_h4_pending_valid = 1;
				retval = 1;
				goto OUT;
			}
			if (s3pro_h4_pending_valid && write_size > 0 &&
			    write_size < BT_BUFFER_SIZE - 1) {
				memmove(&o_buf[1], &o_buf[0], write_size);
				o_buf[0] = s3pro_h4_pending;
				write_size += 1;
				s3pro_h4_pending_valid = 0;
			}
		}
		written = mtk_wcn_stp_send_data(&o_buf[0], write_size, BT_TASK_INDX);
'''
MARK = "S3PRO-BT-H4-MERGE"


def patch_file(path, revert=False):
    if not os.path.exists(path):
        print("  [SKIP] missing:", path)
        return False
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        out = f.read()
    changed = False
    if revert:
        if NEW_WRITE in out:
            out = out.replace(NEW_WRITE, OLD_WRITE, 1)
            changed = True
            print("  [REVERT] H4 merge")
    else:
        if OLD_WRITE not in out:
            print("  [WARN] anchor not found")
            return False
        if MARK in out:
            print("  [SKIP] already patched")
            return False
        out = out.replace(OLD_WRITE, NEW_WRITE, 1)
        changed = True
        print("  [PATCH] H4 merge")
    if changed:
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(out)
    return changed


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(1)
    root = args[0]
    revert = "--revert" in sys.argv
    p_bt = os.path.join(root, TARGET_BT)
    print("=== S3PRO BT H4 merge (no diag logs) ===")
    print("mode:", "REVERT" if revert else "APPLY")
    if "--dry-run" in sys.argv:
        print("bt exists:", os.path.exists(p_bt))
        if os.path.exists(p_bt):
            s = open(p_bt, encoding="utf-8", errors="surrogateescape").read()
            print("  OLD_WRITE anchor count:", s.count(OLD_WRITE))
            print("  already patched:", MARK in s)
        return
    ch = patch_file(p_bt, revert)
    print("=== done:", "REVERTED" if revert else ("OK" if ch else "NO CHANGES"), "===")


if __name__ == "__main__":
    main()
