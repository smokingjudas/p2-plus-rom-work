#!/usr/bin/env python3
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import PurePosixPath

from common import (
    PlanError,
    absolute,
    apply_fs_metadata,
    backup_file,
    copy_file_atomic,
    disjoint,
    load_json,
    read_text_file,
    require_directory,
    require_executable,
    require_regular_file,
    reject_symlink_path,
    resolve_under,
    safe_relative,
    sha256_file,
)
from layout import join_android, layout_from_manifest, layout_request
from metadata import (
    add_fc_entry,
    add_fs_entry,
    fc_covers_path,
    join_prefix,
    load_fc,
    load_fs,
    remove_fc_path,
    remove_fs_path,
    save_fc,
    save_fs,
    validate_label,
)


def normalized_relative(value):
    return safe_relative(value).as_posix()


def paths_overlap(first, second):
    first_path = PurePosixPath(first)
    second_path = PurePosixPath(second)
    return first_path == second_path or first_path in second_path.parents or second_path in first_path.parents


def required_install_paths(destination):
    path = PurePosixPath(destination)
    if len(path.parts) < 2 or path.parts[0] not in ("app", "priv-app"):
        raise PlanError(f"install destination must be below app/ or priv-app/: {destination}")
    result = {destination}
    parent = path.parent
    while parent != PurePosixPath(".") and parent != PurePosixPath(path.parts[0]):
        result.add(parent.as_posix())
        parent = parent.parent
    return result


def parse_mode(value, field):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0o7777:
        raise PlanError(f"{field} must be an integer mode")
    return value


def parse_owner(value, field):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PlanError(f"{field} must be a non-negative integer")
    return value


