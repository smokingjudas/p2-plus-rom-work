#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source ./00_env.sh

APPLY=0
MANIFEST="${FIRSTBOOT_MANIFEST:-$CFG/firstboot_manifest.json}"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --apply) APPLY=1; shift ;;
        --manifest)
            [[ $# -ge 2 ]] || p2_die "--manifest requires a path"
            MANIFEST=$2
            shift 2
            ;;
        -h|--help) printf 'usage: %s [--manifest FILE] [--apply]\n' "$0"; exit 0 ;;
        *) p2_die "unknown option: $1" ;;
    esac
done

p2_require_workspace
p2_require_dir "$WORK"
p2_require_file "$MANIFEST"
p2_require_cmd "$PYTHON"
BACKUP_ROOT="$LOGS/backups/firstboot-$(date +%Y%m%d_%H%M%S)-$$"
ARGS=(--work-root "$WORK" --manifest "$MANIFEST" --backup-root "$BACKUP_ROOT")
[[ $APPLY -eq 1 ]] && ARGS+=(--apply)
"$PYTHON" "$P2_REPO_ROOT/scripts/install_files.py" "${ARGS[@]}"
