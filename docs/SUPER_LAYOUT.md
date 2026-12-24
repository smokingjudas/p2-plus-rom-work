# Super layout reference

## Provenance and status

The supplied `lpdumps -j`, `lpdumps`, `imgkit_scuti unpack --list`, and SHA-256 output describes the image at `P2Plus_StockRom/super.img`. Its SHA-256 is:

```text
9eaaf1b741baf192469830e843934d242e6a6f68e26c6e8c615a036de620d49b
```

That hash matches the previously recorded **stock** `super.img`. This is a useful stock baseline, but it is not evidence of the structure of a separate modified image that boots after modification. Do not substitute this baseline for a fresh dump of the modified image.

## LP metadata

- Metadata version: `10.2`.
- Metadata used: `1384` bytes; metadata maximum: `65536` bytes. These are different values, not a contradiction.
- Metadata slots: `3`.
- Header flags: `virtual_ab_device`.
- Super device size: `12884901888` bytes.
- LP sector size used by the extent calculation: `512` bytes.
- Filesystem block size: `4096` bytes; alignment: `1048576` bytes.
- `super_device.used_size`: `5375606784` bytes, equal to the sum of all recorded partition sizes.
- Groups: `default` maximum `0`; `main_a` and `main_b` maximum `9661579264` bytes each.

`lpdumps -d` prints the alignment (`1048576`), not the metadata size. Use the full `lpdumps` output for metadata fields.

## Populated partitions

| Partition | Group | Size (bytes) | Super start sector | Sectors |
|---|---|---:|---:|---:|
| `odm_dlkm_a` | `main_a` | 348160 | 2048 | 680 |
| `product_a` | `main_a` | 1704591360 | 4096 | 3329280 |
| `system_a` | `main_a` | 1819189248 | 3334144 | 3553104 |
| `system_b` | `main_b` | 580173824 | 6887424 | 1133152 |
| `system_dlkm_a` | `main_a` | 8069120 | 8022016 | 15760 |
| `system_ext_a` | `main_a` | 707665920 | 8038400 | 1382160 |
| `vendor_a` | `main_a` | 541003776 | 9420800 | 1056648 |
| `vendor_dlkm_a` | `main_a` | 14565376 | 10477568 | 28448 |

The other B-slot partitions have no extents in this dump and are treated as empty. A missing JSON `size` is recorded as `size_reported=false` by the layout checker; it is not silently treated as proof that every future image has an empty partition.

## Important discrepancy

`imgkit_scuti unpack --list -i super.img` printed only the seven A-slot partitions. It omitted `system_b`, even though the LP text dump shows `system_b` with a populated extent in `main_b`.

Therefore:

- Do not use the imgkit listing as a complete LP inventory.
- Preserve `system_b` explicitly as a base image during any later super rebuild.
- Keep empty B-slot declarations separate from populated partitions.
- Treat imgkit listing omissions as warnings unless a manifest explicitly marks the expected listing as strict.

## Offline cross-check

Save the three text outputs, then run:

```bash
python3 scripts/super_layout.py --json /path/to/lpdump.json --text /path/to/lpdump.txt --imgkit-list /path/to/imgkit-list.txt --output /path/to/layout-report.json
```

Add `--strict-imgkit-list` only when the listing is required to contain every populated partition. The checker validates partition names, groups, sizes, extent counts, super layout ranges, group totals, alignment, and the used-size sum. It does not unpack, pack, modify, or flash an image.

## Required before a real repack

1. Dump the exact modified booted image separately and record its hash.
2. Preserve original partition images, especially `system_b` and the DLKM images.
3. Verify a no-change EROFS round trip on a Linux-native workspace, including raw UUID bytes, xattrs, timestamps, ownership, modes, symlink targets, and SELinux labels.
4. Recalculate LP sizes, extents, offsets, group headroom, and metadata together. Do not simply raise a size-check constant.
5. Keep flashing, data erasure, and vbmeta changes outside this offline workflow unless separately approved and reviewed.
