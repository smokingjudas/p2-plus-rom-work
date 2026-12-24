# Extracted tree layouts

The content planners use one mapping for file edits, metadata generation, installation, debloat, and repacking. Paths in a manifest can be legacy workspace-relative paths or absolute Android paths. Absolute paths are resolved by the longest matching `android_root`; they are never treated as host paths.

## Flat extraction

Each partition directory is the root of its own filesystem:

```json
{
  "version": 1,
  "kind": "flat",
  "partitions": {
    "product": {"tree": "product", "mount": "/product", "android_root": "/product"},
    "system": {"tree": "system", "mount": "/system", "android_root": "/system"},
    "system_ext": {"tree": "system_ext", "mount": "/system_ext", "android_root": "/system_ext"},
    "vendor": {"tree": "vendor", "mount": "/vendor", "android_root": "/vendor"}
  }
}
```

Thus `/system/etc/init/example.rc` resolves to `WORK/system/etc/init/example.rc`.

## Legacy nested extraction

The system partition has an additional extraction prefix, while the other partitions remain separate:

```json
{
  "version": 1,
  "kind": "nested",
  "partitions": {
    "product": {"tree": "product", "mount": "/product", "android_root": "/product"},
    "system": {"tree": "system/system", "mount": "/system", "android_root": "/system"},
    "system_ext": {"tree": "system_ext", "mount": "/system_ext", "android_root": "/system_ext"},
    "vendor": {"tree": "vendor", "mount": "/vendor", "android_root": "/vendor"}
  }
}
```

## SAR extraction

The system image is the root filesystem. Pack the whole `system` directory with mount `/`; do not pack only its nested `system/` child. Other LP partitions remain separate when their extracted directories are present:

```json
{
  "version": 1,
  "kind": "sar",
  "partitions": {
    "product": {"tree": "product", "mount": "/product", "android_root": "/product"},
    "system": {"tree": "system", "mount": "/", "android_root": "/"},
    "system_ext": {"tree": "system_ext", "mount": "/system_ext", "android_root": "/system_ext"},
    "vendor": {"tree": "vendor", "mount": "/vendor", "android_root": "/vendor"}
  }
}
```

In this mapping:

- `/system/etc/init/example.rc` resolves to `WORK/system/system/etc/init/example.rc`.
- `/etc/init/example.rc` resolves to `WORK/system/etc/init/example.rc`.
- `/vendor/etc/init/example.rc` resolves to `WORK/vendor/etc/init/example.rc` because `/vendor` is more specific than the SAR root `/`.

## Ambiguous trees

Automatic detection refuses missing markers, nested and separate copies of the same partition content, and overlapping pack roots. It does not choose between them. Inspect the extracted directories and supply a reviewed JSON file:

```bash
./prepare_stock.sh --layout /absolute/path/to/reviewed-layout.json
```

After `setup_2nd.sh`, the resulting `$CFG/layout.json` is used by the content wrappers when the manifest does not select a layout. Precedence is an explicit CLI `--layout`, then the manifest's `layout` field, then `P2_WORK_LAYOUT`. Set `P2_WORK_LAYOUT` to provide a workspace default without overriding a manifest choice. `P2_LAYOUT` is reserved for an explicit stock-preparation override and is not inferred from an older workspace config.

`fs_config` and `file_contexts` remain mandatory inputs. In layout-derived install/debloat mode, omit the applicable prefix fields together (`fs_prefix`, `fc_prefix`, `root_fs_path`, and `root_fc_path` for installation); the planner derives them from the logical path and the existing fs_config style. Supplying only part of that set is refused. Legacy manifests must keep their complete explicit values.
