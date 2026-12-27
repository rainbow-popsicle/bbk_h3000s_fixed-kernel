#!/usr/bin/env bash
# 在 GitHub Actions (ubuntu-latest) 上构建 aarch64 安卓内核，并把新内核塞回原厂 boot.img。
#
# 全部行为由环境变量控制，默认值按步步高 S3 Pro（MTK8176）能用的最近似开源树设置：
#   KERNEL_REPO     内核源码地址
#   KERNEL_BRANCH   分支
#   DEFCONFIG       树里的 defconfig 名（没有内嵌 config 时的兜底）
#   KERNEL_TARGET   默认 Image；MTK 树自带 DTB 时可用 Image.gz-dtb
#   LCMPATCH=0      不改 LCM 驱动（默认会把节点名/GPIO 属性名改成 DTS 里真实存在的）
#   BOE_LCM=0       不安装逆向的 NT35523 BOE 屏驱（默认 1 = 安装并选中）
#   ADB_NOAUTH=0    不关闭 adb 授权要求（默认会改 ramdisk 的 ro.adb.secure=0）
#   STOCK_BOOT      原厂 boot.img 路径（有则从中提取真实 .config，并作为打回模板）
#   INPUT_DEFCONFIG 外部 defconfig 文件（社区补丁仓库的 h3000s_defconfig）
#   INPUT_DTB       外部 DTB（社区修正版），优先于从 boot.img 里拆出的那份
#   TOOLCHAIN       gcc49（默认）| host
#   DRY_RUN         1 = 只做工具链/源码/配置三段校验，不编译
#   JOBS            并行度
set -euo pipefail

# 脚本版本号：日志第 1 步会打印，用来确认跑的是不是最新版
BUILD_SH_VERSION="v28-temp-aging-ghid"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="${WORK:-$ROOT/work}"
OUT="${OUT:-$ROOT/out}"
PY="${PY:-python3}"

KERNEL_REPO="${KERNEL_REPO:-https://github.com/Haoduo9/android_kernel_bbk_h3000s.git}"
KERNEL_BRANCH="${KERNEL_BRANCH:-lineage-15.1-h3000s}"
# 编哪个提交。留空 = 用分支最新提交（默认）。
# 注意：H3000S 支持只有 442b953 这一个提交，它的父提交是 2018 年 8 月的
# 原始 cappu 代码，没有 S3 Pro 支持，所以别往 HEAD~1 走。
# 需要指定某个提交时在这里填哈希，例如 KERNEL_REF="442b953"。
KERNEL_REF="${KERNEL_REF:-}"
DEFCONFIG="${DEFCONFIG:-h3000s_defconfig}"
KERNEL_TARGET="${KERNEL_TARGET:-Image}"
STOCK_BOOT="${STOCK_BOOT:-$ROOT/inputs/boot.img}"
INPUT_CONFIG="${INPUT_CONFIG:-$ROOT/inputs/config.txt}"
INPUT_DEFCONFIG="${INPUT_DEFCONFIG:-$ROOT/inputs/defconfig}"
INPUT_DTB="${INPUT_DTB:-$ROOT/inputs/boot.dtb}"
# 作者出货内核的 DTB（触控节点 cap_touch，和树里的 GT911 驱动匹配）优先于树里编的 FIXED5 DTS
USE_INPUT_DTB="${USE_INPUT_DTB:-1}"
TOOLCHAIN="${TOOLCHAIN:-gcc49}"
JOBS="${JOBS:-$(nproc)}"

# ★ 内核版本里显示 GitHub ID：Linux banner 用 KBUILD_BUILD_USER/HOST，
#   uname -r 则在下面由 CONFIG_LOCALVERSION 追加 -<GitHub ID>。
KERNEL_GHID="${KERNEL_GHID:-rainbow-popsicle}"
export KBUILD_BUILD_USER="$KERNEL_GHID"
export KBUILD_BUILD_HOST="github.com/$KERNEL_GHID"

# 宿主工具（conf/dtc/modpost/fixdep）必须带这些 flag：
#   -fcommon   GCC 10+ 取消默认值，老代码的重复定义会炸
#   -fno-PIE -no-pie  Ubuntu 新版默认 PIE，老内核宿主工具不是 PIC
# 关键：必须以**命令行变量**的形式传给 make，才能自动传到 scripts/kconfig
#       这种子 make 里去；写进 Makefile 或 export 都不保证生效。
HOSTCFLAGS_FIX="-Wall -Wmissing-prototypes -Wstrict-prototypes -O2 -fomit-frame-pointer -std=gnu89 -fcommon -fno-PIE -no-pie"
export HOSTCFLAGS_FIX

# 终极手段：包一层 gcc。
# 试过 HOSTCFLAGS（命令行、Makefile、export）都没用——scripts/kconfig 那套
# Makefile 有自己的一套变量，不吃 HOSTCFLAGS。那就让"编译器本身"带 flag，
# 任何 Makefile 都绕不过去。
mkdir -p "$WORK"
cat > "$WORK/hostcc.sh" <<'WRAPEOF'
#!/bin/sh
# 由 build.sh 注入：老内核宿主工具需要 -fcommon/-fno-PIE/-no-pie
exec gcc -fcommon -fno-PIE -no-pie "$@"
WRAPEOF
chmod +x "$WORK/hostcc.sh"
HOSTCC_FIX="$WORK/hostcc.sh"
export HOSTCC_FIX

