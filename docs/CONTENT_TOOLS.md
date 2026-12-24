# Offline content inventory and hosts planning

These tools prepare reviewed content changes; they do not modify a ROM by themselves. The roadmap requires stock provenance and a successful no-change EROFS/super round trip before any real content script is run with `--apply`.

## Inventory APKs, init files, and configuration

Run the read-only scanner against an extracted workspace:

```bash
cd /absolute/path/to/p2-plus-rom-work
export W=/absolute/path/to/workspace
source ./envsetup.sh
python3 scripts/content_inventory.py "$WORK/work" \
  --aapt /absolute/path/to/aapt \
  --output "$W/logs/content_inventory.json"
```

`--apksigner /absolute/path/to/apksigner` can be added for signature verification. Without `aapt`, ZIP structure and hashes are still reported, but Android package names and permission-based references are not inferred from binary manifests. The scanner uses Python's standard library and does not execute APK code or contact the network.

For an air-gap manifest, generate service entries with absolute Android paths instead of manually stripping the extracted prefix:

```bash
python3 scripts/init_manifest.py --work-root "$WORK/work" \
  --output "$W/cfg/init_services.json"
```

Use `--layout /absolute/path/to/layout.json` if automatic detection reports an ambiguous SAR layout. The generated `files` values retain paths such as `/vendor/etc/init/mtkrild.rc` and `/system_ext/etc/init/init.vtservice.rc`; they are inputs for review, not an apply instruction.

The inventory JSON report contains:

- APK paths, sizes, SHA-256 hashes, ZIP contents, native ABIs, optional `aapt`/`apksigner` results, and background-network/any-network/telemetry-suspect permission classes;
- `.rc` service names, executables, `disabled` state, options, and `on` trigger commands;
- XML, property, JSON, shell, config, fstab, and hosts file hashes and parse summaries;
- package-name references found in scanned text files when `aapt` supplied package names;
- symlink paths and targets without following them; and
- parse errors, with a nonzero exit status when any input fails inspection.

Text parsing is bounded by `--max-file-size` (16 MiB by default). XML doctypes and entities are refused. The scanner does not delete apps, strip XML, disable services, or choose keep/purge decisions. Use its report to build explicit manifests and review each dependency.

## App removal and startup changes

The existing debloat planner remains the removal mechanism:

```bash
./03_debloat.sh --manifest /absolute/path/to/debloat_manifest.json
```

Its `remove` entries must name direct children of `app/` or `priv-app/`; removal moves the tree to a backup root instead of deleting it. Populate those entries only after reviewing the inventory and stock package/path evidence. Do not infer removability from a package name alone.

The inventory's init report is an input to the existing exact air-gap planner:

```bash
./01_airgap.sh --manifest /absolute/path/to/airgap_manifest.json
```

Review RIL, modem, IMS, VoLTE, eSIM, NFC, secure-element, Bluetooth, GNSS, Wi-Fi, audio, camera, display, touch, and charging dependencies separately. The scanner and planner do not broadly strip permission XML or native modules.

## Pinned hosts payload

`payload/hosts` is a text copy of the StevenBlack unified hosts file at commit `8066d290cd6a2e677e9f1540dc717a7f66a8ddf0`:

- Source: <https://github.com/StevenBlack/hosts/blob/8066d290cd6a2e677e9f1540dc717a7f66a8ddf0/hosts>
- SHA-256: `28f17709a4aaa2de035dc7f8e33d7bb504c32364ef599ce0d1d2c87174571c1a`
- License: MIT; the complete notice is included as `payload/hosts.LICENSE`.
- The file is not downloaded during scanning or installation.

Review the list before use. It is an optional content input, not a claim that every listed domain is safe to block on this ROM.

Copy `config/examples/hosts_manifest.json` to the workspace config directory and replace every placeholder. In particular, set the absolute payload path, exact UID/GID and SELinux label from the stock metadata, and the existing stock hosts SHA-256 when a file is already present:

```bash
sha256sum /verified/extracted/path/to/system/etc/hosts
```

The host path depends on whether the extraction is flat, legacy nested, or SAR; use the path reported by the selected layout rather than assuming `system/system/etc/hosts`. The example's `expected_existing_sha256` is `null` for a new destination; it must be replaced with the verified old hash before replacing an existing file.

Run the planner first:

```bash
./05_hosts.sh --manifest /absolute/path/to/hosts_manifest.json
```

The dry run checks the payload hash, destination, metadata configs, and old-file hash without writing. After the roadmap gates and explicit stock-by-stock approval, apply mode is:

```bash
./05_hosts.sh --manifest /absolute/path/to/hosts_manifest.json --apply
```

A different existing destination is never overwritten by default. With `"replace": true`, the manifest must also contain the matching `expected_existing_sha256`; apply mode backs up the old file under the timestamped hosts backup root before atomically installing the pinned payload. An identical destination is accepted for idempotent reruns. Source or target changes between planning and apply are refused.

To review a new upstream list, pin a new commit, download both `hosts` and `license.txt`, update the payload and its SHA-256/test/documented values, and repeat the dry run. Do not silently track the moving `master` branch.

## Verification boundary

The fixtures use temporary directories and fake APK tooling. They do not extract or repack the P2 Plus images, install a hosts file into a real tree, or perform a device/network test. Real extraction, metadata comparison, image building, and runtime validation remain separate roadmap gates.
