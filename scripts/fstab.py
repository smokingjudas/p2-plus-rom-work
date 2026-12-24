#!/usr/bin/env python3
import argparse
import os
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


OPTION_NAME = re.compile(r"[A-Za-z0-9_.-]+")
FSTAB_LINE = re.compile(r"^(\s*\S+\s+\S+\s+\S+\s+)(\S+)(.*)$")


def discover_fstabs(root):
    result = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if not os.path.islink(os.path.join(directory, name)))
        for filename in sorted(filenames):
            if filename != "fstab" and not filename.startswith("fstab."):
                continue
            if re.search(r"\.(bak|orig|rej|tmp)$", filename) or filename.endswith("~"):
                continue
            path = os.path.join(directory, filename)
            if not os.path.islink(path) and os.path.isfile(path):
                result.append(path)
    return sorted(result)


def _option_matches(token, options):
    return any(token == option or token.startswith(option + "=") for option in options)


def _remove_field_options(field, options):
    tokens = field.split(",")
    if not any(_option_matches(token, options) for token in tokens):
        return field, False
    kept = [token for token in tokens if token and not _option_matches(token, options)]
    return ",".join(kept), True


def _remove_tail_options(text, options):
    comment_match = re.search(r"(?:^|\s)#", text)
    if comment_match:
        code = text[:comment_match.start()]
        comment = text[comment_match.start():]
    else:
        code = text
        comment = ""
    matches = list(re.finditer(r"(\s*)(\S+)", code))
    if len(matches) < 2:
        return text, False
    records = [(index, match.group(1), match.group(2)) for index, match in enumerate(matches)]
    if any(_option_matches(field, options) for _index, _separator, field in records[:2]):
        raise PlanError("encryption option in non-option fstab field")
    kept_records = records[:2]
    changed = False
    for index, separator, field in records[2:]:
        new_field, field_changed = _remove_field_options(field, options)
        changed = changed or field_changed
        if new_field:
            kept_records.append((index, separator, new_field))
    if not changed:
        return text, False
    pieces = []
    for _index, separator, field in kept_records:
        pieces.extend((separator, field))
    if kept_records[-1][0] == len(records) - 1:
        pieces.append(code[matches[-1].end():])
    return "".join(pieces) + comment, True


def edit_fstab(text, options):
    output = []
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            output.append(line)
            continue
        ending = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
        body = line.rstrip("\r\n")
        match = FSTAB_LINE.match(body)
        if not match:
            raise PlanError(f"invalid fstab line: {body!r}")
        if len(match.group(1).split()) != 3:
            raise PlanError(f"invalid fstab line: {body!r}")
        tokens = match.group(2).split(",")
        kept = []
        changed = False
        for token in tokens:
            remove = _option_matches(token, options)
            changed = changed or remove
            if not remove:
                kept.append(token)
        tail, tail_changed = _remove_tail_options(match.group(3), options)
        changed = changed or tail_changed
        if not changed:
            output.append(line)
            continue
        if not kept:
            raise PlanError(f"refusing to leave empty mount options: {body!r}")
        output.append(match.group(1) + ",".join(kept) + tail + ending)
    return "".join(output)


def run(args):
    work_root = absolute(args.work_root)
    backup_root = absolute(args.backup_root)
    if not disjoint(work_root, backup_root):
        raise PlanError("backup directory must be disjoint from the work tree")

    layout = None
    if args.manifest:
        manifest = load_json(args.manifest)
        files = manifest.get("files")
        options = manifest.get("remove_options")
        if not isinstance(files, list) or not files or not all(isinstance(item, str) for item in files):
            raise PlanError("manifest files must be a non-empty array of paths")
        if len(set(files)) != len(files):
            raise PlanError("manifest files contains duplicates")
        if not isinstance(options, list) or not options or not all(isinstance(item, str) and OPTION_NAME.fullmatch(item) for item in options):
            raise PlanError("manifest remove_options must be a non-empty array of option names")
        if len(set(options)) != len(options):
            raise PlanError("manifest remove_options contains duplicates")
        _layout_value, layout_requested = layout_request(manifest, getattr(args, "layout", None))
        if layout_requested or any(value.startswith("/") for value in files):
            layout = layout_from_manifest(work_root, manifest, getattr(args, "layout", None))
        paths = []
        for relative in files:
            if layout is None:
                try:
                    path = resolve_under(work_root, relative)
                except PlanError as error:
                    if not str(error).startswith("symlink in path is refused:"):
                        raise
                    layout = layout_from_manifest(work_root, manifest, getattr(args, "layout", None))
                    path = layout.resolve(relative)
            else:
                path = layout.resolve(relative)
            require_regular_file(path)
            relative = layout.workspace_relative(path) if layout is not None else relative
            paths.append((path, relative))
    else:
        if args.apply:
            raise PlanError("--apply requires a manifest with exact fstab files and options")
        paths = [(path, os.path.relpath(path, work_root)) for path in discover_fstabs(work_root)]
        options = []

    changes = []
    for path, relative in paths:
        text = read_text_file(path)
        if args.manifest:
            updated = edit_fstab(text, options)
            if updated != text:
                changes.append((path, relative, updated))
        else:
            for number, line in enumerate(text.splitlines(), 1):
                if re.search(r"fileencryption|forceencrypt|encryptable|avb|verity", line, re.I):
                    print(f"{path}:{number}:{line}")

    for path, relative, updated in changes:
        print(f"{'UPDATE' if args.apply else 'WOULD UPDATE'}: {path}")
        if args.apply:
            backup_file(path, backup_root, relative)
            write_text_atomic(path, updated)

    if args.apply:
        print("Fstab options changed only. This does not disable AVB/verity or implement DFE/Ro2RW.")
    elif not args.manifest:
        print("Audit only; no files were changed.")
    elif not changes:
        print("No fstab changes required.")
    else:
        print("Dry run only; pass --apply to make these changes.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--manifest")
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