mkdir -p "$WORK" "$OUT"

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[warn] %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m[error] %s\033[0m\n' "$*" >&2; exit 1; }

# --------------------------------------------------------------------------- #
# 前置检查：确认所有补丁脚本都在。
#   为什么要有这一步：CI 是从 GitHub 仓库 checkout 的，如果某个 scripts/*.py
#   没被推上去，后面只会走到某个 [verify] 闸门报“补丁未生效”，
#   完全看不出真正原因是“文件压根没上传”，白烧一次编译。
step "0/6 检查补丁脚本是否齐全"
MISSING=""
for s in \
    patch_binder_modern.py \
    patch_gt911_touch.py patch_gt911_keys.py patch_gt911_gesture.py \
    patch_sensors.py \
    patch_battery_qmax.py patch_battery_soc.py patch_battery_fgadc.py \
    patch_battery_ocv.py patch_battery_ever100.py patch_battery_rtc.py \
    patch_battery_temp_scale.py patch_battery_aging_helpers.py patch_vermagic_pin.py \
    patch_cv_4350.py patch_ever100_fullfix.py patch_bt_h4_merge.py \
    patch_battery_meter_reset.py patch_vindpm.py patch_dod_debug.py patch_fg_current_debug.py ocv_data.py \
    patch_skip_teardown.py patch_spm_ddrphy.py patch_boe_table23.py patch_boe_lcm.py patch_kpd_hall.py \
    patch_cm36686_i2c.py patch_cm36686_dts.py \
    patch_alsps_eint.py patch_alsps_ap3220.py patch_alsps_abs.py \
    patch_accdet_evsw.py patch_audio_extpa.py patch_accdet_mic_debounce.py patch_cappu_kpoc.py patch_offline_charge.py \
    patch_vcodec_irq.py patch_vcodec_clk.py patch_bt_bluez.py \
    patch_ramdisk.py \
    bootimg.py
do
    [ -f "$ROOT/scripts/$s" ] || MISSING="$MISSING $s"
done
if [ -n "$MISSING" ]; then
    printf '\033[1;31m[error] 以下补丁脚本在仓库里缺失：\033[0m\n' >&2
    for s in $MISSING; do
        printf '\033[1;31m          scripts/%s\033[0m\n' "$s" >&2
    done
    printf '\033[1;31m[error] CI 是从 GitHub 仓库 checkout 的，把缺失文件推到仓库后重跑。\033[0m\n' >&2
    exit 1
fi
echo "  全部补丁脚本都在 ✓"

# --------------------------------------------------------------------------- #
step "1/6 主机依赖（脚本版本 $BUILD_SH_VERSION）"
sudo apt-get update -qq
sudo apt-get install -y -qq --no-install-recommends \
    build-essential bc bison flex libssl-dev libelf-dev file curl \
    python3 zip unzip xz-utils lz4 device-tree-compiler cpio rsync \
    gcc-aarch64-linux-gnu >/dev/null || warn "部分依赖安装失败，继续"
gcc --version | head -1

# --------------------------------------------------------------------------- #
step "2/6 交叉工具链（$TOOLCHAIN）"
# Google 那支 aarch64 GCC 4.9 是 32 位宿主程序，在 ubuntu-24.04 上经常因为
# 缺 ld-linux.so.2 报 "No such file or directory"（看起来像文件不存在，其实是加载器缺失）。
# 这里做成"自动挑一支能跑的"：先本地已有的，再 Google，再 32 位库，最后 Linaro（64 位宿主）。
try_cc() {
    CC_BIN="$1"
    [ -x "$CC_BIN" ] || return 1
    "$CC_BIN" --version >/dev/null 2>&1
}

report_cc() {
    echo "  候选: $1"
    if [ -x "$1" ]; then
        file "$1" 2>/dev/null | sed 's/^/    file: /' || true
        ldd "$1" 2>&1 | grep -i 'not found' | sed 's/^/    ldd : /' || true
    else
        echo "    （文件不存在）"
    fi
}

setup_toolchain() {
    # ① 工程内已有的工具链目录
    if [ -d "$WORK/toolchain" ] && try_cc "$WORK/toolchain/bin/aarch64-linux-android-gcc"; then
        export CROSS_COMPILE="$WORK/toolchain/bin/aarch64-linux-android-"
        echo "复用已有工具链: $WORK/toolchain"
        return 0
    fi

    # ② AOSP / LineageOS 的预编译 GCC 4.9（多源，谁通用谁）
    TC="$WORK/toolchain"
    if [ ! -x "$TC/bin/aarch64-linux-android-gcc" ]; then
        rm -rf "$TC"
        for repo in \
            https://github.com/LineageOS/android_prebuilts_gcc_linux-x86_aarch64_aarch64-linux-android-4.9.git \
            https://android.googlesource.com/platform/prebuilts/gcc/linux-x86/aarch64/aarch64-linux-android-4.9
        do
            echo "克隆预编译 GCC 4.9：$repo"
            if git clone --depth 1 "$repo" "$TC" 2>&1 | tail -3; then
                [ -x "$TC/bin/aarch64-linux-android-gcc" ] && break
            fi
            rm -rf "$TC"
        done
    fi
    if try_cc "$TC/bin/aarch64-linux-android-gcc"; then
        export CROSS_COMPILE="$TC/bin/aarch64-linux-android-"
        return 0
    fi
    report_cc "$TC/bin/aarch64-linux-android-gcc"

    # ③ 补 32 位运行库后再试（这里不能再 || true 吞错了，
    #    上一次失败就是因为安装错误被静默掉）
    warn "32 位工具链跑不起来，尝试补齐 i386 运行库"
    sudo dpkg --add-architecture i386 || warn "add-architecture 失败"
    sudo apt-get update -qq || warn "apt update 失败"
    echo "外来架构：$(dpkg --print-foreign-architectures | tr '\n' ' ')"
    sudo apt-get install -y libc6:i386 libstdc++6:i386 zlib1g:i386 \
        || warn "i386 运行库安装失败（继续尝试下一支）"
    if try_cc "$TC/bin/aarch64-linux-android-gcc"; then
        export CROSS_COMPILE="$TC/bin/aarch64-linux-android-"
        echo "补库后可用"
        return 0
    fi
    ldd "$TC/bin/aarch64-linux-android-gcc" 2>&1 | sed 's/^/    ldd : /' || true

    # ④ Linaro（x86_64 宿主，不需要 32 位库）——多试几个版本
    LIN="$WORK/linaro"
    rm -rf "$LIN"; mkdir -p "$LIN"
    for url in \
        https://releases.linaro.org/components/toolchain/binaries/4.9-2017.01/aarch64-linux-gnu/gcc-linaro-4.9.4-2017.01-x86_64_aarch64-linux-gnu.tar.xz \
        https://releases.linaro.org/components/toolchain/binaries/4.9-2016.02/aarch64-linux-gnu/gcc-linaro-4.9.4-2016.02-x86_64_aarch64-linux-gnu.tar.xz \
        https://releases.linaro.org/components/toolchain/binaries/6.5-2018.12/aarch64-linux-gnu/gcc-linaro-6.5.0-2018.12-x86_64_aarch64-linux-gnu.tar.xz
    do
        echo "尝试 Linaro: $url"
        if curl -fL --retry 2 -o "$WORK/linaro.tar.xz" "$url" 2>/dev/null; then
            if tar -xJf "$WORK/linaro.tar.xz" -C "$LIN" --strip-components=1 2>/dev/null; then
                if try_cc "$LIN/bin/aarch64-linux-gnu-gcc"; then
                    export CROSS_COMPILE="$LIN/bin/aarch64-linux-gnu-"
                    echo "改用 Linaro 工具链: $("$LIN/bin/aarch64-linux-gnu-gcc" --version | head -1)"
                    return 0
                fi
            fi
        fi
    done

    return 1
}

if [ "$TOOLCHAIN" = "gcc49" ]; then
    if ! setup_toolchain; then
        die "没有可用的交叉工具链。把上面的 file/ldd/Linaro 输出发出来，我来换源"
    fi
    if command -v "${CROSS_COMPILE}gcc" >/dev/null 2>&1; then
        "${CROSS_COMPILE}gcc" --version | head -1
    else
        warn "选定的交叉编译器不在 PATH 里：${CROSS_COMPILE}gcc"
    fi
else
    export CROSS_COMPILE="aarch64-linux-gnu-"
    warn "使用发行版工具链，老内核大概率编不过；仅在你清楚原因时使用"
fi

# --------------------------------------------------------------------------- #
step "3/6 拉取内核源码"
SRC="$WORK/kernel"
if [ ! -d "$SRC/.git" ]; then
    # depth 50：要能拿到 HEAD~1，depth 1 不够
    git clone --depth 50 -b "$KERNEL_BRANCH" "$KERNEL_REPO" "$SRC" \
        || git clone --depth 50 "$KERNEL_REPO" "$SRC"
fi
cd "$SRC"
if [ -n "$KERNEL_REF" ]; then
    if git rev-parse --verify -q "$KERNEL_REF" >/dev/null 2>&1; then
        git checkout -q "$KERNEL_REF" || warn "切到 $KERNEL_REF 失败"
        echo "已切到 $KERNEL_REF"
    else
        warn "找不到 $KERNEL_REF（仓库历史太短？），继续用分支最新提交"
    fi
fi
echo "当前提交: $(git log -1 --format='%h %s' 2>/dev/null || echo '(无 git 信息)')"
echo "提交时间: $(git log -1 --format='%ci' 2>/dev/null || echo '-')"

# 如果树里自带 h3000s 的 DTS，就让 kbuild 自己把 DTB 打进 Image.gz-dtb。
# 理由：源码里的屏驱动已经换了一套 GPIO 定义（GPIO_LCD_1V8_EN / RST_EN_NEW），
# 而我们外挂的是从成品内核里拆出来的老 DTB（只有 gpio_lcd_enp/enn）——
# 对不上，内核会直接起不来。
AUTO_DTB=0
if [ "${KERNEL_TARGET_KEEP:-0}" != "1" ] && [ "$KERNEL_TARGET" = "Image" ]; then
    if [ "${USE_INPUT_DTB:-0}" = "1" ] && [ -s "$INPUT_DTB" ]; then
        # 优先用外部 DTB：树里的 h3000s.dts 等同于公开的 FIXED5，
        # 而作者实际出货的内核用的是另一版 DTB（触控节点 cap_touch、带 reg-vcamio-p2-supply），
        # 想和他那套“能显示”的硬件配置完全对齐，就必须用他 boot.img 里拆出来的这份。
        echo "使用外部 DTB（$INPUT_DTB，$(stat -c%s "$INPUT_DTB" 2>/dev/null || wc -c < "$INPUT_DTB") 字节），不再编树里的 DTS"
        echo "编译目标保持 Image.gz，打包时把这份 DTB 追加进去"
        KERNEL_TARGET="Image.gz"
    elif ls arch/arm64/boot/dts/*h3000s* >/dev/null 2>&1; then
        KERNEL_TARGET="Image.gz-dtb"
        AUTO_DTB=1
        echo "发现自带 DTS: $(ls arch/arm64/boot/dts/*h3000s* | tr '\n' ' ')"
        echo "改用 Image.gz-dtb，让内核自己打包 DTB（不再外挂老 DTB）"
    else
        echo "树里没有 h3000s 的 DTS，继续用外挂 DTB"
    fi
fi

echo "编译目标: $KERNEL_TARGET"

# 这棵 H3000S 树把 WireGuard 之类做成了子模块，--depth 1 克隆不会带下来。
# 不处理的话 kconfig 阶段会报 can't open file "net/wireguard/Kconfig" 直接退出。
if [ -f .gitmodules ]; then
    echo "检测到子模块，尝试初始化……"
    git submodule update --init --recursive --depth 1 2>&1 | tail -5 \
        || warn "子模块初始化失败"
fi
# 兜底：Kconfig 引用但文件不存在时，补一个空占位，别让配置阶段卡死
for kfile in net/wireguard/Kconfig; do
    if grep -q "$kfile" net/Kconfig 2>/dev/null && [ ! -f "$kfile" ]; then
        mkdir -p "$(dirname "$kfile")"
        : > "$kfile"
        warn "$kfile 缺失（子模块没同步），已补空占位"
    fi
done

# ★ WireGuard 自动更新脚本导致编译从 7 分钟变 30 分钟
#   scripts/Kbuild.include 末尾有一行
#       $(shell cd "$(srctree)" && ./scripts/fetch-latest-wireguard.sh)
#   Kbuild.include 被几乎所有 Makefile 包含 → 每编译一个子目录都会跑一次。
#   脚本检查 net/wireguard/.check 的时间戳，超过 86400 秒就 curl 一次
#   https://git.zx2c4.com/WireGuard/refs/ —— 该站近年不稳定，
#   每次连接重置要等 ~132 秒超时，且 CI 每次干净 clone 时 .check 不存在，
#   于是每次 make 都重试，几十次累加就是 20 多分钟的额外耗时。
#   本机不需要 WireGuard（net/wireguard 本来就是空占位），
#   创建一个当前时间戳的 .check 让脚本每次立即 exit 0。
if [ -f scripts/fetch-latest-wireguard.sh ]; then
    mkdir -p net/wireguard
    touch net/wireguard/.check
    echo "  [wireguard] 已创建 .check 时间戳，跳过自动更新（避免 curl 超时拖慢编译）"
fi

# 老内核（3.18）+ 新宿主编译器（GCC 10+）的经典冲突：
# GCC 10 起默认 -fno-common，而 dtc 里 yylloc 在 lexer/parser 各定义了一次，
# 旧的 -fcommon 会把它们合并，新的直接链接报 multiple definition。
# 两步一起做：给宿主工具加回 -fcommon，并把 lexer 里的那份改成 extern。
# 老内核（3.18）+ 新宿主 GCC 的两个必踩坑：
#   ① GCC 10+ 取消 -fcommon 默认值  → dtc 的 yylloc 重复定义
#   ② Ubuntu 新版默认 PIE           → 宿主工具(conf/fixdep)链接报
#      "relocation R_X86_64_32 ... can not be used when making a PIE object"
#
# 关键点：这些宿主工具是在**子 make** 里编的（scripts/Makefile.host），
# 顶层 Makefile 改了 HOSTCFLAGS 但如果没 export，子 make 根本收不到。
# 所以这里不只改值，还显式 export 一次。
{
    echo ""
    echo "# ===== build.sh 追加：兼容新宿主编译器 ====="
    echo "HOSTCFLAGS += -fcommon -fno-PIE -no-pie"
    echo "HOSTCXXFLAGS += -fcommon -fno-PIE -no-pie"
    echo "export HOSTCFLAGS HOSTCXXFLAGS"
} >> Makefile
echo "已追加宿主工具兼容开关，当前定义："
grep -nE '^HOST(CFLAGS|CXXFLAGS)|^export HOST(CFLAGS|CXXFLAGS)' Makefile | tail -6 | sed 's/^/  /'

# 第三层保险：直接改内核树里脚本 Makefile 的原文。
# 前面试过"改顶层变量"和"命令行传变量"，都依赖 make 的变量传递规则；
# 这里直接改链接命令本身，只要文件被 sed 到就一定生效。
if [ -f scripts/Makefile.host ]; then
    # 编译：给宿主 C 文件加 -fno-PIE -fcommon
    sed -i 's|^_hostc_flags   = \$(HOSTCFLAGS)|_hostc_flags   = -fno-PIE -fcommon $(HOSTCFLAGS)|' \
        scripts/Makefile.host 2>/dev/null || true
    # 链接：在 $(HOSTCC) 后面硬插 -no-pie
    sed -i -E 's|^(cmd_ld[[:space:]]*=[[:space:]]*\$\(HOSTCC\))|\1 -no-pie|' \
        scripts/Makefile.host 2>/dev/null || true
    echo "scripts/Makefile.host 关键行："
    grep -nE '_hostc_flags|^cmd_ld' scripts/Makefile.host | head -5 | sed 's/^/  /'
fi
for f in scripts/dtc/dtc-lexer.lex.c scripts/dtc/dtc-lexer.l; do
    if [ -f "$f" ] && grep -qE '^[[:space:]]*(YYLTYPE|int)[[:space:]]+yylloc;' "$f"; then
        sed -i -E 's/^([[:space:]]*)(YYLTYPE|int)([[:space:]]+)yylloc;[[:space:]]*$/\1extern \2\3yylloc;/' "$f"
        echo "已把 $f 里的 yylloc 改成 extern"
    fi
done
if [ -f Makefile ]; then
    echo "版本: $(grep -E '^(VERSION|PATCHLEVEL|SUBLEVEL) =' Makefile | awk '{print $3}' | paste -sd.)"
fi

# --------------------------------------------------------------------------- #
step "4/6 确定 .config"
CONFIG_SOURCE="defconfig"

# 社区补丁仓库（Haoduo9/android_kernel_bbk_h3000s_patches）里的 defconfig
# 不在内核树的 arch/arm64/configs 下，先拷进去再当 make 目标用
if [ -f "$INPUT_DEFCONFIG" ]; then
    mkdir -p arch/arm64/configs
    cp "$INPUT_DEFCONFIG" arch/arm64/configs/h3000s_local_defconfig
    DEFCONFIG="h3000s_local_defconfig"
    echo "使用社区 defconfig：$INPUT_DEFCONFIG"
fi
STOCK_INFO="$WORK/stock-info.txt"
STOCK_VER=""

# 优先级：用户手放的 .config > boot.img 内嵌 .config > defconfig
if [ -f "$INPUT_CONFIG" ]; then
    cp "$INPUT_CONFIG" .config
    CONFIG_SOURCE="inputs/config.txt"
    echo "使用你提供的 .config（来自 /proc/config.gz 之类）：$(grep -c '^CONFIG_' .config || true) 项"
fi

# ★ Android 8.1 的 HAL 全靠 /dev/hwbinder 与 /dev/vndbinder，而且 8.1 的
#   libbinder/hwbinder 会发 BC_TRANSACTION_SG（命令 17）并携带 BINDER_TYPE_PTR /
#   BINDER_TYPE_FDA 对象。本树自带的 binder 是 Android 6/7 时代的老驱动
#   （单文件、单 context、无 SG、无 PTR/FDA）。实机日志证据：
#     23 次  binder: BINDER_SET_CONTEXT_MGR already set          (-EBUSY)
#     603 次 binder: unknown command 1078485777                  (=0x40486311, SG)
#     241 次 BC_TRANSACTION_SG buffers_size=24/80/88/96/104      (无法投递)
#   结果：vndservicemanager 起不来 → vendor HAL 注册全失败(-2147483648)
#         → SurfaceFlinger 拿不到 gralloc → IMGeglMakeCurrent 崩 → 黑屏。
#
#   所以整套换成 cappu（小米平板3，3.18.123）的现代 binder：
#     多设备 context（默认 binder,hwbinder,vndbinder）+ SG + PTR/FDA 全套，
#     仍是 3.18 时代 API（无 get_user_pages/refcount_t/kvmalloc/timer_setup），
#     且本树已有 security_binder_* 四个钩子 → 可直接替换。
if [ -f "$ROOT/scripts/patch_binder_modern.py" ]; then
    echo "--- 安装现代 binder 驱动（多设备 context + SG + PTR/FDA）---"
    "$PY" "$ROOT/scripts/patch_binder_modern.py" . \
        --src "$ROOT/kernel-patches/binder-3.18" || die "现代 binder 安装失败"
    # 安装后立刻自检
    if grep -q 'binder_devices_param' drivers/staging/android/binder.c \
       && grep -q 'BINDER_TYPE_PTR' drivers/staging/android/binder.c \
       && grep -q 'binder_alloc.o' drivers/staging/android/Makefile \
       && grep -q 'config ANDROID_BINDER_DEVICES' drivers/staging/android/Kconfig; then
        echo "现代 binder 安装自检：通过"
    else
        die "现代 binder 安装自检失败（驱动/Makefile/Kconfig 检查不通过）"
    fi
else
    die "scripts/patch_binder_modern.py 不存在 —— 老 binder 在 8.1 上跑不通"
fi


if [ -f "$STOCK_BOOT" ]; then
    BOOT_SIZE=$(stat -c%s "$STOCK_BOOT" || echo 0)
    echo "发现 boot.img（$BOOT_SIZE 字节），先做体检（同时用于对齐 release 版本）"
    # 典型大小：原厂 16,777,216；作者成品内核 7~8MB。低于 1MB 一定是传错了。
    if [ "$BOOT_SIZE" -lt 1048576 ]; then
        die "boot.img 只有 $BOOT_SIZE 字节，明显不对（正常是 7~16MB）。
     多半是上传失败：到 GitHub 上看 inputs/boot.img 显示的大小，
     应该是 7.6 MB 左右。重新用 Add file → Upload files 传一遍。"
    fi
    "$PY" "$ROOT/scripts/bootimg.py" info "$STOCK_BOOT" | tee "$STOCK_INFO" || true
    STOCK_VER="$(grep -o 'Linux version [^ ]*' "$STOCK_INFO" | head -1 | awk '{print $3}' || true)"
    echo "原厂内核 release: ${STOCK_VER:-未知}"


    if [ ! -f .config ]; then
        if "$PY" "$ROOT/scripts/bootimg.py" config "$STOCK_BOOT" > "$WORK/stock.config" 2>/dev/null \
            && [ -s "$WORK/stock.config" ]; then
            cp "$WORK/stock.config" .config
            CONFIG_SOURCE="stock-ikconfig"
            echo "已使用设备真实配置：$(grep -c '^CONFIG_' .config || true) 项"
        else
            warn "boot.img 里没有内嵌 .config（CONFIG_IKCONFIG 没开），退回 defconfig"
        fi
    fi
fi

if [ ! -f .config ]; then
    if [ ! -f "arch/arm64/configs/$DEFCONFIG" ]; then
        echo "源码树里没有 arch/arm64/configs/$DEFCONFIG，这份树自带的可选项："
        ls arch/arm64/configs/ 2>/dev/null | grep '_defconfig$' | sed 's/^/  /' | head -30
        die "请把 DEFCONFIG 改成上面某个名字，或把外部 defconfig 放到 inputs/defconfig"
    fi
    echo "将执行: make ARCH=arm64 HOSTCC=$HOSTCC_FIX $DEFCONFIG"
    make ARCH=arm64 HOSTCC="$HOSTCC_FIX" HOSTCFLAGS="$HOSTCFLAGS_FIX" "$DEFCONFIG"
fi

# 老内核 + 新环境常见的几处坑，按需兜底开启，保证能过编译
enable() {
    if grep -q "^$1=y" .config; then
        return 0
    fi
    # boot.img 里抽出的 .config 末尾可能没有换行（最后一行是 CONFIG_...=y）。
    # 直接 >> 会把新符号拼到上一行末尾而被 Kconfig 当垃圾丢掉，必须先补换行。
    if [ -s .config ] && [ "$(tail -c 1 .config | wc -l)" -eq 0 ]; then
        echo >> .config
    fi
    echo "$1=y" >> .config
}
enable CONFIG_IKCONFIG
enable CONFIG_IKCONFIG_PROC

# ★ 光感核心层 + cm36686 驱动必须真的编进内核，否则对 alsps.c 的任何修改
#   （见 scripts/patch_alsps_abs.py）都不会被编译，等于没改。
#   为什么需要这道兜底（实机证据，2026-11-20）：
#     · 本机 m_alsps_input 存在，且 /sys/module 下没有 alsps/cm36686 模块
#       → 它是内建（obj-y），不是 ko；
#     · 但仓库里的 arch/arm64/configs/h3000s_defconfig 第 234 行却是
#           # CONFIG_CUSTOM_KERNEL_ALSPS is not set
#       两者对不上，说明实际出包用的配置不是这份 defconfig（或曾经手工改过）。
#       仓库副本一旦被当成基线使用，整个 ALSPS 会静默消失，光感直接没有。
#   对已经打开的配置是幂等的；对“配置漂了”的情况是保险。
enable CONFIG_CUSTOM_KERNEL_ALSPS
enable CONFIG_MTK_CM36686_NEW

# ★ 原厂电池老化（OCV 差分自动学 qmax）：原厂 7.0 defconfig 是 y，
#   社区移植的 defconfig 变成了 "is not set"，补回。
#   原厂默认不开 LIFETIME_DATA_SUPPORT / CUSTOM_BATTERY_CYCLE_AGING_DATA，
#   这里不强开那两项，保持与原厂一致（只有 OCV battery_aging_check 自动更新）。
enable CONFIG_MTK_ENABLE_AGING_ALGORITHM
enable CONFIG_SOC_BY_HW_FG

# ---- QuickLogic EOS S3 QLSPI（内置麦克风路径）----
# 原厂 h3000s 内核带 QLSPI + ql_voice；社区维护的 lineage 树把驱动源码丢了，
# defconfig 里 CONFIG_MTK_QLSPI_EOS_S3 也被 olddefconfig 清掉。
# 外部 DTB（inputs/boot.dtb）里 qlspi_eos_s3@0 节点仍在，irq=GPIO1、rst=GPIO40。
# 这里把同 compatible 的 Kyocera 902KC 3.18.71 QLSPI 驱动装进内核树（默认开）。
# MT8173 SPI host controller (spi-mt65xx): required so qlspi_eos_s3@0 gets enumerated.
enable CONFIG_SPI_MT65XX   # MT8173 SPI host (spi-mt65xx); needed for qlspi_eos_s3@0 child

if [ "${QLSPI_EOS3:-1}" = "1" ] && [ -f "$ROOT/scripts/patch_qlspi_eos3.py" ]; then
    echo "--- 安装 QuickLogic EOS S3 QLSPI 驱动（麦克风）---"
    "$PY" "$ROOT/scripts/patch_qlspi_eos3.py" . || die "QLSPI 驱动安装失败"
fi

make ARCH=arm64 HOSTCC="$HOSTCC_FIX" HOSTCFLAGS="$HOSTCFLAGS_FIX" olddefconfig

# 兜底是否真的落地：olddefconfig 在符号不存在/依赖不满足时会把它丢掉，
# 这里当场发现，而不是等编完刷机才发现光感又没了。
if [ -f drivers/misc/mediatek/alsps/alsps.c ]; then
    grep -q "^CONFIG_CUSTOM_KERNEL_ALSPS=y" .config \
        || die "配置里 CONFIG_CUSTOM_KERNEL_ALSPS 没能打开 —— ALSPS 核心层不会被编译（光感消失）"
    grep -q "^CONFIG_MTK_CM36686_NEW=y" .config \
        || die "配置里 CONFIG_MTK_CM36686_NEW 没能打开 —— cm36686 驱动不会被编译（光感读不到数）"
    echo "  [config] ALSPS 核心层 + cm36686 驱动已编入内核 ✓"
fi

# 原厂老化配置必须真的落地（Kconfig 定义在 drivers/power/mt81xx/Kconfig）。
grep -q "^CONFIG_MTK_ENABLE_AGING_ALGORITHM=y" .config \
    || die "配置里 CONFIG_MTK_ENABLE_AGING_ALGORITHM 没能打开 —— 原厂 OCV 老化不会编入"
grep -q "^CONFIG_SOC_BY_HW_FG=y" .config \
    || die "配置里 CONFIG_SOC_BY_HW_FG 没能打开 —— battery_aging_check 不会被调用"
if grep -q "^CONFIG_MTK_BATTERY_LIFETIME_DATA_SUPPORT=y" .config \
   || grep -q "^CONFIG_CUSTOM_BATTERY_CYCLE_AGING_DATA=y" .config; then
    warn "老化相关额外 CONFIG 被打开：原厂默认只有 MTK_ENABLE_AGING_ALGORITHM=y"
fi
echo "  [config] 原厂 OCV 老化：CONFIG_MTK_ENABLE_AGING_ALGORITHM=y, SOC_BY_HW_FG=y ✓"

# uname -r 会带 GitHub ID，但预编译 vendor .ko 的 vermagic 仍须保持原厂 release。
if [ -n "$STOCK_VER" ]; then
    echo "--- 固定模块 vermagic 为原厂 release（uname -r 仍带 GitHub ID）---"
    "$PY" "$ROOT/scripts/patch_vermagic_pin.py" . "$STOCK_VER" \
        || die "vermagic pin 补丁失败"
else
    warn "没有 STOCK_VER，无法固定 vermagic —— uname -r 的 GitHub ID 后缀会让预编译模块不匹配"
fi


# ★ 让新内核的 release 字符串和原厂一模一样。
# 这不是洁癖：MTK 的 vendor 分区里有预编译内核模块（比如 wlan.ko），
# 加载时会比对 vermagic/`uname -r`，release 对不上就直接模块加载失败（WiFi 死、相机死）。
BASE_VER="$(grep -E '^(VERSION|PATCHLEVEL|SUBLEVEL) =' Makefile | awk '{print $3}' | paste -sd.)"
if [ -n "$STOCK_VER" ]; then
    case "$STOCK_VER" in
        "$BASE_VER"*)
            LOCAL="${STOCK_VER#"$BASE_VER"}"
            LOCAL="${LOCAL}-${KERNEL_GHID}"
            echo "把 CONFIG_LOCALVERSION 固定为 '$LOCAL'（原厂 $STOCK_VER + GitHub ID $KERNEL_GHID；vermagic 仍固定为原厂）"
            sed -i -e '/^CONFIG_LOCALVERSION=/d' -e '/^CONFIG_LOCALVERSION_AUTO=/d' .config
            printf 'CONFIG_LOCALVERSION="%s"\nCONFIG_LOCALVERSION_AUTO=n\n' "$LOCAL" >> .config
            ;;
        *)
            warn "原厂 release ($STOCK_VER) 与源码树 ($BASE_VER) 版本段不一致！"
            warn "编出来的内核极可能起不来——请换一棵同版本的源码树再试"
            ;;
    esac
else
    warn "没读到原厂内核版本字符串，跳过 LOCALVERSION 对齐"
fi
make ARCH=arm64 HOSTCC="$HOSTCC_FIX" HOSTCFLAGS="$HOSTCFLAGS_FIX" olddefconfig

# ---- 逆向 BOE 屏驱：必须在 .config 生成之后、LCMPATCH/sed 之前 ----
# 默认安装 kernel-patches/boe-lcm/ 里的 nt35523_fhd_vdo_boe 驱动，
# 并把 CONFIG_CUSTOM_KERNEL_LCM 指向它。LCMPATCH 随后会把 compatible
# 从 mediatek,mt8173-lcm 改成设备树上真实存在的 mediatek,nt35523_fhd。
if [ "${BOE_LCM:-1}" = "1" ] && [ -f "$ROOT/scripts/patch_boe_lcm.py" ]; then
    echo "--- 安装逆向 NT35523 BOE 屏驱（默认开）---"
    # ★ GPIO 名字修复必须在安装 BOE 屏驱之前：DTS 用的是 gpio_lcm_rst_en /
    # 已证伪并删除的 BOE 补丁（2026-12-14，详见 docs/显示修复补丁状态表.md）：
    #   patch_boe_gpio_fix.py   —— 基于错误 DTS 假设（设备用 h3000s.dts，GPIO 本就对）
    #   patch_boe_lk_timing.py  —— 错把 LK bootloader 12/12/32ms 当 kernel 值（原厂 kernel 是 5/2/15ms）
    # 原厂 23 项 BOE 表（用户逐指令反汇编证实：vendor id=0/pio89=0 走此表）
    if [ "${BOE_TABLE23:-1}" = "1" ] && [ -f "$ROOT/scripts/patch_boe_table23.py" ]; then
        echo "--- BOE 初始化表换成原厂 23 项（默认开）---"
        "$PY" "$ROOT/scripts/patch_boe_table23.py" "$ROOT" || die "BOE 23项表补丁失败"
    fi
    "$PY" "$ROOT/scripts/patch_boe_lcm.py" . || die "BOE 屏驱补丁失败"
else
    echo "跳过 BOE 屏驱安装（BOE_LCM=${BOE_LCM:-1}）"
fi

# 已证伪并删除 patch_resume_no_wait_token.py（2026-12-14）：基于错误基址 0x4a2e54
# 得出"LOS 无 wait token"的错误结论。用户正确基址 0x422e54 反汇编证实原厂在
# 0x4233fc 明确调用 _cmdq_insert_wait_frame_done_token()，删它是错误改动。

# 已证伪并删除 patch_vdo_eof_event.py（2026-12-14）：LOS14.1 反汇编证实原厂
# resume 里没有 cmdqCoreSetEvent 软件点火（0 处），这是多余动作。

# 已证伪并删除 patch_resume_order.py（2026-12-14）：LOS14.1 反汇编证实原厂
# resume 顺序是 config→lcm_resume→start（0x423204→0x42326c→0x423334），基线本来就是对的。

# ---- 屏驱动补丁：必须在 .config 生成之后、make 之前 ----
# ★ 屏点不亮的真正原因（三个问题叠加，缺一不可）：
#
#   1) 驱动去 of_find_compatible_node(NULL,NULL,"mediatek,mt8173-lcm") 找节点，
#      但设备树里根本没有这个 compatible（原厂 7.0 / FIXED5 / 作者成品三份 DTB
#      全都没有）→ node = NULL → 后面所有 of_get_named_gpio 返回 -2 → 屏永不点亮。
#      设备树里真正带 GPIO 属性的节点是 "mediatek,nt35523_fhd"。
#
#   2) 属性名对不上：驱动查 gpio_lcm_vsp_en/vsn/rst_en/rst_en_new/1v8_en，
#      设备树里只有 gpio_lcd_enp / gpio_lcd_enn / gpio_lcd_rst / gpio_lcd_id。
#
#   3) 硬件只有 4 个 GPIO（id/enp/enn/rst），驱动要 5 个 → 必然有两个指到同一引脚
#      → 第二次 gpio_request 返回 -EBUSY → 代码里 `goto out;` 直接放弃整个初始化。
#      去掉 goto 之后 out: 标签没人引用，-Werror 会报 unused-label，所以标签一起删。
#
#   映射关系：vsp→enp  vsn→enn  rst_en/rst_en_new→rst  1v8→enp（硬件无独立 1.8V 脚）
#   不想要这个行为就设 LCMPATCH=0。
if [ "${LCMPATCH:-1}" = "1" ]; then
    LCM_NAME=$(sed -n 's/^CONFIG_CUSTOM_KERNEL_LCM="\(.*\)"$/\1/p' .config 2>/dev/null | head -1 || true)
    LCM_DIR="drivers/misc/mediatek/lcm/$LCM_NAME"
    echo "当前选中的屏驱动: $LCM_NAME"
    if [ -z "$LCM_NAME" ] || [ ! -d "$LCM_DIR" ]; then
        warn "找不到 $LCM_DIR，退回全目录搜索"
        LCM_DIR="drivers/misc/mediatek/lcm"
    fi

    LCM_FILES=$(grep -rlE 'gpio_lcm_|mediatek,mt8173-lcm' "$LCM_DIR" 2>/dev/null || true)
    if [ -n "$LCM_FILES" ]; then
        for f in $LCM_FILES; do
            sed -i 's/"mediatek,mt8173-lcm"/"mediatek,nt35523_fhd"/g' "$f"
            sed -i 's/gpio_lcm_rst_en_new/gpio_lcd_rst/g' "$f"
            sed -i 's/gpio_lcm_rst_en/gpio_lcd_rst/g' "$f"
            sed -i 's/gpio_lcm_vsp_en/gpio_lcd_enp/g' "$f"
            sed -i 's/gpio_lcm_vsn_en/gpio_lcd_enn/g' "$f"
            sed -i 's/gpio_lcm_1v8_en/gpio_lcd_enp/g' "$f"
            echo "已改: $f"

            if grep -q 'lcm_get_gpio_infor' "$f"; then
                sed -i 's/goto out;/;/' "$f"
                sed -i 's/^[[:space:]]*out:[[:space:]]*$//' "$f"
                echo "  已去掉 goto out 和 out: 标签"
                sed -n '/void lcm_get_gpio_infor/,/^}/p' "$f" > /tmp/lcm_after.txt
                echo "  --- 改后的函数（只看关键行）---"
                grep -nE 'of_find_compatible_node|of_get_named_gpio|goto out|out:' /tmp/lcm_after.txt 2>/dev/null | sed 's/^/    /' || true
            fi
        done
    else
        warn "在 $LCM_DIR 里没找到需要改的字符串，跳过"
    fi

fi


# ★ 唯一的显示兜底：熄屏不拆管线（保留面板 LK 初始化状态）。
#   150+ 版试错证明内核 resume 重建 DSI/PHY 会黑屏；在拿到匹配源码前，
#   这是唯一能正常显示的方案。默认 SKIP_TEARDOWN=1（开机即兜底）。
#   ★ 2026-12-19：sleep death 抓包定位到 kernel suspend 时 CMDQ 驱动会把
#   仍活动的 Scenario 11（CMDQ_SCENARIO_TRIGGER_LOOP）当活动任务杀掉；
#   停 loop 后 resume 也无法恢复（MUTEX0_STREAM_EOF 仍超时）。只跳过 cmdqCoreSuspend
#   也不够：系统真正进入 suspend 后显示仍失去 VSYNC/MUTEX0 事件。现在 skip 生效时
#   primary_display_suspend 开头直接返回保持 trigger loop 常驻，用 s3pro_skip_display
#   wakelock 阻止系统 suspend，并在 cmdq/v2/cmdq_driver.c 的 cmdq_suspend() 里跳过
#   cmdqCoreSuspend() 作为额外防线。SKIP_TEARDOWN=0 仍只用于受控实验。
if [ "${SKIP_TEARDOWN:-1}" = "1" ] && [ -f "$ROOT/scripts/patch_skip_teardown.py" ]; then
    echo "--- 显示兜底：suspend 不拆管线（默认开）---"
    "$PY" "$ROOT/scripts/patch_skip_teardown.py" . || die "skip teardown 补丁失败"
else
    echo "跳过显示兜底（SKIP_TEARDOWN=${SKIP_TEARDOWN:-1}）"
fi

# ✦ SPM suspend 实验：保留 DDRPHY 供电，让显示管线在 CPU 深睡后仍能取帧。
#   只加一个 SPM sleep flag；不会自动释放 s3pro_skip_display wakelock。
#   2026-12-20 实验结论：仅保留 DDRPHY 供电仍会睡死，不是充分条件；
#   默认关闭，仅留作以后对照。需要时显式 DDRPHY_KEEP_ON=1。
if [ "${DDRPHY_KEEP_ON:-0}" = "1" ] && [ -f "$ROOT/scripts/patch_spm_ddrphy.py" ]; then
    echo "--- SPM suspend 实验：保留 DDRPHY 供电 ---"
    "$PY" "$ROOT/scripts/patch_spm_ddrphy.py" . || die "SPM DDRPHY 补丁失败"
else
    echo "跳过 SPM DDRPHY 实验（DDRPHY_KEEP_ON=${DDRPHY_KEEP_ON:-0}）"
fi



# ★ 触摸修复：GT911 分辨率 800x1280 → 1536x2048 + 校准矩阵改恒等变换。
#   实机证据（getevent）：
#     ABS_MT_POSITION_X = 739    正常
#     ABS_MT_POSITION_Y = -466   负数 → Android 直接丢弃 → "触摸完全没反应"
#   根因：
#     1) GT911 配置里 X_MAX=800, Y_MAX=1280（小米平板3 的屏，不是这台）
#     2) 校准矩阵 {0,2559,0, -6557,0,5238784} = 800x1280 屏的 90° 旋转，
#        x 超过 799 后 y' 变负
if [ "${TOUCH_FIX:-1}" = "1" ] && [ -f "$ROOT/scripts/patch_gt911_touch.py" ]; then
    echo "--- 修正 GT911 触摸参数（分辨率 + 校准矩阵）---"
    "$PY" "$ROOT/scripts/patch_gt911_touch.py" . || die "触摸参数修正失败"
else
    echo "跳过触摸修正（TOUCH_FIX=${TOUCH_FIX:-1}）"
fi


# ★ 实体电容触摸按键（默认开启 GTP_KEYS=1）
#
#   依据（都是从原厂/本机数据里取出来的，不是猜的）：
#    1) 本机 DTB（authorparts/kernel.dtb）已声明按键：
#         tpd-key-num       = 4
#         tpd-key-local     = 139(MENU) 172(HOMEPAGE) 158(BACK) 0
#         tpd-key-dim-local = (60,850,50,30) (180,850,50,30) (300,850,50,30) (420,850,50,30)
#    2) 原厂 7.0 内核里有 4 套 GT911 配置数组（@0xaccbf0 等），
#       其 +0x07 字节（GTP_REG_HAVE_KEY=0x804E）为 0x01 = 有按键；
#       本树的 sample 配置是 0x06/0x00 → IC 根本不上报按键。
#    3) 驱动里的 TPD_KEY_COUNT / TPD_KEYS / GTP_KEY_MAP_ARRAY 在本树完全没定义，
#       打开 CONFIG_GTP_HAVE_TOUCH_KEY 会直接编译失败。
#
#   本步：把 defconfig 里该开关打开 + 用原厂配置数组替换 + 补齐三个宏。
if [ "${GTP_KEYS:-1}" = "1" ] && [ -f "$ROOT/scripts/patch_gt911_keys.py" ]; then
    echo "--- 启用 GT911 实体触摸按键（原厂配置 + DTB 键值）---"
    # 注意：构建实际使用的是从原厂 boot.img 提取的 .config，
    # 树里的 defconfig 根本不会被用（build.sh 第 4 步已确定 .config）。
    # 只改 defconfig 是无效的 —— 上一版就是这么白跑的。
    for df in arch/arm64/configs/h3000s_defconfig arch/arm64/configs/defconfig .config; do
        [ -f "$df" ] || continue
        sed -i 's/^# CONFIG_GTP_HAVE_TOUCH_KEY is not set/CONFIG_GTP_HAVE_TOUCH_KEY=y/' "$df"
        grep -q '^CONFIG_GTP_HAVE_TOUCH_KEY=y' "$df" || echo 'CONFIG_GTP_HAVE_TOUCH_KEY=y' >> "$df"
        echo "  $df → $(grep '^CONFIG_GTP_HAVE_TOUCH_KEY' "$df")"
    done
    "$PY" "$ROOT/scripts/patch_gt911_keys.py" . || die "触摸按键补丁失败"
else
    echo "跳过触摸按键（GTP_KEYS=${GTP_KEYS:-1}）"
fi

# ★ GT911 熄屏双击唤醒（默认开启 TOUCH_GESTURE=1）
#   原厂/同树 GT9XX_hotknot 有 doze 手势实现；GT911 当前驱动没有。
#   本步只在 GT911 驱动内追加：
#     - suspend 进入 doze（0x8046=0x09, 0x8040=0x08），保留 IRQ
#     - 触摸线程读 0x814B，双击（0xC0 == v & 0xC0）上报 KEY_POWER
#     - resume 退出 doze 并 reset guitar
if [ "${TOUCH_GESTURE:-1}" = "1" ] && [ -f "$ROOT/scripts/patch_gt911_gesture.py" ]; then
    echo "--- 启用 GT911 熄屏双击唤醒（doze + gesture）---"
    "$PY" "$ROOT/scripts/patch_gt911_gesture.py" . || die "GT911 手势补丁失败"
else
    echo "跳过 GT911 双击唤醒（TOUCH_GESTURE=${TOUCH_GESTURE:-1}）"
fi




# ★ 电量显示 0%：本树 drivers/power/mt81xx/Makefile 漏了 mt6397_fgadc.o，
#   导致 bm_ctrl_cmd() 没有真实实现，只能用 build.sh 注入的弱占位（永远返回 0）。
#   而 battery_meter_get_battery_voltage() 里 `int val = 5;` 只是采样次数占位，
#   调用没写回时就直接返回 5 → VBAT=5 → "VBAT < 3400" → UI_SOC 强制 0。
#   实机证据：voltage_now=5000µV、capacity=0、temp=0，
#             kallsyms 里 bm_ctrl_cmd 是 W（weak）。
#   作者内核也是 0%，因为他同样绕过了这个缺失的 Makefile 条目。
if [ -f "$ROOT/scripts/patch_battery_fgadc.py" ]; then
    echo "--- 修电量显示（把真正的 MT6397 FGADC 驱动加入编译）---"
    "$PY" "$ROOT/scripts/patch_battery_fgadc.py" . || die "FGADC 补丁失败"
else
    warn "scripts/patch_battery_fgadc.py 不存在 —— 电量会一直是 0%"
fi

# ★ 电量恒为 0%（第二层）：FGADC 驱动所有 bm 命令都 `return 0`（状态码），
#   真正的值写进 data 缓冲区；而 mt_battery_meter.c 却把返回值当电量：
#       gFG_capacity_by_c = battery_meter_ctrl(...GET_HW_FG_CAR, &gFG_columb);
#   → 电量恒等于 0。实机证据：voltage/current/ZCV 都是真值，只有 SOC=0。
#   源码里本来就留着一行正确写法的注释：
#       /*gFG_capacity = fgauge_read_capacity(0);*/
#   这个补丁把它恢复成正式代码（三处：initialization / algo_run / algo_run_init）。
if [ -f "$ROOT/scripts/patch_battery_soc.py" ]; then
    echo "--- 修电量显示（把库仑计读数换算成真正的百分比）---"
    "$PY" "$ROOT/scripts/patch_battery_soc.py" . || die "电量 SOC 补丁失败"
else
    warn "scripts/patch_battery_soc.py 不存在 —— 电量仍会恒为 0%"
fi

# ★ 恢复原厂 ever_100 满电锁定（2026-12-10 REA逆向确认）
#   原厂内核有 [100percent-ever100] 字符串，移植树完全没有。
#   原厂 battery_update: if(bat_full && ever100) UI_SOC=100，满电后锁住显示。
#   移植树缺这层锁 → 充99%拔电后 UI_SOC 直接跟随SOC掉到70%。
#   纯源码补丁，保留移植树的JEITA/recharging改进，不碰被注释的死代码。
if [ -f "$ROOT/scripts/patch_battery_ever100.py" ]; then
    echo "--- 恢复原厂 ever_100 满电锁定（修充99%拔电掉70%）---"
    "$PY" "$ROOT/scripts/patch_battery_ever100.py" . || die "ever_100 补丁失败"
else
    warn "scripts/patch_battery_ever100.py 不存在 —— 拔电后电量会掉到70%"
fi

# ★ 恢复原厂 RTC 电量保存（2026-12-10 二次确认后加回）
#   原厂有两套RTC机制并存：
#     1) dod_init(开机一次): 带阈值的渐进±1修正 —— 移植树本来就有
#     2) battery_update(每周期): 全量写UI_SOC到RTC —— 移植树缺这段
#   我当初补的正是第2套(与原厂逐字一致)。之前误判它导致关机并回退，
#   但关机无任何日志证据(last_kmsg/pstore皆空)，属错误归因。
#   加回原厂实现，修重启电量跳变。
if [ -f "$ROOT/scripts/patch_battery_rtc.py" ]; then
    echo "--- 恢复原厂 RTC 电量保存（修重启跳变）---"
    "$PY" "$ROOT/scripts/patch_battery_rtc.py" . || die "RTC 电量保存补丁失败"
else
    warn "scripts/patch_battery_rtc.py 不存在 —— 重启电量仍会跳变"
fi

# ★ ever_100 满电锁定修复补丁（2026-12-10 18:40 实测发现锁失效）
#   实测: 充到UI=100%拔电掉99%,ever_100没锁住。
#   根因: bat_full=true只在插充电器瞬间判定(do_chrdet_int_task),
#         插着充到100%时bat_full不置位→ever_100不置位→锁失效。
#   修法: battery_update充电分支里,UI_SOC>=100时补置bat_full。
if [ -f "$ROOT/scripts/patch_ever100_fullfix.py" ]; then
    echo "--- ever_100 满电锁定修复（补置bat_full）---"
    "$PY" "$ROOT/scripts/patch_ever100_fullfix.py" . || die "ever100 fullfix 补丁失败"
else
    warn "scripts/patch_ever100_fullfix.py 不存在 —— ever_100 锁仍会失效"
fi

# ★ 充电截止电压 CV 4.2V → 4.35V（2026-12-10 用户拆机确认电池规格）
#   原厂 CV 表支持到 4384mV，移植树被砍到 4304mV 且配置 4200mV。
#   补回原厂表尾 5 项 + 配置改 BATTERY_VOLT_04_350000_V(4350mV)。
#   charging_set_cv_voltage 会 snap 到最近表值 4352000。
#   ⚠️ 用户已确认：接受加速电池老化、失去原厂4.2V保守策略。
if [ -f "$ROOT/scripts/patch_cv_4350.py" ]; then
    echo "--- 充电截止电压 CV 4.2V → 4.35V（用户拆机确认）---"
    "$PY" "$ROOT/scripts/patch_cv_4350.py" . || die "CV 4.35V 补丁失败"
else
    warn "scripts/patch_cv_4350.py 不存在 —— CV 仍为 4.2V"
fi

# ★ 临时诊断：FGADC电流raw值日志（2026-12-15，查27倍差异根因）
#   打印 PMIC 0x628 (FG_CURRENT_OUT) 原始值，验证raw是否本身偏大。
if [ -f "$ROOT/scripts/patch_fg_current_debug.py" ]; then
    echo "--- FG电流raw日志（临时，查27倍差异）---"
    "$PY" "$ROOT/scripts/patch_fg_current_debug.py" . || die "FG电流日志补丁失败"
else
    warn "scripts/patch_fg_current_debug.py 不存在"
fi

# ★★ 修复满电卡82%根因：恢复原厂 battery_meter_reset（2026-12-15）
#   移植树该函数体被注释成空 return 0，满电不清 columb/DOD → 卡82%。
#   原厂 3.18.35 @0x77eebc 满电时清零 columb + 设 DOD0/DOD1=100-ui。
#   这是恢复原厂实现，非邪修。内联实现避免跨编译单元链接风险。
if [ -f "$ROOT/scripts/patch_battery_meter_reset.py" ]; then
    echo "--- 恢复原厂 battery_meter_reset（修满电82%）---"
    "$PY" "$ROOT/scripts/patch_battery_meter_reset.py" . || die "battery_meter_reset 恢复补丁失败"
else
    warn "scripts/patch_battery_meter_reset.py 不存在 —— 满电仍卡82%"
fi

# ★★ 修复电脑USB口只能100mA：VINDPM 4.60V→4.36V（2026-12-15 实时i2c实验实锤）
#   VBUS带载跌到~4.43V < 4.60V阈值 → DPM降流到100mA。
#   实验: 降到4.36V后电流8mA→1193mA。给USB线损留余量。
if [ -f "$ROOT/scripts/patch_vindpm.py" ]; then
    echo "--- 修电脑USB充电100mA (VINDPM 4.60→4.36V) ---"
    "$PY" "$ROOT/scripts/patch_vindpm.py" . || die "VINDPM补丁失败"
else
    warn "scripts/patch_vindpm.py 不存在 —— 电脑USB仍100mA"
fi

# ★ 临时诊断：DOD 计算全参数日志（2026-12-14，抓完82%数据后删除）
#   在 fgauge_update_dod 里加 KERN_ERR 日志，绕过 console 过滤。
#   抓满电卡顿那一刻的 dod1/columb/DOD0/cap/aging/capH/tune/chg/cap_by_v/ui。
#   只加日志不改算法，安全可逆。数据到手后整块删除即可。
if [ -f "$ROOT/scripts/patch_dod_debug.py" ]; then
    echo "--- DOD 诊断日志（临时，抓82%数据）---"
    "$PY" "$ROOT/scripts/patch_dod_debug.py" . || die "DOD 诊断日志补丁失败"
else
    warn "scripts/patch_dod_debug.py 不存在 —— 无法抓DOD参数"
fi

# ★ 电池容量（Qmax）配错：本机 7200mAh，内核按 4000mAh 累积库仑计。
#   设备 DTB 里 battery = "ariel_battery"，dmesg 确认走的是
#       ariel8_custom_battery_init()
#   而该函数里作者留了 todo，Qmax 全是 4000（MTK 通用占位值）：
#       /* todo: should update ariel8 battery capacity here */
#       p_meter_data->q_max_pos_50 = 4000;
#   用 4000 当分母算 DOD，放掉 4000mAh 就认为放完了，实际还剩 3200mAh，
#   于是出现"显示 66% 一夜关机""20 分钟只涨 1%""拔电瞬间断电"等现象。
#   本机 nvram 里没有电池参数（只有 BT_Addr/WIFI），运行期补不回来，只能改源码。
if [ -f "$ROOT/scripts/patch_battery_qmax.py" ]; then
    echo "--- 修电池容量（Qmax 4000 → 7200 mAh）---"
    "$PY" "$ROOT/scripts/patch_battery_qmax.py" . || die "Qmax 补丁失败"
else
    warn "scripts/patch_battery_qmax.py 不存在 —— 电量估算仍会偏差 1.8 倍"
fi

# ★ OCV 曲线用错机型：ariel8_custom_battery_init() 里留着 todo，
#   把 p1v1(另一台机) 的 ZCV 曲线借给本机用。p1v1 满电只有 4082mV，
#   而本机 S3 Pro 原厂满电 4324mV —— 同电压下换算出的电量系统性偏差。
#   原厂曲线从本包 inputs/boot.img 的原厂内核(3.18.35)里提取：
#   p_battery_profile_t0..t3 / p_r_profile_t0..t3，各 70 项。
if [ -f "$ROOT/scripts/patch_battery_ocv.py" ] && [ -f "$ROOT/scripts/ocv_data.py" ]; then
    echo "--- 修电池 OCV 曲线（p1v1 → S3 Pro 原厂 4324mV 曲线）---"
    "$PY" "$ROOT/scripts/patch_battery_ocv.py" . || die "OCV 曲线补丁失败"
else
    warn "scripts/patch_battery_ocv.py / ocv_data.py 不存在 —— 仍用 p1v1 曲线，电量会系统性偏差"
fi

# ★ 电池温度上报单位：BMT_status.temperature 是 ℃ 整数，Android power_supply
#   的 temp 约定是 0.1℃。不乘 10 会让 healthd 把 14℃ 显示成 1.4℃。
#   只改 BAT_TEMP 这一个对外属性，内部 gFG_temp / JEITA / 老化仍是 ℃。
if [ -f "$ROOT/scripts/patch_battery_temp_scale.py" ]; then
    echo "--- 修电池温度上报单位（power_supply temp = ℃×10）---"
    "$PY" "$ROOT/scripts/patch_battery_temp_scale.py" . || die "电池温度单位补丁失败"
else
    warn "scripts/patch_battery_temp_scale.py 不存在 —— Android 温度仍会小 10 倍"
fi

# ★ 开原厂 OCV 老化后才会编到的电池老代码：battery_aging_check() 里调用了
#   reset_parameter_car()，但 h3000s 移植树只留调用没有定义 → 隐含声明报错。
#   按 MTK 原版补回：HW_RESET + 清 gFG_columb。
if [ -f "$ROOT/scripts/patch_battery_aging_helpers.py" ]; then
    echo "--- 补回原厂 aging helper reset_parameter_car() ---"
    "$PY" "$ROOT/scripts/patch_battery_aging_helpers.py" . || die "电池 aging helper 补丁失败"
else
    warn "scripts/patch_battery_aging_helpers.py 不存在 —— 启用 aging 会编译失败"
fi

# ★ 传感器驱动没打开（自动亮度 / 自动旋转用不了）
#   硬件确认方式：自写的静态 ARM 探测工具直接读 I2C 寄存器
#     加速度计 /dev/i2c-6 @0x19, WHO_AM_I(0x0F) = 0x33  → LIS3DH
#     光线距离 /dev/i2c-8 @0x1C, 0x80=0xEE 0x92=0xEE     → CM36686
#   两处缺失性质不同：
#     CM36686  → accelerometer/alsps 的 Makefile 里有引用，只是配置没开
#     LIS3DH   → accelerometer/Makefile 里【完全没有】lis3dh/ 这一行，
#                必须补一行，光开配置不生效
if [ -f "$ROOT/scripts/patch_sensors.py" ]; then
    echo "--- 打开传感器驱动（LIS3DH 加速度计 + CM36686 光感）---"
    "$PY" "$ROOT/scripts/patch_sensors.py" . || warn "传感器补丁失败（不影响内核其它部分）"
else
    warn "scripts/patch_sensors.py 不存在 —— 自动亮度/自动旋转用不了"
fi

# ★ cm36686 编译失败的兜底：它用了 I2C_MASK_FLAG / I2C_WR_FLAG / I2C_RS_FLAG，
#   这三个宏在 include/linux/i2c.h 里被 #ifdef CONFIG_MTK_I2C_EXTENSION 包着，
#   而 MT8173 不在该选项的 def_bool 平台列表里 → 宏不存在 → 编译报
#       error: 'I2C_MASK_FLAG' undeclared
#   不去打开 CONFIG_MTK_I2C_EXTENSION（那会改变整条 I2C 驱动的消息处理路径，
#   触摸屏等设备共用同一条总线，风险太大），改为在 cm36686.c 里补同值兜底定义。
if [ -f "$ROOT/scripts/patch_cm36686_i2c.py" ]; then
    echo "--- 修 cm36686 的 I2C 宏缺失（补兜底定义）---"
    "$PY" "$ROOT/scripts/patch_cm36686_i2c.py" . || die "cm36686 I2C 宏补丁失败"
else
    warn "scripts/patch_cm36686_i2c.py 不存在 —— cm36686 会编译失败"
fi

# ★ cm36686 运行期失败：光感注册不上。
#   实机 dmesg（build 68）：
#       [Sensor dts] Device Tree: can not find alsps node!. Go to use old cust info
#       <ALS/PS> cm36686_init 1903 : get_alsps_dts_func fail
#       <ALS/PS> alsps_real_driver_init fail
#   原因：cm36686.c 找的是 compatible="mediatek,CM36686"，
#   而本机 DTB 里 alsps 节点的 compatible 是 "mediatek,alsps"，必然找不到。
#   且它失败后直接 return 0（一次都不尝试），而 alsps_cust 又只是个
#   未初始化的全局变量（全零，i2c_num=0）。
#   对照：同批的 LIS3DH 加速度计成功了 —— 因为它的 init 有 builtin 兜底。
#   修法：照 LIS3DH 的模式，给 alsps_cust 填真实参数（i2c-8 @ 0x1C），
#         并让 DTS 查找失败时兜底到它。
if [ -f "$ROOT/scripts/patch_cm36686_dts.py" ]; then
    echo "--- 让 cm36686 在 DTB 无匹配节点时兜底到静态配置 ---"
    "$PY" "$ROOT/scripts/patch_cm36686_dts.py" . || die "cm36686 DTS 兜底补丁失败"
else
    warn "scripts/patch_cm36686_dts.py 不存在 —— 光感仍注册不上"
fi

# ★ EINT 补丁 —— 光感 probe 失败的真正原因（2026-11-17 实机定位）
#   现象：刷了带 cm36686 的内核后，光感依然没有，dmesg：
#       <ALS/PS> cm36686_setup_eint 1065 : Cannot find alsps pinctrl default!
#       <ALS/PS> cm36686_setup_eint 1099 : null irq node!!
#       cm36686: probe of 8-001c failed with error -22
#   根因（两处名字写错 + 一处危险写法）：
#     1) 驱动找 EINT 节点用的是 "mediatek, ALS-eint"（逗号后多一个空格，
#        名字本身也不对），而本机 DTB 里是 /alspseint@0
#        compatible = "mediatek,alsps_int"，interrupts = <0x61 0x08>。
#        名字对不上 → irq_node=NULL → setup_eint 走 else → return -EINVAL。
#     2) alspseint@0 没有 "debounce" 属性，原代码会把 ints[0]=0 传给
#        gpio_request(0)，等于乱抢 GPIO 0。
#     3) EINT 失败被当成致命错误。但核心层 alsps.c 的 ALS 数据是定时器
#        轮询出来的（mod_timer(&cxt->timer_als, ...)），不依赖 EINT。
#   修法：见 scripts/patch_alsps_eint.py（A/B/C 三段）。
if [ -f "$ROOT/scripts/patch_alsps_eint.py" ]; then
    echo "--- 修 cm36686 的 EINT 节点名（光感 probe 失败根因）---"
    "$PY" "$ROOT/scripts/patch_alsps_eint.py" . || die "alsps EINT 补丁失败"
else
    warn "scripts/patch_alsps_eint.py 不存在 —— 光感仍会 probe 失败(-22)"
fi

# ★ 把驱动改成说 AP3220 的话 —— 光感真正能出数的关键
#   本机光感是 AP3220（原厂驱动内部名 ap3xx6），不是 CM36686：
#     · 原厂 7.0 内核字符串：ap3xx6 ×54、AP3220 ×11、cm36686 零次
#     · 实机裸 syscall 探针：i2c-8@0x1C 有 ACK；CM36686 的 0x60 全总线无 ACK
#   原厂驱动寄存器表（反汇编 ap3xx6 得出）：
#     reg0x00  bit0 = ALS 使能（orr #0x1 @0x8381234）
#              bit1 = PS  使能（orr #0x2 @0x8381350）
#     reg0x0C/0x0D = ALS 数据(小端)，reg0x0E/0x0F = PS 数据(小端)
#     I2C：写 = send({reg,val},2)；读 = send(reg,1)+recv(val,1)，无 MTK 扩展标志
#   实机已验证：置 bit0 后 ALS 由恒 0 变为持续变化，手电筒直照达 28452(0x6F24)。
if [ -f "$ROOT/scripts/patch_alsps_ap3220.py" ]; then
    echo "--- 把 cm36686 驱动重映射为 AP3220（寄存器/使能位/I2C 读法）---"
    "$PY" "$ROOT/scripts/patch_alsps_ap3220.py" . || die "AP3220 重映射补丁失败"
else
    warn "scripts/patch_alsps_ap3220.py 不存在 —— 光感仍按 CM36686 解析，读不到数据"
fi

# ★ 光感上报方式：EV_REL → EV_ABS（让 HAL 真正收得到 lux）
#   2026-11-20 实机证据（只读取证，非推测）：
#     · m_alsps_input 的能力位是 REL=107 / ABS=101 —— bit0(REL_X)/bit8 都在 REL 里，
#       这正是 alsps.c（EV_REL 版）的特征；若编译的是 alsps_module.c（EV_ABS 版），
#       REL 只会是 0x6（只留 PS 的 bit1/bit2）。
#     · 头文件里 EVENT_TYPE_ALS_STATUS 本来就写成 ABS_WHEEL，却用 input_report_rel
#       发出去 —— 名字是 ABS 轴、实际按 REL 发，语义自己就矛盾。
#     · 框架侧：mRecentLightSamples 一直涨（事件在流），但
#       mAmbientLux / mLastObservedLux 恒为 0.0，sensorservice 的 LIGHT 事件全是
#       0.00 —— 典型的「按 REL 发、按 ABS 收」，HAL 永远匹配不到事件。
#   修法：scripts/patch_alsps_abs.py（A/B/C 三段，写法对齐树里现成的
#   alsps_module.c：报告用 input_report_abs、能力位用 EV_ABS）。
if [ -f "$ROOT/scripts/patch_alsps_abs.py" ]; then
    echo "--- 把 ALSPS 光感上报从 EV_REL 改成 EV_ABS（对齐 HAL 期望）---"
    "$PY" "$ROOT/scripts/patch_alsps_abs.py" . || die "ALSPS ABS 补丁失败"
else
    warn "scripts/patch_alsps_abs.py 不存在 —— 光感仍按 EV_REL 上报，HAL 收不到 lux"
fi

# ★ 3.5mm 耳机插入没反应：ACCDET input 设备补 EV_SW 上报
#   本 ROM config_useDevInputEventForAudioJack=true，framework 只走 input EV_SW
#   路径，不订阅 h2w switch uevent；但内核 ACCDET input 只上报媒体键，两边错配。
#   补丁给 ACCDET 补上 SW_HEADPHONE_INSERT/SW_MICROPHONE_INSERT 上报。
if [ -f "$ROOT/scripts/patch_accdet_evsw.py" ]; then
    echo "--- 给 ACCDET 补 EV_SW 上报（修耳机插入无反应）---"
    "$PY" "$ROOT/scripts/patch_accdet_evsw.py" . || die "ACCDET EV_SW 补丁失败"
else
    warn "scripts/patch_accdet_evsw.py 不存在 —— 耳机插拔仍不会切音频"
fi

# S3PRO_EXT_PA: 原厂 h3000s 用 ext_pa_enable 控制外部扬声器 PA；lineage 分支丢失了该定制。
# 插耳机时 ext_pa_enable=false，Audio_Amp 关闭时拉低 pio37；拔出后为 true，再拉高 PA。
if [ -f "$ROOT/scripts/patch_audio_extpa.py" ]; then
    echo "--- h3000s external speaker PA enable (ext_pa_enable + pio37) ---"
    "$PY" "$ROOT/scripts/patch_audio_extpa.py" . || die "audio ext_pa patch failed"
fi

# S3PRO_MIC_DEB0: stock h3000s DTS uses debounce0=0x2000 (for micbias1 voltage),
# external boot.dtb carries generic 0x1500. Restore stock value after DT parse.
if [ -f "$ROOT/scripts/patch_accdet_mic_debounce.py" ]; then
    echo "--- h3000s stock ACCDET debounce0=0x2000 (micbias) ---"
    "$PY" "$ROOT/scripts/patch_accdet_mic_debounce.py" . || die "ACCDET mic debounce patch failed"
fi

# S3PRO_ACCDET_EINT_LOW: fix ACCDET EINT initial polarity from DTS (LEVEL_LOW)
if [ -f "$ROOT/scripts/patch_accdet_eint_polarity.py" ]; then
    echo "--- ACCDET EINT polarity fix (DTS LEVEL_LOW) ---"
    "$PY" "$ROOT/scripts/patch_accdet_eint_polarity.py" . || die "ACCDET EINT polarity fix failed"
fi

# S3PRO_CAPPU_KPOC: cappu cab11f9bb8 off-mode charging fix (kernel power-off charging).
#   fs/proc/cmdline.c: snapshot saved_command_line at open time so init sees
#   battery_meter_probe's appended androidboot.mode=charger -> ro.bootmode=charger.
#   battery_common.c: KPOC + charger present -> hold battery_suspend_lock.
if [ -f "$ROOT/scripts/patch_cappu_kpoc.py" ]; then
    echo "--- S3PRO_CAPPU_KPOC: port cappu off-mode charging (cmdline open-time + wake_lock) ---"
    "$PY" "$ROOT/scripts/patch_cappu_kpoc.py" . || die "S3PRO_CAPPU_KPOC patch failed"
fi

# ★ 霍尔皮套传感器（合盖休眠 / 开盖唤醒）
#   原厂 3.18.35 在 kpd 里用 EINT 监听霍尔（字符串 hall_eint_register /
#   "mediatek,hall-eint" / HALL report wakeup 都在原厂内核里）；
#   当前移植树 kpd.c 完全没有这段，只有 SPM/wakeup 侧引用 WEV_HALL，
#   等于唤醒源在等一个永远不会来的信号。
#   本机 DTB 里 hall_1 节点齐全：compatible="mediatek,hall-eint"、
#   hall_eint-gpio=&gpio 0x7c、interrupts=<0x7c 0x2>（EINT124 下降沿）。
#   补丁走标准 input KEY_POWER 上报，不依赖 7.0 私有背光接口（LOS15.1 没有）。
if [ -f "$ROOT/scripts/patch_kpd_hall.py" ]; then
    echo "--- 给 kpd 加霍尔皮套传感器（EINT124，开盖唤醒）---"
    "$PY" "$ROOT/scripts/patch_kpd_hall.py" . || die "霍尔皮套补丁失败"
else
    warn "scripts/patch_kpd_hall.py 不存在 —— 皮套合盖/开盖无响应"
fi

# ★ VPU 时钟补丁 —— 默认【关闭】
#   假设：vdec_power_on 里所有 clk_prepare/clk_enable 被注释，VPU 无时钟。
#   疑点：clk_summary 里 enable_count=0 是在【空闲时】测的，空闲时时钟本来就该关，
#         所以这个假设【未被证实】，不能当已知根因而默认打开。
#   真正已证实的失败链是用户态日志里的：
#         Can not find MVA from VA → Cannot init driver
#         → InitVideoDecodeHW failed → OMX error 0x80001005
#         → ACodec 放弃 → VLC 回退软解 → PPT 卡顿
#   12-02 实测：设备内核(Sep25)不含此补丁；14.1 能播 4K 而 15.1 不能，
#   OMX 库与驱动源码均相同，差异只能在内核运行态 —— 故默认打开验证。
#   用 VCODEC_CLK_FIX=0 关闭（A/B 对照）。
if [ "${VCODEC_CLK_FIX:-1}" = "1" ]; then
    if [ -f "$ROOT/scripts/patch_vcodec_clk.py" ]; then
        echo "--- [实验] 修 VPU 硬解时钟（vdec_power_on 补 vcodecpll_ck/vdec_sel）---"
        "$PY" "$ROOT/scripts/patch_vcodec_clk.py" . || die "vcodec 时钟补丁失败"
    else
        warn "scripts/patch_vcodec_clk.py 不存在"
    fi
else
    echo "--- VPU 时钟补丁：已关闭（VCODEC_CLK_FIX=1 开启）---"
fi

# ★ VDEC/VENC 中断号重映射 —— 默认【开启】（有实机证据）
#   证据：属性 ro.mtk_sec_video_path_support=0 之后，解码器初始化通过了，
#         但紧接着报 MtkOmxVdecDecodeThread() line: 1400 WAIT timeout，
#         且 /proc/interrupts 里始终没有 VDEC(SPI 204) 那一行。
#   原因：vcodec_driver_init()（module_init）里 irq_of_parse_and_map 时
#         MTK 层级中断控制器 mtk-sysirq 还没就绪，返回 0；
#         之后 request_irq(0) 必失败，VPU 永远等不到完成中断。
#   修法：在 vcodec_probe()（中断控制器已就绪）里补一次映射。
if [ -f "$ROOT/scripts/patch_vcodec_irq.py" ]; then
    echo "--- 修 VDEC/VENC 中断映射（probe 阶段重映射）---"
    "$PY" "$ROOT/scripts/patch_vcodec_irq.py" . || die "vcodec IRQ 补丁失败"
else
    warn "scripts/patch_vcodec_irq.py 不存在 —— 硬解仍会 WAIT timeout 卡死"
fi

# ★ MT6630 蓝牙 H4 分包修复（2026-12-10 从 bt_diag 脚本提取，去掉诊断日志）
#   根因: HAL 把 HCI 命令拆两次 write(1B H4头)+(命令体)，内核封装成独立 STP 包
#         → 固件 ASSERT hcit_mtk_stp.c #2452
#   修法: BT_write 里缓存单字节 H4 头，下次 write 合并后再发。
#   只保留 H4 合并逻辑，不含原诊断脚本的 print_hex_dump（避免日志刷屏）。
if [ -f "$ROOT/scripts/patch_bt_h4_merge.py" ]; then
    echo "--- MT6630 蓝牙 H4 分包修复（无诊断日志）---"
    "$PY" "$ROOT/scripts/patch_bt_h4_merge.py" . || die "BT H4 合并补丁失败"
else
    warn "scripts/patch_bt_h4_merge.py 不存在 —— BT H4 分包 ASSERT 仍会复现"
fi

# ---- 蓝牙 bluez 补丁：已关闭（默认不执行）----
# 背景：曾把 stp_chrdev_bt.c 的 BT_open() 里 set_bluez(0) 改成 1，想让 STP 输出
#       标准 H4 帧给 AOSP 的 H4Protocol 读。实测 bluez=0/1 两种模式都失败，最终确认
#       真正卡点在内核 WMT 层 mtk_wcn_wmt_func_off(BT) 返回 FALSE（触发 HW RST 死循环），
#       与 STP 帧格式无关。详见 docs/蓝牙调查全记录.md。
# 恢复方式：设环境变量 S3PRO_BT_BLUEZ=1 重新开启。
if [ "${S3PRO_BT_BLUEZ:-0}" = "1" ]; then
    if [ -f "$ROOT/scripts/patch_bt_bluez.py" ]; then
        echo "--- 蓝牙 STP 切 BlueZ/H4 模式 ---"
        "$PY" "$ROOT/scripts/patch_bt_bluez.py" . || die "BT BlueZ 补丁失败"
    else
        warn "scripts/patch_bt_bluez.py 不存在 —— 蓝牙仍是 MTK 私有帧模式"
    fi
else
    echo "--- 蓝牙 bluez 补丁：已跳过（保持 MTK 私有帧模式 set_bluez(0)）---"
fi

# ★ 补丁生效性验证（防"脚本跑了但没改到"）
#   前几轮出现过：build.sh 里有调用、补丁脚本也正确，但内核里没有兜底字符串
#   （build 68/69 都是这样），导致光感始终注册不上却看不出原因。
#   这里直接检查源码里是否真的出现了兜底代码，没有就立即失败。
if [ -f "drivers/misc/mediatek/alsps/cm36686-new/cm36686.c" ]; then
    if grep -q "fall back to alsps_cust" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] cm36686 DTS 兜底代码已写入源码 ✓"
    else
        die "cm36686 DTS 兜底补丁未生效（源码里找不到 fall back to alsps_cust）"
    fi
    if grep -q "struct alsps_hw alsps_cust = {" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] alsps_cust 静态配置已初始化 ✓"
    else
        die "alsps_cust 静态配置未初始化（补丁未生效）"
    fi
    # EINT 补丁三段，任何一段没写进去都会让光感继续 probe 失败(-22)
    if grep -q "mediatek,alsps_int" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] EINT 节点名已改为 mediatek,alsps_int ✓"
    else
        die "EINT 节点名补丁未生效（源码里找不到 mediatek,alsps_int）"
    fi
    if grep -q "no debounce prop" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] debounce 保护已写入（不会乱抓 GPIO 0）✓"
    else
        die "debounce 保护补丁未生效"
    fi
    if grep -q "continue in polling mode" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] EINT 失败已改为非致命 ✓"
    else
        die "EINT 非致命补丁未生效（probe 仍会因 -22 失败）"
    fi
    # 标定表项数必须与结构体一致：als_level 15 项、als_value 16 项
    if grep -q "0x2A8" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] 标定表/PS 阈值已用 DTB 真实值 ✓"
    else
        warn "alsps_cust 标定表似乎还是旧值（缺 0x2A8）"
    fi
    # ---- AP3220 重映射：任何一段没进源码，光感都读不到数 ----
    if grep -q "AP3220-REMAP" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] AP3220 重映射已写入源码 ✓"
    else
        die "AP3220 重映射补丁未生效（光感寄存器仍按 CM36686 解析）"
    fi
    if grep -q "i2c_master_recv" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] I2C 读已改为 send+recv（不再用 MTK 扩展位）✓"
    else
        die "I2C 读路径补丁未生效（读操作会因 addr=0x181c 全部 NAK）"
    fi
    if grep -q "v |= 0x01;" drivers/misc/mediatek/alsps/cm36686-new/cm36686.c; then
        echo "  [verify] ALS 使能位已改为 reg0x00 bit0 置 1 ✓"
    else
        die "ALS 使能位补丁未生效（CM36686 语义是清 bit0，对 AP3220 正好相反）"
    fi
    if grep -q "CM36686_REG_ALS_DATA		0X0C" drivers/misc/mediatek/alsps/cm36686-new/cm36686.h 2>/dev/null || \
       grep -qE "CM36686_REG_ALS_DATA[[:space:]]+0X0C" drivers/misc/mediatek/alsps/cm36686-new/cm36686.h; then
        echo "  [verify] ALS 数据寄存器已改为 0x0C ✓"
    else
        die "头文件 ALS_DATA 未改为 0x0C（会读到 CM36686 的寄存器）"
    fi
    # ---- 光感上报方式必须是 EV_ABS，否则 HAL 收不到 lux ----
    if grep -q "input_report_abs(dev, EVENT_TYPE_ALS_VALUE, value)" drivers/misc/mediatek/alsps/alsps.c; then
        echo "  [verify] ALS 上报已改为 input_report_abs（EV_ABS）✓"
    else
        die "ALSPS ABS 补丁未生效（alsps.c 仍是 input_report_rel）"
    fi
    if grep -q "input_set_capability(dev, EV_ABS, EVENT_TYPE_ALS_VALUE)" drivers/misc/mediatek/alsps/alsps.c; then
        echo "  [verify] ALS 能力位已改为 EV_ABS ✓"
    else
        die "ALS 能力位补丁未生效（alsps.c 仍是 EV_REL）"
    fi
