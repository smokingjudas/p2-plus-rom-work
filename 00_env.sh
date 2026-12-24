#!/usr/bin/env bash
P2_REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export P2_REPO_ROOT

: "${W:?Set W to the writable workspace directory}"
[[ "$W" = /* && "$W" != "/" ]] || { printf 'ERROR: W must be an absolute non-root path\n' >&2; return 1 2>/dev/null || exit 1; }
export W
export WORK="${WORK:-$W/work}"
export SRC="${SRC:-$W/src}"
export CFG="${CFG:-$W/cfg}"
export P2_LAYOUT="${P2_LAYOUT:-}"
export P2_WORK_LAYOUT="${P2_WORK_LAYOUT:-$P2_LAYOUT}"
if [[ -z "$P2_WORK_LAYOUT" && -f "$CFG/layout.json" ]]; then
    P2_WORK_LAYOUT="$CFG/layout.json"
fi
export P2_WORK_LAYOUT
export BASE="${BASE:-$W/base}"
export OUT="${OUT:-$W/out}"
export LOGS="${LOGS:-$W/logs}"
export TMPDIR_P2="${TMPDIR_P2:-$W/tmp}"
export APKSRC="${APKSRC:-}"
export DUMP="${DUMP:-}"
export SUPER_IMG="${SUPER_IMG:-}"
export IMG="${IMG:-}"
if [[ -z "$IMG" ]] && command -v imgkit_scuti >/dev/null 2>&1; then
    IMG="$(command -v imgkit_scuti)"
fi
export IMG
export PYTHON="${PYTHON:-python3}"
export AAPT="${AAPT:-}"
if [[ -z "$AAPT" ]] && command -v aapt >/dev/null 2>&1; then
    AAPT="$(command -v aapt)"
fi
export AAPT
export LPDUMP="${LPDUMP:-}"
if [[ -z "$LPDUMP" ]] && command -v lpdump >/dev/null 2>&1; then
    LPDUMP="$(command -v lpdump)"
fi
export LPDUMP
export DUMP_EROFS="${DUMP_EROFS:-}"
if [[ -z "$DUMP_EROFS" ]] && command -v dump.erofs >/dev/null 2>&1; then
    DUMP_EROFS="$(command -v dump.erofs)"
fi
export DUMP_EROFS
export FSCK_EROFS="${FSCK_EROFS:-}"
if [[ -z "$FSCK_EROFS" ]] && command -v fsck.erofs >/dev/null 2>&1; then
    FSCK_EROFS="$(command -v fsck.erofs)"
fi
export FSCK_EROFS
export FILE_TOOL="${FILE_TOOL:-file}"

p2_die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

p2_require_file() {
    [[ -f "$1" && ! -L "$1" ]] || p2_die "required regular file not found: $1"
}

p2_require_dir() {
    [[ -d "$1" && ! -L "$1" ]] || p2_die "required real directory not found: $1"
}

p2_require_cmd() {
    command -v "$1" >/dev/null 2>&1 || p2_die "required command not found: $1"
}

p2_require_img() {
    [[ -n "$IMG" && -f "$IMG" && -x "$IMG" && ! -L "$IMG" ]] || p2_die "set IMG to an executable imgkit_scuti binary"
}

p2_require_workspace() {
    [[ -n "$W" && "$W" = /* && "$W" != "/" && ! -L "$W" ]] || p2_die "refusing unsafe workspace: $W"
}
