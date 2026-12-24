#!/usr/bin/env python3
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from common import (
    PlanError,
    absolute,
    disjoint,
    load_json,
    require_directory,
    require_executable,
    require_regular_file,
    reject_symlink_path,
    resolve_under,
    safe_relative,
    under,
)
from image_info import ALLOWED_EXPECTED, UUID_PATTERN, compare_expected, inspect_image
from layout import PARTITION_NAMES, layout_from_manifest, layout_request, normalize_android_path


NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
REQUIRED_EROFS_EXPECTED = {"file_uuid", "dump_uuid", "block_size", "features", "created"}
EROFS_FORBIDDEN_ARGS = {"-o", "--output", "-s", "--source", "-m", "--mount", "--fs-config", "--file-contexts", "--uuid", "-b", "--block-size"}
SUPER_FORBIDDEN_ARGS = {"-o", "--output", "-d", "--device-size", "--metadata-size", "--slots", "-n", "--name", "-a", "--alignment", "-b", "--block-size", "-g", "-p", "-i"}


def positive_int(value, field, allow_zero=False):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or (value == 0 and not allow_zero):
        raise PlanError(f"{field} must be {'a non-negative' if allow_zero else 'a positive'} integer")
    return value


def string_list(value, field):
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise PlanError(f"{field} must be an array of non-empty strings")
    if len(set(value)) != len(value):
        raise PlanError(f"{field} contains duplicates")
    return value


def validate_extra_args(value, field, forbidden):
    values = string_list(value, field)
    for argument in values:
        if argument in forbidden or any(argument.startswith(option + "=") for option in forbidden if option.startswith("--")):
            raise PlanError(f"{field} may not override critical option {argument!r}")
    return values


def tool_path(value, field):
    if not isinstance(value, str) or not value:
        raise PlanError(f"{field} must be a non-empty string")
    if value.startswith("/"):
        path = absolute(value)
    else:
        resolved = shutil.which(value)
        if resolved is None:
            raise PlanError(f"{field} was not found on PATH: {value}")
        path = absolute(resolved)
    return require_executable(path)


def validate_expected(expected, field, erofs, block_size=None):
    if not isinstance(expected, dict) or not expected:
        raise PlanError(f"{field} expected metadata must be a non-empty object")
    unknown = set(expected) - ALLOWED_EXPECTED
    if unknown:
        raise PlanError(f"{field} has unknown expected metadata fields: {sorted(unknown)}")
    if erofs:
        missing = REQUIRED_EROFS_EXPECTED - set(expected)
        if missing:
            raise PlanError(f"{field} expected metadata is missing {sorted(missing)}")
    for key in ("file_uuid", "dump_uuid"):
        if key in expected and (not isinstance(expected[key], str) or not UUID_PATTERN.fullmatch(expected[key])):
            raise PlanError(f"{field} {key} must be a UUID string")
    if "features" in expected:
        string_list(expected["features"], f"{field} features")
    if "created" in expected and not isinstance(expected["created"], str):
        raise PlanError(f"{field} created must be a string")
    for key in ("block_size", "blocks", "root_nid", "inode_count", "lz4_max_distance", "sb_size"):
        if key in expected:
            positive_int(expected[key], f"{field} {key}", allow_zero=True)
    if "magic" in expected and (not isinstance(expected["magic"], str) or not re.fullmatch(r"0x[0-9A-Fa-f]+", expected["magic"])):
        raise PlanError(f"{field} magic must be a hexadecimal string")
    if erofs and expected.get("block_size") != block_size:
        raise PlanError(f"{field} expected block_size must equal the pack block size {block_size}")