fi

# 验证 ACCDET EV_SW 补丁（耳机插拔切音频）
if [ -f "drivers/misc/mediatek/accdet/mt8173/accdet.c" ]; then
    if grep -q "static void accdet_switch_and_report" drivers/misc/mediatek/accdet/mt8173/accdet.c; then
        echo "  [verify] ACCDET EV_SW 上报函数已写入 ✓"
    else
        die "ACCDET EV_SW 补丁未生效（accdet.c 无 accdet_switch_and_report）"
    fi
    if grep -q "SW_HEADPHONE_INSERT, kpd_accdet_dev->swbit" drivers/misc/mediatek/accdet/mt8173/accdet.c; then
        echo "  [verify] ACCDET EV_SW 能力位已声明 ✓"
    else
        die "ACCDET EV_SW 能力位补丁未生效"
    fi
fi

# 同样的方式验证 Qmax 补丁
if [ -f "drivers/power/mt81xx/mt_bm_data.c" ]; then
    if grep -q "q_max_pos_50 = 7200" drivers/power/mt81xx/mt_bm_data.c; then
        echo "  [verify] Qmax 已改为 7200mAh ✓"
    else
        warn "Qmax 补丁未生效（源码里没有 q_max_pos_50 = 7200）"
    fi
fi

# 验证 vcodec 时钟补丁（仅在显式开启时检查）
if [ "${VCODEC_CLK_FIX:-1}" = "1" ]; then
    if [ -f "drivers/misc/mediatek/videocodec/mt8173/videocodec_kernel_driver.c" ]; then
        if grep -q "s3pro_vdec_pll" drivers/misc/mediatek/videocodec/mt8173/videocodec_kernel_driver.c; then
            echo "  [verify] VPU 时钟补丁已写入 vdec_power_on ✓"
        else
            die "VPU 时钟补丁未生效（源码里找不到 s3pro_vdec_pll）"
        fi
    fi
