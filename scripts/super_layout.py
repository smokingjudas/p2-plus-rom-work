#!/usr/bin/env python3
import argparse
import json
import re
import sys
from pathlib import Path

from common import PlanError, absolute, load_json, read_text_file, write_text_atomic

LP_SECTOR_SIZE = 512


def integer(value, field, allow_missing=False):
    if value is None and allow_missing:
        return 0
    if isinstance(value, bool):
        raise PlanError(f"{field} must be an integer")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        result = int(value)
    else:
        raise PlanError(f"{field} must be a decimal integer, got {value!r}")
    if result < 0:
        raise PlanError(f"{field} cannot be negative")
    return result


def name(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        raise PlanError(f"{field} has an invalid name: {value!r}")
    return value


def parse_json_layout(data):
    if not isinstance(data, dict):
        raise PlanError("lpdumps JSON root must be an object")
    partitions = []
    for item in data.get("partitions", []):
        if not isinstance(item, dict):
            raise PlanError("each JSON partition must be an object")
        partitions.append({
            "name": name(item.get("name"), "partition"),
            "group": name(item.get("group_name"), "partition group"),
            "size": integer(item.get("size"), "partition size", allow_missing=True),
            "size_reported": "size" in item,
            "is_dynamic": item.get("is_dynamic"),
        })
    groups = []
    for item in data.get("groups", []):
        if not isinstance(item, dict):
            raise PlanError("each JSON group must be an object")
        groups.append({
            "name": name(item.get("name"), "group"),
            "maximum_size": integer(item.get("maximum_size"), "group maximum size", allow_missing=True),
        })
    block_devices = data.get("block_devices", [])
    if len(block_devices) != 1 or not isinstance(block_devices[0], dict):
        raise PlanError("expected exactly one JSON block device")
    block = block_devices[0]
    super_device = data.get("super_device")
    if not isinstance(super_device, dict):
        raise PlanError("super_device must be an object")
    return {
        "partitions": partitions,
        "groups": groups,
        "block_device": {
            "name": name(block.get("name"), "block device"),
            "size": integer(block.get("size"), "block device size"),
            "block_size": integer(block.get("block_size"), "block size"),
            "alignment": integer(block.get("alignment"), "alignment"),
        },
        "super_device": {
            "name": name(super_device.get("name"), "super device"),
            "used_size": integer(super_device.get("used_size"), "used size"),
            "total_size": integer(super_device.get("total_size"), "total size"),
        },
    }


def parse_text_layout(text):
    metadata = {}
    partitions = {}
    layout = {}
    current = None
    in_table = False
    in_layout = False
    metadata_patterns = {
        "version": r"^Metadata version:\s*(\S+)",
        "size": r"^Metadata size:\s*(\d+) bytes",
        "max_size": r"^Metadata max size:\s*(\d+) bytes",
        "slot_count": r"^Metadata slot count:\s*(\d+)",
        "header_flags": r"^Header flags:\s*(.+)$",
    }
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line == "Partition table:":
            in_table = True
            in_layout = False
            current = None
            continue
        if line == "Super partition layout:":
            in_table = False
            in_layout = True
            current = None
            continue
        if line in ("Block device table:", "Group table:"):
            in_table = False
            in_layout = False
            current = None
            continue
        matched_metadata = False
        for key, pattern in metadata_patterns.items():
            match = re.match(pattern, line)
            if match:
                metadata[key] = match.group(1)
                matched_metadata = True
                break
        if matched_metadata:
            continue
        if in_layout:
            match = re.match(r"^super:\s*(\d+)\s*\.\.\s*(\d+):\s*(\S+)\s*\((\d+)\s+sectors\)$", line)
            if match:
                start, end, partition_name, sectors = match.groups()
                layout[partition_name] = {
                    "start_sector": int(start),
                    "end_sector": int(end),
                    "sectors": int(sectors),
                }
            continue
        if not in_table:
            continue
        match = re.match(r"^Name:\s*(\S+)$", line)
        if match:
            current = {
                "name": match.group(1),
                "group": None,
                "attributes": None,
                "extents": [],
            }
            partitions[current["name"]] = current
            continue
        if current is None:
            continue
        match = re.match(r"^Group:\s*(\S+)$", line)
        if match:
            current["group"] = match.group(1)
            continue
        match = re.match(r"^Attributes:\s*(.+)$", line)
        if match:
            current["attributes"] = match.group(1).strip()
            continue
        match = re.match(r"^(\d+)\s*\.\.\s*(\d+)\s+linear\s+super\s+(\d+)$", line)
        if match:
            first, last, linear = (int(value) for value in match.groups())
            if last < first:
                raise PlanError(f"invalid extent for {current['name']}")
            current["extents"].append({"first": first, "last": last, "linear_sector": linear})
    for partition in partitions.values():
        partition["extent_sectors"] = sum(extent["last"] - extent["first"] + 1 for extent in partition["extents"])
    return {"metadata": metadata, "partitions": partitions, "layout": layout}


def analyze(json_data, text, imgkit_lines=None, strict_imgkit_list=False):
    source = parse_json_layout(json_data)
    parsed_text = parse_text_layout(text)
    errors = []
    warnings = []
    json_partitions = {item["name"]: item for item in source["partitions"]}
    text_partitions = parsed_text["partitions"]
    if len(json_partitions) != len(source["partitions"]):
        errors.append("duplicate partition names in JSON")
    if set(json_partitions) != set(text_partitions):
        errors.append("JSON and text partition name sets differ")
    for partition_name in sorted(set(json_partitions) & set(text_partitions)):
        json_part = json_partitions[partition_name]
        text_part = text_partitions[partition_name]
        if json_part["group"] != text_part["group"]:
            errors.append(f"group mismatch for {partition_name}")
        extent_bytes = text_part["extent_sectors"] * LP_SECTOR_SIZE
        if extent_bytes != json_part["size"]:
            errors.append(f"size mismatch for {partition_name}: JSON={json_part['size']} extents={extent_bytes}")
        layout = parsed_text["layout"].get(partition_name)
        if text_part["extent_sectors"] == 0:
            if layout is not None:
                errors.append(f"empty partition has a super layout extent: {partition_name}")
            continue
        if layout is None:
            errors.append(f"populated partition lacks a super layout extent: {partition_name}")
            continue
        if layout["end_sector"] - layout["start_sector"] != layout["sectors"]:
            errors.append(f"layout range/count mismatch for {partition_name}")
        if layout["sectors"] != text_part["extent_sectors"]:
            errors.append(f"layout sector count mismatch for {partition_name}")
        if text_part["extents"] and layout["start_sector"] != text_part["extents"][0]["linear_sector"]:
            errors.append(f"layout start mismatch for {partition_name}")
    populated = {item["name"] for item in source["partitions"] if item["size"] > 0}
    if set(parsed_text["layout"]) != populated:
        errors.append("super layout populated partition set differs from JSON sizes")
    total_size = sum(item["size"] for item in source["partitions"])
    if total_size != source["super_device"]["used_size"]:
        errors.append(f"partition size sum {total_size} != super used_size {source['super_device']['used_size']}")
    if source["block_device"]["size"] != source["super_device"]["total_size"]:
        errors.append("block device size != super_device total_size")
    group_totals = {group["name"]: 0 for group in source["groups"]}
    for partition in source["partitions"]:
        if partition["group"] not in group_totals:
            errors.append(f"unknown group {partition['group']} for {partition['name']}")
        else:
            group_totals[partition["group"]] += partition["size"]
    for group in source["groups"]:
        if group_totals[group["name"]] > group["maximum_size"]:
            errors.append(f"group {group['name']} exceeds maximum size")
    alignment = source["block_device"]["alignment"]
    ranges = sorted(parsed_text["layout"].values(), key=lambda item: item["start_sector"])
    previous_end = None
    for extent in ranges:
        if alignment and (extent["start_sector"] * LP_SECTOR_SIZE) % alignment:
            errors.append(f"unaligned super extent at sector {extent['start_sector']}")
        if previous_end is not None and extent["start_sector"] < previous_end:
            errors.append("overlapping super extents")
        previous_end = extent["end_sector"]
    imgkit_report = {"checked": imgkit_lines is not None, "listed": [], "missing_populated": [], "unexpected": []}
    if imgkit_lines is not None:
        listed = {line.strip() for line in imgkit_lines if line.strip() and not line.lstrip().startswith("[INFO]")}
        imgkit_report["listed"] = sorted(listed)
        imgkit_report["missing_populated"] = sorted(populated - listed)
        imgkit_report["unexpected"] = sorted(listed - set(json_partitions))
        if imgkit_report["missing_populated"]:
            warnings.append("imgkit_scuti listing omits populated partitions: " + ", ".join(imgkit_report["missing_populated"]))
        if strict_imgkit_list and imgkit_report["missing_populated"]:
            errors.append("imgkit_scuti listing is incomplete under --strict-imgkit-list")
    return {
        "status": "error" if errors else "ok",
        "metadata": parsed_text["metadata"],
        "block_device": source["block_device"],
        "super_device": source["super_device"],
        "groups": source["groups"],
        "group_totals": group_totals,
        "partitions": source["partitions"],
        "text_partitions": text_partitions,
        "super_layout": parsed_text["layout"],
        "partition_size_sum": total_size,
        "imgkit_list": imgkit_report,
        "warnings": warnings,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", required=True)
    parser.add_argument("--text", required=True)
    parser.add_argument("--imgkit-list")
    parser.add_argument("--output")
    parser.add_argument("--strict-imgkit-list", action="store_true")
    args = parser.parse_args()
    try:
        json_data = load_json(absolute(args.json))
        text = read_text_file(absolute(args.text))
        imgkit_lines = read_text_file(absolute(args.imgkit_list)).splitlines() if args.imgkit_list else None
        report = analyze(json_data, text, imgkit_lines, args.strict_imgkit_list)
        rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if args.output:
            write_text_atomic(absolute(args.output), rendered, allow_unsupported_xattrs=True)
        else:
            print(rendered, end="")
        return 1 if report["errors"] else 0
    except (PlanError, OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