class Repack:
    requires_compress_level_option = True

    def __init__(self, args):
        self.args = args
        self.manifest = load_json(args.manifest)
        self.work_root = absolute(self.manifest.get("work_root"))
        require_directory(self.work_root)
        _layout_value, layout_requested = layout_request(self.manifest, getattr(self.args, "layout", None))
        self.layout = layout_from_manifest(self.work_root, self.manifest, getattr(self.args, "layout", None)) if layout_requested else None
        self.output_root = absolute(self.manifest.get("output_root"))
        if not disjoint(self.work_root, self.output_root):
            raise PlanError("work_root and output_root must be disjoint")
        self.tool = tool_path(getattr(args, "img", None) or self.manifest.get("tool"), "tool")
        self.file_tool = tool_path(self.manifest.get("file_tool", "file"), "file_tool")
        self.dump_erofs = tool_path(self.manifest.get("dump_erofs", "dump.erofs"), "dump_erofs")
        self.block_size = positive_int(self.manifest.get("block_size"), "block_size")
        self.command_timeout = positive_int(self.manifest.get("command_timeout", 3600), "command_timeout")
        erofs = self.manifest.get("erofs", {})
        if not isinstance(erofs, dict):
            raise PlanError("erofs must be an object")
        self.compress = erofs.get("compress")
        if self.compress is not None and (not isinstance(self.compress, str) or not self.compress):
            raise PlanError("erofs.compress must be a non-empty string or null")
        self.compress_level = erofs.get("compress_level")
        if self.compress_level is not None:
            positive_int(self.compress_level, "erofs.compress_level", allow_zero=True)
        self.compress_level_option = erofs.get("compress_level_option")
        if self.compress_level is not None and self.requires_compress_level_option and not self.compress_level_option:
            raise PlanError("compress_level_option is required when compress_level is set")
        if self.compress_level_option is not None and (not isinstance(self.compress_level_option, str) or not self.compress_level_option.startswith("-")):
            raise PlanError("compress_level_option must be a command-line option")
        if self.compress_level_option in EROFS_FORBIDDEN_ARGS:
            raise PlanError("compress_level_option may not override a critical option")
        self.timestamp = erofs.get("timestamp")
        if self.timestamp is not None:
            positive_int(self.timestamp, "erofs.timestamp", allow_zero=True)
        self.extra_args = validate_extra_args(erofs.get("extra_args", []), "erofs.extra_args", EROFS_FORBIDDEN_ARGS)
        self.partitions = self.parse_partitions(self.manifest.get("partitions", []))
        self.base_images = self.parse_base_images(self.manifest.get("base_images", []))
        self.erofs_names = {item["name"] for item in self.partitions}
        self.names = self.erofs_names | {item["name"] for item in self.base_images}
        if len(self.names) != len(self.partitions) + len(self.base_images):
            raise PlanError("partition and base image names must be unique")
        self.super_spec = self.parse_super(self.manifest.get("super"))
        self.super_output = absolute(self.super_spec["output"])
        under(self.output_root, self.super_output)
        output_paths = [item["output"] for item in self.partitions] + [self.super_output]
        if len({str(path) for path in output_paths}) != len(output_paths):
            raise PlanError("output paths must be unique")
        output_resolved = self.output_root.resolve()
        for item in self.base_images:
            image_resolved = item["image"].resolve()
            if image_resolved == output_resolved or output_resolved in image_resolved.parents:
                raise PlanError(f"base image cannot be inside output_root: {item['image']}")
        self.validate_group_sizes()

    def layout_partition(self, name):
        if self.layout is None:
            return None
        base_name = name[:-2] if name.endswith(("_a", "_b")) else name
        if base_name not in PARTITION_NAMES:
            return None
        return self.layout.partition(base_name)

    def parse_partitions(self, values):
        if not isinstance(values, list):
            raise PlanError("partitions must be an array")
        result = []
        seen = set()
        for item in values:
            if not isinstance(item, dict):
                raise PlanError("each partition must be an object")
            name = item.get("name")
            if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name) or name in seen:
                raise PlanError(f"invalid or duplicate partition name: {name!r}")
            seen.add(name)
            layout_item = self.layout_partition(name)
            if layout_item is not None:
                if "tree" in item and safe_relative(item.get("tree")).as_posix() != layout_item.tree:
                    raise PlanError(f"tree for {name} does not match the declared layout: {layout_item.tree}")
                if "mount" in item and normalize_android_path(item.get("mount"), f"mount point for {name}") != layout_item.mount:
                    raise PlanError(f"mount for {name} does not match the declared layout: {layout_item.mount}")
                mount = layout_item.mount
                tree_relative = layout_item.tree
            else:
                mount = normalize_android_path(item.get("mount"), f"mount point for {name}")
                if "tree" not in item:
                    raise PlanError(f"tree is required for {name} without a matching layout entry")
                tree_relative = safe_relative(item.get("tree")).as_posix()
            tree = resolve_under(self.work_root, tree_relative)
            require_directory(tree)
            fs_config = require_regular_file(absolute(item.get("fs_config")))
            fc_config = require_regular_file(absolute(item.get("file_contexts")))
            if fs_config.resolve() == fc_config.resolve():
                raise PlanError(f"fs_config and file_contexts must be different files for {name}")
            if not disjoint(tree, fs_config) or not disjoint(tree, fc_config):
                raise PlanError(f"metadata configs must be outside the source tree for {name}")
            output_resolved = self.output_root.resolve()
            for config in (fs_config, fc_config):
                config_resolved = config.resolve()
                if config_resolved == output_resolved or output_resolved in config_resolved.parents:
                    raise PlanError(f"metadata config cannot be inside output_root: {config}")
            output = absolute(item.get("output"))
            under(self.output_root, output)
            if output.resolve() == self.output_root.resolve():
                raise PlanError(f"output cannot equal output_root: {output}")
            reject_symlink_path(output)
            uuid = item.get("uuid")
            if not isinstance(uuid, str) or not UUID_PATTERN.fullmatch(uuid):
                raise PlanError(f"invalid UUID for {name}")
            slot_size = positive_int(item.get("slot_size"), f"{name} slot_size")
            max_size = positive_int(item.get("max_size", slot_size), f"{name} max_size")
            if max_size > slot_size:
                raise PlanError(f"{name} max_size cannot exceed slot_size")
            expected = item.get("expected")
            validate_expected(expected, name, erofs=True, block_size=self.block_size)
            timestamp = item.get("timestamp", self.timestamp)
            if timestamp is not None:
                positive_int(timestamp, f"{name} timestamp", allow_zero=True)
            result.append({
                "name": name,
                "mount": mount,
                "tree": tree,
                "fs_config": fs_config,
                "file_contexts": fc_config,
                "output": output,
                "uuid": uuid,
                "slot_size": slot_size,
                "max_size": max_size,
                "expected": expected,
                "extra_args": validate_extra_args(item.get("extra_args", []), f"{name} extra_args", EROFS_FORBIDDEN_ARGS),
                "timestamp": timestamp,
            })
        return result

    def parse_base_images(self, values):
        if not isinstance(values, list):
            raise PlanError("base_images must be an array")
        result = []
        seen = set()
        for item in values:
            if not isinstance(item, dict):
                raise PlanError("each base image must be an object")
            name = item.get("name")
            if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name) or name in seen:
                raise PlanError(f"invalid or duplicate base image name: {name!r}")
            seen.add(name)
            image = require_regular_file(absolute(item.get("image")))
            size = positive_int(item.get("size"), f"{name} size")
            if image.stat().st_size > size:
                raise PlanError(f"base image is larger than its slot: {image}")
            expected = item.get("expected", {})
            if expected:
                validate_expected(expected, name, erofs=False)
            result.append({"name": name, "image": image, "size": size, "expected": expected})
        return result

    def parse_super(self, value):
        if not isinstance(value, dict):
            raise PlanError("super must be an object")
        output = absolute(value.get("output"))
        under(self.output_root, output)
        if output.resolve() == self.output_root.resolve():
            raise PlanError(f"super output cannot equal output_root: {output}")
        reject_symlink_path(output)
        device_size = positive_int(value.get("device_size"), "super.device_size")
        metadata_size = positive_int(value.get("metadata_size"), "super.metadata_size")
        slots = positive_int(value.get("slots"), "super.slots")
        alignment = positive_int(value.get("alignment"), "super.alignment")
        block_size = positive_int(value.get("block_size"), "super.block_size")
        name = value.get("name", "super")
        if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
            raise PlanError("super.name is invalid")
        virtual_ab = value.get("virtual_ab", False)
        if not isinstance(virtual_ab, bool):
            raise PlanError("super.virtual_ab must be boolean")
        groups_value = value.get("groups")
        if not isinstance(groups_value, list) or not groups_value:
            raise PlanError("super.groups must be a non-empty array")
        groups = {}
        for group in groups_value:
            if not isinstance(group, dict):
                raise PlanError("each super group must be an object")
            group_name = group.get("name")
            if not isinstance(group_name, str) or not NAME_PATTERN.fullmatch(group_name) or group_name in groups:
                raise PlanError(f"invalid or duplicate group name: {group_name!r}")
            groups[group_name] = positive_int(group.get("size"), f"group {group_name} size", allow_zero=True)
        partitions_value = value.get("partitions")
        if not isinstance(partitions_value, list) or not partitions_value:
            raise PlanError("super.partitions must be a non-empty array")
        partitions = []
        seen = set()
        for part in partitions_value:
            if not isinstance(part, dict):
                raise PlanError("each super partition must be an object")
            part_name = part.get("name")
            if not isinstance(part_name, str) or not NAME_PATTERN.fullmatch(part_name) or part_name in seen:
                raise PlanError(f"invalid or duplicate super partition name: {part_name!r}")
            seen.add(part_name)
            group = part.get("group")
            if group not in groups:
                raise PlanError(f"unknown group for super partition {part_name}: {group!r}")
            if part.get("readonly", True) is not True:
                raise PlanError(f"only readonly super partitions are supported: {part_name}")
            source = part.get("source")
            if source is not None:
                if source not in self.names:
                    raise PlanError(f"unknown source for super partition {part_name}: {source}")
                if "size" in part:
                    raise PlanError(f"source-backed super partition cannot override size: {part_name}")
                size = None
            else:
                size = positive_int(part.get("size"), f"{part_name} size", allow_zero=True)
                if size > 0:
                    raise PlanError(f"partition without a source must have size 0: {part_name}")
            partitions.append({"name": part_name, "group": group, "source": source, "size": size})
        expected_listing = value.get("expected_listing")
        if expected_listing is not None:
            expected_listing = string_list(expected_listing, "super.expected_listing")
            unknown = set(expected_listing) - seen
            if unknown:
                raise PlanError(f"super.expected_listing contains unknown partitions: {sorted(unknown)}")
        return {
            "output": output,
            "device_size": device_size,
            "metadata_size": metadata_size,
            "slots": slots,
            "alignment": alignment,
            "block_size": block_size,
            "name": name,
            "virtual_ab": virtual_ab,
            "groups": groups,
            "partitions": partitions,
            "expected_listing": expected_listing,
            "extra_args": validate_extra_args(value.get("extra_args", []), "super.extra_args", SUPER_FORBIDDEN_ARGS),
        }

    def source_for(self, name):
        for item in self.partitions:
            if item["name"] == name:
                return item
        for item in self.base_images:
            if item["name"] == name:
                return item
        raise PlanError(f"unknown source: {name}")

    def slot_size(self, part):
        if part["source"] is None:
            return part["size"]
        return self.source_for(part["source"])["slot_size" if part["source"] in self.erofs_names else "size"]

    def validate_group_sizes(self):
        totals = {name: 0 for name in self.super_spec["groups"]}
        for part in self.super_spec["partitions"]:
            totals[part["group"]] += self.slot_size(part)
        for group, total in totals.items():
            if total > self.super_spec["groups"][group]:
                raise PlanError(f"group {group} slot total {total} exceeds group size {self.super_spec['groups'][group]}")
            print(f"group {group}: planned slots {total} <= {self.super_spec['groups'][group]}")

    def erofs_command(self, item, output):
        command = [
            str(self.tool), "pack", "--type", "erofs",
            "-s", str(item["tree"]),
            "-o", str(output),
            "-m", item["mount"],
            "--fs-config", str(item["fs_config"]),
            "--file-contexts", str(item["file_contexts"]),
            "-b", str(self.block_size),
            "--uuid", item["uuid"],
        ]
        if self.compress:
            command += ["--compress", self.compress]
        if item["timestamp"] is not None:
            command += ["--timestamp", str(item["timestamp"])]
        if self.compress_level is not None:
            command += [self.compress_level_option, str(self.compress_level)]
        command += self.extra_args + item["extra_args"]
        return command

    def super_command(self, output, image_overrides=None):
        image_overrides = image_overrides or {}
        spec = self.super_spec
        command = [
            str(self.tool), "pack", "--type", "super",
            "-o", str(output),
            "-d", str(spec["device_size"]),
            "--metadata-size", str(spec["metadata_size"]),
            "--slots", str(spec["slots"]),
            "-n", spec["name"],
            "-a", str(spec["alignment"]),
            "-b", str(spec["block_size"]),
        ]
        if spec["virtual_ab"]:
            command.append("--virtual-ab")
        for group, size in spec["groups"].items():
            if group == "default" and size == 0:
                continue
            command += ["-g", f"{group}:{size}"]
        for part in spec["partitions"]:
            command += ["-p", f"{part['name']}:readonly:{self.slot_size(part)}:{part['group']}"]
            if part["source"] is not None:
                source = self.source_for(part["source"])
                default_image = source["output"] if "output" in source else source["image"]
                image = image_overrides.get(part["source"], default_image)
                command += ["-i", f"{part['name']}={image}"]
        command += spec["extra_args"]
        return command

    def run_command(self, command):
        print("+ " + shlex.join(str(part) for part in command))
        try:
            result = subprocess.run(
                [str(part) for part in command],
                capture_output=True,
                text=True,
                check=False,
                timeout=self.command_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise PlanError(f"command timed out: {command[0]}") from exc
        if result.returncode != 0:
            raise PlanError(f"command failed ({result.returncode}): {command[0]}\n{result.stdout}\n{result.stderr}")
        return result

    def check_output(self, path):
        reject_symlink_path(path)
        if path.exists() or path.is_symlink():
            require_regular_file(path)
            if not self.args.replace:
                raise PlanError(f"output exists; pass --replace to replace it: {path}")

    def preflight(self):
        for item in self.base_images:
            actual = inspect_image(item["image"], str(self.file_tool), str(self.dump_erofs))
            if item["expected"]:
                compare_expected(actual, item["expected"])
        for item in self.partitions:
            self.check_output(item["output"])
            print("plan erofs: " + shlex.join(self.erofs_command(item, item["output"])))
        self.check_output(self.super_output)
        print("plan super: " + shlex.join(self.super_command(self.super_output)))
        if not self.args.apply:
            print("Dry run only; pass --apply to pack and inspect images.")

    def apply(self):
        reject_symlink_path(self.output_root)
        self.output_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".p2-repack-", dir=self.output_root) as temporary_name:
            temporary = Path(temporary_name)
            staged = {}
            for item in self.partitions:
                staged_path = temporary / (item["name"] + ".img")
                self.run_command(self.erofs_command(item, staged_path))
                actual = inspect_image(staged_path, str(self.file_tool), str(self.dump_erofs))
                compare_expected(actual, item["expected"])
                actual_size = staged_path.stat().st_size
                if actual_size > item["max_size"]:
                    raise PlanError(f"packed {item['name']} is {actual_size} bytes, above max_size {item['max_size']}")
                if actual_size > item["slot_size"]:
                    raise PlanError(f"packed {item['name']} does not fit slot_size {item['slot_size']}")
                staged[item["name"]] = staged_path
                print(f"verified {item['name']}: {actual_size} bytes <= {item['max_size']}")
            staged_super = temporary / "super.img"
            overrides = {name: path for name, path in staged.items()}
            self.run_command(self.super_command(staged_super, overrides))
            require_regular_file(staged_super)
            listing = self.run_command([str(self.tool), "unpack", "--list", "-i", str(staged_super)])
            expected_names = set(self.super_spec["expected_listing"] or [])
            listed_names = {line.strip() for line in listing.stdout.splitlines() if line.strip() and not line.lstrip().startswith("[INFO]")}
            missing = expected_names - listed_names
            if missing:
                raise PlanError(f"super listing is missing expected partitions: {sorted(missing)}")
            if not expected_names:
                print("super listing recorded; expected_listing is not set, so listing omissions are not fatal")
            for item in self.partitions:
                self.check_output(item["output"])
                reject_symlink_path(item["output"])
                item["output"].parent.mkdir(parents=True, exist_ok=True)
                reject_symlink_path(item["output"])
                os.replace(staged[item["name"]], item["output"])
            self.check_output(self.super_output)
            reject_symlink_path(self.super_output)
            self.super_output.parent.mkdir(parents=True, exist_ok=True)
            reject_symlink_path(self.super_output)
            os.replace(staged_super, self.super_output)
        print(json.dumps({
            "images": [{"name": item["name"], "output": str(item["output"]), "slot_size": item["slot_size"]} for item in self.partitions],
            "super": str(self.super_output),
            "super_listing": sorted(listed_names),
        }, sort_keys=True))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--layout", help="layout JSON file, or auto/flat/nested/sar")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    if args.replace and not args.apply:
        print("error: --replace requires --apply", file=sys.stderr)
        return 1
    try:
        repack = Repack(args)
        repack.preflight()
        if args.apply:
            repack.apply()
    except (PlanError, OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