fi

# 验证 vcodec IRQ 重映射补丁（默认必查）
if [ -f "drivers/misc/mediatek/videocodec/mt8173/videocodec_kernel_driver.c" ]; then
    if grep -q "S3PRO-DIAG" drivers/misc/mediatek/videocodec/mt8173/videocodec_kernel_driver.c; then
        echo "  [verify] VDEC/VENC 中断重映射补丁已写入 probe ✓"
    else
        die "VDEC IRQ 重映射补丁未生效（源码里找不到 S3PRO-DIAG）"
    fi
fi

# 验证传感器驱动配置真的被打开
for k in CONFIG_MTK_LIS3DH CONFIG_MTK_CM36686_NEW CONFIG_CUSTOM_KERNEL_ALSPS; do
    if grep -q "^$k=y" .config; then
        echo "  [verify] $k=y ✓"
    else
        warn "$k 未打开（自动亮度/自动旋转可能失效）"
    fi
done
grep -E '^CONFIG_LOCALVERSION' .config || true

# 把和上次链接失败相关的开关打出来，方便下一轮定位到底缺哪个提供者
echo "--- 电池 / SDIO / vcore 相关开关 ---"
grep -E '^CONFIG_MTK_(BATTERY|SDIO|VCORE|CHARGER|SMART)' .config || echo "  （一个都没有）"

