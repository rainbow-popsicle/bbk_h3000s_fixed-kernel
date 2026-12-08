#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 MT6630 STP 蓝牙层加 HCI 字节级诊断日志（定位固件 ASSERT 的第一因）。

=== 背景 ===
Android 8.1 HIDL 蓝牙栈下，BT_open 成功后 framework 发第一个 HCI 命令
(HCI Read Local Version, opcode 0x1009, 字节 01 09 10 00) 时，
固件确定性 ASSERT (hcit_mtk_stp.c #2452)。
原厂 7.0 用完全相同的固件却正常 → 差异在发给固件的 HCI 命令字节级封装。

=== 本补丁抓什么 ===
1. BT_write(): HAL → 内核的原始 HCI 命令（framework 发的第一个命令到底是什么）
2. mtk_wcn_stp_send_data():  STP 封装后的完整字节（含 header/crc，是否分包）
3. BT_read():  内核 → HAL 的 HCI 响应（固件有没有回 Command Complete）
4. bt_cdev_rst_cb(): reset 消息与 rstflag 变化

所有日志用 [S3PRO-BT-DIAG] 前缀，logcat -d | grep S3PRO-BT-DIAG 即可。

=== 用法 ===
    python patch_bt_stp_diag.py <内核树根> [--dry-run]

=== 回退 ===
    python patch_bt_stp_diag.py <内核树根> --revert
"""
import os
import sys

TARGET_BT = os.path.join(
    "drivers", "misc", "mediatek", "connectivity", "common",
    "common_main", "linux", "stp_chrdev_bt.c")
TARGET_CORE = os.path.join(
    "drivers", "misc", "mediatek", "connectivity", "common",
    "common_main", "core", "stp_core.c")

MARK = "S3PRO-BT-DIAG"

# ---------- stp_chrdev_bt.c 的改动 ----------
# 1) BT_write: 在 send_data 前 dump 原始 HCI 命令
OLD_WRITE = (
    "\t\twritten = mtk_wcn_stp_send_data(&o_buf[0], write_size, BT_TASK_INDX);\n")
NEW_WRITE = (
    "\t\t/* S3PRO-BT-DIAG: dump raw HCI command from HAL before STP encapsulation */\n"
    "\t\tprintk(KERN_ERR \"[S3PRO-BT-DIAG] BT_WRITE len=%d hex:\", write_size);\n"
    "\t\tprint_hex_dump(KERN_ERR, \"[S3PRO-BT-DIAG] W \", DUMP_PREFIX_OFFSET,\n"
    "\t\t\t16, 1, &o_buf[0], write_size, false);\n"
    "\t\twritten = mtk_wcn_stp_send_data(&o_buf[0], write_size, BT_TASK_INDX);\n"
    "\t\tprintk(KERN_ERR \"[S3PRO-BT-DIAG] BT_WRITE sent=%d\\n\", written);\n")

# 2) BT_read: 在 copy_to_user 前 dump 响应
OLD_READ = (
    "\t/* Got something from STP driver */\n"
    "\tif (copy_to_user(buf, i_buf, retval)) {\n")
NEW_READ = (
    "\t/* Got something from STP driver */\n"
    "\t/* S3PRO-BT-DIAG: dump HCI response read from STP */\n"
    "\tif (retval > 0) {\n"
    "\t\tprintk(KERN_ERR \"[S3PRO-BT-DIAG] BT_READ len=%d hex:\", retval);\n"
    "\t\tprint_hex_dump(KERN_ERR, \"[S3PRO-BT-DIAG] R \", DUMP_PREFIX_OFFSET,\n"
    "\t\t\t16, 1, i_buf, retval, false);\n"
    "\t}\n"
    "\tif (copy_to_user(buf, i_buf, retval)) {\n")

# 3) rstflag 变化时打印（reset start / end）
OLD_RST_START = (
    "\t\t\t\tBT_INFO_FUNC(\"BT reset start!\\n\");\n"
    "\t\t\t\trstflag = 1;\n")
NEW_RST_START = (
    "\t\t\t\tBT_INFO_FUNC(\"BT reset start!\\n\");\n"
    "\t\t\t\tprintk(KERN_ERR \"[S3PRO-BT-DIAG] RST_START rstflag=1\\n\");\n"
    "\t\t\t\trstflag = 1;\n")
OLD_RST_END = (
    "\t\t\t\tBT_INFO_FUNC(\"BT reset end!\\n\");\n"
    "\t\t\t\trstflag = 2;\n")
NEW_RST_END = (
    "\t\t\t\tBT_INFO_FUNC(\"BT reset end!\\n\");\n"
    "\t\t\t\tprintk(KERN_ERR \"[S3PRO-BT-DIAG] RST_END rstflag=2\\n\");\n"
    "\t\t\t\trstflag = 2;\n")

# ---------- stp_core.c 的改动 ----------
# 4) mtk_wcn_stp_send_data: dump 封装后的完整 STP 包（含 header + payload + crc）
# 注意: (*sys_if_tx)(&tx_buf[0], ...) 在 stp_core.c 出现 2 次
#   - stp_send_data_no_ps() ~1143  (BT 不走这里)
#   - mtk_wcn_stp_send_data() ~2726 (BT_write 调用的就是这个)
# 用紧邻的前一行 stp_dbg_pkt_log 的精确文本区分 —— 2726 处是 8 参数单行形式
OLD_SEND = (
    "\t\tstp_dbg_pkt_log(type, 0, 0, 0, PKT_DIR_TX, buffer, length);\n"
    "\t\t(*sys_if_tx) (&stp_core_ctx.tx_buf[0], (MTKSTP_HEADER_SIZE + length + 2), &ret);\n")
NEW_SEND = (
    "\t\tstp_dbg_pkt_log(type, 0, 0, 0, PKT_DIR_TX, buffer, length);\n"
    "\t\t/* S3PRO-BT-DIAG: dump STP packet from mtk_wcn_stp_send_data */\n"
    "\t\tif (type == BT_TASK_INDX) {\n"
    "\t\t\tprintk(KERN_ERR \"[S3PRO-BT-DIAG] STP_TX type=%d len=%d payload:\",\n"
    "\t\t\t\ttype, length);\n"
    "\t\t\tprint_hex_dump(KERN_ERR, \"[S3PRO-BT-DIAG] S \", DUMP_PREFIX_OFFSET,\n"
    "\t\t\t\t16, 1, buffer, length, false);\n"
    "\t\t\tprintk(KERN_ERR \"[S3PRO-BT-DIAG] STP_TX full_len=%d header:\",\n"
    "\t\t\t\t(MTKSTP_HEADER_SIZE + length + 2));\n"
    "\t\t\tprint_hex_dump(KERN_ERR, \"[S3PRO-BT-DIAG] H \", DUMP_PREFIX_OFFSET,\n"
    "\t\t\t\t16, 1, &stp_core_ctx.tx_buf[0], MTKSTP_HEADER_SIZE, false);\n"
    "\t\t}\n"
    "\t\t(*sys_if_tx) (&stp_core_ctx.tx_buf[0], (MTKSTP_HEADER_SIZE + length + 2), &ret);\n")


def patch_file(path, pairs, revert=False):
    if not os.path.exists(path):
        print("  [SKIP] missing:", path)
        return False
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        src = f.read()
    out = src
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
                print("  [SKIP] already patched:", old.strip()[:60])
                continue
            out = out.replace(old, new, 1)
            changed = True
            print("  [PATCH]", old.strip()[:70])
    if changed:
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(out)
    return changed



# ---------- H4 分包修复（与诊断日志同一个脚本，确保一起编进内核）----------
# 决定性证据: HAL 把 HCI 命令拆成 write(1字节H4头)+write(命令体) 两次,
# 固件收到两个残缺 STP 包后 ASSERT hcit_mtk_stp.c #2452.
# 修法: 缓存单字节 H4 头, 下次 write 时合并成一个完整包.
H4_GLOBAL_OLD = "static volatile INT32 rstflag;\n"
H4_GLOBAL_NEW = (
    "static volatile INT32 rstflag;\n"
    "/* S3PRO-BT-H4-MERGE: cache split H4 header */\n"
    "static UINT8 s3pro_h4_pending;\n"
    "static volatile INT32 s3pro_h4_pending_valid;\n")
H4_ENTRY_OLD = (
    '\tBT_DBG_FUNC("%s: count %zd pos %lld\\n", __func__, count, *f_pos);\n'
    '\tif (rstflag) {\n')
H4_ENTRY_NEW = (
    '\tBT_DBG_FUNC("%s: count %zd pos %lld\\n", __func__, count, *f_pos);\n'
    '\t/* S3PRO-BT-H4-MERGE: HAL splits HCI cmd into write(1B H4)+write(body) */\n'
    '\t/* cache the 1-byte H4 header and merge on next write */\n'
    '\tif (count == 1 && !s3pro_h4_pending_valid) {\n'
    '\t\tUINT8 first;\n'
    '\t\tif (copy_from_user(&first, buf, 1) == 0 && first >= 0x01 && first <= 0x04) {\n'
    '\t\t\ts3pro_h4_pending = first;\n'
    '\t\t\ts3pro_h4_pending_valid = 1;\n'
    '\t\t\tup(&wr_mtx);\n'
    '\t\t\treturn 1;\n'
    '\t\t}\n'
    '\t}\n'
    '\tif (rstflag) {\n')
H4_COPY_OLD = (
    '\t\tif (copy_from_user(&o_buf[0], &buf[0], write_size)) {\n'
    '\t\t\tretval = -EFAULT;\n'
    '\t\t\tgoto OUT;\n'
    '\t\t}\n')
H4_COPY_NEW = (
    '\t\tif (copy_from_user(&o_buf[0], &buf[0], write_size)) {\n'
    '\t\t\tretval = -EFAULT;\n'
    '\t\t\tgoto OUT;\n'
    '\t\t}\n'
    '\t\t/* S3PRO-BT-H4-MERGE: prepend cached H4 header */\n'
    '\t\tif (s3pro_h4_pending_valid && write_size > 0 && write_size < BT_BUFFER_SIZE - 1) {\n'
    '\t\t\tmemmove(&o_buf[1], &o_buf[0], write_size);\n'
    '\t\t\to_buf[0] = s3pro_h4_pending;\n'
    '\t\t\twrite_size += 1;\n'
    '\t\t\ts3pro_h4_pending_valid = 0;\n'
    '\t\t}\n')

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(1)
    root = args[0]
    dry = "--dry-run" in sys.argv
    revert = "--revert" in sys.argv

    p_bt = os.path.join(root, TARGET_BT)
    p_core = os.path.join(root, TARGET_CORE)

    print("=== S3PRO BT STP diagnostics ===")
    print("target BT  :", p_bt)
    print("target CORE:", p_core)
    print("mode       :", "REVERT" if revert else ("DRY-RUN" if dry else "APPLY"))

    if dry:
        for p in (p_bt, p_core):
            print("  check exists:", os.path.exists(p), p)
        return

    any_change = False
    # ★ 关键顺序: H4 分包修复必须在诊断日志之前应用!
    # 诊断日志(NEW_WRITE)插入的代码会改变 BT_write 里 H4_ENTRY_OLD/H4_COPY_OLD
    # 的锚点文本; 若先打诊断日志, H4 补丁就匹配不到 -> 静默失败.
    any_change |= patch_file(p_bt, [
        (H4_GLOBAL_OLD, H4_GLOBAL_NEW),
        (H4_ENTRY_OLD, H4_ENTRY_NEW),
        (H4_COPY_OLD, H4_COPY_NEW),
        (OLD_WRITE, NEW_WRITE),
        (OLD_READ, NEW_READ),
        (OLD_RST_START, NEW_RST_START),
        (OLD_RST_END, NEW_RST_END),
    ], revert)
    any_change |= patch_file(p_core, [(OLD_SEND, NEW_SEND)], revert)

    if not any_change:
        print("=== no changes made ===")
    else:
        print("=== patch applied:", "REVERTED" if revert else "OK", "===")


if __name__ == "__main__":
    main()
