# P2 Plus ROM Roadmap

This roadmap is an execution plan for producing a reviewed, offline-built ROM for the Oukitel P2 Plus (MT6789, Android 16, VAB/dynamic partitions). It separates repository evidence from device results and does not claim that this repository already produces a bootable ROM.

## Project definition

**Device:** Oukitel P2 Plus, MT6789, Android 16, A/B VAB dynamic partitions. The intended source is `P2Plus_StockRom`, described as pure stock. The running phone audit showed KernelSU and `ro.debuggable=1`; it is not a pure-stock baseline.

**Required outcome:**

- retain Wi-Fi, display, audio, touch, charging, and camera hardware;
- remove or disable cellular RIL/modem/IMS/VoLTE/eSIM behavior while retaining WLAN;
- debloat and de-google the product and reviewed system partitions;
- install only reviewed FOSS replacements with exact metadata;
- preserve stock partition, EROFS, UUID, ownership, mode, capability, symlink, xattr, SELinux, timestamp, and compression behavior except for documented changes;
- pass clean-data boot, hardware, app, and cellular-air-gap verification; and
- keep flashing and device mutation explicit and approval-gated.

## Status model

| Label | Meaning |
|---|---|
| **Complete** | Implemented and covered by repository fixtures or verified workspace evidence. |
| **In progress** | Tooling or evidence exists, but real-tree or real-device proof is incomplete. |
| **Blocked** | Cannot proceed without a stock input, workspace result, or separate approval. |
| **Not started** | No implementation or real-world verification exists. |

## Current status

| Workstream | Status | Evidence and boundary |
|---|---|---|
| Offline planning and fixture tests | **Complete** | Shell entry points, Python planners, and temporary-directory fixtures are present; 90 fixture tests pass in the current checkout. |
| Stock provenance | **Blocked** | The stock super image hash is known, but provenance and a fresh image set must still be verified. |
| Workspace and stock extraction | **In progress** | Planning and wrapper tooling exist. A WSL extraction was reported in chat, but its outputs and workspace consistency are not verified in this checkout. |
| Metadata-preserving no-change repack | **Blocked** | Stock-derived manifest generation and an Android-aware EROFS repacker are implemented; no real EROFS or super round trip passes. |
| Cellular air-gap | **In progress** | Manifest-driven property and init edits are fixture-tested; no real stock service list or hardware review has passed. |
| Fstab and DFE | **In progress** | Exact fstab option removal is fixture-tested; AVB/verity and DFE/Ro2RW implementation are incomplete. |
| Debloat and FOSS replacement | **In progress** | Planner, backup, hash, package, metadata, and destination checks are fixture-tested; real APK and partition inventories are incomplete. |
| Firstboot | **In progress** | Hash-verified file planning exists. The payload is intentionally disabled and has no activation trigger. |
| Real image build | **Blocked** | Requires stock provenance, metadata-safe round trip, reviewed manifests, and successful offline inspection. |
| Flash and boot verification | **Blocked** | Not approved and not automated in this repository. |

### Workspace recovery handoff

The following are user-reported WSL results from the conversation, not repository-verified evidence:

- `prepare_stock.sh --apply` reportedly extracted fresh stock trees and generated metadata. `setup_2nd.sh --apply` skipped existing `src/`, `work/`, and `cfg/` directories, so those copies may be stale. Preserve the old directories, refresh from the fresh stock dump, and verify the actual tree layout, `build.prop` path, generated metadata prefixes, and `layout.json` before using any manifest.
- UUID extraction reportedly ran out of space in `/tmp` and succeeded with workspace-backed temporary storage. Set `TMPDIR_P2` to the Linux-native workspace for large temporary extraction and verify the extraction tool honors it.
- An earlier repack manifest was manually edited to remove `expected.created` and `expected.features`, which are required. Regenerate it from fresh stock inventories with `generate_repack_manifest.sh`; review every generated field rather than carrying forward stale values.
- The reported EROFS creation time differed between stock (2009) and a packed image (2048). Treat this as an unresolved metadata mismatch: verify timestamp interpretation and the selected packer inputs before deliberately changing expectations. Never silently rewrite the manifest or downgrade metadata failures.
- A prior system image reportedly exceeded its original slot while product fit. Recalculate sizes from the refreshed trees and original LP layout; do not treat those reported sizes as current measurements.

An optional metadata-difference report may help review repacked images, but it must be report-only: it must not mutate expected values or bypass hard failures for packing, missing metadata, invalid SELinux metadata, slot overflow, or LP/super construction.

## Phase 1 — Establish a trusted baseline

**Goal:** create a read-only, proven stock baseline that every later manifest and build derives from.

**Exit criteria:**

- Record SHA-256 hashes for every stock partition and `super.img`.
- Preserve source ownership: stock images are separate from rooted-phone audits and modified work trees.
- Capture fresh LP JSON/text, imgkit listing, partition inventory, UUID data, and stock EROFS metadata.
- Confirm original LP metadata, slot sizes, populated partitions, groups, extents, offsets, alignment, and superblock fields.
- Verify enough physical storage on a Linux-native filesystem. Do not rely on WSL/VHDX free-space estimates.
- Document which stock partition images are reused unchanged.

**Gate:** no stock editing or real repack may begin until this phase passes.

## Phase 2 — Prove metadata-preserving tooling

**Goal:** show that a real no-change extraction, edit-free repack, and re-extraction is indistinguishable in metadata that affects boot and device behavior.