# olddefconfig 会悄悄丢掉依赖不满足的选项。把 defconfig 里写了、
# 但最终 .config 里没有的键列出来——这些往往就是"驱动没编进去"的真凶。
if [ -f "arch/arm64/configs/$DEFCONFIG" ]; then
    echo "--- defconfig 里有、最终配置里没有的键（可能被 olddefconfig 丢了）---"
    grep -E '^CONFIG_[A-Z0-9_]+=' "arch/arm64/configs/$DEFCONFIG" \
        | sed 's/=.*//' | sort -u > "$WORK/cfg_want.txt"
    grep -E '^CONFIG_[A-Z0-9_]+=' .config \
        | sed 's/=.*//' | sort -u > "$WORK/cfg_has.txt"
    comm -23 "$WORK/cfg_want.txt" "$WORK/cfg_has.txt" | head -40 | sed 's/^/  /' || true
    echo "  （以上若为空，说明配置完全按 defconfig 生效）"
fi

# 社区树的 h3000s_defconfig 不完整：链接时 bm_ctrl_cmd / sdio_* 没有实现者。
# 先注入 weak 占位让内核能链接出来（weak 会被真实实现覆盖），
# 目的是先拿到一个能开机的东西，再回头把配置补对。
# 不想要这个行为就设 ALLOW_STUBS=0。
if [ "${ALLOW_STUBS:-1}" = "1" ]; then
    STUB_DIR="drivers/misc/mediatek"
    if [ -d "$STUB_DIR" ]; then
        cat > "$STUB_DIR/h3000s_stubs.c" <<'STUBEOF'
