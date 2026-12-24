# P2 Plus project roadmap and status

This is a reference snapshot, not a claim that a bootable ROM exists. Status labels distinguish repository-verified work, prior reported work, and unfinished device work.

## Project definition

**Device:** Oukitel P2 Plus, MT6789, Android 16, A/B VAB dynamic partitions. The intended source is `P2Plus_StockRom`, described as pure stock. The running phone audit showed KernelSU and `ro.debuggable=1`; it must not be treated as pure stock.

**Goals, in priority order:**

1. Logical cellular air-gap with WLAN retained: no RIL/modem/IMS/VoLTE/eSIM stack and no unnecessary native cellular services.
2. Debloat and degoogle the product partition; install reviewed FOSS replacements for launcher, dialer, contacts, messages, camera, file manager and DocumentsUI provider, gallery, browser, and WebView where practical.
3. Retain display, audio input/output, touch, charging, Wi-Fi, and cameras.
4. Disable unnecessary native modules/services and remove unnecessary apps/overlays without breaking required hardware.
5. Disable fileencryption/verity where feasible through a separately verified DFE/Ro2RW process.
6. Preserve stock alignment, compression choices, UUIDs, ownership, modes, symlinks, SELinux labels, timestamps, and the original super layout.
7. Optional later work: Samsung Tab S7 Lite spoofing, MAC randomization every 12 minutes, auditing VPN, fat hosts file, and an updated trusted certificate snapshot.
8. Remove AndroidSetupWizard only after a clean-data boot test. Production images must remove KernelSU, always-on ADB, debug logging/factory modes, and vbmeta patches.

## Status at a glance

| Area | Status | Evidence / boundary |
|---|---|---|
| Stock super listing and extraction | **Reported completed in prior work** | `imgkit_scuti` listed seven A-slot partitions and unpacked `super.img`; this repository does not rerun or modify those images. |
| Stock system extraction | **Reported completed in prior work** | The prior session unpacked `system.img` to a DrvFs inspection tree; metadata preservation was not proven. |
| Device audit collector | **Implemented in this repository** | `collect-radio-airgap.ps1` has explicit serial selection, timeouts, and read-only commands; no PowerShell parser was available for a parser test. |
| Environment and setup wrappers | **Implemented and shell-parsed** | `envsetup.sh`, `00_env.sh`, `prepare_stock.sh`, and `setup_2nd.sh` are present; real workspace initialization and stock extraction have not been run by this repository. |
| Airgap editor | **Implemented and fixture-tested** | Manifest-driven properties and init edits; no real tree was changed. Binary chmod and broad XML stripping are not implemented. |
| Fstab editor | **Implemented and fixture-tested** | Exact option removal only. It does not disable AVB/verity or implement DFE/Ro2RW. |
| Debloat/install planner | **Implemented and fixture-tested** | Hash, package, path, backup, metadata, and idempotence fixtures pass. No real APK tree was changed. |
| Firstboot file installer | **Implemented and fixture-tested** | Hash-verified files and explicit metadata. Payload service is disabled and has no triggers; no firstboot runtime behavior is achieved. |
| EROFS/super repack planner | **Implemented with fake-tool fixtures** | Staging, inspection, slot caps, group checks, and output replacement are tested with fake tools. No real repack has passed. |
| UUID inventory | **Implemented** | Reports `file` and `dump.erofs` forms without automatic byte reversal. Raw UUID bytes remain a separate verification task. |
| LP layout cross-check | **Implemented and fixture-tested** | `scripts/super_layout.py` validates JSON/text sizes, extents, groups, alignment, and imgkit listing omissions. The supplied stock geometry is documented in `docs/SUPER_LAYOUT.md`. |
| Static APK audit | **Implemented and fixture-tested; not run on the ROM** | `scripts/apk_audit.py` performs offline ZIP/hash inspection with optional bounded `aapt` and `apksigner` parsing. No APK code is executed. |
| Real EROFS round trip | **Not achieved** | The prior small test preserved file content but differed in block count, root NID, timestamp, features, and compression statistics. |
| Real super rebuild | **Not achieved** | Original LP metadata and a verified pack path are not complete. |
| Flash and boot test | **Not achieved and not approved** | No flashing, `fastboot -w`, vbmeta patching, or raw disk writes are included. |
| Production air-gap/DFE/degoogle ROM | **Not achieved** | Real content changes, repack, clean-data boot, and runtime verification remain. |

