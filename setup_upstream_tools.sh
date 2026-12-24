#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export W="${W:-/home/end/work/p2_plus_2026}"
source ./00_env.sh

APPLY=0
TARGET=all
JOBS="${JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || printf '2')}"
TOOL_ROOT="${TOOL_ROOT:-$W/upstream-tools}"
EROFS_UTILS_REPO="${EROFS_UTILS_REPO:-https://git.kernel.org/pub/scm/linux/kernel/git/xiang/erofs-utils.git}"
EROFS_UTILS_REF="${EROFS_UTILS_REF:-0538bc065ae05b2714dca9e9a13e26a04bfb48ad}"
ANDROID_TOOLS_REPO="${ANDROID_TOOLS_REPO:-https://github.com/nmeum/android-tools.git}"
ANDROID_TOOLS_REF="${ANDROID_TOOLS_REF:-37.0.1}"
EROFS_PACKAGES=(
    build-essential autoconf automake libtool pkg-config git
    liblz4-dev liblzma-dev libzstd-dev libuuid-dev libselinux1-dev
)
ANDROID_TOOLS_PACKAGES=(
    build-essential cmake ninja-build git python3
    libbrotli-dev libpcre2-dev libusb-1.0-0-dev libzstd-dev liblz4-dev
    libprotobuf-dev protobuf-compiler libfmt-dev
)

