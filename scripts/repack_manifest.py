#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from common import PlanError, absolute, disjoint, load_json, read_text_file, reject_symlink_path, require_directory, require_regular_file, resolve_under, safe_relative, write_text_atomic
from image_info import UUID_PATTERN, inspect_image
from layout import PARTITION_NAMES, parse_layout
from repack import NAME_PATTERN, Repack, tool_path

REQUIRED_METADATA = ("file_uuid", "dump_uuid", "block_size", "features", "created")


def integer(value, field, allow_zero=False):
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or (value == 0 and not allow_zero):
        raise PlanError(f"{field} must be {'a non-negative' if allow_zero else 'a positive'} integer")
    return value


def name(value, field):
    if not isinstance(value, str) or not NAME_PATTERN.fullmatch(value):
        raise PlanError(f"{field} has an invalid name: {value!r}")
    return value


def json_list(path):
    source = require_regular_file(path)
    try:
        value = json.loads(read_text_file(source))
    except json.JSONDecodeError as exc:
        raise PlanError(f"invalid JSON in {source}: {exc}") from exc
    if not isinstance(value, list):
        raise PlanError(f"JSON root must be an array: {source}")
    return value


def load_report(dump):
    report = load_json(dump / "logs/layout_report.json")
    if report.get("status") != "ok" or report.get("errors"):
        raise PlanError(f"stock layout report is not valid: {report.get('errors', report.get('status'))}")
    for key in ("partitions", "groups"):
        if not isinstance(report.get(key), list) or not report[key]:
            raise PlanError(f"stock layout report requires a nonempty {key} array")
    for key in ("metadata", "block_device", "super_device"):
        if not isinstance(report.get(key), dict):
            raise PlanError(f"stock layout report requires a {key} object")
    return report


def load_inventory(dump):
    result = {}
    for item in json_list(dump / "logs/image_inventory.json"):
        if not isinstance(item, dict):
            raise PlanError("each image inventory entry must be an object")
        partition = name(item.get("partition"), "image partition")
        if partition in result:
            raise PlanError(f"duplicate image inventory partition: {partition}")
        image = resolve_under(dump / "images", safe_relative(item.get("path")))
        require_regular_file(image)
        size = integer(item.get("size"), f"image size for {partition}")
        if image.stat().st_size != size:
            raise PlanError(f"image inventory size mismatch for {partition}")
        result[partition] = {"image": image, "size": size}
    if not result:
        raise PlanError("stock image inventory is empty")
    return result


def report_partitions(report):
    result = {}
    order = []
    for item in report["partitions"]:
        if not isinstance(item, dict):
            raise PlanError("each stock partition must be an object")
        partition = name(item.get("name"), "stock partition")
        if partition in result:
            raise PlanError(f"duplicate stock partition: {partition}")
        result[partition] = {
            "name": partition,
            "group": name(item.get("group"), f"group for {partition}"),
            "size": integer(item.get("size"), f"size for {partition}", allow_zero=True),
        }
        order.append(partition)
    return result, order


def load_layout(dump, work_root, layout_value):
    if layout_value is None:
        candidate = dump / "config/layout.json"
        if candidate.exists() or candidate.is_symlink():
            layout_value = str(candidate)
    return parse_layout(work_root, layout_value)


def timestamp_from_created(created):
    if not isinstance(created, str) or not created:
        raise PlanError("stock EROFS created timestamp is missing")
    try:
        parsed = time.strptime(created, "%a %b %d %H:%M:%S %Y")
    except ValueError as exc:
        raise PlanError(f"cannot derive a timestamp from stock created value {created!r}; pass --timestamp") from exc
    timestamp = int(time.mktime(parsed))
    if timestamp < 0 or time.ctime(timestamp) != created:
        raise PlanError(f"cannot reproduce stock created value {created!r}; pass --timestamp")
    return timestamp


def stock_metadata(image, file_tool, dump_erofs):
    metadata = inspect_image(str(image), str(file_tool), str(dump_erofs))
    missing = [key for key in REQUIRED_METADATA if key not in metadata]
    if missing:
        raise PlanError(f"stock EROFS metadata for {image} is missing {missing}")
    for key in ("file_uuid", "dump_uuid"):
        if not isinstance(metadata[key], str) or not UUID_PATTERN.fullmatch(metadata[key]):
            raise PlanError(f"stock EROFS metadata for {image} has an invalid {key}")
    if not isinstance(metadata["features"], list) or not all(isinstance(item, str) and item for item in metadata["features"]):
        raise PlanError(f"stock EROFS metadata for {image} has invalid features")
    integer(metadata["block_size"], f"block size for {image}")
    if not isinstance(metadata["created"], str) or not metadata["created"]:
        raise PlanError(f"stock EROFS metadata for {image} has an invalid created value")
    return metadata


