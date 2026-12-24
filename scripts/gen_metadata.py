#!/usr/bin/env python3
import argparse
import json
import os
import re
import stat
import struct
import sys
from pathlib import Path

from common import PlanError, absolute, require_directory, write_text_atomic

CONTEXT_PATTERN = re.compile(
    r"^[A-Za-z0-9_]+:[A-Za-z0-9_]+:[A-Za-z0-9_]+:s[0-9]+(?::[A-Za-z0-9_.,-]+)?$"
)
SUPPORTED_XATTRS = {"security.selinux", "security.capability"}


def normalize_mount_point(value):
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//"):
        raise PlanError(f"mount point must be an absolute POSIX path: {value!r}")
    if any(character.isspace() for character in value) or "\\" in value or "\x00" in value:
        raise PlanError(f"mount point contains unsupported characters: {value!r}")
    normalized = value.rstrip("/") or "/"
    if normalized != "/" and any(part in ("", ".", "..") for part in normalized.split("/")[1:]):
        raise PlanError(f"mount point contains an unsafe component: {value!r}")
    return normalized


def validate_name(name):
    if not name or name in (".", "..") or "\\" in name or "\x00" in name:
        raise PlanError(f"unsafe extracted filename: {name!r}")
    if any(character.isspace() for character in name):
        raise PlanError(f"whitespace in extracted filename is refused: {name!r}")
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PlanError(f"extracted filename is not valid UTF-8: {name!r}") from exc


def metadata_path(mount_point, relative):
    if not relative:
        return mount_point
    prefix = "" if mount_point == "/" else mount_point
    return f"{prefix}/{relative}"


def read_xattrs(path):
    try:
        names = os.listxattr(path, follow_symlinks=False)
    except OSError as exc:
        raise PlanError(f"cannot list xattrs for {path}: {exc}") from exc
    result = {}
    for name in names:
        try:
            result[name] = os.getxattr(path, name, follow_symlinks=False)
        except OSError as exc:
            raise PlanError(f"cannot read xattr {name!r} for {path}: {exc}") from exc
    return result


def parse_label(value, path):
    try:
        label = value.rstrip(b"\x00").decode("utf-8")
    except (AttributeError, TypeError, UnicodeDecodeError) as exc:
        raise PlanError(f"invalid SELinux xattr for {path}") from exc
    if not CONTEXT_PATTERN.fullmatch(label):
        raise PlanError(f"invalid or missing SELinux context for {path}: {label!r}")
    return label


def parse_capability(value, path):
    if len(value) != 20:
        raise PlanError(f"capability xattr for {path} is not the imgkit-representable v2 format")
    magic = struct.unpack_from("<I", value, 0)[0]
    if magic & 0xFF000000 != 0x02000000 or not magic & 0x1:
        raise PlanError(f"capability xattr for {path} has an unsupported revision or effective flag")
    permitted_low, inheritable_low, permitted_high, inheritable_high = struct.unpack_from("<4I", value, 4)
    if inheritable_low or inheritable_high:
        raise PlanError(f"capability xattr for {path} has inheritable capabilities that imgkit cannot preserve")
    mask = permitted_low | (permitted_high << 32)
    if not mask:
        raise PlanError(f"capability xattr for {path} has an empty permitted mask")
    return f"capabilities=0X{mask:X}"


def make_entry(path, relative, mount_point, xattr_reader):
    try:
        metadata = os.lstat(path)
    except OSError as exc:
        raise PlanError(f"cannot inspect extracted entry {path}: {exc}") from exc
    if not (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode) or stat.S_ISLNK(metadata.st_mode)):
        raise PlanError(f"unsupported file type in extracted tree: {path}")
    xattrs = xattr_reader(path)
    unsupported = sorted(set(xattrs) - SUPPORTED_XATTRS)
    if unsupported:
        raise PlanError(f"unsupported xattrs for {path}: {unsupported}; refusing to discard them")
    if "security.selinux" not in xattrs:
        raise PlanError(f"missing security.selinux xattr for {path}; refusing to invent a label")
    label = parse_label(xattrs["security.selinux"], path)
    capability = None
    if "security.capability" in xattrs:
        capability = parse_capability(xattrs["security.capability"], path)
    path_in_image = metadata_path(mount_point, relative)
    mode = stat.S_IMODE(metadata.st_mode)
    fs_line = f"{path_in_image} {metadata.st_uid} {metadata.st_gid} {mode:04o}"
    if capability:
        fs_line += f" {capability}"
    return {
        "path": path_in_image,
        "uid": metadata.st_uid,
        "gid": metadata.st_gid,
        "mode": mode,
        "label": label,
        "capabilities": capability,
        "fs_line": fs_line,
        "fc_line": f"{re.escape(path_in_image)} {label}",
    }


def generate_metadata(tree, mount_point, xattr_reader=None):
    root = require_directory(absolute(tree))
    mount_point = normalize_mount_point(mount_point)
    xattr_reader = xattr_reader or read_xattrs
    entries = []

    def visit(path, relative):
        entries.append(make_entry(path, relative, mount_point, xattr_reader))
        metadata = os.lstat(path)
        if not stat.S_ISDIR(metadata.st_mode):
            return
        try:
            with os.scandir(path) as scanner:
                children = sorted(scanner, key=lambda entry: entry.name)
        except OSError as exc:
            raise PlanError(f"cannot scan extracted directory {path}: {exc}") from exc
        for child in children:
            validate_name(child.name)
            child_relative = f"{relative}/{child.name}" if relative else child.name
            visit(Path(child.path), child_relative)

    visit(root, "")
    fs_text = "# Generated from extracted metadata; paths use the packer mount point.\n"
    fc_text = "# Generated from extracted security.selinux xattrs; exact paths only.\n"
    fs_text += "\n".join(entry["fs_line"] for entry in entries) + "\n"
    fc_text += "\n".join(entry["fc_line"] for entry in entries) + "\n"
    return fs_text, fc_text, entries


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tree")
    parser.add_argument("--mount-point", required=True)
    parser.add_argument("--fs-output", required=True)
    parser.add_argument("--fc-output", required=True)
    parser.add_argument("--report-output")
    args = parser.parse_args()
    try:
        fs_output = absolute(args.fs_output)
        fc_output = absolute(args.fc_output)
        if fs_output == fc_output:
            raise PlanError("fs_output and fc_output must be different files")
        fs_text, fc_text, entries = generate_metadata(args.tree, args.mount_point)
        write_text_atomic(fs_output, fs_text, allow_unsupported_xattrs=True)
        write_text_atomic(fc_output, fc_text, allow_unsupported_xattrs=True)
        if args.report_output:
            report = [
                {key: value for key, value in entry.items() if key not in ("fs_line", "fc_line")}
                for entry in entries
            ]
            write_text_atomic(
                absolute(args.report_output),
                json.dumps(report, indent=2, sort_keys=True) + "\n",
                allow_unsupported_xattrs=True,
            )
        print(f"generated {len(entries)} exact fs_config and file_contexts entries")
        return 0
    except (PlanError, OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
