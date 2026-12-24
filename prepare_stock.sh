#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source ./envsetup.sh

APPLY=0
CONFIG_SRC="${CONFIG_SRC:-}"
LAYOUT="${P2_LAYOUT:-}"
if [[ -z "$LPDUMP" ]] && command -v lpdumps >/dev/null 2>&1; then
    LPDUMP="$(command -v lpdumps)"
    export LPDUMP
fi
if [[ -z "$DUMP_EROFS" ]] && command -v dump.erofs >/dev/null 2>&1; then
    DUMP_EROFS="$(command -v dump.erofs)"
    export DUMP_EROFS
fi
FSCK_EROFS="${FSCK_EROFS:-}"
if [[ -z "$FSCK_EROFS" ]] && command -v fsck.erofs >/dev/null 2>&1; then
    FSCK_EROFS="$(command -v fsck.erofs)"
fi

while [[ $# -gt 0 ]]; do
    case "$1" in
        --apply) APPLY=1; shift ;;
        --config-src)
            [[ $# -ge 2 ]] || p2_die "--config-src requires a path"
            CONFIG_SRC=$2
            shift 2
            ;;
        --layout)
            [[ $# -ge 2 ]] || p2_die "--layout requires a path or layout name"
            LAYOUT=$2
            shift 2
            ;;
        -h|--help) printf 'usage: %s [--config-src DIR] [--layout FILE|auto|flat|nested|sar] [--apply]\n' "$0"; exit 0 ;;
        *) p2_die "unknown option: $1" ;;
    esac
done

p2_require_workspace
p2_env_check
p2_require_cmd "$PYTHON"
ARGS=(
    --workspace "$W"
    --stock-rom "$STOCK_ROM"
    --super-img "$SUPER_IMG"
    --dump "$DUMP"
    --tool "$IMG"
    --lp-dump "$LPDUMP"
    --fsck-erofs "$FSCK_EROFS"
    --dump-erofs "$DUMP_EROFS"
)
if [[ -n "$CONFIG_SRC" ]]; then
    ARGS+=(--config-src "$CONFIG_SRC")
fi
if [[ -n "$LAYOUT" ]]; then
    ARGS+=(--layout "$LAYOUT")
fi
[[ $APPLY -eq 1 ]] && ARGS+=(--apply)
"$PYTHON" "$P2_REPO_ROOT/scripts/prepare_stock.py" "${ARGS[@]}"
