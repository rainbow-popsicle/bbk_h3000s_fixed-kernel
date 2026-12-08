#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复 Android 8.1 HIDL 蓝牙栈把 HCI 命令拆成两次 write 导致固件 ASSERT。

=== 决定性证据（S3PRO-BT-DIAG 内核日志）===
    BT_WRITE len=1: 01           <- H4 CMD 头，单独一次 write
    STP_TX type=0 len=1 payload: 01
    BT_WRITE len=3: 09 10 00     <- 命令体，单独一次 write
    STP_TX type=0 len=3 payload: 09 10 00
    -> 100us 后固件 ASSERT hcit_mtk_stp.c #2452

HAL 一次 HCI 命令（01 09 10 00 = HCI Read Local Version）被拆成两次 write，
内核每次 write 都封装成独立 STP 包发出 → 固件收到两个残缺包 → ASSERT。
原厂 7.0 的 BlueDroid 栈一次性写完整 4 字节。

=== 修法 ===
在 BT_write() 里合并连续的小包：
  - 若 write 只有 1 字节且是合法 H4 类型(1=CMD,2=ACL,3=SCO,4=EVT)，
    存到全局 h4_pending 并返回 1（暂不发）
  - 下一次 write 时，把 h4_pending + 新数据拼成一个 buffer 一起发
  - 这样 01 + 09 10 00 合并为 01 09 10 00 一个 STP 包

=== 依赖 ===
在诊断补丁之后运行（本补丁不依赖诊断日志，但可共存）。

=== 用法 ===
    python patch_bt_h4_merge.py <内核树根> [--dry-run] [--revert]
"""
import os
import sys

TARGET = os.path.join(
    "drivers", "misc", "mediatek", "connectivity", "common",
    "common_main", "linux", "stp_chrdev_bt.c")
MARK = "S3PRO-BT-H4-MERGE"

# 1) 全局缓存变量（加在 rstflag 声明后）
OLD_GLOBAL = "static volatile INT32 rstflag;\n"
NEW_GLOBAL = (
    "static volatile INT32 rstflag;\n"
    "/* S3PRO-BT-H4-MERGE: 缓存 HAL 分两次写的 H4 头 */\n"
    "static UINT8 s3pro_h4_pending;\n"
    "static volatile INT32 s3pro_h4_pending_valid;\n")

# 2) BT_write 入口：拦截单字节 H4 头
OLD_ENTRY = (
    "\tBT_DBG_FUNC(\"%s: count %zd pos %lld\\n\", __func__, count, *f_pos);\n"
    "\tif (rstflag) {\n")
NEW_ENTRY = (
    "\tBT_DBG_FUNC(\"%s: count %zd pos %lld\\n\", __func__, count, *f_pos);\n"
    "\t/* S3PRO-BT-H4-MERGE: HAL 把 HCI 命令拆成 write(1字节H4头)+write(命令体)。\n"
    "\t * 先缓存单字节 H4 头，等下一次 write 合并成一个完整 STP 包。 */\n"
    "\tif (count == 1 && !s3pro_h4_pending_valid) {\n"
    "\t\tUINT8 first;\n"
    "\t\tif (copy_from_user(&first, buf, 1) == 0 &&\n"
    "\t\t    first >= 0x01 && first <= 0x04) {\n"
    "\t\t\ts3pro_h4_pending = first;\n"
    "\t\t\ts3pro_h4_pending_valid = 1;\n"
    "\t\t\tup(&wr_mtx);\n"
    "\t\t\treturn 1;\n"
    "\t\t}\n"
    "\t}\n"
    "\tif (rstflag) {\n")

# 3) copy_from_user 后：把 pending 头拼到 buffer 前面
# 锚点用 copy_from_user 块结尾（其后是诊断日志，所以不能依赖 send_data 紧邻）
OLD_COPY = (
    "\t\tif (copy_from_user(&o_buf[0], &buf[0], write_size)) {\n"
    "\t\t\tretval = -EFAULT;\n"
    "\t\t\tgoto OUT;\n"
    "\t\t}\n")
NEW_COPY = (
    "\t\tif (copy_from_user(&o_buf[0], &buf[0], write_size)) {\n"
    "\t\t\tretval = -EFAULT;\n"
    "\t\t\tgoto OUT;\n"
    "\t\t}\n"
    "\n"
    "\t\t/* S3PRO-BT-H4-MERGE: 拼上缓存的 H4 头 */\n"
    "\t\tif (s3pro_h4_pending_valid && write_size > 0 &&\n"
    "\t\t    write_size < BT_BUFFER_SIZE - 1) {\n"
    "\t\t\tmemmove(&o_buf[1], &o_buf[0], write_size);\n"
    "\t\t\to_buf[0] = s3pro_h4_pending;\n"
    "\t\t\twrite_size += 1;\n"
    "\t\t\ts3pro_h4_pending_valid = 0;\n"
    "\t\t}\n")


def apply(path, revert=False):
    if not os.path.exists(path):
        print("  [SKIP] missing:", path)
        return False
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        s = f.read()
    out = s
    pairs = [(OLD_GLOBAL, NEW_GLOBAL), (OLD_ENTRY, NEW_ENTRY), (OLD_COPY, NEW_COPY)]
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
        print(__doc__)
        sys.exit(1)
    root = args[0]
    dry = "--dry-run" in sys.argv
    revert = "--revert" in sys.argv
    p = os.path.join(root, TARGET)
    print("=== S3PRO BT H4 merge ===")
    print("target:", p)
    print("mode:", "REVERT" if revert else ("DRY-RUN" if dry else "APPLY"))
    if dry:
        print("exists:", os.path.exists(p))
        if os.path.exists(p):
            s = open(p, encoding="utf-8", errors="surrogateescape").read()
            for tag in [OLD_GLOBAL, OLD_ENTRY, OLD_COPY]:
                print("  anchor count:", s.count(tag))
        return
    if apply(p, revert):
        print("=== done:", "REVERTED" if revert else "OK", "===")
    else:
        print("=== no changes ===")


if __name__ == "__main__":
    main()
