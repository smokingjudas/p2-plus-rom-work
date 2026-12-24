#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import stat
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from apk_audit import audit_apk, resolve_tool
from common import PlanError, absolute, require_directory, write_text_atomic


CONFIG_SUFFIXES = {".xml", ".prop", ".conf", ".cfg", ".rc", ".json", ".sh"}
CONFIG_NAMES = {"hosts", "build.prop", "default.prop"}


def relative_path(root, path):
    return path.relative_to(root).as_posix()


def is_config(path):
    name = path.name
    return (
        path.suffix.lower() in CONFIG_SUFFIXES
        or name in CONFIG_NAMES
        or name.startswith("fstab")
    )


def parse_init(text):
    services = []
    triggers = []
    current_service = None
    current_trigger = None
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.strip()
        parts = stripped.split()
        if not parts:
            continue
        if line[0].isspace():
            if current_service is not None:
                option = {"command": stripped, "line": number}
                current_service["options"].append(option)
                if parts[0] == "disabled":
                    current_service["disabled"] = True
            if current_trigger is not None and parts[0] in {"start", "stop", "setprop"}:
                current_trigger["commands"].append({"command": stripped, "line": number})
            continue
        current_service = None
        current_trigger = None
        if parts[0] == "service" and len(parts) >= 3:
            current_service = {
                "name": parts[1],
                "executable": parts[2],
                "line": number,
                "disabled": False,
                "options": [],
            }
            services.append(current_service)
        elif parts[0] == "on" and len(parts) >= 2:
            current_trigger = {
                "trigger": " ".join(parts[1:]),
                "line": number,
                "commands": [],
            }
            triggers.append(current_trigger)
    return {"services": services, "triggers": triggers}


def parse_xml(data):
    upper = data.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise PlanError("XML doctypes and entities are refused")
    root = ET.fromstring(data)
    return {"root": root.tag, "elements": sum(1 for _ in root.iter())}


def symlink_entry(root, path):
    return {"path": relative_path(root, path), "target": os.readlink(path)}


def inventory(root_value, aapt=None, apksigner=None, max_file_size=16 * 1024 * 1024):
    if isinstance(max_file_size, bool) or not isinstance(max_file_size, int) or max_file_size <= 0:
        raise PlanError("max file size must be a positive integer")
    root = require_directory(absolute(root_value))
    apks = []
    config_files = []
    symlinks = []
    errors = []
    texts = {}
    packages = set()

    for directory, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(directory)
        real_directories = []
        for name in sorted(dirnames):
            path = current / name
            if path.is_symlink():
                symlinks.append(symlink_entry(root, path))
            else:
                real_directories.append(name)
        dirnames[:] = real_directories

        for name in sorted(filenames):
            path = current / name
            relative = relative_path(root, path)
            if path.is_symlink():
                symlinks.append(symlink_entry(root, path))
                continue
            try:
                mode = path.stat().st_mode
            except OSError as exc:
                errors.append(f"{relative}: {exc}")
                continue
            if not stat.S_ISREG(mode):
                errors.append(f"{relative}: not a regular file")
                continue
            if name.lower().endswith(".apk"):
                try:
                    result = audit_apk(path, aapt, apksigner)
                    result["path"] = relative
                    apks.append(result)
                    package = result.get("badging", {}).get("package_name")
                    if package:
                        packages.add(package)
                    if "error" in result:
                        errors.append(f"{relative}: {result['error']}")
                except (PlanError, OSError, ValueError, TypeError) as exc:
                    errors.append(f"{relative}: {exc}")
                continue
            if not is_config(path):
                continue
            try:
                size = path.stat().st_size
                if size > max_file_size:
                    config_files.append({"path": relative, "size": size, "skipped": "file too large"})
                    continue
                data = path.read_bytes()
                text = data.decode("utf-8")
                item = {
                    "path": relative,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                if path.suffix.lower() == ".rc":
                    item["init"] = parse_init(text)
                if path.suffix.lower() == ".xml":
                    try:
                        item["xml"] = parse_xml(data)
                    except (ET.ParseError, PlanError, ValueError, LookupError) as exc:
                        item["xml_error"] = str(exc)
                        errors.append(f"{relative}: {exc}")
                config_files.append(item)
                texts[relative] = text
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                errors.append(f"{relative}: {exc}")

    references = []
    for relative, text in sorted(texts.items()):
        for package in sorted(packages):
            if package in text:
                references.append({"package": package, "path": relative})

    config_files.sort(key=lambda item: item["path"])
    apks.sort(key=lambda item: item["path"])
    symlinks.sort(key=lambda item: item["path"])
    return {
        "root": str(root),
        "apk_count": len(apks),
        "apks": apks,
        "config_file_count": len(config_files),
        "config_files": config_files,
        "init_file_count": sum(1 for item in config_files if "init" in item),
        "symlinks": symlinks,
        "references": references,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--aapt")
    parser.add_argument("--apksigner")
    parser.add_argument("--max-file-size", type=int, default=16 * 1024 * 1024)
    parser.add_argument("--output")
    args = parser.parse_args()
    try:
        aapt = resolve_tool(args.aapt, "aapt") if args.aapt else None
        apksigner = resolve_tool(args.apksigner, "apksigner") if args.apksigner else None
        report = inventory(args.root, aapt, apksigner, args.max_file_size)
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
