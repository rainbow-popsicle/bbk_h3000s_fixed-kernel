#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 ariel8(本机 ariel_battery) 的 OCV/R 曲线换成 S3 Pro 原厂曲线。

=== 为什么要做 ===
drivers/power/mt81xx/mt_bm_data.c 里 ariel8_custom_battery_init() 留着 todo：
    /* todo: should update arile8 zcv table here */
    p_meter_data->p_battery_profile_t0 = p1v1_custom_battery_profile_t0;   <- 借 p1v1 的曲线
    ...
p1v1 是另一台机(P1)的电池：满电 OCV 只有 4082mV，而本机 S3 Pro 真实满电 4324mV。
用错曲线 → 电压法换算的 SOC 系统性偏差（同电压下电显示的电量不对、
校准 DOD0 错位、库仑计基准跑偏），这是"电量曲线不正常"的根因。

=== 原厂曲线怎么来的 ===
从 s3pro_crack_v2.1/images/boot.img 的原厂内核(3.18.35, gzip)里，
找到 mt_battery_meter_custom_data 结构体的指针字段：
    p_battery_profile_t0..t3 = 0xed70a8 / 0xed7738 / 0xed7dc8 / 0xed8458
    p_r_profile_t0..t3       = 0xed8ae8 / 0xed9178 / 0xed9808 / 0xed9e98
每表 70 项(battery_profile_saddles=70)，与 ocv_data.py 里的数据一致
（数据由 work/extract_ocv_tables.py 从同一 boot.img 提取，可复现）。

=== 改什么 ===
1) 在 ariel8_custom_battery_init() 之前插入 8 张真实表 + 2 张全 0 温度模板表。
2) 函数里 saddle 数与 10 个表指针改指向新表（只动 ariel8，不碰 p1v1/default）。
3) 幂等：检测到标记就跳过。

用法：
    python patch_battery_ocv.py <内核树根> [--dry-run]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ocv_data

TARGET = os.path.join("drivers", "power", "mt81xx", "mt_bm_data.c")
MARK = "S3PRO: 原厂 OCV 曲线"

FUNC = "void ariel8_custom_battery_init(struct mt_battery_meter_custom_data *p_meter_data)"


def _fmt_table(cname, rows, per_line=5):
    lines = ["static struct %s %s[] = {" % (
        "BATTERY_PROFILE_STRUCT" if "battery_profile" in cname else "R_PROFILE_STRUCT",
        cname)]
    buf = "\t"
    for i, (a, b) in enumerate(rows):
        buf += "{%d, %d}, " % (a, b)
        if (i + 1) % per_line == 0:
            lines.append(buf.rstrip())
            buf = "\t"
    if buf.strip():
        lines.append(buf.rstrip())
    lines.append("};")
    return "\n".join(lines)


def build_tables():
    """生成要插入到 ariel8 函数之前的 C 表定义"""
    out = ["/* %s —— 从原厂 boot.img(3.18.35) 提取，70 项/表，勿改数值 */" % MARK]
    for name in ("t0", "t1", "t2", "t3"):
        out.append(_fmt_table("s3pro_custom_battery_profile_%s" % name,
                              getattr(ocv_data, "BATTERY_PROFILE_" + name.upper())))
        out.append("")
    for name in ("t0", "t1", "t2", "t3"):
        out.append(_fmt_table("s3pro_custom_r_profile_%s" % name,
                              getattr(ocv_data, "R_PROFILE_" + name.upper())))
        out.append("")
    # 两张全 0 温度模板表：运行时由 fgauge_construct_battery_profile() 按温度插值填充。
    # 必须与各温度表同项数(70)，否则插值越界。
    zero = [(0, 0)] * ocv_data.SADDLES
    out.append(_fmt_table("s3pro_custom_battery_profile_temperature", zero))
    out.append("")
    out.append(_fmt_table("s3pro_custom_r_profile_temperature", zero))
    return "\n".join(out) + "\n"