def validate_manifest(manifest):
    with tempfile.TemporaryDirectory(prefix="p2-repack-manifest-") as temporary:
        path = Path(temporary) / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        Repack(argparse.Namespace(manifest=str(path), apply=False, replace=False, layout=None))


def generate_manifest(dump, work_root, output_root, config_dir, selected, layout_value=None, tool=None, file_tool=None, dump_erofs=None, timestamp=None):
    dump = require_directory(absolute(dump))
    work_root = require_directory(absolute(work_root))
    output_root = absolute(output_root)
    config_dir = require_directory(absolute(config_dir or dump / "config"))
    if not disjoint(work_root, output_root) or not disjoint(dump, output_root):
        raise PlanError("output_root must be disjoint from work_root and the stock dump")
    if not isinstance(selected, (list, tuple)) or not selected:
        raise PlanError("select at least one edited partition")
    if len(set(selected)) != len(selected) or any(item not in PARTITION_NAMES for item in selected):
        raise PlanError("edited partitions must be unique product, system, system_ext, or vendor names")
    if timestamp is not None:
        integer(timestamp, "timestamp")
    tool = tool_path(tool or os.environ.get("IMG"), "tool")
    file_tool = tool_path(file_tool or os.environ.get("FILE_TOOL") or "file", "file_tool")
    dump_erofs = tool_path(dump_erofs or os.environ.get("DUMP_EROFS") or "dump.erofs", "dump_erofs")
    report = load_report(dump)
    partitions, order = report_partitions(report)
    inventory = load_inventory(dump)
    populated = {partition for partition, item in partitions.items() if item["size"] > 0}
    if set(inventory) != populated:
        raise PlanError("stock image inventory does not match populated LP partitions")
    for partition, item in inventory.items():
        if partitions[partition]["size"] != item["size"]:
            raise PlanError(f"LP and image inventory sizes differ for {partition}")
    layout = load_layout(dump, work_root, layout_value)
    selected_stock = [f"{item}_a" for item in selected]
    for base, partition in zip(selected, selected_stock):
        if partition not in partitions or partitions[partition]["size"] <= 0:
            raise PlanError(f"selected partition {partition} is not populated in the stock LP layout")
        layout.partition(base)
    selected_set = set(selected_stock)
    partition_entries = []
    block_sizes = set()
    for base in PARTITION_NAMES:
        if base not in selected:
            continue
        partition = f"{base}_a"
        metadata = stock_metadata(inventory[partition]["image"], file_tool, dump_erofs)
        block_sizes.add(integer(metadata["block_size"], f"EROFS block size for {partition}"))
        layout_item = layout.partition(base)
        fs_config = require_regular_file(config_dir / f"{base}_fs_config")
        file_contexts = require_regular_file(config_dir / f"{base}_file_contexts")
        if fs_config.resolve() == file_contexts.resolve():
            raise PlanError(f"fs_config and file_contexts must differ for {base}")
        partition_timestamp = timestamp if timestamp is not None else timestamp_from_created(metadata["created"])
        slot_size = partitions[partition]["size"]
        partition_entries.append({
            "name": partition,
            "mount": layout_item.mount,
            "tree": layout_item.tree,
            "fs_config": str(fs_config),
            "file_contexts": str(file_contexts),
            "output": str(output_root / f"{partition}.img"),
            "uuid": metadata["dump_uuid"],
            "slot_size": slot_size,
            "max_size": slot_size,
            "expected": {key: metadata[key] for key in REQUIRED_METADATA},
            "timestamp": partition_timestamp,
        })
    if len(block_sizes) != 1:
        raise PlanError("selected stock partitions do not share one EROFS block size")
    base_images = []
    base_names = set()
    for partition in order:
        if partition in selected_set or partitions[partition]["size"] == 0:
            continue
        base_names.add(partition)
        base_images.append({
            "name": partition,
            "image": str(inventory[partition]["image"]),
            "size": partitions[partition]["size"],
        })
    super_partitions = []
    for partition in order:
        item = partitions[partition]
        if partition in selected_set or partition in base_names:
            super_partitions.append({"name": partition, "group": item["group"], "source": partition})
        else:
            if item["size"] != 0:
                raise PlanError(f"populated partition {partition} has no image source")
            super_partitions.append({"name": partition, "group": item["group"], "size": 0})
    groups = []
    group_names = set()
    for group in report["groups"]:
        if not isinstance(group, dict):
            raise PlanError("each stock group must be an object")
        group_name = name(group.get("name"), "stock group")
        if group_name in group_names:
            raise PlanError(f"duplicate stock group: {group_name}")
        group_names.add(group_name)
        groups.append({"name": group_name, "size": integer(group.get("maximum_size"), f"size for group {group_name}", allow_zero=True)})
    metadata_fields = report["metadata"]
    block_device = report["block_device"]
    super_device = report["super_device"]
    device_size = integer(super_device.get("total_size"), "super device size")
    if integer(block_device.get("size"), "block device size") != device_size:
        raise PlanError("stock block device and super device sizes differ")
    if integer(super_device.get("used_size"), "super used size", allow_zero=True) != sum(item["size"] for item in partitions.values()):
        raise PlanError("stock used size does not match partition sizes")
    header_flags = metadata_fields.get("header_flags")
    if not isinstance(header_flags, str) or not header_flags:
        raise PlanError("stock metadata header flags are missing")
    manifest = {
        "work_root": str(work_root),
        "layout": layout.as_dict(),
        "output_root": str(output_root),
        "tool": str(tool),
        "file_tool": str(file_tool),
        "dump_erofs": str(dump_erofs),
        "block_size": block_sizes.pop(),
        "command_timeout": 3600,
        "erofs": {
            "compress": None,
            "compress_level": None,
            "compress_level_option": None,
            "timestamp": None,
            "extra_args": [],
        },
        "partitions": partition_entries,
        "base_images": base_images,
        "super": {
            "output": str(output_root / "super.img"),
            "device_size": device_size,
            "metadata_size": integer(metadata_fields.get("max_size"), "metadata maximum size"),
            "slots": integer(metadata_fields.get("slot_count"), "metadata slot count"),
            "alignment": integer(block_device.get("alignment"), "super alignment"),
            "block_size": integer(block_device.get("block_size"), "super block size"),
            "name": name(block_device.get("name"), "super name"),
            "virtual_ab": "virtual_ab_device" in header_flags.split(),
            "groups": groups,
            "partitions": super_partitions,
            "extra_args": [],
        },
    }
    validate_manifest(manifest)
    return manifest