## Phase 0 — Provenance and diagnosis

**Achieved/reported:**

- A large device audit was collected and parsed in prior work, including properties, packages, services, init files, mounts, hardware inventory, and radio-related state.
- The earlier softlock was diagnosed as a runtime state problem involving zygote/Bluetooth HAL/vtservice/persist properties. The encoded lesson is to avoid `stop zygote` for state changes and use a full reboot or a reviewed init change instead.
- Stock `super.img` was listed and unpacked with `imgkit_scuti`; normal `lpunpack`/`lpmake` was not suitable for this image.

**Still required:**

- Establish provenance for every stock image and preserve the original hashes.
- Capture original LP/super metadata with a tool that understands this super; do not substitute values from the other LLM's status document.
- Dump the exact modified booted image separately. The supplied `9eaaf1b7…` hash matches the earlier stock image and is not proof of the modified image's layout.
- Keep the pure-stock source separate from the modified `P2Plus_Work` tree and from the rooted phone audit.

## Phase 1 — Workspace and tooling

**Implemented in this repository:**

- Shared environment checks and a dry-run-by-default workspace initializer.
- Explicit tool paths for `imgkit_scuti`, `file`, `dump.erofs`, Python, and optional `aapt`/`lpdump`.
- Partition image inventory with both UUID display forms and lowercase `dump.erofs -s` superblock parsing.

**Still required:**

- Verify current workspace cleanup and VHDX state read-only before any further cleanup or compaction.
- Create a Linux-native ext4 workspace with sufficient physical space. Do not treat WSL's sparse VHDX free-space report as physical host free space.
- Prove a no-change unpack → pack → unpack comparison on the chosen workspace before editing real trees.

## Phase 2 — Content changes

### Air-gap

**Implemented:** manifest-driven build-property replacement and init-service `disabled`/start-comment edits, with backups and dry runs.

**Not achieved:**

- No real service list has been validated against the stock init files.
- The earlier script's binary `chmod` and broad telephony XML stripping are deliberately not reproduced as unsafe automatic actions.
- Native RIL/IMS/VoLTE/NFC/secure-element/Bluetooth/GNSS service decisions still need a keep/purge review. APK removal alone is insufficient because native services were running.
- Wi-Fi, audio, camera, display, touch, and charging must be regression-tested after any service change.

### Fstab / DFE

**Implemented:** exact fstab option removal for explicitly listed options, preserving non-option fields and comments.

**Not achieved:** AVB/verity disabling, DFE/Ro2RW, clean-data validation, and any flash/boot test. `02_dfe.sh` is intentionally named and documented as a limited fstab helper.

### Debloat and FOSS replacements

**Implemented:** direct-child removal restrictions, removal backups, absolute reviewed sources, SHA-256 checks, `aapt` package verification, destination overwrite refusal, exact metadata planning, and idempotent apply.

**Still required:**

- Populate the actual keep/purge list and reviewed APK source hashes from the pure-stock tree.
- Run `scripts/apk_audit.py` over the complete ROM APK set and review the resulting package, permission, native-library, and signature inventory.
- Add the required FOSS apps and their exact fs_config/file_contexts entries. Do not assume a catch-all SELinux rule is sufficient.
- Review system-partition Google/eUICC/IMS residual packages separately from product-partition debloat.
- Verify FOSS app launch, default roles, launcher, dialer, messages, browser, WebView, camera, and DocumentsUI behavior on a device.