**Exit criteria:**

- Complete a real no-change EROFS round trip on the Linux-native workspace.
- Compare raw super and partition UUID bytes, not only display strings.
- Compare xattrs, timestamps, ownership, modes, capabilities, symlink targets, SELinux labels, features, block counts, root NIDs, and compression layout.
- For Android fs_config/file_contexts support, use the Android-aware repack path and verify the selected `mkfs.erofs` exposes its required options. Generic Ubuntu `mkfs.erofs` may not support them.
- Verify tool options from local packer help; do not assume zstd, dedupe, clusters, or other flags.
- Confirm staged output replacement, inspection, and super-listing checks.
- Preserve `system_b`, DLKM images, and every unchanged partition as original images.

**Gate:** no real content script may run with `--apply`, and no real repack may run, until the no-change test passes.

## Phase 3 — Review content changes

**Goal:** turn stock inventory data into the smallest reviewed, deterministic, reversible change set.

### Cellular air-gap

- Build and review explicit property changes and init-service decisions.
- Review RIL, modem, IMS, VoLTE, eSIM, NFC, secure-element, Bluetooth, and GNSS residuals separately.
- Do not infer keep/purge decisions from package names alone.
- Preserve WLAN and classify every native module or service required for Wi-Fi.
- Regress display, audio, touch, charging, cameras, and baseband-adjacent behavior after service changes.

### Fstab and DFE

- Use exact option removal and retain non-option fields and comments.
- Separate fstab edits from AVB/DFE/Ro2RW work.
- Document a DFE/Ro2RW method only after a separate, reviewed implementation has passed clean-data tests.
- Do not claim DFE, verity removal, or encryption removal until device behavior proves it.

### Debloat and FOSS replacement

- Generate the real package/path inventory with `scripts/apk_audit.py`.
- Populate explicit keep/purge lists and exact reviewed APK hashes.
- Review system-partition Google, eUICC, IMS, and telephony residuals separately from product debloat.
- For every replacement, verify package name, signature, permissions, native libraries, destination metadata, and fs_config/file_contexts entries.
- Test launcher, dialer, contacts, messages, browser, WebView, camera, gallery, file manager, and DocumentsUI.

### Firstboot

- Keep the payload disabled until a clean-data boot and trigger review is complete.
- If activated, specify every init/property trigger and test repeated boots, upgrades, setup, locale, timezone, IME, roles, appops, and SetupWizard behavior.
- Remove AndroidSetupWizard only after that validation succeeds.

**Gate:** run every content wrapper in dry-run mode and inspect planned paths and metadata. Apply only after explicit stock-by-stock review.

## Phase 4 — Build offline images

**Goal:** create a staged, inspectable image set without changing the device.

**Exit criteria:**

- Use only reviewed manifests derived from the pristine stock inventory.
- Preserve backups outside the work tree.
- Recalculate LP sizes, extents, offsets, group headroom, slot sizes, and super metadata together.
- Repack only partitions with reviewed edits.
- Inspect every output image and verify the final super listing.
- Treat metadata differences as explicit review findings; packing, metadata-input, size, and super-construction failures remain fatal.
- Replace final outputs transactionally.
- Produce a build report with source hashes, tool versions, manifest hashes, and output hashes.

**Gate:** delivery to a device is blocked until the full offline build report passes and a separate flashing plan is approved.

## Phase 5 — Controlled flash and runtime verification

**Goal:** validate the image on a diagnostic or approved test device.

Before any flash, select slots explicitly, state the receiving slot, document whether data will be wiped, separate DFE/clean-data decisions from the flash command, and prohibit automated `fastboot -w`, vbmeta patching, raw disk writes, and production key changes.

Required runtime checks include slot, boot, property, service, SELinux, mount, and partition health; Wi-Fi, audio, touch, charging, display, and cameras; launcher, dialer, contacts, messages, browser, WebView, gallery, file manager, DocumentsUI, and FOSS apps; telephony residue; repeated boot and clean-data behavior; KernelSU, ADB, debugging, factory modes, logging, and vbmeta state; and WLAN/MAC, VPN, and network behavior.

**Gate:** each runtime failure returns to the affected content or metadata phase; a boot-only result is not completion.

## Phase 6 — Production hardening

**Not started.**

- Remove rooted or modified boot components, including KernelSU.
- Disable always-on ADB and debug/factory modes.
- Remove debug logging and unnecessary native debug services.
- Complete production verity/vbmeta work only with a reviewed, supported, and verified process.
- Perform verified-boot and release validation.

## Optional work

Optional work is not on the critical path.

- Samsung Tab S7 Lite spoofing.
- Twelve-minute MAC randomization.
- Audited VPN configuration.
- Expanded hosts/DNS blocking.
- Trusted certificate snapshot and update procedure.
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

## Dependency order

```text
1. Verify stock provenance and original partition/super metadata
   |
2. Establish a Linux-native, metadata-preserving workspace
   |
3. Pass a real no-change EROFS and super round trip
   |
4. Build reviewed air-gap, fstab, debloat, and FOSS manifests
   |
5. Run every content script as a dry run and resolve metadata conflicts
   |
6. Build and inspect staged offline images
   |
7. Obtain separate approval for slot, data, flash, and boot testing
   |
8. Validate hardware, apps, repeated boot, and cellular air-gap behavior
   |
9. Production hardening and verified-boot validation
```
