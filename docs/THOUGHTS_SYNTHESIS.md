# Redacted synthesis of the `thoughts` branch

This document intentionally contains only technical findings needed for the ROM roadmap. It does not copy the branch's raw audits, personal paths, device identifiers, account details, or other private material.

## Useful technical inventory

- Device audits and collection scripts for properties, packages, init services, processes, permissions, and radio-related state.
- `imgkit_scuti` notes for EROFS and super unpacking/packing.
- LP tools: `lpdumps`, `lpmake`, and `lpunpack`.
- EROFS tools: `mkfs.erofs`, `dump.erofs`, and `fsck.erofs`.
- AVB and sparse-image inspection tools.
- Historical build and repack logs, including metadata-prefix, memory-use, and LP-geometry observations.

## Findings worth preserving

- Use a Linux-native workspace for metadata-sensitive work; DrvFs/NTFS extraction has not passed a complete metadata round trip.
- Normalize and verify `fs_config` and `file_contexts` paths rather than assuming generated prefixes are correct.
- Check memory use before large EROFS packs; the historical logs record an OOM kill.
- `lpdumps -d` reports alignment, not metadata size.
- LP partition sizes, extents, offsets, group limits, and metadata must be recalculated together.
- A tool's partition listing may not be a complete LP inventory; cross-check it with `lpdumps` and preserve populated B-slot content explicitly.
- Static APK review should cover package identity, permissions, components, native libraries, signature state, and debug/backup flags without executing APK code.

## Unsafe or unverified historical material

The raw branch contains broad deletion commands, guessed-offset extraction, hard-coded layout values, vbmeta/verity-disabling steps, data-erasing commands, and contradictory size reports. None of those instructions is endorsed by this repository. They must not be executed or copied into a build pipeline without fresh evidence and explicit review.

## Privacy and removal

The raw `thoughts` branch has not been copied into this repository. This synthesis preserves the technical knowledge needed for the roadmap without preserving its private raw material. You can remove the branch after confirming that no raw audits, APKs, logs, or other artifacts are still needed. Keep a separate verified stock backup; removing a branch is not a backup strategy.