### Firstboot

**Implemented:** a hash-verified installer for `payload/firstboot_setup.sh` and `payload/firstboot_setup.rc`.

**Not achieved:**

- The payload service is `disabled` and has no `on property` triggers. Installing it does not run setup skipping, locale, timezone, role, IME, or appops commands.
- Any runtime enablement requires separate review and a clean-data boot test. AndroidSetupWizard removal remains deferred until that test.

## Phase 3 — Metadata-safe EROFS and super repack

**Implemented in the planner:**

- Explicit source trees, configs, outputs, UUIDs, fixed LP slot sizes, packed-size caps, expected superblock fields, and group sizes.
- Path traversal/symlink refusal and disjoint work/output/backup roots.
- Staging in a private temporary directory, inspection before output replacement, and explicit super listing checks.
- Zero-sized default-group support and explicit handling of imgkit listing omissions such as populated `system_b`.
- Exact UUID argument passthrough with no automatic byte-order rewrite.

**Still required:**

- Run a real no-change round trip and compare raw UUID bytes, xattrs, timestamps, ownership, modes, symlink targets, SELinux labels, features, block count, root NID, and compression layout.
- Verify local `imgkit_scuti pack --help` before specifying compression-level or other optional flags. Do not assume dedupe, large clusters, zstd, or Android fs-config support.
- Recalculate partition sizes, extents, offsets, group headroom, and super metadata together. Raising a size-check constant is not an LP resize.
- Obtain and verify the original super layout before producing `super_new.img`.

## Phase 4 — Flash and runtime verification

**Not achieved:**

- No flash or boot test has been performed or approved by this repository.
- Required later sequence, only after a verified image exists: explicit fastboot slot selection, approved flashing, a deliberate clean-data decision for DFE, and runtime verification of properties, services, apps, hardware, and air-gap behavior.
- Do not include `fastboot -w` or vbmeta/verity changes in an automated script.

## Phase 5 — Optional and production work

**Not started:**

- Samsung Tab S7 Lite spoofing.
- Twelve-minute MAC rotation, hosts/DNS blocking, auditing VPN, and trusted certificate snapshot.
- SetupWizard removal after clean-data validation.
- Production removal of KernelSU, always-on ADB, debug logging/factory modes, and vbmeta patches, followed by release/verified-boot validation.

## Decision log

| Decision | Rationale |
|---|---|
| Pure stock is the only source | The running phone is rooted/modified and is not a valid baseline. |
| Manifest-driven changes | Prevents old hard-coded sizes, UUIDs, and metadata rewrites from silently changing stock state. |
| Dry run by default | Makes path, metadata, and tool mistakes visible before mutation. |
| Backups instead of deletion | Removed app trees and edited configs remain recoverable. |
| Fail closed on metadata conflicts | Guessing SELinux labels, ownership, modes, or regex ordering can make a ROM unbootable or insecure. |
| Staged repack outputs | A failed inspection must not replace a known-good final image. |
| No flashing path | This repository is an offline planning and verification toolset. |

## Next dependency-ordered steps

```text
[required] verify stock provenance and original LP/super metadata
   ├─ preserve hashes and read-only sources
   └─ capture fresh partition sizes, groups, UUIDs, and EROFS metadata

[required] establish a Linux-native metadata-preserving workspace
   ├─ check physical space and current cleanup state read-only
   └─ pass a no-change EROFS round trip, including raw metadata

[parallel] populate reviewed manifests from the pristine trees
   ├─ airgap service/property list
   ├─ fstab exact option list
   ├─ debloat keep/purge and APK hash/package list
   └─ firstboot payload review with triggers still disabled

[after the round trip passes] run dry runs for every content script
   └─ resolve every metadata conflict explicitly

[then] build offline images with 04_repack.sh --apply
   └─ inspect every image and the super listing before any delivery

[only with separate approval] flash and perform clean-data boot/runtime tests
```
