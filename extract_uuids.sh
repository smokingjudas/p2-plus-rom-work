#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source ./00_env.sh

p2_require_workspace
p2_require_cmd "$IMG"
p2_require_file "$SUPER_IMG"
p2_require_cmd "$FILE_TOOL"
p2_require_cmd "$DUMP_EROFS"
p2_require_cmd "$PYTHON"

TMP=$(mktemp -d "${TMPDIR:-/tmp}/p2-uuids.XXXXXX")
trap 'rm -rf -- "$TMP"' EXIT
"$IMG" unpack -i "$SUPER_IMG" -o "$TMP" -l 1
mapfile -d '' -t IMAGES < <(find "$TMP" -maxdepth 1 -type f -name '*.img' -print0 | sort -z)
[[ ${#IMAGES[@]} -gt 0 ]] || p2_die "no partition images found in $TMP"
"$PYTHON" "$P2_REPO_ROOT/scripts/image_info.py" --file-tool "$FILE_TOOL" --dump-erofs "$DUMP_EROFS" "${IMAGES[@]}"