class Debloat:
    def __init__(self, args):
        self.args = args
        self.manifest = load_json(args.manifest)
        self.work_root = absolute(args.work_root)
        self.backup_root = absolute(args.backup_root)
        if not disjoint(self.work_root, self.backup_root):
            raise PlanError("backup directory must be disjoint from the work tree")
        product_value = self.manifest.get("product_tree", "product")
        _layout_value, layout_requested = layout_request(self.manifest, getattr(args, "layout", None))
        self.layout = None
        if layout_requested or (isinstance(product_value, str) and product_value.startswith("/")):
            self.layout = layout_from_manifest(self.work_root, self.manifest, getattr(args, "layout", None))
        if self.layout is not None:
            self.product_tree = self.layout.resolve(product_value)
        else:
            product_relative = normalized_relative(product_value)
            self.product_tree = resolve_under(self.work_root, product_relative)
        require_directory(self.product_tree)
        self.fs_config = absolute(self.manifest.get("fs_config"))
        self.fc_config = absolute(self.manifest.get("file_contexts"))
        require_regular_file(self.fs_config)
        require_regular_file(self.fc_config)
        if self.fs_config.resolve() == self.fc_config.resolve():
            raise PlanError("fs_config and file_contexts must be different files")
        if not disjoint(self.product_tree, self.fs_config) or not disjoint(self.product_tree, self.fc_config):
            raise PlanError("metadata configs must be outside the product tree")
        android_root_mode = self.layout is not None and isinstance(product_value, str) and product_value.startswith("/")
        prefix_fields = ("fs_prefix", "fc_prefix")
        if android_root_mode and any(field in self.manifest for field in prefix_fields) and not all(field in self.manifest for field in prefix_fields):
            raise PlanError("fs_prefix and fc_prefix must be provided together in explicit metadata mode")
        self.derive_metadata = android_root_mode and not any(field in self.manifest for field in prefix_fields)
        self.product_android = self.layout.android_path(self.product_tree) if self.derive_metadata else None
        self.fs_prefix = self.manifest.get("fs_prefix", "product/")
        self.fc_prefix = self.manifest.get("fc_prefix", "/product")
        if not self.derive_metadata and (not isinstance(self.fs_prefix, str) or not self.fs_prefix or not isinstance(self.fc_prefix, str) or not self.fc_prefix):
            raise PlanError("fs_prefix and fc_prefix must be non-empty strings")
        self.allow_regex_coverage = self.manifest.get("allow_regex_coverage", False)
        self.allow_unsupported_xattrs = self.manifest.get("allow_unsupported_xattrs", False)
        if not isinstance(self.allow_regex_coverage, bool) or not isinstance(self.allow_unsupported_xattrs, bool):
            raise PlanError("allow_regex_coverage and allow_unsupported_xattrs must be boolean")
        self.removals = self.parse_removals(self.manifest.get("remove", []))
        self.installs = self.parse_installs(self.manifest.get("install", []))
        self.aapt = self.manifest.get("aapt")
        if self.installs and not self.aapt:
            raise PlanError("aapt is required when install entries are present")
        if self.aapt:
            self.aapt = require_executable(absolute(self.aapt))
        self.plan = None

    def parse_removals(self, values):
        if not isinstance(values, list):
            raise PlanError("remove must be an array")
        result = []
        seen = set()
        for item in values:
            if not isinstance(item, dict):
                raise PlanError("each remove entry must be an object")
            relative = normalized_relative(item.get("path"))
            parts = PurePosixPath(relative).parts
            if len(parts) != 2 or parts[0] not in ("app", "priv-app"):
                raise PlanError(f"remove path must be a direct child of app/ or priv-app/: {relative}")
            if relative in seen:
                raise PlanError(f"duplicate remove path: {relative}")
            seen.add(relative)
            target = resolve_under(self.product_tree, relative)
            result.append({"path": relative, "target": target, "package": item.get("package")})
        return result

    def parse_installs(self, values):
        if not isinstance(values, list):
            raise PlanError("install must be an array")
        result = []
        destinations = set()
        for item in values:
            if not isinstance(item, dict):
                raise PlanError("each install entry must be an object")
            source_value = item.get("source")
            if not isinstance(source_value, str) or not source_value.startswith("/"):
                raise PlanError("install source must be an absolute path")
            source = require_regular_file(source_value)
            expected_hash = item.get("sha256")
            if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_hash):
                raise PlanError(f"install source requires a SHA-256: {source}")
            if sha256_file(source) != expected_hash.lower():
                raise PlanError(f"SHA-256 mismatch for {source}")
            destination = normalized_relative(item.get("destination"))
            if destination in destinations:
                raise PlanError(f"duplicate install destination: {destination}")
            for other in destinations:
                if paths_overlap(destination, other):
                    raise PlanError(f"overlapping install destinations: {destination} and {other}")
            destinations.add(destination)
            for removal in self.removals:
                if paths_overlap(destination, removal["path"]):
                    raise PlanError(f"install destination overlaps removal: {destination} and {removal['path']}")
            required = required_install_paths(destination)
            package = item.get("package")
            if not isinstance(package, str) or not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+", package):
                raise PlanError(f"invalid APK package name: {package!r}")
            uid = parse_owner(item.get("uid"), "uid")
            gid = parse_owner(item.get("gid"), "gid")
            mode = parse_mode(item.get("mode", 0o644), "mode")
            directory_mode = parse_mode(item.get("directory_mode", 0o755), "directory_mode")
            label = item.get("label")
            validate_label(label)
            target = resolve_under(self.product_tree, destination)
            if target.exists():
                require_regular_file(target)
                if sha256_file(target) != expected_hash.lower():
                    raise PlanError(f"refusing to overwrite different APK: {target}")
            result.append({
                "source": source,
                "sha256": expected_hash.lower(),
                "destination": destination,
                "target": target,
                "required": required,
                "package": package,
                "uid": uid,
                "gid": gid,
                "mode": mode,
                "directory_mode": directory_mode,
                "label": label,
            })
        return result

    def verify_apks(self):
        for item in self.installs:
            try:
                result = subprocess.run(
                    [str(self.aapt), "dump", "badging", str(item["source"])],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise PlanError(f"aapt timed out for {item['source']}") from exc
            if result.returncode != 0:
                raise PlanError(f"aapt failed for {item['source']}: {result.stderr.strip()}")
            match = re.search(r"(?m)^package: name='([^']+)'", result.stdout)
            if not match or match.group(1) != item["package"]:
                raise PlanError(f"APK package mismatch for {item['source']}: expected {item['package']}")

    def metadata_plan(self):
        fs_lines, fs_entries = load_fs(self.fs_config)
        fc_lines, fc_entries = load_fc(self.fc_config)
        original_fs = list(fs_lines)
        original_fc = list(fc_lines)
        fs_paths = {}
        fc_paths = {}

        def paths_for(relative):
            if self.derive_metadata:
                return self.layout.metadata_paths(join_android(self.product_android, relative), fs_entries)
            return join_prefix(self.fs_prefix, relative), join_prefix(self.fc_prefix, relative)

        removed_fs = 0
        removed_fc = 0
        for removal in self.removals:
            relative = removal["path"]
            fs_path, fc_path = paths_for(relative)
            fs_paths[relative] = fs_path
            fc_paths[relative] = fc_path
            removed_fs += remove_fs_path(fs_lines, fs_entries, fs_path)
            removed_fc += remove_fc_path(fc_lines, fc_entries, fc_path)

        required = {}
        for item in self.installs:
            for relative in item["required"]:
                if relative in required:
                    previous = required[relative]
                    previous_signature = (previous["uid"], previous["gid"], previous["directory_mode"], previous["label"])
                    current_signature = (item["uid"], item["gid"], item["directory_mode"], item["label"])
                    if previous_signature != current_signature:
                        raise PlanError(f"conflicting metadata requirements for shared path {relative}")
                else:
                    required[relative] = item
        for relative in sorted(required, key=lambda value: (len(PurePosixPath(value).parts), value)):
            item = required[relative]
            is_destination = relative == item["destination"]
            mode = item["mode"] if is_destination else item["directory_mode"]
            fs_path, fc_path = paths_for(relative)
            fs_paths[relative] = fs_path
            fc_paths[relative] = fc_path
            add_fs_entry(fs_lines, fs_entries, fs_path, item["uid"], item["gid"], mode)
            add_fc_entry(fc_lines, fc_entries, fc_path, item["label"], self.allow_regex_coverage)

        for item in self.installs:
            top = PurePosixPath(item["destination"]).parts[0]
            if top not in fs_paths:
                fs_top, fc_top = paths_for(top)
                fs_paths[top] = fs_top
                fc_paths[top] = fc_top
            fs_top = fs_paths[top]
            fc_top = fc_paths[top]
            if not any(entry[0].rstrip("/") == fs_top.rstrip("/") for entry in fs_entries):
                raise PlanError(f"top-level fs_config entry is required: {fs_top}")
            if not fc_covers_path(fc_entries, fc_top):
                raise PlanError(f"top-level file_contexts coverage is required: {fc_top}")

        fs_by_path = {entry[0]: " ".join(entry) for entry in fs_entries}
        self.plan = {
            "fs_lines": fs_lines,
            "fc_lines": fc_lines,
            "original_fs": original_fs,
            "original_fc": original_fc,
            "fs_by_path": fs_by_path,
            "fs_paths": fs_paths,
            "fc_paths": fc_paths,
            "removed_fs": removed_fs,
            "removed_fc": removed_fc,
            "required": required,
        }
        print(f"metadata plan: remove fs={removed_fs} fc={removed_fc}; install paths={len(required)}")

    def preflight(self):
        self.verify_apks()
        for item in self.installs:
            top = PurePosixPath(item["destination"]).parts[0]
            require_directory(resolve_under(self.product_tree, top))
        self.metadata_plan()
        for removal in self.removals:
            print(f"remove: {removal['target']}" if removal["target"].exists() else f"already absent: {removal['target']}")
        for item in self.installs:
            print(f"install: {item['source']} -> {item['target']} package={item['package']}")
        if not self.args.apply:
            print("Dry run only; pass --apply to make these changes.")

    def move_to_backup(self, removal):
        target = removal["target"]
        if not target.exists():
            print(f"already absent: {target}")
            return
        destination = resolve_under(self.backup_root, "product_tree/" + removal["path"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            raise PlanError(f"backup destination already exists: {destination}")
        shutil.move(str(target), str(destination))
        print(f"backed up: {target} -> {destination}")

    def apply(self):
        if read_text_file(self.fs_config).splitlines() != self.plan["original_fs"] or read_text_file(self.fc_config).splitlines() != self.plan["original_fc"]:
            raise PlanError("metadata configs changed during the plan; refusing to overwrite them")
        reject_symlink_path(self.backup_root)
        self.backup_root.mkdir(parents=True, exist_ok=True)
        if self.plan["fs_lines"] != self.plan["original_fs"]:
            backup_file(self.fs_config, self.backup_root, "configs/fs_config", self.allow_unsupported_xattrs)
        if self.plan["fc_lines"] != self.plan["original_fc"]:
            backup_file(self.fc_config, self.backup_root, "configs/file_contexts", self.allow_unsupported_xattrs)
        for removal in self.removals:
            self.move_to_backup(removal)
        for item in self.installs:
            item["target"].parent.mkdir(parents=True, exist_ok=True)
            if not item["target"].exists():
                if sha256_file(item["source"]) != item["sha256"]:
                    raise PlanError(f"source changed after preflight: {item['source']}")
                fs_path = self.plan["fs_paths"][item["destination"]]
                copy_file_atomic(item["source"], item["target"], [self.plan["fs_by_path"][fs_path]], self.allow_unsupported_xattrs)
                print(f"installed: {item['target']}")
            else:
                print(f"identical APK already present: {item['target']}")
        if self.plan["fs_lines"] != self.plan["original_fs"]:
            save_fs(self.fs_config, self.plan["fs_lines"], self.allow_unsupported_xattrs)
        if self.plan["fc_lines"] != self.plan["original_fc"]:
            save_fc(self.fc_config, self.plan["fc_lines"], self.allow_unsupported_xattrs)
        for relative in sorted(self.plan["required"]):
            target = resolve_under(self.product_tree, relative)
            fs_path = self.plan["fs_paths"][relative]
            apply_fs_metadata(target, [self.plan["fs_by_path"][fs_path]])
        print(json.dumps({
            "removed": [item["path"] for item in self.removals],
            "installed": [item["destination"] for item in self.installs],
            "metadata_fs_entries": len(self.plan["fs_lines"]),
            "metadata_fc_entries": len(self.plan["fc_lines"]),
        }, sort_keys=True))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--backup-root", required=True)
    parser.add_argument("--layout", help="layout JSON file, or auto/flat/nested/sar")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        debloat = Debloat(args)
        debloat.preflight()
        if args.apply:
            debloat.apply()
    except (PlanError, OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