/*
 * 由 build.sh 自动生成的临时占位。
 * 原因：h3000s_defconfig 没有启用 bm_ctrl_cmd / sdio_start_ot_transfer 的提供者，
 * 链接 vmlinux 时报 undefined reference。weak 符号可被真实实现覆盖。
 */
/* S3PRO: 签名必须与 mt_battery_meter_hal.h 里的声明一致；
 * 真正的实现在 drivers/power/mt81xx/mt6397_fgadc.c（由 patch_battery_fgadc.py 加入编译），
 * 强符号会覆盖这里的弱占位。签名写错会让电量一直读到占位值 5 → 0%。 */
__attribute__((weak)) int bm_ctrl_cmd(int cmd, void *data) { (void)cmd; (void)data; return 0; }
__attribute__((weak)) int sdio_stop_transfer(void *arg) { (void)arg; return 0; }
__attribute__((weak)) int sdio_start_ot_transfer(void *arg) { (void)arg; return 0; }
STUBEOF
        if ! grep -q 'h3000s_stubs.o' "$STUB_DIR/Makefile" 2>/dev/null; then
            echo 'obj-y += h3000s_stubs.o' >> "$STUB_DIR/Makefile"
        fi
        echo "已注入 weak 占位：$STUB_DIR/h3000s_stubs.c"
    fi