usage() {
    printf 'usage: %s [--target all|erofs|android-tools] [--jobs N] [--apply]\n' "$0"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --apply) APPLY=1; shift ;;
        --target)
            [[ $# -ge 2 ]] || p2_die "--target requires a value"
            TARGET=$2
            shift 2
            ;;
        --jobs)
            [[ $# -ge 2 ]] || p2_die "--jobs requires a value"
            JOBS=$2
            shift 2
            ;;
        -h|--help) usage; exit 0 ;;
        *) p2_die "unknown option: $1" ;;
    esac
done

[[ "$TARGET" == all || "$TARGET" == erofs || "$TARGET" == android-tools ]] || p2_die "invalid target: $TARGET"
[[ "$JOBS" =~ ^[1-9][0-9]*$ ]] || p2_die "jobs must be a positive integer"
[[ "$TOOL_ROOT" = /* && "$TOOL_ROOT" != / ]] || p2_die "TOOL_ROOT must be an absolute non-root path"
[[ "$TOOL_ROOT" != /mnt/c && "$TOOL_ROOT" != /mnt/f && "$TOOL_ROOT" != /mnt/c/* && "$TOOL_ROOT" != /mnt/f/* ]] || p2_die "TOOL_ROOT must be on Linux-native storage"
[[ "$TOOL_ROOT" != *[[:space:]]* ]] || p2_die "TOOL_ROOT must not contain whitespace"

run() {
    printf '+ '
    printf '%q ' "$@"
    printf '\n'
    if [[ $APPLY -eq 1 ]]; then
        "$@"
    fi
}

run_in() {
    local directory=$1
    shift
    printf '+ (cd %q && ' "$directory"
    printf '%q ' "$@"
    printf ')\n'
    if [[ $APPLY -eq 1 ]]; then
        (cd "$directory" && "$@")
    fi
}

clone_source() {
    local repository=$1 ref=$2 destination=$3 recursive=$4
    if [[ $APPLY -eq 0 ]]; then
        printf '+ git clone %s %s\n' "$repository" "$destination"
        printf '+ git -C %q fetch --depth 1 origin %q\n' "$destination" "$ref"
        printf '+ git -C %q checkout --detach FETCH_HEAD\n' "$destination"
        if [[ "$recursive" == yes ]]; then
            printf '+ git -C %q submodule update --init --recursive --depth 1\n' "$destination"
        fi
        return
    fi
    if [[ -e "$destination" && ! -d "$destination/.git" ]]; then
        p2_die "source destination exists but is not a git checkout: $destination"
    fi
    if [[ ! -d "$destination/.git" ]]; then
        if [[ "$recursive" == yes ]]; then
            git clone --recurse-submodules --shallow-submodules "$repository" "$destination"
        else
            git clone "$repository" "$destination"
        fi
    fi
    local actual
    actual=$(git -C "$destination" remote get-url origin)
    [[ "$actual" == "$repository" ]] || p2_die "source repository mismatch for $destination: $actual"
    [[ -z "$(git -C "$destination" status --porcelain)" ]] || p2_die "source checkout has uncommitted changes: $destination"
    git -C "$destination" fetch --depth 1 origin "$ref"
    git -C "$destination" checkout --detach FETCH_HEAD
    if [[ "$recursive" == yes ]]; then
        git -C "$destination" submodule update --init --recursive --depth 1
    fi
}

install_packages() {
    local packages=("$@")
    mapfile -t packages < <(printf '%s\n' "${packages[@]}" | sort -u)
    if [[ $APPLY -eq 0 ]]; then
        printf '+ apt-get update && apt-get install -y --no-install-recommends'
        printf ' %q' "${packages[@]}"
        printf '\n'
        return
    fi
    [[ $EUID -eq 0 ]] || p2_die "package installation requires root; rerun with sudo or install the listed packages first"
    apt-get update
    apt-get install -y --no-install-recommends "${packages[@]}"
}

build_erofs() {
    local source="$TOOL_ROOT/src/erofs-utils"
    local build="$TOOL_ROOT/build/erofs-utils"
    clone_source "$EROFS_UTILS_REPO" "$EROFS_UTILS_REF" "$source" no
    if [[ $APPLY -eq 1 ]]; then
        mkdir -p "$build" "$TOOL_ROOT/prefix"
    fi
    run_in "$source" ./autogen.sh
    run_in "$build" "$source/configure" \
        --prefix="$TOOL_ROOT/prefix" \
        --enable-lz4 --enable-lzma --with-libzstd --with-selinux --with-uuid \
        --without-libcurl --without-openssl --without-libxml2 --without-json-c \
        --without-libnl3 --without-qpl --without-xxhash
    run make -C "$build" -j"$JOBS"
    run make -C "$build" install
}

build_android_tools() {
    local source="$TOOL_ROOT/src/android-tools"
    local build="$TOOL_ROOT/build/android-tools"
    clone_source "$ANDROID_TOOLS_REPO" "$ANDROID_TOOLS_REF" "$source" yes
    if [[ $APPLY -eq 1 ]]; then
        mkdir -p "$build" "$TOOL_ROOT/prefix"
    fi
    run cmake -S "$source" -B "$build" -G Ninja \
        -DCMAKE_INSTALL_PREFIX="$TOOL_ROOT/prefix" \
        -DANDROID_TOOLS_ADB_ENABLE_MDNS=OFF
    run cmake --build "$build" --parallel "$JOBS"
    run cmake --install "$build"
}

write_environment() {
    local environment="$TOOL_ROOT/env.sh"
    local content
    content=$(cat <<EOF
# Generated by setup_upstream_tools.sh.
export P2_TOOL_ROOT=$(printf '%q' "$TOOL_ROOT")
EOF
)
    if [[ "$TARGET" == all || "$TARGET" == erofs ]]; then
        content+=$'\n'"export MAKE_EROFS=$(printf '%q' "$TOOL_ROOT/prefix/bin/mkfs.erofs")"
        content+=$'\n'"export DUMP_EROFS=$(printf '%q' "$TOOL_ROOT/prefix/bin/dump.erofs")"
        content+=$'\n'"export FSCK_EROFS=$(printf '%q' "$TOOL_ROOT/prefix/bin/fsck.erofs")"
    fi
    if [[ "$TARGET" == all || "$TARGET" == android-tools ]]; then
        content+=$'\n'"export LPDUMP=$(printf '%q' "$TOOL_ROOT/prefix/bin/lpdump")"
        content+=$'\n'"export LPUNPACK=$(printf '%q' "$TOOL_ROOT/prefix/bin/lpunpack")"
        content+=$'\n'"export SIMG2IMG=$(printf '%q' "$TOOL_ROOT/prefix/bin/simg2img")"
        content+=$'\n'"export IMG2SIMG=$(printf '%q' "$TOOL_ROOT/prefix/bin/img2simg")"
    fi
    if [[ $APPLY -eq 0 ]]; then
        printf '%s\n' "$content"
        return
    fi
    [[ ! -L "$environment" ]] || p2_die "refusing to replace symlink: $environment"
    mkdir -p "$TOOL_ROOT"
    local temporary="$environment.tmp.$$"
    printf '%s\n' "$content" > "$temporary"
    mv -f "$temporary" "$environment"
}

verify_tools() {
    [[ $APPLY -eq 1 ]] || return 0
    local tool
    if [[ "$TARGET" == all || "$TARGET" == erofs ]]; then
        for tool in mkfs.erofs dump.erofs fsck.erofs; do
            [[ -x "$TOOL_ROOT/prefix/bin/$tool" ]] || p2_die "missing built tool: $TOOL_ROOT/prefix/bin/$tool"
        done
        "$TOOL_ROOT/prefix/bin/mkfs.erofs" --version
    fi
    if [[ "$TARGET" == all || "$TARGET" == android-tools ]]; then
        for tool in lpmake lpunpack lpdump simg2img img2simg; do
            [[ -x "$TOOL_ROOT/prefix/bin/$tool" ]] || p2_die "missing built tool: $TOOL_ROOT/prefix/bin/$tool"
        done
    fi
}

printf 'tool_root=%s\ntarget=%s\nmode=%s\n' "$TOOL_ROOT" "$TARGET" "$([[ $APPLY -eq 1 ]] && printf apply || printf dry-run)"
printf 'erofs_utils=%s ref=%s\n' "$EROFS_UTILS_REPO" "$EROFS_UTILS_REF"
printf 'android_tools=%s ref=%s\n' "$ANDROID_TOOLS_REPO" "$ANDROID_TOOLS_REF"
packages=()
if [[ "$TARGET" == all || "$TARGET" == erofs ]]; then
    packages+=("${EROFS_PACKAGES[@]}")
fi
if [[ "$TARGET" == all || "$TARGET" == android-tools ]]; then
    packages+=("${ANDROID_TOOLS_PACKAGES[@]}")
fi
if [[ ${#packages[@]} -gt 0 ]]; then
    install_packages "${packages[@]}"
fi
if [[ $APPLY -eq 1 ]]; then
    mkdir -p "$TOOL_ROOT/src" "$TOOL_ROOT/build" "$TOOL_ROOT/prefix"
fi
if [[ "$TARGET" == all || "$TARGET" == erofs ]]; then
    build_erofs
fi
if [[ "$TARGET" == all || "$TARGET" == android-tools ]]; then
    build_android_tools
fi
write_environment
verify_tools
printf 'environment=%s\n' "$TOOL_ROOT/env.sh"
printf 'note: generic mkfs.erofs does not enable WITH_ANDROID; AOSP Soong is required for --fs-config-file\n'