def write_manifest(manifest, output, replace=False, protected_roots=()):
    output = absolute(output)
    reject_symlink_path(output)
    for root in protected_roots:
        root = absolute(root)
        try:
            output.relative_to(root)
        except ValueError:
            continue
        raise PlanError(f"manifest output cannot be inside {root}: {output}")
    if os.path.lexists(output) and not replace:
        raise PlanError(f"manifest already exists; pass --replace to overwrite it: {output}")
    write_text_atomic(output, json.dumps(manifest, indent=2, sort_keys=True) + "\n", allow_unsupported_xattrs=True)
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dump", required=True)
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--output-root", required=True)
    parser.add_argument("--config-dir")
    parser.add_argument("--layout")
    parser.add_argument("--partition", action="append", choices=PARTITION_NAMES, required=True)
    parser.add_argument("--tool", default=os.environ.get("IMG"))
    parser.add_argument("--file-tool", default=os.environ.get("FILE_TOOL") or "file")
    parser.add_argument("--dump-erofs", default=os.environ.get("DUMP_EROFS") or "dump.erofs")
    parser.add_argument("--timestamp", type=int)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    try:
        manifest = generate_manifest(
            args.dump,
            args.work_root,
            args.output_root,
            args.config_dir,
            args.partition,
            layout_value=args.layout,
            tool=args.tool,
            file_tool=args.file_tool,
            dump_erofs=args.dump_erofs,
            timestamp=args.timestamp,
        )
        output = write_manifest(manifest, args.output, args.replace, (args.dump, args.work_root))
        print(f"wrote {output}: {len(manifest['partitions'])} editable partitions, {len(manifest['base_images'])} base images")
        print("review compression and metadata before any repack apply")
        return 0
    except (PlanError, OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
