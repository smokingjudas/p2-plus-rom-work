from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from common import PlanError, absolute, load_json, reject_symlink_path, require_directory, require_regular_file, resolve_under, safe_relative, write_text_atomic


PARTITION_NAMES = ("product", "system", "system_ext", "vendor")
LAYOUT_KINDS = ("flat", "nested", "sar", "explicit")
SAR_ROOT_MARKERS = (
    "init",
    "init.environ.rc",
    "default.prop",
    "fstab",
    "first_stage_ramdisk",
    "second_stage_resources",
    "linkerconfig",
    "bootstrap-apex",
    "metadata",
    "postinstall",
    "vendor_dlkm",
    "system_dlkm",
    "odm_dlkm",
)
SYSTEM_CONTENT_MARKERS = ("etc", "bin", "build.prop", "app", "priv-app", "framework")


def normalize_android_path(value, field="Android path"):
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//"):
        raise PlanError(f"{field} must be an absolute POSIX path: {value!r}")
    if "\\" in value or "\x00" in value or any(character.isspace() for character in value):
        raise PlanError(f"{field} contains unsupported characters: {value!r}")
    raw_parts = value.split("/")[1:]
    if raw_parts and raw_parts[-1] == "":
        raw_parts = raw_parts[:-1]
    if any(part in ("", ".", "..") for part in raw_parts):
        raise PlanError(f"{field} contains an unsafe component: {value!r}")
    return "/" + "/".join(raw_parts) if raw_parts else "/"


def join_android(root, relative=""):
    root = normalize_android_path(root, "Android root")
    if not relative:
        return root
    relative = str(safe_relative(relative))
    return normalize_android_path(("" if root == "/" else root) + "/" + relative)


def _lexists(path):
    return os.path.lexists(str(path))


def _real_directory(path):
    return path.is_dir() and not path.is_symlink()


def _has_content(path):
    return _real_directory(path) and any(True for _child in path.iterdir())


def _classify_system_tree(system_root):
    nested = system_root / "system"
    markers = [name for name in SAR_ROOT_MARKERS if _lexists(system_root / name)]
    nested_content = _real_directory(nested) and any(
        _lexists(nested / name) for name in SYSTEM_CONTENT_MARKERS
    )
    root_content = any(_lexists(system_root / name) for name in ("etc", "build.prop"))
    if markers and _real_directory(nested):
        if not nested_content:
            raise PlanError(f"SAR system tree has no recognizable nested system content: {nested}")
        return "sar"
    if markers:
        raise PlanError(f"SAR root markers exist but nested system directory is missing: {system_root}")
    if _real_directory(nested) and nested_content and not root_content:
        return "nested"
    if not _lexists(nested) and root_content:
        return "flat"
    raise PlanError(
        f"ambiguous system extraction layout: {system_root}; provide an explicit layout JSON"
    )


def _partition_from_value(work_root, name, value):
    if not isinstance(value, dict):
        raise PlanError(f"layout partition {name} must be an object")
    tree = safe_relative(value.get("tree")).as_posix()
    mount = normalize_android_path(value.get("mount"), f"{name} mount")
    android_root = normalize_android_path(value.get("android_root", mount), f"{name} android_root")
    return PartitionLayout(name=name, tree=tree, mount=mount, android_root=android_root)


@dataclass(frozen=True)
class PartitionLayout:
    name: str
    tree: str
    mount: str
    android_root: str

    def as_dict(self):
        return {
            "tree": self.tree,
            "mount": self.mount,
            "android_root": self.android_root,
        }


