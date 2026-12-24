#!/usr/bin/env bash

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    printf 'ERROR: source this file instead of executing it: source ./envsetup.sh\n' >&2
    exit 1
fi

P2_ENVSETUP_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export P2_ENVSETUP_ROOT

export W="${W:-/home/end/work/p2_plus_2026}"
export STOCK_ROM="${STOCK_ROM:-}"
export DUMP="${DUMP:-$W/stock_dump}"
export SUPER_IMG="${SUPER_IMG:-}"

source "$P2_ENVSETUP_ROOT/00_env.sh"

P2_UPSTREAM_ENV="${P2_UPSTREAM_ENV:-$W/upstream-tools/env.sh}"
if [[ -f "$P2_UPSTREAM_ENV" && ! -L "$P2_UPSTREAM_ENV" ]]; then
    source "$P2_UPSTREAM_ENV"
fi

export P2_TOOLCHAIN="${P2_TOOLCHAIN:-upstream}"
P2_ADVISORY_ENV="${P2_ADVISORY_ENV:-$W/advisory-tools/env.sh}"
case "$P2_TOOLCHAIN" in
    upstream) ;;
    advisory)
        [[ -f "$P2_ADVISORY_ENV" && ! -L "$P2_ADVISORY_ENV" ]] || p2_die "advisory toolchain environment not found: $P2_ADVISORY_ENV; run ./setup_advisory_tools.sh --apply"
        source "$P2_ADVISORY_ENV"
        ;;
    *) p2_die "unknown P2_TOOLCHAIN: $P2_TOOLCHAIN" ;;
esac

p2_env_check() {
    p2_require_workspace
    [[ -n "$STOCK_ROM" ]] || p2_die "STOCK_ROM must point at a directory containing the raw stock images"
    [[ -n "$SUPER_IMG" ]] || p2_die "SUPER_IMG must point at the raw stock super.img"
    p2_require_dir "$STOCK_ROM"
    p2_require_file "$SUPER_IMG"
    if [[ "$DUMP" == "$STOCK_ROM" ]]; then
        p2_die "DUMP must be a prepared extraction directory, not the raw STOCK_ROM folder"
    fi
    printf 'workspace=%s\nstock_rom=%s\nprepared_dump=%s\nsuper_img=%s\n' \
        "$W" "$STOCK_ROM" "$DUMP" "$SUPER_IMG"
    printf 'note: setup_2nd.sh expects extracted trees/configs under DUMP\n'
}
