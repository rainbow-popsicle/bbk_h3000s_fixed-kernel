#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MT6630 蓝牙诊断日志 + H4 分包修复（合一脚本，确保一起编进内核）。

根因（S3PRO-BT-DIAG 铁证）: HAL 把 HCI 命令拆两次 write: write(1B H4头)+write(命令体)，
内核每次封装成独立 STP 包 -> 固件 ASSERT hcit_mtk_stp.c #2452。
修复: 在 BT_write 里缓存单字节 H4 头，下次 write 合并；H4 逻辑嵌入 OLD_WRITE 替换块。

用法: python patch_bt_stp_diag.py <内核树根> [--dry-run] [--revert]
"""
import os
import sys

TARGET_BT = os.path.join("drivers", "misc", "mediatek", "connectivity",
    "common", "common_main", "linux", "stp_chrdev_bt.c")
TARGET_CORE = os.path.join("drivers", "misc", "mediatek", "connectivity",
    "common", "common_main", "core", "stp_core.c")

# 用 raw triple-quote 直接写 C 代码块，不需转义
OLD_WRITE = r'''		written = mtk_wcn_stp_send_data(&o_buf[0], write_size, BT_TASK_INDX);
'''
NEW_WRITE = r'''		/* S3PRO-BT-H4-MERGE + DIAG */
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
			printk(KERN_ERR "[S3PRO-BT-DIAG] BT_WRITE len=%d hex:", write_size);
			print_hex_dump(KERN_ERR, "[S3PRO-BT-DIAG] W ", DUMP_PREFIX_OFFSET,
				16, 1, &o_buf[0], write_size, false);
		}
		written = mtk_wcn_stp_send_data(&o_buf[0], write_size, BT_TASK_INDX);
		printk(KERN_ERR "[S3PRO-BT-DIAG] BT_WRITE sent=%d\n", written);
'''
OLD_READ = r'''	/* Got something from STP driver */
	if (copy_to_user(buf, i_buf, retval)) {
'''
NEW_READ = r'''	/* Got something from STP driver */
	if (retval > 0) {
		printk(KERN_ERR "[S3PRO-BT-DIAG] BT_READ len=%d hex:", retval);
		print_hex_dump(KERN_ERR, "[S3PRO-BT-DIAG] R ", DUMP_PREFIX_OFFSET,
			16, 1, i_buf, retval, false);
	}
	if (copy_to_user(buf, i_buf, retval)) {
'''
OLD_SEND = r'''		stp_dbg_pkt_log(type, 0, 0, 0, PKT_DIR_TX, buffer, length);
		(*sys_if_tx) (&stp_core_ctx.tx_buf[0], (MTKSTP_HEADER_SIZE + length + 2), &ret);
'''
NEW_SEND = r'''		stp_dbg_pkt_log(type, 0, 0, 0, PKT_DIR_TX, buffer, length);
		if (type == BT_TASK_INDX) {
			printk(KERN_ERR "[S3PRO-BT-DIAG] STP_TX type=%d len=%d payload:", type, length);
			print_hex_dump(KERN_ERR, "[S3PRO-BT-DIAG] S ", DUMP_PREFIX_OFFSET,
				16, 1, buffer, length, false);
		}
		(*sys_if_tx) (&stp_core_ctx.tx_buf[0], (MTKSTP_HEADER_SIZE + length + 2), &ret);
'''


def patch_file(path, pairs, revert=False):
    if not os.path.exists(path):
        print("  [SKIP] missing:", path)
        return False
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        out = f.read()
    changed = False
    for old, new in pairs:
        if revert:
            if new in out:
                out = out.replace(new, old)
                changed = True
                print("  [REVERT]", old.strip().splitlines()[0][:60])
        else:
            if old not in out:
                print("  [WARN] anchor not found:", old.strip()[:70])
                continue
            if new in out:
                print("  [SKIP] already patched")
                continue
            out = out.replace(old, new, 1)
            changed = True
            print("  [PATCH]", old.strip().splitlines()[0][:60])
    if changed:
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(out)
    return changed


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__); sys.exit(1)
    root = args[0]
    revert = "--revert" in sys.argv
    p_bt = os.path.join(root, TARGET_BT)
    p_core = os.path.join(root, TARGET_CORE)
    print("=== S3PRO BT diag + H4 merge ===")
    print("mode:", "REVERT" if revert else "APPLY")
    if "--dry-run" in sys.argv:
        print("bt exists:", os.path.exists(p_bt), "core exists:", os.path.exists(p_core))
        if os.path.exists(p_bt):
            s = open(p_bt, encoding="utf-8", errors="surrogateescape").read()
            print("  OLD_WRITE anchor count:", s.count(OLD_WRITE))
            print("  OLD_READ anchor count:", s.count(OLD_READ))
        return
    ch = patch_file(p_bt, [(OLD_WRITE, NEW_WRITE), (OLD_READ, NEW_READ)], revert)
    ch |= patch_file(p_core, [(OLD_SEND, NEW_SEND)], revert)
    print("=== done:", "REVERTED" if revert else ("OK" if ch else "NO CHANGES"), "===")


if __name__ == "__main__":
    main()