OLD_ASSIGN = """	p_meter_data->battery_profile_saddles =
	    sizeof(p1v1_custom_battery_profile_temperature) / sizeof(struct BATTERY_PROFILE_STRUCT);
	p_meter_data->battery_r_profile_saddles =
	    sizeof(p1v1_custom_r_profile_temperature) / sizeof(struct R_PROFILE_STRUCT);

	/* todo: should update arile8 zcv table here */
	p_meter_data->p_battery_profile_t0 = p1v1_custom_battery_profile_t0;
	p_meter_data->p_battery_profile_t1 = p1v1_custom_battery_profile_t1;
	p_meter_data->p_battery_profile_t2 = p1v1_custom_battery_profile_t2;
	p_meter_data->p_battery_profile_t3 = p1v1_custom_battery_profile_t3;
	p_meter_data->p_r_profile_t0 = p1v1_custom_r_profile_t0;
	p_meter_data->p_r_profile_t1 = p1v1_custom_r_profile_t1;
	p_meter_data->p_r_profile_t2 = p1v1_custom_r_profile_t2;
	p_meter_data->p_r_profile_t3 = p1v1_custom_r_profile_t3;

	p_meter_data->p_battery_profile_temperature = p1v1_custom_battery_profile_temperature;
	p_meter_data->p_r_profile_temperature = p1v1_custom_r_profile_temperature;"""

NEW_ASSIGN = """	/* S3PRO: 原厂 OCV/R 曲线（替换 p1v1 借用表） */
	p_meter_data->battery_profile_saddles =
	    sizeof(s3pro_custom_battery_profile_t0) / sizeof(struct BATTERY_PROFILE_STRUCT);
	p_meter_data->battery_r_profile_saddles =
	    sizeof(s3pro_custom_r_profile_t0) / sizeof(struct R_PROFILE_STRUCT);

	p_meter_data->p_battery_profile_t0 = s3pro_custom_battery_profile_t0;
	p_meter_data->p_battery_profile_t1 = s3pro_custom_battery_profile_t1;
	p_meter_data->p_battery_profile_t2 = s3pro_custom_battery_profile_t2;
	p_meter_data->p_battery_profile_t3 = s3pro_custom_battery_profile_t3;
	p_meter_data->p_r_profile_t0 = s3pro_custom_r_profile_t0;
	p_meter_data->p_r_profile_t1 = s3pro_custom_r_profile_t1;
	p_meter_data->p_r_profile_t2 = s3pro_custom_r_profile_t2;
	p_meter_data->p_r_profile_t3 = s3pro_custom_r_profile_t3;

	p_meter_data->p_battery_profile_temperature = s3pro_custom_battery_profile_temperature;
	p_meter_data->p_r_profile_temperature = s3pro_custom_r_profile_temperature;"""


def patch_text(src):
    if MARK in src:
        return src, False, "已打过补丁"

    idx = src.find(FUNC)
    if idx < 0:
        raise RuntimeError("找不到 %s" % FUNC)

    # 只在 ariel8 函数体内替换赋值段（从 FUNC 到下一个 struct mt_bm_item）
    end = src.find("struct mt_bm_item", idx)
    if end < 0:
        raise RuntimeError("找不到 ariel8 函数结束标记")
    body = src[idx:end]
    if OLD_ASSIGN not in body:
        raise RuntimeError("ariel8 函数内未找到 p1v1 表赋值段，源码结构不符")
    body = body.replace(OLD_ASSIGN, NEW_ASSIGN, 1)
    src = src[:idx] + body + src[end:]

    # 在 ariel8 函数之前插入表定义
    idx = src.find(FUNC)
    src = src[:idx] + build_tables() + "\n" + src[idx:]
    return src, True, "替换 ariel8 的 10 个表指针 + 2 个 saddle，插入 10 张原厂表"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv

    path = os.path.join(tree, TARGET)
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()

    new, changed, msg = patch_text(src)
    if not changed:
        print("[ok]  %s，跳过" % msg)
        return

    if dry:
        print("[dry] %s" % msg)
        print("[dry] 原文件 %d 字节 -> %d 字节" % (len(src), len(new)))
        return

    with open(path, "w", encoding="utf-8") as f:
        f.write(new)
    print("[ok]  %s" % msg)


if __name__ == "__main__":
    main()
