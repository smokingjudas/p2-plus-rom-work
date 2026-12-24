# Manifest examples

These files are templates, not device-specific configuration. Replace every placeholder and verify every value against the pristine stock images before using `--apply`.

## Common rules

- Paths in `work_root`, `product_tree`, `root`, `tree`, and source/destination fields are resolved without following symlinks. Relative paths may not contain `..` or escape their assigned root.
- `layout` selects the extracted-tree mapping. It can be `auto`, `flat`, `nested`, `sar`, or a JSON file. Absolute manifest paths such as `/system/build.prop` and `/vendor/etc/init/example.rc` are Android paths, not host paths; the layout maps them to the extracted tree. Legacy relative paths remain literal and are not silently rewritten.
- A SAR system extraction uses the whole `system` directory as its pack root with mount `/`; its nested `system/` directory represents `/system`. A flat or legacy nested extraction uses the corresponding partition subtree and mount. Ambiguous or overlapping trees are refused; use `prepare_stock.sh --layout FILE` with a reviewed mapping when automatic detection cannot decide.
- `fs_config` and `file_contexts` are always explicit inputs. The scripts do not invent ownership, modes, capabilities, or SELinux labels. When `root` or `product_tree` is an absolute Android path and the prefix fields are omitted, metadata paths are derived from the same layout; otherwise the explicit prefix fields are required.
- `uid`, `gid`, `mode`, and `label` in install entries describe the exact metadata to apply. Parent directories use `directory_mode`; their ownership and label come from the same entry.
- `allow_regex_coverage` defaults to `false`. Enable it only after confirming that an existing file_contexts regex has the same label and that its ordering is correct for Android. Conflicting regexes are otherwise refused.
- `allow_unsupported_xattrs` defaults to `false`. It is only for non-Android fixtures on filesystems without xattr support; never enable it for ROM work because xattrs or security metadata could be lost.
- Backup roots must be disjoint from the work tree. Apply mode creates timestamp/PID backup directories; dry runs do not modify the work tree or configs.
- File installation refuses to overwrite a different existing file by default. `"replace": true` additionally requires `expected_existing_sha256` to match that file; apply mode backs it up before replacement. An identical destination is accepted for idempotent reruns.

## Airgap

`airgap_manifest.json` contains property edits and init-service edits. Each service must name every init file in which it should be inspected. A service must be found in at least one listed file; otherwise the plan fails. Use absolute Android paths so `/vendor/etc/init/...` cannot be confused with `vendor/init/...`. The example uses the conventional `/system/build.prop`; replace it with the exact stock property file if the device uses another verified location. The script adds `disabled` and comments matching `start` commands. It does not chmod binaries or remove permission XMLs.

Generate a service-only starting point from an extracted tree with:

```bash
python3 scripts/init_manifest.py --work-root "$WORK" --output "$W/cfg/init_services.json"
```

Its `files` entries are absolute Android paths. Merge the reviewed entries into the air-gap manifest and add property entries separately; do not copy placeholder filenames into an apply run.

## Fstab

`dfe_manifest.json` names exact fstab files and exact mount options to remove. Without a manifest, `02_dfe.sh` is an audit only. Applying requires a manifest. This script does not disable AVB/verity and does not implement DFE/Ro2RW.

## Debloat

`debloat_manifest.json` shows one reviewed APK install below the logical `/product` root. `remove` entries are direct children of `app/` or `priv-app/`; removals are moved to the backup root rather than deleted. `aapt` is mandatory when installs are present and must report the expected package. Source SHA-256 values are mandatory. Existing different destination APKs are refused. Omit `fs_prefix` and `fc_prefix` only in layout-derived mode; legacy manifests must keep them explicit.

## Firstboot files

`firstboot_manifest.json` shows installation of the two files in `payload/` below the logical `/system` root. In layout-derived mode, `root_fs_path` and `root_fc_path` are computed from the selected layout and the actual fs_config path style; legacy manifests must continue to provide them explicitly. The payload init service is `disabled` and has no `on property` triggers. Installing it does not activate firstboot commands. Review the payload and enable triggers separately only after a clean-data boot test.

## Hosts file

`hosts_manifest.json` installs the pinned `payload/hosts` text file at `etc/hosts` below the logical `/system` root. Its source SHA-256 is already filled in; replace the absolute source path, UID/GID, SELinux label, and other stock-specific values before use. If the destination exists, set `expected_existing_sha256` to its verified SHA-256. The payload is StevenBlack/hosts at commit `8066d290cd6a2e677e9f1540dc717a7f66a8ddf0`, under MIT; see `payload/hosts.LICENSE` and `docs/CONTENT_TOOLS.md`.

