# Script review and remaining limitations

## Review corrections for this iteration

- Do not copy UY-Scuti or ImgKit-Scuti binaries into this repository without a verified license and corresponding source terms. Attribution alone is not redistribution permission, and a non-commercial notice is not interchangeable with GPL or MIT licensing.
- Do not apply the proposed metadata generator unchanged. It hard-codes root ownership/mode, invents a fallback SELinux label, ignores capabilities, and uses prefixes that may not match the packer's mount-point lookup. Generated metadata must come from actual `lstat`/xattr data and fail closed on missing or unsupported metadata.
- Keep the validated LP-extent fallback until an alternative `lpunpack` path has been tested successfully on this exact super image. The fallback derives extents from fresh LP output; it does not use a guessed hard-coded offset.
- Preserve every untouched partition as its original image in the super manifest. Only edited trees should be packed again. In particular, retain `system_b`, DLKM images, and any unchanged product/system/system_ext/vendor image verbatim.
- The recorded stock SHA-256 is provenance for the specific inspected image, not a universal value for every stock dump. Keep it with that image's inventory rather than treating it as a layout constant.

## Corrections made in this iteration

- Replaced ad hoc path handling with absolute, normalized, symlink-refusing path checks and explicit relative-path validation.
- Fixed shell wrappers that could read a missing `--manifest` value under `set -u`.
- Fixed `extract_uuids.sh` and setup checks so non-executable `.img` files are not required to be executable.
- Made setup dry runs non-mutating and changed writable-tree copying to use pristine `src/` trees instead of copying directly from the dump.
- Added the missing fstab backup-root argument and kept `02_dfe.sh` scoped to fstab option editing.
- Corrected airgap init comments to produce normal indented `# start ...` lines and made repeated edits idempotent.
- Removed an incorrect metadata rule that treated normal parent/child fs_config entries as conflicts.
- Added explicit SELinux label validation and fail-closed file_contexts regex conflict handling.
- Added debloat and reviewed-file planning before mutation, source hashes, APK package checks, destination overwrite refusal, config backups, and repeat-apply fixtures.
- Made the firstboot payload disabled with no init triggers; installation does not activate runtime commands.
- Replaced the repack size-check approach with explicit fixed `slot_size` and `max_size` values, group-total checks, and source-backed super partition sizing.
- Made repack outputs transactional at the image level: pack and inspect in a temporary directory, check the super listing, then replace final outputs.
- Added explicit serial selection and per-command timeouts to the PowerShell collector.
- Added offline fixtures for traversal, symlinks, metadata, airgap, fstab, debloat, installation, UUID mismatches, and repack transaction behavior.
- Added a redacted stock LP layout reference and a privacy-safe synthesis of the `thoughts` branch without copying raw logs.
- Added `scripts/super_layout.py` to cross-check LP JSON/text geometry and flag imgkit listing omissions such as populated `system_b`.
- Updated repack handling for zero-sized default groups and explicit `expected_listing` requirements.
- Added `scripts/apk_audit.py` for offline static APK inventory with optional bounded `aapt` and `apksigner` parsing.
- Added staged stock preparation with LP cross-checks, explicit config inputs, trimmed EROFS working copies, `system_b` verification, and DrvFS/workspace refusal.
- Canonicalized executable tool paths so symlinked tool directories work without weakening ROM data-path symlink checks.
- Added a validated `system_b` LP-extent fallback for imgkit_scuti layouts that omit populated B-slot partitions; it copies exact staged extents, including multiple extents, and verifies their size.
- Added recursive output-path inventory and unique partition-file detection, plus per-partition imgkit extraction to avoid ambiguous multi-partition output.
- Reviewed CRB Kitchen and MIO-KITCHEN-SOURCE read-only: their workflows favor LP-aware extraction, explicit metadata/checksum capture, and root-preserved ownership, permissions, and contexts.
- Handle imgkit_scuti slot-stripped output names such as `odm_dlkm.img` using isolated per-partition output directories and alias validation.
- Added a dry-run upstream source-build environment for kernel EROFS utilities and Android command-line tools, with pinned refs, workspace-local outputs, and generated tool-path exports.
- Added `scripts/gen_metadata.py` for strict metadata generation from extracted trees, including exact mount-relative paths, real ownership/modes, symlink handling, SELinux labels, and representable capabilities.
- Made `CONFIG_SRC` optional reference input; without it, stock preparation generates configs after tree extraction instead of depending on another kitchen.
- Removed implicit raw-stock path defaults and made `STOCK_ROM`/`SUPER_IMG` explicit requirements.
- Added fail-closed flat, legacy nested, and SAR layout mapping. SAR preparation packs the whole system root, content scripts accept logical Android paths, and init manifest generation preserves `etc` in paths such as `/vendor/etc/init/...`.

