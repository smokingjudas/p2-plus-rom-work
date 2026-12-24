#!/usr/bin/env python3
import argparse
import json
import re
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
    save_fc,
    save_fs,
    validate_label,
)


def normalized_relative(value):
    return safe_relative(value).as_posix()


def required_paths(destination):
    path = PurePosixPath(destination)
    result = {destination}
    parent = path.parent
    while parent != PurePosixPath("."):
        result.add(parent.as_posix())
        parent = parent.parent
    return result


def paths_overlap(first, second):
    first_path = PurePosixPath(first)
    second_path = PurePosixPath(second)
    return first_path == second_path or first_path in second_path.parents or second_path in first_path.parents


def parse_mode(value, field):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0o7777:
        raise PlanError(f"{field} must be an integer mode")
    return value


def parse_owner(value, field):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PlanError(f"{field} must be a non-negative integer")
    return value


class Installer:
    def __init__(self, args):
        self.args = args
        self.manifest = load_json(args.manifest)
        self.work_root = absolute(args.work_root)
        self.backup_root = absolute(args.backup_root)
        if not disjoint(self.work_root, self.backup_root):
            raise PlanError("backup directory must be disjoint from the work tree")
        root_value = self.manifest.get("root")
        _layout_value, layout_requested = layout_request(self.manifest, getattr(args, "layout", None))
        self.layout = None
        if layout_requested or (isinstance(root_value, str) and root_value.startswith("/")):
            self.layout = layout_from_manifest(self.work_root, self.manifest, getattr(args, "layout", None))
        if self.layout is not None:
            self.root = self.layout.resolve(root_value)
        else:
            root_relative = normalized_relative(root_value)
            self.root = resolve_under(self.work_root, root_relative)
        require_directory(self.root)
        self.fs_config = absolute(self.manifest.get("fs_config"))
        self.fc_config = absolute(self.manifest.get("file_contexts"))
        require_regular_file(self.fs_config)
        require_regular_file(self.fc_config)
        if self.fs_config.resolve() == self.fc_config.resolve():
            raise PlanError("fs_config and file_contexts must be different files")
        if not disjoint(self.root, self.fs_config) or not disjoint(self.root, self.fc_config):
            raise PlanError("metadata configs must be outside the installation root")
        self.root_value = root_value
        metadata_fields = ("fs_prefix", "fc_prefix", "root_fs_path", "root_fc_path")
        android_root_mode = self.layout is not None and isinstance(root_value, str) and root_value.startswith("/")
        if android_root_mode and any(field in self.manifest for field in metadata_fields) and not all(field in self.manifest for field in metadata_fields):
            raise PlanError("explicit metadata mode requires fs_prefix, fc_prefix, root_fs_path, and root_fc_path together")
        self.derive_metadata = android_root_mode and not any(field in self.manifest for field in metadata_fields)
        self.fs_prefix = self.manifest.get("fs_prefix", "system/system/")
        self.fc_prefix = self.manifest.get("fc_prefix", "/system")
        self.root_fs_path = self.manifest.get("root_fs_path")
        self.root_fc_path = self.manifest.get("root_fc_path")
        if not self.derive_metadata:
            if not isinstance(self.fs_prefix, str) or not self.fs_prefix or not isinstance(self.fc_prefix, str) or not self.fc_prefix:
                raise PlanError("fs_prefix and fc_prefix must be non-empty strings")
            if not isinstance(self.root_fs_path, str) or not self.root_fs_path or self.root_fs_path.startswith("/"):
                raise PlanError("root_fs_path must be a non-empty relative fs_config path")
            safe_relative(self.root_fs_path)
            if not isinstance(self.root_fc_path, str) or not self.root_fc_path.startswith("/") or any(character.isspace() for character in self.root_fc_path) or ".." in self.root_fc_path.split("/"):
                raise PlanError("root_fc_path must be an absolute literal file_contexts path")
        self.root_android = self.layout.android_path(self.root) if self.derive_metadata else None
        self.allow_regex_coverage = self.manifest.get("allow_regex_coverage", False)
        self.allow_unsupported_xattrs = self.manifest.get("allow_unsupported_xattrs", False)
        if not isinstance(self.allow_regex_coverage, bool) or not isinstance(self.allow_unsupported_xattrs, bool):
            raise PlanError("allow_regex_coverage and allow_unsupported_xattrs must be boolean")
        self.files = self.parse_files(self.manifest.get("files", []))
        self.plan = None

    def parse_files(self, values):
        if not isinstance(values, list) or not values:
            raise PlanError("files must be a non-empty array")
        result = []
        destinations = set()
        for item in values:
            if not isinstance(item, dict):
                raise PlanError("each file entry must be an object")
            source_value = item.get("source")
            if not isinstance(source_value, str) or not source_value.startswith("/"):
                raise PlanError("file source must be an absolute path")
            source = require_regular_file(source_value)
            expected_hash = item.get("sha256")
            if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_hash):
                raise PlanError(f"file source requires a SHA-256: {source}")
            if sha256_file(source) != expected_hash.lower():
                raise PlanError(f"SHA-256 mismatch for {source}")
            destination = normalized_relative(item.get("destination"))
            if destination in destinations:
                raise PlanError(f"duplicate destination: {destination}")
            for other in destinations:
                if paths_overlap(destination, other):
                    raise PlanError(f"overlapping destinations: {destination} and {other}")
            destinations.add(destination)
            target = resolve_under(self.root, destination)
            replace = item.get("replace", False)
            if not isinstance(replace, bool):
                raise PlanError(f"replace must be boolean for {destination}")
            expected_existing = item.get("expected_existing_sha256")
            if expected_existing is not None and (
                not isinstance(expected_existing, str)
                or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_existing)
            ):
                raise PlanError(f"expected_existing_sha256 must be a SHA-256 or null for {destination}")
            expected_existing = expected_existing.lower() if expected_existing else None
            existing_hash = None
            if target.exists():
                require_regular_file(target)
                existing_hash = sha256_file(target)
                if existing_hash != expected_hash.lower() and not replace:
                    raise PlanError(f"refusing to overwrite different file: {target}")
                if existing_hash != expected_hash.lower() and (
                    expected_existing is None or existing_hash != expected_existing
                ):
                    raise PlanError(f"refusing to replace unverified file: {target}")
            elif expected_existing is not None:
                raise PlanError(f"expected existing file is absent: {target}")
            uid = parse_owner(item.get("uid"), "uid")
            gid = parse_owner(item.get("gid"), "gid")
            mode = parse_mode(item.get("mode", 0o644), "mode")
            directory_mode = parse_mode(item.get("directory_mode", 0o755), "directory_mode")
            label = item.get("label")
            validate_label(label)
            result.append({
                "source": source,
                "sha256": expected_hash.lower(),
                "destination": destination,
                "target": target,
                "required": required_paths(destination),
                "replace": replace,
                "expected_existing_sha256": expected_existing,
                "existing_sha256": existing_hash,
                "uid": uid,
                "gid": gid,
                "mode": mode,
                "directory_mode": directory_mode,
                "label": label,
            })
        return result

    def metadata_plan(self):
        fs_lines, fs_entries = load_fs(self.fs_config)
        fc_lines, fc_entries = load_fc(self.fc_config)
        original_fs = list(fs_lines)
        original_fc = list(fc_lines)
        required = {}
        for item in self.files:
            for relative in item["required"]:
                if relative in required:
                    previous = required[relative]
                    previous_signature = (previous["uid"], previous["gid"], previous["directory_mode"], previous["label"])
                    current_signature = (item["uid"], item["gid"], item["directory_mode"], item["label"])
                    if previous_signature != current_signature:
                        raise PlanError(f"conflicting metadata requirements for shared path {relative}")
                else:
                    required[relative] = item
        fs_paths = {}
        fc_paths = {}
        if self.derive_metadata:
            self.root_fs_path, self.root_fc_path = self.layout.metadata_paths(self.root_android, fs_entries)
        for relative in sorted(required, key=lambda value: (len(PurePosixPath(value).parts), value)):
            item = required[relative]
            is_destination = relative == item["destination"]
            mode = item["mode"] if is_destination else item["directory_mode"]
            if self.derive_metadata:
                android_path = join_android(self.root_android, relative)
                fs_path, fc_path = self.layout.metadata_paths(android_path, fs_entries)
            else:
                fs_path = join_prefix(self.fs_prefix, relative)
                fc_path = join_prefix(self.fc_prefix, relative)
            fs_paths[relative] = fs_path
            fc_paths[relative] = fc_path
            add_fs_entry(fs_lines, fs_entries, fs_path, item["uid"], item["gid"], mode)
            add_fc_entry(fc_lines, fc_entries, fc_path, item["label"], self.allow_regex_coverage)
        if not any(entry[0].rstrip("/") == self.root_fs_path.rstrip("/") for entry in fs_entries):
            raise PlanError(f"installation root fs_config entry is required: {self.root_fs_path}")
        if not fc_covers_path(fc_entries, self.root_fc_path):
            raise PlanError(f"installation root file_contexts coverage is required: {self.root_fc_path}")
        fs_by_path = {entry[0]: " ".join(entry) for entry in fs_entries}
        self.plan = {
            "fs_lines": fs_lines,
            "fc_lines": fc_lines,
            "original_fs": original_fs,
            "original_fc": original_fc,
            "fs_by_path": fs_by_path,
            "fs_paths": fs_paths,
            "fc_paths": fc_paths,
            "required": required,
        }
        print(f"metadata plan: install paths={len(required)}")

    def preflight(self):
        self.metadata_plan()
        for item in self.files:
            action = "replace" if item["existing_sha256"] not in (None, item["sha256"]) else "install"
            print(f"{action}: {item['source']} -> {item['target']} sha256={item['sha256']}")
        if not self.args.apply:
            print("Dry run only; pass --apply to make these changes.")

    def apply(self):
        if read_text_file(self.fs_config).splitlines() != self.plan["original_fs"] or read_text_file(self.fc_config).splitlines() != self.plan["original_fc"]:
            raise PlanError("metadata configs changed during the plan; refusing to overwrite them")
        reject_symlink_path(self.backup_root)
        self.backup_root.mkdir(parents=True, exist_ok=True)
        if self.plan["fs_lines"] != self.plan["original_fs"]:
            backup_file(self.fs_config, self.backup_root, "configs/fs_config", self.allow_unsupported_xattrs)
        if self.plan["fc_lines"] != self.plan["original_fc"]:
            backup_file(self.fc_config, self.backup_root, "configs/file_contexts", self.allow_unsupported_xattrs)
        replaced = []
        for item in self.files:
            if sha256_file(item["source"]) != item["sha256"]:
                raise PlanError(f"source changed after preflight: {item['source']}")
            target = item["target"]
            current_hash = sha256_file(target) if target.exists() else None
            if current_hash != item["existing_sha256"]:
                raise PlanError(f"target changed after preflight: {target}")
            item["target"].parent.mkdir(parents=True, exist_ok=True)
            if current_hash is None:
                fs_path = self.plan["fs_paths"][item["destination"]]
                copy_file_atomic(item["source"], target, [self.plan["fs_by_path"][fs_path]], self.allow_unsupported_xattrs)
                print(f"installed: {target}")
            elif current_hash == item["sha256"]:
                print(f"identical file already present: {target}")
            else:
                if not item["replace"]:
                    raise PlanError(f"refusing to overwrite different file: {target}")
                backup_file(target, self.backup_root, "root/" + item["destination"], self.allow_unsupported_xattrs)
                fs_path = self.plan["fs_paths"][item["destination"]]
                copy_file_atomic(item["source"], target, [self.plan["fs_by_path"][fs_path]], self.allow_unsupported_xattrs)
                replaced.append(item["destination"])
                print(f"replaced: {target}; backup={self.backup_root / 'root' / item['destination']}")
        if self.plan["fs_lines"] != self.plan["original_fs"]:
            save_fs(self.fs_config, self.plan["fs_lines"], self.allow_unsupported_xattrs)
        if self.plan["fc_lines"] != self.plan["original_fc"]:
            save_fc(self.fc_config, self.plan["fc_lines"], self.allow_unsupported_xattrs)
        for relative in sorted(self.plan["required"]):
            target = resolve_under(self.root, relative)
            fs_path = self.plan["fs_paths"][relative]
            apply_fs_metadata(target, [self.plan["fs_by_path"][fs_path]])
        print(json.dumps({
            "installed": [item["destination"] for item in self.files],
            "replaced": replaced,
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
        installer = Installer(args)
        installer.preflight()
        if args.apply:
            installer.apply()
    except (PlanError, OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
