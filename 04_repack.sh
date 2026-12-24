#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source ./00_env.sh

APPLY=0
REPLACE=0
MANIFEST="${REPACK_MANIFEST:-$CFG/repack_manifest.json}"
LAYOUT=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --apply) APPLY=1; shift ;;
        --replace) REPLACE=1; shift ;;
        --manifest)
            [[ $# -ge 2 ]] || p2_die "--manifest requires a path"
            MANIFEST=$2
            shift 2
            ;;
        --layout)
            [[ $# -ge 2 ]] || p2_die "--layout requires a path or layout name"
            LAYOUT=$2
            shift 2
            ;;
        -h|--help) printf 'usage: %s [--manifest FILE] [--layout FILE|auto|flat|nested|sar] [--apply [--replace]]\n' "$0"; exit 0 ;;
        *) p2_die "unknown option: $1" ;;
    esac
done

p2_require_workspace
p2_require_file "$MANIFEST"
p2_require_cmd "$PYTHON"
ARGS=(--manifest "$MANIFEST")
[[ -n "$LAYOUT" ]] && ARGS+=(--layout "$LAYOUT")
[[ $APPLY -eq 1 ]] && ARGS+=(--apply)
[[ $REPLACE -eq 1 ]] && ARGS+=(--replace)
"$PYTHON" "$P2_REPO_ROOT/scripts/repack.py" "${ARGS[@]}"
