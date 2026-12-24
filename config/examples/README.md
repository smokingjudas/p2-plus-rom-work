# Manifest examples

These files are templates, not device-specific configuration. Replace every placeholder and verify every value against the pristine stock images before using `--apply`.

## Common rules

- Paths in `work_root`, `product_tree`, `root`, `tree`, and source/destination fields are resolved without following symlinks. Relative paths may not contain `..` or escape their assigned root.
- `fs_config` and `file_contexts` are always explicit inputs. The scripts do not invent ownership, modes, capabilities, or SELinux labels.
- `uid`, `gid`, `mode`, and `label` in install entries describe the exact metadata to apply. Parent directories use `directory_mode`; their ownership and label come from the same entry.
- `allow_regex_coverage` defaults to `false`. Enable it only after confirming that an existing file_contexts regex has the same label and that its ordering is correct for Android. Conflicting regexes are otherwise refused.
- `allow_unsupported_xattrs` defaults to `false`. It is only for non-Android fixtures on filesystems without xattr support; never enable it for ROM work because xattrs or security metadata could be lost.
- Backup roots must be disjoint from the work tree. Apply mode creates timestamp/PID backup directories; dry runs do not modify the work tree or configs.
- File installation refuses to overwrite a different existing file by default. `"replace": true` additionally requires `expected_existing_sha256` to match that file; apply mode backs it up before replacement. An identical destination is accepted for idempotent reruns.

## Airgap

`airgap_manifest.json` contains property edits and init-service edits. Each service must name every init file in which it should be inspected. A service must be found in at least one listed file; otherwise the plan fails. The script adds `disabled` and comments matching `start` commands. It does not chmod binaries or remove permission XMLs.

## Fstab

`dfe_manifest.json` names exact fstab files and exact mount options to remove. Without a manifest, `02_dfe.sh` is an audit only. Applying requires a manifest. This script does not disable AVB/verity and does not implement DFE/Ro2RW.

## Debloat

`debloat_manifest.json` shows one reviewed APK install. `remove` entries are direct children of `app/` or `priv-app/`; removals are moved to the backup root rather than deleted. `aapt` is mandatory when installs are present and must report the expected package. Source SHA-256 values are mandatory. Existing different destination APKs are refused.

## Firstboot files

`firstboot_manifest.json` shows installation of the two files in `payload/`. `root_fs_path` and `root_fc_path` are required so the installation root is not inferred. The payload init service is `disabled` and has no `on property` triggers. Installing it does not activate firstboot commands. Review the payload and enable triggers separately only after a clean-data boot test.

## Hosts file

`hosts_manifest.json` installs the pinned `payload/hosts` text file at `etc/hosts` below the explicit system root. Its source SHA-256 is already filled in; replace the absolute source path, UID/GID, SELinux label, and other stock-specific values before use. If the destination exists, set `expected_existing_sha256` to its verified SHA-256. The payload is StevenBlack/hosts at commit `8066d290cd6a2e677e9f1540dc717a7f66a8ddf0`, under MIT; see `payload/hosts.LICENSE` and `docs/CONTENT_TOOLS.md`.

## Repack

`repack_manifest.json` shows the complete planner shape. `slot_size` is the fixed LP allocation used in the super partition spec. `max_size` is the maximum packed EROFS file size and cannot exceed `slot_size`. Base images use `size` for their fixed LP allocation. A source-backed super partition cannot override its source size; a partition without a source must have size zero.

An untouched partition must be represented as a `base_images` entry and referenced by its super partition's `source`; it must not also be listed under `partitions` for EROFS repacking. This preserves the original image bytes instead of recompressing or rewriting metadata. Edited partitions are the only partitions that should be packed again.

The stock preparation metadata generator uses these source/mount pairs so its rules match the files scanned by imgkit: `product` → `product` at `/product`, `system` → `system/system` at `/system`, `system_ext` → `system_ext` at `/system_ext`, and `vendor` → `vendor` at `/vendor`. A repack manifest for an edited tree must use the same source root and mount point. The generator emits exact paths, requires every SELinux xattr, and refuses unsupported xattrs rather than dropping them.

Every EROFS partition requires `uuid` plus `expected.file_uuid`, `expected.dump_uuid`, `expected.block_size`, `expected.features`, and `expected.created`. Optional expected fields include `blocks`, `root_nid`, `inode_count`, `lz4_max_distance`, `sb_size`, and `magic`. UUID strings are passed to the packer exactly as manifested; the scripts do not reverse UUID bytes. Both `file` and lowercase `dump.erofs -s` are checked after packing. Raw UUID-byte and complete superblock equivalence still require a separate no-change round-trip verification.

`erofs.extra_args` and `super.extra_args` are explicit argument arrays. Verify all tool-specific option names against the local `imgkit_scuti pack --help`; the scripts do not assume support for compression levels, dedupe, zstd, or other optional flags.

A group may have size zero. A zero-sized `default` group is accepted for layout validation but omitted from the pack command because imgkit creates it automatically. `super.expected_listing` optionally names partitions that must appear in the imgkit listing. If it is omitted, listing omissions are reported but are not fatal; this is important because imgkit can omit populated B-slot partitions such as `system_b`. Set the field explicitly when strict listing verification is required.

Apply mode packs into a private temporary directory, inspects every EROFS image, checks the requested super listing, and only then replaces final outputs. Existing outputs require `--apply --replace`; symlinks and non-regular outputs are refused.
