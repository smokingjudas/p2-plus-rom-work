# p2-plus-rom-work

Offline, manifest-driven helpers for the Oukitel P2 Plus custom ROM workspace. The repository contains planners and reviewed-file installers, not a flashing tool.

## Safety boundary

- No script in this repository flashes a device, formats data, patches vbmeta, writes a raw disk, or enables firstboot triggers.
- Start from a verified pure-stock image set. The rooted/modified phone audit is not a pure-stock source.
- Keep the original images read-only. Use a Linux-native, metadata-preserving workspace with enough free space; DrvFs extraction has not passed a complete EROFS round trip.
- Every content script defaults to a dry run. `--apply` is required for changes. Backups are created outside the work tree.
- `fs_config` and `file_contexts` must be supplied explicitly for every modified tree. Do not guess ownership, modes, capabilities, symlink targets, or SELinux labels.
- Reuse original images verbatim for partitions that are not edited. Do not repack an untouched partition merely to make the workflow uniform.
- Do not reuse sizes, UUIDs, or layout values from old chat scripts. Populate manifests from fresh inspection of the stock images.
- The EROFS test round trip in the prior work preserved extracted file content but did not preserve the complete superblock/metadata state. Do not use that test image for a ROM.

## Quickstart

Source the environment helper from this repository. The raw stock paths are deliberately required rather than inferred from another kitchen's workspace:

```bash
export W=/home/end/work/p2_plus_2026
export STOCK_ROM=/absolute/path/to/raw/images
export SUPER_IMG="$STOCK_ROM/super.img"
source ./envsetup.sh
p2_env_check
export IMG=/absolute/path/to/imgkit_scuti
export PYTHON=python3
source ./envsetup.sh
p2_env_check
```

`STOCK_ROM` is the read-only raw image folder. `DUMP` defaults to `$W/stock_dump` and is the separate prepared extraction directory expected by `setup_2nd.sh`; it must contain the extracted partition trees, `config/`, and base images before that script is applied. The helper does not unpack or copy anything.

Prepare the stock extraction directory first. The command is a dry run by default. With no `CONFIG_SRC`, it detects the flat, legacy nested, or SAR layout, generates `fs_config` and `file_contexts` from the extracted trees using their actual metadata and pack source/mount pairs, and writes `config/layout.json`. Use `./prepare_stock.sh --layout /absolute/path/to/reviewed-layout.json` when automatic detection finds ambiguous content. `CONFIG_SRC` is optional and is used only to copy reference configs for comparison. Apply mode requires root, a Linux-native `W`/`DUMP`, and `P2_SPACE_CONFIRMED=1` after checking physical free space:

```bash
./prepare_stock.sh
./setup_2nd.sh
./extract_uuids.sh
./01_airgap.sh --manifest /absolute/path/to/airgap_manifest.json
./02_dfe.sh --manifest /absolute/path/to/dfe_manifest.json
./03_debloat.sh --manifest /absolute/path/to/debloat_manifest.json
./03b_firstboot.sh --manifest /absolute/path/to/firstboot_manifest.json
python3 scripts/content_inventory.py "$WORK" --aapt /absolute/path/to/aapt --output "$W/logs/content_inventory.json"
./05_hosts.sh --manifest /absolute/path/to/hosts_manifest.json
./generate_repack_manifest.sh --partition product --partition system
./04_repack.sh --manifest "$CFG/repack_manifest.json"
```

The generator uses the reviewed configs in `$CFG` by default; use `--config-dir` to select another metadata directory. It reads fresh LP and EROFS metadata from the prepared stock dump and requires every edited partition to be listed explicitly.

Add `--apply` only after reviewing the dry-run plan and completing the stock/metadata verification described in [docs/ROADMAP.md](docs/ROADMAP.md). `04_repack.sh --apply` is an offline image-building operation only; it does not authorize flashing.

## Files

