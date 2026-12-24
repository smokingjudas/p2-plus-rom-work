#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source ./00_env.sh

DUMP="${DUMP:-$W/stock_dump}"
OUT="${OUT:-$W/out}"
MANIFEST="${REPACK_MANIFEST:-$CFG/repack_manifest.json}"
CONFIG_DIR="${CONFIG_DIR:-$CFG}"
LAYOUT="${P2_LAYOUT:-${P2_WORK_LAYOUT:-}}"
TIMESTAMP="${TIMESTAMP:-}"
REPLACE=0
PARTITIONS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dump)
            [[ $# -ge 2 ]] || p2_die "--dump requires a path"
            DUMP=$2
            shift 2
            ;;
        --work-root)
            [[ $# -ge 2 ]] || p2_die "--work-root requires a path"
            WORK=$2
            shift 2
            ;;
        --output)
            [[ $# -ge 2 ]] || p2_die "--output requires a path"
            MANIFEST=$2
            shift 2
            ;;
        --output-root)
            [[ $# -ge 2 ]] || p2_die "--output-root requires a path"
            OUT=$2
            shift 2
            ;;
        --config-dir)
            [[ $# -ge 2 ]] || p2_die "--config-dir requires a path"
            CONFIG_DIR=$2
            shift 2
            ;;
        --layout)
            [[ $# -ge 2 ]] || p2_die "--layout requires a path or layout name"
            LAYOUT=$2
            shift 2
            ;;
        --partition)
            [[ $# -ge 2 ]] || p2_die "--partition requires product, system, system_ext, or vendor"
            PARTITIONS+=("$2")
            shift 2
            ;;
        --tool)
            [[ $# -ge 2 ]] || p2_die "--tool requires a path"
            IMG=$2
            shift 2
            ;;
        --file-tool)
            [[ $# -ge 2 ]] || p2_die "--file-tool requires a path"
            FILE_TOOL=$2
            shift 2
            ;;
        --dump-erofs)
            [[ $# -ge 2 ]] || p2_die "--dump-erofs requires a path"
            DUMP_EROFS=$2
            shift 2
            ;;
        --timestamp)
            [[ $# -ge 2 ]] || p2_die "--timestamp requires Unix seconds"
            TIMESTAMP=$2
            shift 2
            ;;
        --replace) REPLACE=1; shift ;;
        -h|--help) printf 'usage: %s --partition product [--partition system] [--layout FILE|auto|flat|nested|sar] [--replace]\n' "$0"; exit 0 ;;
        *) p2_die "unknown option: $1" ;;
    esac
done

p2_require_workspace
p2_require_dir "$WORK"
p2_require_dir "$DUMP"
p2_require_cmd "$PYTHON"
ARGS=(
    --dump "$DUMP"
    --work-root "$WORK"
    --output "$MANIFEST"
    --output-root "$OUT"
)
[[ -n "$CONFIG_DIR" ]] && ARGS+=(--config-dir "$CONFIG_DIR")
[[ -n "$LAYOUT" ]] && ARGS+=(--layout "$LAYOUT")
[[ -n "$TIMESTAMP" ]] && ARGS+=(--timestamp "$TIMESTAMP")
[[ -n "$IMG" ]] && ARGS+=(--tool "$IMG")
[[ -n "$FILE_TOOL" ]] && ARGS+=(--file-tool "$FILE_TOOL")
[[ -n "$DUMP_EROFS" ]] && ARGS+=(--dump-erofs "$DUMP_EROFS")
[[ $REPLACE -eq 1 ]] && ARGS+=(--replace)
for partition in "${PARTITIONS[@]}"; do
    ARGS+=(--partition "$partition")
done
"$PYTHON" "$P2_REPO_ROOT/scripts/repack_manifest.py" "${ARGS[@]}"