## Verification completed here

- `bash -n` passed for all shell entry points and the payload shell script.
- `python3 -m py_compile scripts/*.py` passed.
- `python3 -m unittest discover -s tests -v` passed all 70 fixture tests.
- The repack fixtures use fake tools; they prove planner and transaction behavior, not imgkit_scuti or EROFS compatibility.
- Debloat/install fixtures explicitly set `allow_unsupported_xattrs` because the sandbox `/tmp` filesystem does not support xattrs. ROM manifests default to strict xattr preservation.

## Remaining limitations

1. **No real ROM repack passed.** The prior small EROFS test had matching extracted file content but different block count, root NID, creation time, features, and compression statistics. It is not a valid ROM image.
2. **UUID byte order is not fully verified.** The tools display UUIDs differently. The scripts preserve the manifested string and compare both display forms; they do not automatically reverse bytes or prove raw superblock UUID equality.
3. **Metadata equivalence is incomplete.** xattrs, timestamps, ownership, modes, symlink targets, SELinux labels, capabilities, and complete superblock state still require a real no-change comparison.
4. **LP/super fidelity is incomplete.** Original LP metadata was not fully captured. Slot sizes and group totals are checked arithmetically, but extents, offsets, and tool-specific super metadata are not proven equivalent.
5. **Tool options are manifest-driven.** Compression level, dedupe, cluster size, zstd, and similar flags must be checked against the local `imgkit_scuti pack --help`. No optional flag is assumed.
6. **PowerShell was not parser-tested.** `pwsh`, `powershell`, and .NET tooling were unavailable in the sandbox. Test the collector on a diagnostic device before relying on its JSON output.
7. **ShellCheck was unavailable.** Shell syntax was checked with `bash -n`; shellcheck diagnostics remain pending.
8. **No real content tree was modified.** Airgap, fstab, debloat, and firstboot fixtures use temporary directories. Actual stock trees still need reviewed manifests and dry-run inspection.
9. **No flashing or runtime validation.** There is no boot test, clean-data test, DFE/Ro2RW verification, or production root/vbmeta removal in this repository.
10. **The modified booted image is not available here.** The supplied hash matches the earlier stock image. A fresh dump of the modified image is still required before producing its repack manifest.
11. **The ROM APK audit has not been run.** The static auditor is fixture-tested, but no ROM APK tree was available in the sandbox.
12. **No Yandex Drive connector or verified multi-volume downloader is available.** A public link and a supported download method would be required; credentials should not be pasted into the conversation.
13. **Real stock extraction was reported successful on the user's WSL, but generated metadata has not been validated against a real image.** The preparation fixtures prove planning and parsing; the generated-config path, fsck.erofs metadata preservation, and the subsequent no-change round trip remain device-workspace checks.

## Review rules for the next iteration

- Start with a fresh pure-stock manifest; do not copy values from the earlier status document.
- Run every content wrapper without `--apply` first and inspect the planned paths and metadata.
- Preserve original images and backups. Never use broad `rm -rf` cleanup on a source or work tree.
- Require a successful real no-change round trip before using `--apply` on a repack manifest.
- Keep firstboot triggers disabled until a separate, explicit clean-data boot review.