| Path | Purpose |
|---|---|
| `envsetup.sh` | Sourceable path defaults, raw-stock/prepared-dump separation, and `P2_TOOLCHAIN=advisory` selection |
| `00_env.sh` | Shared environment and safety checks |
| `prepare_stock.sh`, `scripts/prepare_stock.py` | Staged stock extraction with output-path inventory, LP checks, validated `system_b` extent fallback, and optional reference configs |
| `scripts/gen_metadata.py` | Strict generation of exact fs_config/file_contexts entries from extracted ownership, modes, symlinks, and xattrs |
| `scripts/layout.py`, `scripts/init_manifest.py` | Fail-closed flat/nested/SAR path mapping and absolute-Android-path init manifest generation |
| `setup_2nd.sh` | Workspace initialization; dry run by default |
| `setup_upstream_tools.sh`, `docs/UPSTREAM_TOOLS.md` | Dry-run upstream EROFS/Android-tools source build environment and generated tool paths |
| `setup_advisory_tools.sh`, `docs/ADVISORY_TOOLS.md` | Opt-in, hash-pinned advisory EROFS/LP/ImgKit environment in `$W/advisory-tools` |
| `01_airgap.sh`, `scripts/airgap.py` | Explicit build-property and init-service edits |
| `02_dfe.sh`, `scripts/fstab.py` | Fstab audit and exact option removal; not a complete DFE implementation |
| `03_debloat.sh`, `scripts/debloat.py` | Hash- and package-verified product debloat/install planner |
| `03b_firstboot.sh`, `05_hosts.sh`, `scripts/install_files.py` | Reviewed-file installer with exact metadata and verified replacement backups |
| `scripts/content_inventory.py` | Read-only APK, init-service, config, symlink, and package-reference inventory |
| `payload/` | Disabled firstboot templates and the pinned StevenBlack hosts text payload with its MIT notice |
| `04_repack.sh`, `scripts/repack.py` | Staged offline EROFS/super pack planner |
| `04_repack_android.sh`, `scripts/repack_android.py` | Direct Android `mkfs.erofs` packing with mandatory metadata inputs and strict repack validation |
| `generate_repack_manifest.sh`, `scripts/repack_manifest.py` | Generate and validate a repack manifest from prepared stock inventories |
| `extract_uuids.sh`, `scripts/image_info.py` | Partition inventory using both UUID display forms |
| `scripts/super_layout.py` | Cross-check LP JSON/text extents, groups, alignment, and imgkit listing omissions |
| `scripts/apk_audit.py` | Offline static APK inventory using ZIP parsing, optional `aapt`/`apksigner`, and permission classes |
| `collect-radio-airgap.ps1` | Read-only PowerShell 7 ADB collector |
| `config/examples/` | Placeholder manifests and field guide |
| `tests/` | Offline fixture tests |
| `docs/ROADMAP.md` | Achieved, implemented, reported, and not-achieved work |
| `docs/SUPER_LAYOUT.md` | Redacted stock LP geometry and imgkit listing discrepancy |
| `docs/THOUGHTS_SYNTHESIS.md` | Privacy-safe technical synthesis; raw branch logs are not copied |
| `docs/SCRIPT_REVIEW.md` | Corrections and remaining limitations |
| `docs/CONTENT_TOOLS.md` | Offline content inventory, app/startup review, and pinned hosts workflow |
| `docs/LAYOUTS.md` | Flat, legacy nested, and SAR path/pack mappings and ambiguous-layout handling |
| `docs/ADVISORY_TOOLS.md` | Exact advisory release/commit pins, asset hashes, WSL setup, and compatibility limits |

## Upstream toolchain

See [docs/UPSTREAM_TOOLS.md](docs/UPSTREAM_TOOLS.md) for the complete tool matrix, source pins, Ubuntu installation commands, license limits, and verification steps. The dry-run source-build environment builds generic upstream EROFS and Android command-line tools into `$W/upstream-tools`; AOSP `WITH_ANDROID` fs-config support remains a separate Soong build. ImgKit-Scuti is an external prerequisite with no detected license and is not bundled.

For the requested advisory versions, use [docs/ADVISORY_TOOLS.md](docs/ADVISORY_TOOLS.md): `setup_advisory_tools.sh` installs hash-checked external artifacts into `$W/advisory-tools`, and `P2_TOOLCHAIN=advisory` selects them explicitly.

## Third-party notices

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for attribution and detected license status. The pinned hosts text payload and its MIT notice are included; no third-party binaries are bundled or relicensed.

## Collector

PowerShell 7 is required. Select the device explicitly and optionally enable `UseSu` only when needed:

```powershell
pwsh -File ./collect-radio-airgap.ps1 -Serial '<adb-serial>' -OutFile ./snapshot.json
pwsh -File ./collect-radio-airgap.ps1 -Serial '<adb-serial>' -IncludeLogcat -UseSu
```

The collector uses per-command timeouts and read-only shell commands. It does not change device settings. PowerShell parsing was not available in the development sandbox, so run it first on a diagnostic device.

## Verification

```bash
for file in *.sh payload/*.sh; do bash -n "$file" || exit 1; done
python3 -m py_compile scripts/*.py
python3 -m unittest discover -s tests -v
```

The fixtures use fake tools and temporary directories. They do not pack or flash a real ROM image. The APK auditor is also offline and does not execute APK code; run it against your ROM tree with `python3 scripts/apk_audit.py /path/to/rom --aapt /path/to/aapt --output /path/to/apk-audit.json`. See [docs/SCRIPT_REVIEW.md](docs/SCRIPT_REVIEW.md) for the remaining verification gaps.
