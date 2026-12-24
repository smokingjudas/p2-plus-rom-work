#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export W="${W:-/home/end/work/p2_plus_2026}"
source ./00_env.sh

APPLY=0
TARGET=all
JOBS="${JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || printf '2')}"
TOOL_ROOT="${TOOL_ROOT:-$W/advisory-tools}"
EROFS_REPO="https://github.com/sekaiacg/erofs-tools"
EROFS_RELEASE="v1.9.4-261112"
LP_REPO="https://github.com/billradar/android-lp-tools"
LP_RELEASE="latest"
LP_REF="0f191bc94f8097166a23025ec71665e63622280c"
IMGKIT_REPO="https://github.com/Kindness-Kismet/ImgKit-Scuti.git"
IMGKIT_REF="571e7cd73481379123265bbfb76af6c54400c8f6"

usage() {
    printf 'usage: %s [--target all|erofs|lp|imgkit] [--jobs N] [--apply]\n' "$0"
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

[[ "$TARGET" == all || "$TARGET" == erofs || "$TARGET" == lp || "$TARGET" == imgkit ]] || p2_die "invalid target: $TARGET"
[[ "$JOBS" =~ ^[1-9][0-9]*$ ]] || p2_die "jobs must be a positive integer"
[[ "$TOOL_ROOT" = /* && "$TOOL_ROOT" != / ]] || p2_die "TOOL_ROOT must be an absolute non-root path"
[[ "$TOOL_ROOT" != /mnt/c && "$TOOL_ROOT" != /mnt/f && "$TOOL_ROOT" != /mnt/c/* && "$TOOL_ROOT" != /mnt/f/* ]] || p2_die "TOOL_ROOT must be on Linux-native storage"
[[ "$TOOL_ROOT" != *[[:space:]]* ]] || p2_die "TOOL_ROOT must not contain whitespace"
[[ ! -L "$TOOL_ROOT" ]] || p2_die "TOOL_ROOT must not be a symlink"

case "$(uname -m)" in
    x86_64|amd64)
        EROFS_ARCH=Linux_x86_64
        EROFS_SHA256=f6dab1ba9a1c73c91874912998a3b617ab1565aeca6808bdd0afa7d50583f43b
        LP_ARCH=linux-amd64
        LP_SHA256=cbd878fae92bc1f6c0fcc914f9cf6003827ef7962fd90ce8f131848868e3aa80
        ;;
    aarch64|arm64)
        EROFS_ARCH=Linux_aarch64
        EROFS_SHA256=72388a6c40efb9527bd9c70dc4f693ce9beb858de19b847ebdfa04a6cdd9d937
        LP_ARCH=linux-arm64
        LP_SHA256=df5170774eb1034a428819a391bad8c2a182e03c86986f176f686d5281871b42
        ;;
    *) p2_die "unsupported architecture: $(uname -m)" ;;
esac

EROFS_ASSET="erofs-tools-v1.9.4-gf36cadb5-261112-${EROFS_ARCH}.zip"
EROFS_URL="$EROFS_REPO/releases/download/$EROFS_RELEASE/$EROFS_ASSET"
LP_ASSET="android-lp-tools-latest-$LP_ARCH.tar.gz"
LP_URL="$LP_REPO/releases/download/$LP_RELEASE/$LP_ASSET"

ensure_dir() {
    [[ ! -L "$1" ]] || p2_die "refusing symlink directory: $1"
    mkdir -p "$1"
    [[ -d "$1" && ! -L "$1" ]] || p2_die "not a real directory: $1"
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
    [[ $EUID -eq 0 ]] || p2_die "package installation requires root; install the listed packages first"
    apt-get update
    apt-get install -y --no-install-recommends "${packages[@]}"
}

download_asset() {
    local url=$1 expected=$2 destination=$3 temporary actual
    if [[ $APPLY -eq 0 ]]; then
        printf '+ curl -fL --retry 3 %q -o %q\n' "$url" "$destination"
        printf '+ sha256sum %q  # expected %s\n' "$destination" "$expected"
        return
    fi
    ensure_dir "$(dirname "$destination")"
    [[ ! -L "$destination" ]] || p2_die "refusing symlink download: $destination"
    temporary="$destination.tmp.$$"
    rm -f -- "$temporary"
    curl -fL --retry 3 "$url" -o "$temporary"
    actual=$(sha256sum "$temporary" | awk '{print $1}')
    if [[ "$actual" != "$expected" ]]; then
        rm -f -- "$temporary"
        p2_die "SHA-256 mismatch for $url: expected $expected, got $actual"
    fi
    mv -f -- "$temporary" "$destination"
}

install_erofs() {
    local archive="$TOOL_ROOT/downloads/$EROFS_ASSET"
    local prefix="$TOOL_ROOT/prefix/bin"
    local staging tool
    download_asset "$EROFS_URL" "$EROFS_SHA256" "$archive"
    if [[ $APPLY -eq 0 ]]; then
        printf '+ unzip -q %q -d <staging>\n' "$archive"
        for tool in mkfs.erofs dump.erofs fsck.erofs extract.erofs; do
            printf '+ install -m 0755 <staging>/%s %q\n' "$tool" "$prefix/$tool"
        done
        return
    fi
    ensure_dir "$TOOL_ROOT/.staging"
    ensure_dir "$prefix"
    staging=$(mktemp -d "$TOOL_ROOT/.staging/erofs.XXXXXX")
    unzip -q "$archive" -d "$staging"
    for tool in mkfs.erofs dump.erofs fsck.erofs extract.erofs; do
        [[ -f "$staging/$tool" ]] || p2_die "missing EROFS tool in release: $tool"
        install -m 0755 "$staging/$tool" "$prefix/$tool"
    done
    rm -r -- "$staging"
}

install_lp() {
    local archive="$TOOL_ROOT/downloads/$LP_ASSET"
    local prefix="$TOOL_ROOT/prefix/bin"
    local staging source_dir tool
    download_asset "$LP_URL" "$LP_SHA256" "$archive"
    if [[ $APPLY -eq 0 ]]; then
        printf '+ tar -xzf %q -C <staging>\n' "$archive"
        for tool in lpmake lpunpack lpdump lpadd lpflash; do
            printf '+ install -m 0755 <staging>/android-lp-tools-latest-%s/%s %q\n' "$LP_ARCH" "$tool" "$prefix/$tool"
        done
        return
    fi
    ensure_dir "$TOOL_ROOT/.staging"
    ensure_dir "$prefix"
    staging=$(mktemp -d "$TOOL_ROOT/.staging/lp.XXXXXX")
    tar -xzf "$archive" -C "$staging"
    source_dir="$staging/android-lp-tools-latest-$LP_ARCH"
    [[ -d "$source_dir" ]] || p2_die "unexpected LP archive layout: $source_dir"
    for tool in lpmake lpunpack lpdump lpadd lpflash; do
        [[ -f "$source_dir/$tool" ]] || p2_die "missing LP tool in release: $tool"
        install -m 0755 "$source_dir/$tool" "$prefix/$tool"
    done
    rm -r -- "$staging"
}

clone_imgkit() {
    local source="$TOOL_ROOT/src/imgkit-scuti" actual
    if [[ $APPLY -eq 0 ]]; then
        printf '+ git clone %q %q\n' "$IMGKIT_REPO" "$source"
        printf '+ git -C %q fetch --depth 1 origin %q\n' "$source" "$IMGKIT_REF"
        printf '+ git -C %q checkout --detach FETCH_HEAD\n' "$source"
        return
    fi
    ensure_dir "$TOOL_ROOT/src"
    if [[ -e "$source" && ! -d "$source/.git" ]]; then
        p2_die "ImgKit destination exists but is not a git checkout: $source"
    fi
    if [[ ! -d "$source/.git" ]]; then
        git clone "$IMGKIT_REPO" "$source"
    fi
    actual=$(git -C "$source" remote get-url origin)
    [[ "$actual" == "$IMGKIT_REPO" ]] || p2_die "ImgKit repository mismatch: $actual"
    [[ -z "$(git -C "$source" status --porcelain)" ]] || p2_die "ImgKit source checkout has uncommitted changes: $source"
    git -C "$source" fetch --depth 1 origin "$IMGKIT_REF"
    git -C "$source" checkout --detach FETCH_HEAD
    actual=$(git -C "$source" rev-parse HEAD)
    [[ "$actual" == "$IMGKIT_REF" ]] || p2_die "ImgKit commit mismatch: $actual"
}

install_imgkit() {
    local source="$TOOL_ROOT/src/imgkit-scuti"
    local prefix="$TOOL_ROOT/prefix/bin"
    local build
    clone_imgkit
    if [[ $APPLY -eq 0 ]]; then
        printf '+ git -C %q archive %q | tar -x -C <build>\n' "$source" "$IMGKIT_REF"
        printf '+ CARGO_TARGET_DIR=<build>/target cargo build --release --jobs %q --manifest-path <build>/Cargo.toml\n' "$JOBS"
        printf '+ install -m 0755 <build>/target/release/imgkit_scuti %q\n' "$prefix/imgkit_scuti"
        return
    fi
    ensure_dir "$TOOL_ROOT/build"
    ensure_dir "$prefix"
    build=$(mktemp -d "$TOOL_ROOT/build/imgkit.XXXXXX")
    git -C "$source" archive "$IMGKIT_REF" | tar -x -C "$build"
    CARGO_TARGET_DIR="$build/target" cargo build --release --jobs "$JOBS" --manifest-path "$build/Cargo.toml"
    [[ -x "$build/target/release/imgkit_scuti" ]] || p2_die "ImgKit build did not produce a binary"
    install -m 0755 "$build/target/release/imgkit_scuti" "$prefix/imgkit_scuti"
}

write_environment() {
    local environment="$TOOL_ROOT/env.sh"
    local content
    content=$(cat <<EOF
export P2_ADVISORY_TOOL_ROOT=$(printf '%q' "$TOOL_ROOT")
export P2_ADVISORY_EROFS_RELEASE=$(printf '%q' "$EROFS_RELEASE")
export P2_ADVISORY_LP_REF=$(printf '%q' "$LP_REF")
export P2_ADVISORY_IMG_KIT_REF=$(printf '%q' "$IMGKIT_REF")
EOF
)
    if [[ "$TARGET" == all || "$TARGET" == erofs ]]; then
        content+=$'\n'"export MAKE_EROFS=$(printf '%q' "$TOOL_ROOT/prefix/bin/mkfs.erofs")"
        content+=$'\n'"export DUMP_EROFS=$(printf '%q' "$TOOL_ROOT/prefix/bin/dump.erofs")"
        content+=$'\n'"export FSCK_EROFS=$(printf '%q' "$TOOL_ROOT/prefix/bin/fsck.erofs")"
        content+=$'\n'"export EXTRACT_EROFS=$(printf '%q' "$TOOL_ROOT/prefix/bin/extract.erofs")"
    fi
    if [[ "$TARGET" == all || "$TARGET" == lp ]]; then
        content+=$'\n'"unset SIMG2IMG IMG2SIMG"
        content+=$'\n'"export LPDUMP=$(printf '%q' "$TOOL_ROOT/prefix/bin/lpdump")"
        content+=$'\n'"export LPUNPACK=$(printf '%q' "$TOOL_ROOT/prefix/bin/lpunpack")"
        content+=$'\n'"export LEMAKE=$(printf '%q' "$TOOL_ROOT/prefix/bin/lpmake")"
        content+=$'\n'"export LPADD=$(printf '%q' "$TOOL_ROOT/prefix/bin/lpadd")"
        content+=$'\n'"export LPFLASH=$(printf '%q' "$TOOL_ROOT/prefix/bin/lpflash")"
    fi
    if [[ "$TARGET" == all || "$TARGET" == imgkit ]]; then
        content+=$'\n'"export IMG=$(printf '%q' "$TOOL_ROOT/prefix/bin/imgkit_scuti")"
    fi
    if [[ $APPLY -eq 0 ]]; then
        printf '%s\n' "$content"
        return
    fi
    [[ ! -L "$environment" ]] || p2_die "refusing to replace symlink: $environment"
    ensure_dir "$TOOL_ROOT"
    local temporary="$environment.tmp.$$"
    printf '%s\n' "$content" > "$temporary"
    mv -f "$temporary" "$environment"
}

verify_tools() {
    [[ $APPLY -eq 1 ]] || return 0
    local prefix="$TOOL_ROOT/prefix/bin" tool help_text
    if [[ "$TARGET" == all || "$TARGET" == erofs ]]; then
        for tool in mkfs.erofs dump.erofs fsck.erofs extract.erofs; do
            [[ -x "$prefix/$tool" ]] || p2_die "missing EROFS tool: $prefix/$tool"
        done
        "$prefix/mkfs.erofs" --version
        "$prefix/dump.erofs" --version
        "$prefix/fsck.erofs" --version
        help_text=$("$prefix/mkfs.erofs" --help 2>&1)
        [[ "$help_text" == *--fs-config-file* ]] || p2_die "advisory mkfs.erofs lacks --fs-config-file"
        [[ "$help_text" == *--file-contexts* ]] || p2_die "advisory mkfs.erofs lacks --file-contexts"
    fi
    if [[ "$TARGET" == all || "$TARGET" == lp ]]; then
        for tool in lpmake lpunpack lpdump lpadd lpflash; do
            [[ -x "$prefix/$tool" ]] || p2_die "missing LP tool: $prefix/$tool"
        done
        help_text=$("$prefix/lpdump" --help 2>&1)
        [[ "$help_text" == *'-j'* ]] || p2_die "advisory lpdump lacks JSON output support"
    fi
    if [[ "$TARGET" == all || "$TARGET" == imgkit ]]; then
        [[ -x "$prefix/imgkit_scuti" ]] || p2_die "missing ImgKit binary"
        "$prefix/imgkit_scuti" --help >/dev/null
    fi
}

printf 'tool_root=%s\ntarget=%s\nmode=%s\n' "$TOOL_ROOT" "$TARGET" "$([[ $APPLY -eq 1 ]] && printf apply || printf dry-run)"
printf 'erofs=%s/%s asset=%s sha256=%s\n' "$EROFS_REPO" "$EROFS_RELEASE" "$EROFS_ASSET" "$EROFS_SHA256"
printf 'lp=%s/%s ref=%s asset=%s sha256=%s\n' "$LP_REPO" "$LP_RELEASE" "$LP_REF" "$LP_ASSET" "$LP_SHA256"
printf 'imgkit=%s ref=%s\n' "$IMGKIT_REPO" "$IMGKIT_REF"

if [[ $APPLY -eq 1 && ( "$TARGET" == all || "$TARGET" == imgkit ) ]]; then
    command -v cargo >/dev/null 2>&1 || p2_die "cargo is required for ImgKit; install Rust 1.85 or newer with edition-2024 support"
fi

packages=(curl unzip tar git)
if [[ "$TARGET" == all || "$TARGET" == imgkit ]]; then
    packages+=(build-essential pkg-config liblzma-dev libzstd-dev libssl-dev)
fi
install_packages "${packages[@]}"

if [[ $APPLY -eq 1 ]]; then
    ensure_dir "$TOOL_ROOT"
    ensure_dir "$TOOL_ROOT/downloads"
    ensure_dir "$TOOL_ROOT/prefix/bin"
fi
if [[ "$TARGET" == all || "$TARGET" == erofs ]]; then
    install_erofs
fi
if [[ "$TARGET" == all || "$TARGET" == lp ]]; then
    install_lp
fi
if [[ "$TARGET" == all || "$TARGET" == imgkit ]]; then
    install_imgkit
fi
write_environment
verify_tools
printf 'environment=%s\n' "$TOOL_ROOT/env.sh"
printf 'note: select with P2_TOOLCHAIN=advisory before sourcing envsetup.sh; real-image verification is still required\n'