fi

# --------------------------------------------------------------------------- #
# 干跑：只验证"工具链 + 源码 + 配置"这三段，几分钟出结果，不耗时编译。
# 第一次接新机型/新源码树时强烈建议先跑它。
if [ "${DRY_RUN:-0}" = "1" ]; then
    step "5/6 干跑（DRY_RUN=1），跳过编译"
    echo "源码版本      : $BASE_VER"
    echo "原厂 release  : ${STOCK_VER:-未知}"
    echo "配置来源      : $CONFIG_SOURCE"
    echo "CONFIG 条目   : $(grep -c '^CONFIG_' .config || true)"
    echo "  =y 条目     : $(grep -c '=y$' .config || true)"
    echo "  =m 条目     : $(grep -c '=m$' .config || true)"
    echo "LOCALVERSION  : $(grep -E '^CONFIG_LOCALVERSION=' .config | head -1 || true)"
    echo "编译目标      : $KERNEL_TARGET"
    echo ""
    echo "干跑通过：工具链能跑、源码树可读、配置能定型。"
    echo "去掉 DRY_RUN（或把 workflow 的 dry_run 关掉）即可正式编译。"
    exit 0
fi

# --------------------------------------------------------------------------- #
step "5/6 编译（-j$JOBS，目标 $KERNEL_TARGET）"
BUILD_LOG="$OUT/build.log"
set +e
make ARCH=arm64 CROSS_COMPILE="$CROSS_COMPILE" HOSTCC="$HOSTCC_FIX" HOSTCFLAGS="$HOSTCFLAGS_FIX" \
        -j"$JOBS" "$KERNEL_TARGET" 2>&1 | tee "$BUILD_LOG"
RC=${PIPESTATUS[0]}
set -e
if [ "$RC" -ne 0 ]; then
    echo "----- 最后 60 行编译错误 -----"
    tail -60 "$BUILD_LOG"
    die "编译失败（退出码 $RC）"
fi

IMG=""
for cand in "arch/arm64/boot/$KERNEL_TARGET" \
            "arch/arm64/boot/Image.gz" \
            "arch/arm64/boot/Image"; do
    if [ -f "$cand" ]; then IMG="$cand"; break; fi
done
[ -n "$IMG" ] || die "找不到编出来的内核镜像"
echo "产物: $IMG ($(stat -c%s "$IMG") 字节)"

# --------------------------------------------------------------------------- #
# ★ 验证关键补丁的标记是否真的进入了内核镜像（防「编译通过但补丁没生效」）
#
#   动机（2026-11-24 实测）：patch_vdo_eof_event.py 打了、CI 绿了、内核也编出来了，
#   但运行时 dpmgr_path_is_idle() 把点火挡住，trig 仍是 0 —— 编译期完全看不出。
#   为了至少有「补丁有没有被编进去」这一层保证，这里用 pr_alert 里的
#   "[S3PRO_XXX]" 字符串做静态验证：
#       标记不在镜像里  = 补丁根本没生效 -> 直接 die（不让坏包流出去）
#       标记在镜像里    = 补丁代码确实编进去了（运行时是否起作用仍需 dmesg 判据）
#
#   只检查【当前开启的】补丁，关掉的补丁当然不会有标记。
CHECK_MARKS=""
# 显示相关：兜底补丁 + 逆向 BOE 屏驱
[ "${SKIP_TEARDOWN:-1}" = "1" ] && CHECK_MARKS="$CHECK_MARKS S3PRO_SKIP_TEARDOWN"
[ "${BOE_LCM:-1}" = "1" ] && CHECK_MARKS="$CHECK_MARKS S3PRO_BOE_LCM"
[ "${BOE_TABLE23:-1}" = "1" ] && CHECK_MARKS="$CHECK_MARKS S3PRO_BOE_TABLE23"
[ "${TOUCH_GESTURE:-1}" = "1" ] && CHECK_MARKS="$CHECK_MARKS S3PRO_GT911_GESTURE"
[ "${DDRPHY_KEEP_ON:-0}" = "1" ] && CHECK_MARKS="$CHECK_MARKS S3PRO_SPM_KEEP_DDRPHY"
# 注：其他功能补丁（binder/battery/传感器）的生效验证保持原有方式，此处不额外加标记。

