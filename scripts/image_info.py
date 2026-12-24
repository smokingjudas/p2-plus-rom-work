#!/usr/bin/env python3
import argparse
import json
import re
import subprocess
import sys

from common import PlanError, require_regular_file


UUID_PATTERN = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
ALLOWED_EXPECTED = {
    "file_uuid",
    "dump_uuid",
    "created",
    "block_size",
    "blocks",
    "root_nid",
    "inode_count",
    "features",
    "lz4_max_distance",
    "sb_size",
    "magic",
}


def run_tool(command, timeout=60):
    try:
        result = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise PlanError(f"{command[0]} timed out for {command[-1]}") from exc
    except OSError as exc:
        raise PlanError(f"cannot run {command[0]}: {exc}") from exc
    if result.returncode != 0:
        raise PlanError(f"{command[0]} failed for {command[-1]}: {result.stdout.strip()}")
    return result.stdout


def parse_file_uuid(output):
    match = re.search(rf"\buuid=({UUID_PATTERN.pattern})", output, re.I)
    if not match:
        raise PlanError(f"file output has no EROFS UUID: {output.strip()!r}")
    return match.group(1)


def parse_dump_superblock(output):
    result = {}
    patterns = {
        "dump_uuid": r"^Filesystem UUID:\s*(\S+)\s*$",
        "created": r"^Filesystem created:\s*(.+?)\s*$",
        "block_size": r"^Filesystem blocksize:\s*(\d+)\s*$",
        "blocks": r"^Filesystem blocks:\s*(\d+)\s*$",
        "root_nid": r"^Filesystem root nid:\s*(\d+)\s*$",
        "inode_count": r"^Filesystem inode count:\s*(\d+)\s*$",
        "lz4_max_distance": r"^Filesystem lz4_max_distance:\s*(\d+)\s*$",
        "sb_size": r"^Filesystem sb_size:\s*(\d+)\s*$",
        "magic": r"^Filesystem magic number:\s*(0x[0-9A-Fa-f]+)\s*$",
    }
    integer_fields = {"block_size", "blocks", "root_nid", "inode_count", "lz4_max_distance", "sb_size"}
    for key, pattern in patterns.items():
        match = re.search(pattern, output, re.M | re.I)
        if match:
            value = match.group(1)
            result[key] = int(value) if key in integer_fields else value
    features = re.search(r"^Filesystem features:\s*(.+?)\s*$", output, re.M | re.I)
    if features:
        result["features"] = features.group(1).split()
    if "dump_uuid" not in result:
        raise PlanError(f"dump.erofs output has no filesystem UUID: {output.strip()!r}")
    return result


def inspect_image(image, file_tool="file", dump_erofs="dump.erofs"):
    image = require_regular_file(image)
    file_output = run_tool([file_tool, "-b", str(image)])
    dump_output = run_tool([dump_erofs, "-s", str(image)])
    result = {"image": str(image), "file_uuid": parse_file_uuid(file_output)}
    result.update(parse_dump_superblock(dump_output))
    return result


def normalized(value, key):
    if key == "features" and isinstance(value, list):
        return sorted(value)
    if key in ("file_uuid", "dump_uuid") and isinstance(value, str):
        return value.lower()
    if key == "created" and isinstance(value, str):
        return " ".join(value.split())
    if key == "magic" and isinstance(value, str):
        return value.lower()
    return value


def compare_expected(actual, expected):
    if not isinstance(expected, dict) or not expected:
        raise PlanError("expected image metadata must be a non-empty object")
    unknown = set(expected) - ALLOWED_EXPECTED
    if unknown:
        raise PlanError(f"unknown expected metadata fields: {sorted(unknown)}")
    mismatches = []
    for key, wanted in expected.items():
        if key not in actual:
            mismatches.append(f"{key}: missing from inspection")
            continue
        if normalized(actual[key], key) != normalized(wanted, key):
            mismatches.append(f"{key}: expected {wanted!r}, got {actual[key]!r}")
    if mismatches:
        raise PlanError("image metadata mismatch: " + "; ".join(mismatches))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file-tool", default="file")
    parser.add_argument("--dump-erofs", default="dump.erofs")
    parser.add_argument("--allow-errors", action="store_true")
    parser.add_argument("images", nargs="+")
    args = parser.parse_args()
    failed = False
    for image in args.images:
        try:
            result = inspect_image(image, args.file_tool, args.dump_erofs)
        except (PlanError, OSError) as exc:
            failed = True
            result = {"image": image, "error": str(exc)}
        print(json.dumps(result, sort_keys=True))
    return 1 if failed and not args.allow_errors else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PlanError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