@dataclass(frozen=True)
class WorkspaceLayout:
    work_root: Path
    kind: str
    partitions: tuple[PartitionLayout, ...]

    def __post_init__(self):
        object.__setattr__(self, "work_root", require_directory(self.work_root))
        if self.kind not in LAYOUT_KINDS:
            raise PlanError(f"unknown layout kind: {self.kind}")
        names = [item.name for item in self.partitions]
        if set(names) != set(PARTITION_NAMES) or len(names) != len(PARTITION_NAMES):
            raise PlanError(f"layout must contain exactly: {', '.join(PARTITION_NAMES)}")
        roots = []
        for item in self.partitions:
            root = resolve_under(self.work_root, item.tree)
            require_directory(root)
            roots.append((item.name, root))
        for index, (first_name, first_root) in enumerate(roots):
            for second_name, second_root in roots[index + 1:]:
                if first_root == second_root or first_root in second_root.parents or second_root in first_root.parents:
                    raise PlanError(
                        f"overlapping partition trees are refused: {first_name}={first_root}, {second_name}={second_root}"
                    )

    def partition(self, name):
        for item in self.partitions:
            if item.name == name:
                return item
        raise PlanError(f"unknown layout partition: {name}")

    def partition_for_android(self, value):
        path = normalize_android_path(value)
        matches = []
        for item in self.partitions:
            root = item.android_root
            if root == "/":
                relative = path.lstrip("/")
            elif path == root:
                relative = ""
            elif path.startswith(root + "/"):
                relative = path[len(root) + 1:]
            else:
                continue
            matches.append((len(root), item, relative))
        if not matches:
            raise PlanError(f"Android path is outside the extracted partitions: {path}")
        longest = max(match[0] for match in matches)
        selected = [match for match in matches if match[0] == longest]
        if len(selected) != 1:
            names = ", ".join(match[1].name for match in selected)
            raise PlanError(f"ambiguous Android path {path}: matching partitions: {names}")
        _length, item, relative = selected[0]
        return path, item, relative

    def resolve_android(self, value):
        path, item, relative = self.partition_for_android(value)
        tree = item.tree if not relative else f"{item.tree}/{relative}"
        return resolve_under(self.work_root, tree)

    def metadata_paths(self, value, fs_entries=None):
        path, item, relative = self.partition_for_android(value)
        absolute_fs = join_android(item.mount, relative)
        candidates = [absolute_fs]
        if absolute_fs != "/":
            candidates.append(absolute_fs.lstrip("/"))
        fs_entries = fs_entries or []
        exact = [
            candidate for candidate in candidates
            if any(entry[0].rstrip("/") == candidate.rstrip("/") for entry in fs_entries)
        ]
        if len(exact) == 1:
            fs_path = exact[0]
        elif len(exact) > 1:
            raise PlanError(f"ambiguous fs_config path style for {path}")
        else:
            styles = {
                entry[0].startswith("/")
                for entry in fs_entries
                if entry and entry[0] != "/"
            }
            if len(styles) > 1:
                raise PlanError(f"mixed fs_config path styles; cannot infer paths for {path}")
            fs_path = absolute_fs if not styles or styles == {True} else absolute_fs.lstrip("/")
        return fs_path, path

    def resolve(self, value):
        if not isinstance(value, str) or not value:
            raise PlanError(f"path must be a non-empty string: {value!r}")
        if value.startswith("/"):
            return self.resolve_android(value)
        relative = safe_relative(value)
        try:
            return resolve_under(self.work_root, relative)
        except PlanError as error:
            return self._resolve_sar_alias(relative, error)

    def _resolve_sar_alias(self, relative, original_error):
        if self.kind != "sar" or not relative.parts or relative.parts[0] != "system":
            raise original_error
        parts = relative.parts
        current = self.work_root
        link = None
        link_index = -1
        for index, part in enumerate(parts):
            current = current / part
            if current.is_symlink():
                link = current
                link_index = index
                break
        if link is None or link_index == len(parts) - 1:
            raise original_error
        system = self.partition("system")
        if system.mount != "/" or system.android_root != "/":
            raise original_error
        try:
            raw_target = os.readlink(link)
            if "\\" in raw_target or "\x00" in raw_target or any(character.isspace() for character in raw_target):
                raise original_error
            parent_android = join_android(system.mount, "/".join(parts[1:link_index]))
            if raw_target.startswith("/"):
                target_android = normalize_android_path(raw_target, "SAR symlink target")
            else:
                target_android = join_android(parent_android, raw_target)
            intended_android = "/" + "/".join(parts[:link_index + 1])
            if target_android != intended_android:
                raise original_error
            target = self.resolve_android(target_android)
            require_directory(target)
            candidate = self.resolve_android("/" + relative.as_posix())
        except (OSError, RuntimeError, ValueError, PlanError):
            raise original_error
        if candidate != target.joinpath(*parts[link_index + 1:]):
            raise original_error
        if candidate == absolute(self.work_root / relative):
            raise original_error
        require_regular_file(candidate)
        return candidate

    def workspace_relative(self, path):
        target = absolute(path)
        reject_symlink_path(target)
        try:
            return target.relative_to(self.work_root).as_posix()
        except ValueError as exc:
            raise PlanError(f"path is outside work root {self.work_root}: {target}") from exc

    def android_path(self, path):
        target = absolute(path)
        reject_symlink_path(target)
        relative = self.workspace_relative(target)
        matches = []
        for item in self.partitions:
            root = resolve_under(self.work_root, item.tree)
            try:
                child = target.relative_to(root)
            except ValueError:
                continue
            child_relative = "" if child == Path(".") else child.as_posix()
            matches.append((len(root.parts), item, child_relative))
        if not matches:
            raise PlanError(f"extracted path is outside the declared partition trees: {relative}")
        longest = max(match[0] for match in matches)
        selected = [match for match in matches if match[0] == longest]
        if len(selected) != 1:
            raise PlanError(f"ambiguous extracted path: {relative}")
        _length, item, child_relative = selected[0]
        return join_android(item.android_root, child_relative)

    def pack_entries(self):
        return [(item.name, item.tree, item.mount) for item in self.partitions]

    def as_dict(self):
        return {
            "version": 1,
            "kind": self.kind,
            "partitions": {item.name: item.as_dict() for item in self.partitions},
        }

    def write(self, output):
        write_text_atomic(output, json.dumps(self.as_dict(), indent=2, sort_keys=True) + "\n")