if [ -n "$CHECK_MARKS" ]; then
    echo "--- 验证补丁标记是否进入内核镜像 ---"
    # 镜像可能是 Image / Image.gz / Image.gz-dtb，按 gzip 魔数(1f8b)判断是否需要解压；
    # gz-dtb 尾部追加了 DTB，gzip -dc 会解出内核部分后报错，|| true 吞掉即可。
    UNPACKED="$WORK/kernel_unpacked"
    _magic="$(od -An -tx1 -N2 "$IMG" 2>/dev/null | tr -d ' \n')"
    if [ "$_magic" = "1f8b" ]; then
        gzip -dc "$IMG" > "$UNPACKED" 2>/dev/null || true
    else
        cp "$IMG" "$UNPACKED"
    fi
    MISS_MARK=""
    for m in $CHECK_MARKS; do
        if grep -qa -- "$m" "$UNPACKED" 2>/dev/null; then
            echo "  [OK]   $m"
        else
            echo "  [MISS] $m"
            MISS_MARK="$MISS_MARK $m"
        fi
    done
    # 只保留解压副本到打包结束，之后清掉避免产物变大
    if [ -n "$MISS_MARK" ]; then
        die "以下补丁标记未进入内核镜像（补丁没生效）：$MISS_MARK"
    fi
fi

# --------------------------------------------------------------------------- #
step "6/6 打包回 boot.img"
cp "$IMG" "$OUT/$(basename "$IMG")"
sha256sum "$IMG" | tee "$OUT/kernel.sha256"

if [ -f "$STOCK_BOOT" ]; then
    # 注意 || true：set -e 下 grep 找不到会直接终止整个脚本，
    # 那样连后面的兜底逻辑都走不到
    KIND="$(grep -o '格式=[A-Za-z0-9_-]*' "$STOCK_INFO" | head -1 | cut -d= -f2 || true)"
    [ -n "$KIND" ] || KIND="unknown"
    echo "原厂内核格式: $KIND"

    # MTK 常见 Image.gz-dtb：原厂 DTB 直接追加在内核后面。必须原样接回去，
    # 否则新内核里没有这块板子的硬件描述（屏、触摸、PMIC 全在里面）。
    SPLICE_EXTRA=()
    DTB_PATH=""
    if [ "$AUTO_DTB" = "1" ]; then
        echo "内核已自带 DTB（Image.gz-dtb），不再外挂"
    elif [ -f "$INPUT_DTB" ]; then
        DTB_PATH="$INPUT_DTB"
        SPLICE_EXTRA=(--dtb "$DTB_PATH")
        echo "使用 inputs/boot.dtb（$(stat -c%s "$DTB_PATH") 字节，社区修正版）"
    elif "$PY" "$ROOT/scripts/bootimg.py" kernel-parts \
            --image "$STOCK_BOOT" --outdir "$WORK/kparts" > "$WORK/kparts.log" 2>&1; then
        if [ -s "$WORK/kparts/kernel.dtb" ]; then
            DTB_PATH="$WORK/kparts/kernel.dtb"
            SPLICE_EXTRA=(--dtb "$DTB_PATH")
            echo "原厂带追加 DTB（$(stat -c%s "$DTB_PATH") 字节），打包时会接回新内核"
        fi
    else
        warn "拆内核分段失败，按没有追加 DTB 处理"
    fi

    # 公开树里 Image.gz-dtb 目标会把"它自己的" DTB 打进内核。
    # 那棵树的 DTB 描述的是 GPD XD+ 之类，不是 H3000S，接上去必定黑屏。
    if [ -n "$DTB_PATH" ]; then
        case "$(basename "$IMG")" in
            *dtb*)
                warn "当前目标 $(basename "$IMG") 会带上公开树自带的 DTB（机型不对）"
                warn "请把 KERNEL_TARGET 改成 Image，由本脚本 gzip 后接回原厂 DTB"
                ;;
        esac
    fi

    if [ "$AUTO_DTB" = "1" ]; then
        echo "跳过压缩：$IMG 已经是 Image.gz-dtb"
    elif [ "$KIND" = "gzip" ] && [ "${IMG##*.}" != "gz" ]; then
        echo "原厂是压缩内核，把新 Image 压成 Image.gz"
        gzip -9 -n -c "$IMG" > "$OUT/Image.gz"
        IMG="$OUT/Image.gz"
    fi
    "$PY" "$ROOT/scripts/bootimg.py" splice \
        --template "$STOCK_BOOT" --kernel "$IMG" "${SPLICE_EXTRA[@]}" --out "$OUT/boot.img"

    # 相机兼容垫片（libui_shim.so）不在这里编 —— 它是纯用户态的库，与内核无关。
    # 单独用 .github/workflows/build-camera-shim.yml 生成。

    # 屏不亮的时候根本没法点"允许 USB 调试"，adb 会一直 unauthorized，
    # 日志抓不到。把 ramdisk 里的 ro.adb.secure 改成 0，adb 直接连。
    # 不想关就设 ADB_NOAUTH=0。
    if [ "${ADB_NOAUTH:-1}" = "1" ]; then
        if [ -f "$ROOT/scripts/patch_ramdisk.py" ]; then
            echo "--- 关闭 adb 授权要求（ro.adb.secure=0），方便抓开机日志 ---"
            "$PY" "$ROOT/scripts/patch_ramdisk.py" "$OUT/boot.img" \
                || warn "改 ramdisk 属性失败，adb 仍需要授权"
        else
            warn "scripts/patch_ramdisk.py 不存在：adb 仍然需要授权（屏不亮时没法点同意）"
            warn "想要免授权，把 scripts/patch_ramdisk.py 也传到仓库里"
        fi
    fi

    # ★ 硬解必需：关掉"安全视频路径"。
    #   现象（实机）：VLC 播 4K 先花屏1秒→流畅约3秒→卡成PPT；
    #       logcat: Cannot init driver ×30 → InitVideoDecodeHW failed (not compatible
    #       → ACodec ERROR(0x80001005) → VLC 退回软解。
    #   原因：/system/build.prop 里 ro.mtk_sec_video_path_support=1，
    #        OMX 库据此创建"安全实例"（bSecureInst=TRUE），内核 vcodec 驱动
    #        跳过 request_irq 把活干给 MTEE/TrustZone；而本内核虽开了
    #        CONFIG_MTK_IN_HOUSE_TEE_SUPPORT，TEE 侧的 VPU 初始化却失败。
    #   修法：把该属性置 0，强制走普通（非安全）解码路径。
    #   放在 ramdisk 的 default.prop 里是因为 ro.* 属性"先设先赢"，
    #   它能盖过 /system/build.prop，这样只刷 boot.img 也能生效。
    if [ -f "$ROOT/scripts/patch_ramdisk.py" ]; then
        echo "--- 关闭安全视频路径（ro.mtk_sec_video_path_support=0）---"
        "$PY" "$ROOT/scripts/patch_ramdisk.py" "$OUT/boot.img" \
            --prop ro.mtk_sec_video_path_support=0 \
            || warn "关闭安全视频路径失败，硬解仍会因 TEE 初始化失败"
        if "$PY" "$ROOT/scripts/patch_ramdisk.py" "$OUT/boot.img" --check 2>/dev/null \
                | grep -qi "sec_video_path"; then
            echo "  [verify] ro.mtk_sec_video_path_support 已写入 ramdisk ✓"
        else
            warn "ramdisk 里没读到 sec_video_path 属性，硬解可能仍失败"
        fi
    else
        warn "scripts/patch_ramdisk.py 不存在：安全视频路径不会被关闭，硬解仍不可用"
    fi


    # S3PRO_OFFLINE_CHARGE: fix the charger service binary path in the ramdisk.
    # The ramdisk has /sbin/charger (Android 8.1 healthd charger; accepts -c),
    # but init.mt8173.rc said '/sbin/healthd -c' and there is no /sbin/healthd.
    # Combined with the KPOC source patch this lets off-mode charging work.
    if [ -f "$ROOT/scripts/patch_offline_charge.py" ]; then
        echo "--- S3PRO_OFFLINE_CHARGE: ramdisk charger service -> /sbin/charger -c ---"
        "$PY" "$ROOT/scripts/patch_offline_charge.py" "$OUT/boot.img" \
            || die "S3PRO_OFFLINE_CHARGE patch failed"
        "$PY" "$ROOT/scripts/patch_offline_charge.py" "$OUT/boot.img" --check >/dev/null \
            || die "S3PRO_OFFLINE_CHARGE verify failed"
    else
        warn "scripts/patch_offline_charge.py missing: offline charging charger path not fixed"
    fi

    # 自检：内核里必须带 binder,hwbinder,vndbinder，否则 /dev/hwbinder 不会创建，
    # Android 8 的 HAL 全部起不来（作者的内核里就有这个字符串）。
    # 注意两点：
    #  1) 补丁加的是三个独立设备名（"binder"/"hwbinder"/"vndbinder"），
    #     不是 Kconfig 那种逗号连写的字符串；
    #  2) 必须查**未压缩**的内核（arch/arm64/boot/Image 或 vmlinux），
    #     在 Image.gz-dtb 里 grep 文本是查不到的（压缩过了）。
    CHK=""
    if [ -f arch/arm64/boot/Image ]; then
        CHK="arch/arm64/boot/Image"
    elif [ -f vmlinux ]; then
        CHK="vmlinux"
    fi
    HB=0
    VB=0
    if [ -n "$CHK" ]; then
        grep -qa 'hwbinder' "$CHK" && HB=1
        grep -qa 'vndbinder' "$CHK" && VB=1
        echo "自检（查 $CHK）: hwbinder=$HB vndbinder=$VB"
    else
        gzip -dc "$IMG" 2>/dev/null | grep -qa 'hwbinder' && HB=1
        gzip -dc "$IMG" 2>/dev/null | grep -qa 'vndbinder' && VB=1
        echo "自检（解压后查）: hwbinder=$HB vndbinder=$VB"
    fi
    if [ "$HB" = "1" ] && [ "$VB" = "1" ]; then
        echo "自检通过：hwbinder / vndbinder 设备名都在内核里"
    else
        die "内核里缺 hwbinder 或 vndbinder —— /dev/hwbinder 不会出现，HAL 起不来"
    fi
    # ★ 现代 binder 是否真的编进去了（两项检查，各自独立收尾）
    #   标记 1：CONFIG_ANDROID_BINDER_DEVICES 的默认值，编译后是字符串字面量
    MC=0
    if [ -f "$CHK" ]; then
        grep -qa 'binder,hwbinder,vndbinder' "$CHK" && MC=1
    else
        gzip -dc "$IMG" 2>/dev/null | grep -qa 'binder,hwbinder,vndbinder' && MC=1
    fi
    echo "自检（binder 设备名）: devices=$MC"
    if [ "$MC" = "1" ]; then
        echo "自检通过：binder,hwbinder,vndbinder 三设备（各自 context）已编入内核"
    else
        die "内核里没有 binder 设备名默认值 —— 现代 binder 没装进去，/dev/hwbinder 会被 -EBUSY 挡掉"
    fi

    #   标记 2：现代 binder 的事务日志格式串带第三个尺寸（extra_buffers_size），
    #           老驱动只有 data_size-offsets_size 两个，绝不会出现 %lld-%lld-%lld
    SG=0
    if [ -f "$CHK" ]; then
        grep -qa 'size %lld-%lld-%lld' "$CHK" && SG=1
    else
        gzip -dc "$IMG" 2>/dev/null | grep -qa 'size %lld-%lld-%lld' && SG=1
    fi
    echo "自检（SG / extra_buffers_size）: sg=$SG"
    if [ "$SG" = "1" ]; then
        echo "自检通过：BC_TRANSACTION_SG + extra_buffers_size 已编入内核"
    else
        die "内核里没有 SG/extra_buffers_size 痕迹 —— 8.1 的 hwbinder 事务会被拒，HAL 全废"
    fi
    sha256sum "$OUT/boot.img" | tee "$OUT/boot.sha256"
else
    warn "没有 inputs/boot.img，只输出裸内核，不生成可刷的 boot.img"
fi

{
    echo "kernel_repo=$KERNEL_REPO"
    echo "kernel_branch=$KERNEL_BRANCH"
    echo "kernel_version=$(grep -E '^(VERSION|PATCHLEVEL|SUBLEVEL) =' Makefile | awk '{print $3}' | paste -sd.)"
    echo "stock_kernel_version=${STOCK_VER:-未知}"
    echo "defconfig=$DEFCONFIG"
    echo "config_source=$CONFIG_SOURCE"
    echo "toolchain=$TOOLCHAIN"
    echo "kernel_target=$KERNEL_TARGET"
    echo "kernel_image=$(basename "$IMG")"
} > "$OUT/build-info.txt"
cat "$OUT/build-info.txt"

printf '\n\033[1;32m完成：%s\033[0m\n' "$OUT"
ls -la "$OUT"
