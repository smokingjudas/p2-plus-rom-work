# Advisory toolchain

`setup_advisory_tools.sh` installs the external tool versions requested from the advisory into `$W/advisory-tools`. It is opt-in and does not replace the existing `setup_upstream_tools.sh` workflow. Downloads and builds happen only with `--apply`; the default is a non-mutating dry run. Third-party binaries are not stored in this repository or granted any additional license by it.

## Exact inputs

| Component | Pinned input | Linux x86_64 SHA-256 | Linux aarch64 SHA-256 |
|---|---|---|---|
| EROFS tools | `sekaiacg/erofs-tools` release `v1.9.4-261112`, asset `erofs-tools-v1.9.4-gf36cadb5-261112-<arch>.zip` | `f6dab1ba9a1c73c91874912998a3b617ab1565aeca6808bdd0afa7d50583f43b` | `72388a6c40efb9527bd9c70dc4f693ce9beb858de19b847ebdfa04a6cdd9d937` |
| LP tools | `billradar/android-lp-tools` release `latest`, release commit `0f191bc94f8097166a23025ec71665e63622280c`, asset `android-lp-tools-latest-<arch>.tar.gz` | `cbd878fae92bc1f6c0fcc914f9cf6003827ef7962fd90ce8f131848868e3aa80` | `df5170774eb1034a428819a391bad8c2a182e03c86986f176f686d5281871b42` |
| ImgKit-Scuti | `Kindness-Kismet/ImgKit-Scuti` commit `571e7cd73481379123265bbfb76af6c54400c8f6` | Source build; no binary asset | Source build; no binary asset |

The LP asset URL contains the mutable tag `latest`, but the setup refuses any downloaded content whose SHA-256 differs from the values above. The EROFS asset name and hash similarly identify the exact release artifact. ImgKit has no upstream `Cargo.lock`; its source commit is pinned, but crates.io dependency resolution is not hermetic.

## Rust prerequisite for ImgKit

ImgKit uses Rust edition 2024. Install Rust 1.85 or newer with [rustup](https://rustup.rs/) if `cargo` is not already available:

```bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
source "$HOME/.cargo/env"
cargo --version
rustc --version
```

The setup script checks for `cargo` before applying the ImgKit target. Package installation requires root; otherwise install the printed packages first.

## Install and select

Run these commands in the Linux-native WSL workspace, not on DrvFS:

```bash
cd /home/end/work/p2_plus_2026
export W=/home/end/work/p2_plus_2026

./setup_advisory_tools.sh --target all
./setup_advisory_tools.sh --target all --apply

export P2_TOOLCHAIN=advisory
source ./envsetup.sh
p2_env_check
```

The generated environment is `$W/advisory-tools/env.sh`. It exports the advisory `MAKE_EROFS`, `DUMP_EROFS`, `FSCK_EROFS`, `EXTRACT_EROFS`, `LPDUMP`, `LPUNPACK`, `LEMAKE`, `LPADD`, `LPFLASH`, and `IMG` paths. `SIMG2IMG` and `IMG2SIMG` are unset for the LP target because the billradar archive does not contain them.

To return to the previous upstream environment:

```bash
export P2_TOOLCHAIN=upstream
source ./envsetup.sh
```

Individual targets are available for inspection or recovery:

```bash
./setup_advisory_tools.sh --target erofs
./setup_advisory_tools.sh --target lp
./setup_advisory_tools.sh --target imgkit
```

`TOOL_ROOT` can override `$W/advisory-tools`; it must be an absolute, non-root, Linux-native path without whitespace. `JOBS` controls the Cargo build parallelism.

## Verification performed

The pinned x86_64 assets were downloaded only for inspection and hash verification. The advisory `mkfs.erofs` reports `v1.9.4-gf36cadb5`, supports `lz4`, `lz4hc`, `lzma`, `deflate`, and `zstd`, and exposes Android `--fs-config-file` and `--file-contexts` options. The billradar `lpdump` exposes `-j`/`--json`. Apply mode checks these interfaces again and refuses a mismatched artifact.

The native apply, Cargo build, and real-image round trip have not been run in this sandbox. Run them in WSL and inspect the output before using the tools for a ROM.

## Workflow boundaries

- `prepare_stock.py` still uses ImgKit extraction with the validated LP extent fallback. `lpunpack` is installed but is not silently substituted; switching it requires a separate real-image test.
- Do not enable `-E dedupe` or `-E fragments` merely because they are available. Confirm kernel EROFS feature support and compare a no-change image, including superblock features, UUIDs, xattrs, ownership, modes, symlinks, timestamps, and compression layout.
- Do not use the advisory's Qualcomm `qti_dynamic_partitions` example for this Oukitel stock. Preserve its `main_a`/`main_b` groups, slot sizes, extents, metadata version, and raw/sparse format.
- No flashing, vbmeta patching, data erasure, or device mutation is part of this setup.
