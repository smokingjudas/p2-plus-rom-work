#!/usr/bin/env python3
import argparse
import re
import sys

from common import (
    PlanError,
    absolute,
    backup_file,
    disjoint,
    load_json,
    read_text_file,
    require_regular_file,
    resolve_under,
    write_text_atomic,
)
from layout import layout_from_manifest, layout_request


def service_block(lines, service):
    header = re.compile(rf"^service\s+{re.escape(service)}(?:\s+.*)?$")
    for index, line in enumerate(lines):
        if header.match(line.rstrip("\r\n")):
            end = index + 1
            while end < len(lines):
                current = lines[end]
                if current.strip() and not current[0].isspace():
                    break
                end += 1
            return index, end
    return None


def edit_rc(text, service):
    lines = text.splitlines(keepends=True)
    block = service_block(lines, service)
    if block is None:
        return text, False, False
    start, end = block
    changed = False
    if not any(re.match(r"^\s+disabled(?:\s|$)", line) for line in lines[start + 1:end]):
        ending = "\r\n" if lines[start].endswith("\r\n") else "\n"
        lines.insert(start + 1, f"    disabled{ending}")
        changed = True
    start_pattern = re.compile(rf"^(\s*)start\s+{re.escape(service)}(?:\s+.*)?$")
    for index, line in enumerate(lines):
        match = start_pattern.match(line.rstrip("\r\n"))
        if match:
            ending = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
            lines[index] = f"{match.group(1)}# {line.lstrip().rstrip()}{ending}"
            changed = True
    return "".join(lines), changed, True


def edit_properties(text, key, value):
    lines = text.splitlines(keepends=True)
    pattern = re.compile(rf"^{re.escape(key)}=")
    lines = [line for line in lines if not pattern.match(line)]
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += "\n"
    lines.append(f"{key}={value}\n")
    return "".join(lines)


def run(args):
    manifest = load_json(args.manifest)
    work_root = absolute(args.work_root)
    backup_root = absolute(args.backup_root)
    if not disjoint(work_root, backup_root):
        raise PlanError("backup directory must be disjoint from the work tree")
    properties = manifest.get("properties", [])
    services = manifest.get("services", [])
    if not isinstance(properties, list) or not isinstance(services, list):
        raise PlanError("properties and services must be arrays")
    _layout_value, layout_requested = layout_request(manifest, getattr(args, "layout", None))
    layout = None
    if layout_requested:
        layout = layout_from_manifest(work_root, manifest, getattr(args, "layout", None))
    else:
        candidates = [item.get("file") for item in properties if isinstance(item, dict)]
        for item in services:
            if isinstance(item, dict) and isinstance(item.get("files"), list):
                candidates.extend(item["files"])
        if any(isinstance(value, str) and value.startswith("/") for value in candidates):
            layout = layout_from_manifest(work_root, manifest, None)

    originals = {}
    texts = {}

    def get_file(relative, label):
        if not isinstance(relative, str):
            raise PlanError(f"{label} path must be a string")
        path = layout.resolve(relative) if layout is not None else resolve_under(work_root, relative)
        require_regular_file(path)
        if path not in texts:
            originals[path] = read_text_file(path)
            texts[path] = originals[path]
        return path

    for item in properties:
        if not isinstance(item, dict):
            raise PlanError("each property entry must be an object")
        key = item.get("key")
        value = item.get("value")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
            raise PlanError(f"invalid property key: {key!r}")
        if not isinstance(value, str) or "\n" in value or "\r" in value:
            raise PlanError(f"property value must be a single-line string: {key}")
        path = get_file(item.get("file"), "property file")
        texts[path] = edit_properties(texts[path], key, value)

    for item in services:
        if not isinstance(item, dict):
            raise PlanError("each service entry must be an object")
        service = item.get("name")
        files = item.get("files")
        if not isinstance(service, str) or not service or not isinstance(files, list) or not files:
            raise PlanError("each service requires a name and at least one init file")
        found = False
        for relative in files:
            path = get_file(relative, "init file")
            texts[path], _, service_found = edit_rc(texts[path], service)
            found = found or service_found
        if not found:
            raise PlanError(f"service not found in any listed init file: {service}")

    changes = [path for path in texts if texts[path] != originals[path]]
    for path in changes:
        print(f"{'UPDATE' if args.apply else 'WOULD UPDATE'}: {path}")
        if args.apply:
            relative = layout.workspace_relative(path) if layout is not None else path.relative_to(work_root).as_posix()
            backup_file(path, backup_root, relative)
            write_text_atomic(path, texts[path])
    if not changes:
        print("No airgap changes required.")
    elif not args.apply:
        print("Dry run only; pass --apply to make these changes.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--backup-root", required=True)
    parser.add_argument("--layout", help="layout JSON file, or auto/flat/nested/sar")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        run(args)
    except (PlanError, OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