## Repack

Generate a starting manifest from a prepared pure-stock dump by listing every edited partition explicitly:

```bash
./generate_repack_manifest.sh --partition product --partition system
./04_repack.sh --manifest "$CFG/repack_manifest.json"
```

The generator reads the stock LP and image inventories, inspects the original EROFS images, embeds the reviewed layout, and preserves every unselected populated image as a base image. The wrapper uses the reviewed working configs in `$CFG` by default; pass `--config-dir` to use a different metadata directory. It does not use a live rooted ADB device as the stock baseline. Existing manifests are refused unless `--replace` is supplied. Compression and metadata still require review; the generated manifest is not authorization for a real repack.

`repack_manifest.json` shows the complete planner shape. `slot_size` is the fixed LP allocation used in the super partition spec. `max_size` is the maximum packed EROFS file size and cannot exceed `slot_size`. Base images use `size` for their fixed LP allocation. A source-backed super partition cannot override its source size; a partition without a source must have size zero.

An untouched partition must be represented as a `base_images` entry and referenced by its super partition's `source`; it must not also be listed under `partitions` for EROFS repacking. This preserves the original image bytes instead of recompressing or rewriting metadata. Edited partitions are the only partitions that should be packed again.

Stock preparation detects and records the source/mount pairs in `config/layout.json`. Flat partitions use their extracted roots at `/product`, `/system`, `/system_ext`, and `/vendor`; a SAR system image uses the whole `system` root at `/`, including its nested `system/` directory and root-level files. A repack manifest for an edited tree must use the same source root and mount point. When `layout` is present, explicit `tree` and `mount` values are checked against it, and they may be omitted for a known partition. The generator emits exact paths, requires every SELinux xattr, and refuses unsupported xattrs rather than dropping them.

Every EROFS partition requires `uuid` plus `expected.file_uuid`, `expected.dump_uuid`, `expected.block_size`, `expected.features`, and `expected.created`. Optional expected fields include `blocks`, `root_nid`, `inode_count`, `lz4_max_distance`, `sb_size`, and `magic`. UUID strings are passed to the packer exactly as manifested; the scripts do not reverse UUID bytes. Both `file` and lowercase `dump.erofs -s` are checked after packing. Raw UUID-byte and complete superblock equivalence still require a separate no-change round-trip verification.

`erofs.extra_args` and `super.extra_args` are explicit argument arrays. Verify all tool-specific option names against the local `imgkit_scuti pack --help`; the scripts do not assume support for compression levels, dedupe, zstd, or other optional flags.

A group may have size zero. A zero-sized `default` group is accepted for layout validation but omitted from the pack command because imgkit creates it automatically. `super.expected_listing` optionally names partitions that must appear in the imgkit listing. If it is omitted, listing omissions are reported but are not fatal; this is important because imgkit can omit populated B-slot partitions such as `system_b`. Set the field explicitly when strict listing verification is required.

Apply mode packs into a private temporary directory, inspects every EROFS image, checks the requested super listing, and only then replaces final outputs. Existing outputs require `--apply --replace`; symlinks and non-regular outputs are refused.

### Direct Android `mkfs.erofs`

After reviewing the manifest and completing the required no-change round trip, the direct packer can be inspected with:

```bash
./04_repack_android.sh --mkfs /absolute/path/to/android/mkfs.erofs
```

It reuses the existing `Repack` parser, output transaction, and strict expected-metadata checks, but invokes `mkfs.erofs` for EROFS and ImgKit only for the super image. The selected binary must expose `--fs-config-file`, a file-contexts option, `--mount-point`, and `--mkfs-time`; otherwise the driver refuses to pack rather than dropping SELinux or other Android metadata. It passes the manifest's fs_config and file_contexts explicitly and uses `--mkfs-time` so `-T` does not replace every source file's mtime.

Compression must be explicitly selected. `erofs.extra_args` and `erofs.mkfs_extra_args` are refused by this driver, so dedupe, fragments, big-pcluster, and other experimental flags are not enabled implicitly. LP slot sizes and base images are not changed; raising a slot size requires a separate reviewed LP geometry recalculation. Direct apply additionally requires `--roundtrip-verified`, an explicit attestation that a real no-change EROFS/super comparison passed; the script cannot perform that verification itself.
