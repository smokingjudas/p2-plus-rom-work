#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source ./00_env.sh

APPLY=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --apply) APPLY=1; shift ;;
        -h|--help) printf 'usage: %s [--apply]\n' "$0"; exit 0 ;;
        *) p2_die "unknown option: $1" ;;
    esac
done

p2_require_workspace
PARTITIONS=(product system system_ext vendor)
CONFIGS=(product_fs_config product_file_contexts system_fs_config system_file_contexts system_ext_fs_config system_ext_file_contexts vendor_fs_config vendor_file_contexts)
BASE_IMAGES="${BASE_IMAGES:-odm_dlkm.img system_b.img system_dlkm.img vendor_dlkm.img}"
read -r -a BASE_IMAGE_LIST <<< "$BASE_IMAGES"

if [[ $APPLY -eq 1 ]]; then
    p2_require_cmd "$IMG"
    p2_require_file "$SUPER_IMG"
    for directory in "${PARTITIONS[@]}"; do p2_require_dir "$DUMP/$directory"; done
    for config in "${CONFIGS[@]}"; do p2_require_file "$DUMP/config/$config"; done
    for image in "${BASE_IMAGE_LIST[@]}"; do p2_require_file "$DUMP/$image"; done
    mkdir -p "$W"/{src,work,cfg,base,out,tmp,logs,scripts}
    df -h "$W" | tail -1
else
    df -h "$(dirname "$W")" | tail -1
fi
printf 'workspace=%s\nmode=%s\n' "$W" "$([[ $APPLY -eq 1 ]] && printf apply || printf dry-run)"

for directory in "${PARTITIONS[@]}"; do
    for path in "$DUMP/$directory" "$SRC/$directory" "$WORK/$directory"; do
        [[ ! -L "$path" ]] || p2_die "symlink path refused: $path"
    done
    if [[ ! -d "$SRC/$directory" ]]; then
        printf 'copy %s -> %s\n' "$DUMP/$directory" "$SRC/$directory"
        [[ $APPLY -eq 1 ]] && cp -a -- "$DUMP/$directory" "$SRC/$directory"
    else
        printf 'present %s\n' "$SRC/$directory"
    fi
    if [[ ! -d "$WORK/$directory" ]]; then
        printf 'copy %s -> %s\n' "$SRC/$directory" "$WORK/$directory"
        [[ $APPLY -eq 1 ]] && cp -a -- "$SRC/$directory" "$WORK/$directory"
    else
        printf 'present %s\n' "$WORK/$directory"
    fi
done

for config in "${CONFIGS[@]}"; do
    [[ ! -L "$DUMP/config/$config" && ! -L "$CFG/$config" ]] || p2_die "symlink config path refused: $config"
    if [[ ! -f "$CFG/$config" ]]; then
        printf 'copy %s -> %s\n' "$DUMP/config/$config" "$CFG/$config"
        [[ $APPLY -eq 1 ]] && cp -a -- "$DUMP/config/$config" "$CFG/$config"
    fi
done
if [[ -f "$DUMP/config/layout.json" ]]; then
    [[ ! -L "$DUMP/config/layout.json" && ! -L "$CFG/layout.json" ]] || p2_die "symlink layout path refused"
    if [[ ! -f "$CFG/layout.json" ]]; then
        printf 'copy %s -> %s\n' "$DUMP/config/layout.json" "$CFG/layout.json"
        [[ $APPLY -eq 1 ]] && cp -a -- "$DUMP/config/layout.json" "$CFG/layout.json"
    fi
fi
for image in "${BASE_IMAGE_LIST[@]}"; do
    [[ ! -L "$DUMP/$image" && ! -L "$BASE/$image" ]] || p2_die "symlink image path refused: $image"
    if [[ ! -f "$BASE/$image" ]]; then
        printf 'copy %s -> %s\n' "$DUMP/$image" "$BASE/$image"
        [[ $APPLY -eq 1 ]] && cp -a -- "$DUMP/$image" "$BASE/$image"
    fi
done

if [[ $APPLY -eq 1 ]]; then
    mkdir -p "$LOGS"
    "$IMG" unpack --list -i "$SUPER_IMG" > "$LOGS/super_list.txt" 2>&1
    if [[ -n "$LPDUMP" ]] && command -v "$LPDUMP" >/dev/null 2>&1; then
        "$LPDUMP" "$SUPER_IMG" > "$LOGS/super_lpdump.txt" 2>&1 || true
    else
        printf 'lpdump not found; super metadata inventory not run\n'
    fi
fi
printf 'workspace=%s\n' "$W"