def _detect_partitions(work_root, kind):
    system_root = require_directory(work_root / "system")
    result = {}
    for name in PARTITION_NAMES:
        if name == "system":
            if kind == "sar":
                result[name] = PartitionLayout(name, "system", "/", "/")
            elif kind == "nested":
                result[name] = PartitionLayout(name, "system/system", "/system", "/system")
            else:
                result[name] = PartitionLayout(name, "system", "/system", "/system")
            continue
        direct = work_root / name
        nested = system_root / name
        if _real_directory(direct):
            if _real_directory(nested) and _has_content(nested):
                raise PlanError(
                    f"ambiguous {name} extraction: both {direct} and {system_root / name} contain content; "
                    "provide an explicit layout JSON"
                )
            result[name] = PartitionLayout(name, name, f"/{name}", f"/{name}")
        elif _real_directory(nested):
            raise PlanError(
                f"{name} content is nested below the SAR system tree: {nested}; "
                "provide an explicit layout JSON"
            )
        else:
            raise PlanError(f"extracted partition directory is missing: {direct}")
    return tuple(result[name] for name in PARTITION_NAMES)


def detect_layout(work_root, expected=None):
    root = require_directory(absolute(work_root))
    kind = _classify_system_tree(root / "system")
    if expected is not None and expected != "auto" and kind != expected:
        raise PlanError(f"detected {kind} layout, expected {expected}: {root}")
    return WorkspaceLayout(root, kind, _detect_partitions(root, kind))


def parse_layout(work_root, value):
    root = require_directory(absolute(work_root))
    if value is None or value == "auto":
        return detect_layout(root)
    if isinstance(value, str) and value in LAYOUT_KINDS:
        if value == "explicit":
            raise PlanError("explicit layout requires a JSON object or file")
        return detect_layout(root, expected=value)
    if isinstance(value, str):
        value = load_json(absolute(value))
    if not isinstance(value, dict):
        raise PlanError("layout must be an object or a JSON file path")
    if "partitions" not in value or not isinstance(value["partitions"], dict):
        raise PlanError("layout JSON requires a partitions object")
    kind = value.get("kind", "explicit")
    if kind not in LAYOUT_KINDS:
        raise PlanError(f"unknown layout kind: {kind}")
    partitions = []
    for name in PARTITION_NAMES:
        if name not in value["partitions"]:
            raise PlanError(f"layout JSON is missing partition {name}")
        partitions.append(_partition_from_value(root, name, value["partitions"][name]))
    return WorkspaceLayout(root, kind, tuple(partitions))


def layout_request(manifest, cli_value=None):
    if cli_value is not None:
        return cli_value, True
    if "layout" in manifest:
        return manifest["layout"], True
    value = os.environ.get("P2_WORK_LAYOUT")
    return value, bool(value)


def layout_from_manifest(work_root, manifest, cli_value=None):
    value, requested = layout_request(manifest, cli_value)
    return parse_layout(work_root, value if requested else None)


def main():
    import argparse
    import sys

    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--layout")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        layout = parse_layout(args.work_root, args.layout)
        layout.write(args.output)
        print(json.dumps(layout.as_dict(), indent=2, sort_keys=True))
        return 0
    except (PlanError, OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
