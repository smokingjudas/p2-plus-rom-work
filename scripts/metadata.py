from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from common import PlanError, read_text_file, write_text_atomic


FS_MODE = re.compile(r"^0?[0-7]{3,4}$")
SELINUX_LABEL = re.compile(r"^u:object_r:[A-Za-z0-9_]+:s[0-9]+$")


def validate_label(label):
    if not isinstance(label, str) or not SELINUX_LABEL.fullmatch(label):
        raise PlanError(f"invalid SELinux label: {label!r}")
    return label


def parse_fs_metadata(text: str) -> list[list[str]]:
    entries = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split()
        if len(parts) not in (4, 5):
            raise PlanError(f"fs_config line {number} must have 4 or 5 fields")
        if not FS_MODE.fullmatch(parts[3]):
            raise PlanError(f"fs_config line {number} has an invalid mode: {parts[3]!r}")
        try:
            int(parts[1])
            int(parts[2])
        except ValueError as exc:
            raise PlanError(f"fs_config line {number} has a non-numeric owner") from exc
        entries.append(parts)
    return entries


def parse_fc_metadata(text: str) -> list[list[str]]:
    entries = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not parts[1].strip():
            raise PlanError(f"file_contexts line {number} must contain a pattern and label")
        entries.append([parts[0], parts[1].strip()])
    return entries


def load_fs(path: str | Path) -> tuple[list[str], list[list[str]]]:
    lines = read_text_file(path).splitlines()
    return lines, parse_fs_metadata("\n".join(lines))


def load_fc(path: str | Path) -> tuple[list[str], list[list[str]]]:
    lines = read_text_file(path).splitlines()
    return lines, parse_fc_metadata("\n".join(lines))


def save_fs(path: str | Path, lines: list[str], allow_unsupported_xattrs: bool = False) -> None:
    parse_fs_metadata("\n".join(lines))
    write_text_atomic(path, "\n".join(lines) + "\n", allow_unsupported_xattrs)


def save_fc(path: str | Path, lines: list[str], allow_unsupported_xattrs: bool = False) -> None:
    parse_fc_metadata("\n".join(lines))
    write_text_atomic(path, "\n".join(lines) + "\n", allow_unsupported_xattrs)


def join_prefix(prefix: str, relative: str) -> str:
    if not isinstance(prefix, str) or not prefix:
        raise PlanError("metadata prefix must be a non-empty string")
    relative = relative.lstrip("/")
    if prefix.endswith("/"):
        return prefix + relative
    return prefix + "/" + relative


def fs_has_path(entries: list[list[str]], path: str) -> bool:
    for entry in entries:
        candidate = entry[0].rstrip("/")
        wanted = path.rstrip("/")
        if candidate == wanted or candidate + "/" == wanted + "/" or wanted.startswith(candidate + "/"):
            return True
    return False


def fc_covers_path(entries: list[list[str]], path: str) -> bool:
    for pattern, _label in entries:
        try:
            if re.fullmatch(pattern, path):
                return True
        except re.error as exc:
            raise PlanError(f"invalid file_contexts regex {pattern!r}: {exc}") from exc
    return False


def literal_fc_path(pattern: str) -> str | None:
    if not pattern.startswith("/"):
        return None
    if re.search(r"(?<!\\)[\\^$*+?{}\[\]|()]", pattern):
        return None
    value = pattern.replace("\\/", "/")
    if "\\" in value:
        return None
    return value


def raw_literal_fc_path(pattern: str) -> str | None:
    if not pattern.startswith("/"):
        return None
    if re.search(r"[\\^$*+?{}\[\]|()]", pattern):
        return None
    return pattern


def literal_variants(path: str) -> set[str]:
    return {path, re.escape(path)}


def add_fs_entry(lines: list[str], entries: list[list[str]], path: str, uid: int, gid: int, mode: int) -> bool:
    if uid < 0 or gid < 0 or not 0 <= mode <= 0o7777:
        raise PlanError(f"invalid fs metadata for {path}")
    new_parts = [path, str(uid), str(gid), f"{mode:04o}"]
    matches = []
    for entry in entries:
        candidate = entry[0].rstrip("/")
        wanted = path.rstrip("/")
        if candidate == wanted:
            matches.append(entry)
    if matches:
        if len(matches) > 1:
            raise PlanError(f"duplicate fs_config entries for {path}")
        if matches[0] == new_parts:
            return False
        raise PlanError(f"conflicting fs_config entry for {path}: {' '.join(matches[0])}")
    lines.append(" ".join(new_parts))
    entries.append(new_parts)
    return True


def remove_fs_path(lines: list[str], entries: list[list[str]], path: str) -> int:
    kept_lines = []
    kept_entries = []
    removed = 0
    wanted = path.rstrip("/")
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            kept_lines.append(line)
            continue
        parts = line.split()
        candidate = parts[0].rstrip("/")
        if candidate == wanted or candidate.startswith(wanted + "/"):
            removed += 1
            continue
        kept_lines.append(line)
        kept_entries.append(parts)
    lines[:] = kept_lines
    entries[:] = kept_entries
    return removed


def add_fc_entry(lines: list[str], entries: list[list[str]], path: str, label: str, allow_regex_coverage: bool = False) -> bool:
    validate_label(label)
    if not path.startswith("/"):
        raise PlanError(f"invalid file_contexts metadata for {path}")
    variants = literal_variants(path)
    exact_matches = []
    regex_coverage = False
    for pattern, existing_label in entries:
        if pattern in variants:
            if existing_label != label:
                raise PlanError(f"conflicting file_contexts entry for {path}: {pattern} {existing_label}")
            exact_matches.append(pattern)
            continue
        try:
            covers = re.fullmatch(pattern, path) is not None
        except re.error as exc:
            raise PlanError(f"invalid file_contexts regex {pattern!r}: {exc}") from exc
        if covers:
            if existing_label != label or not allow_regex_coverage:
                raise PlanError(f"file_contexts regex {pattern} already covers {path} with label {existing_label}; refusing to override ordering")
            regex_coverage = True
    if len(exact_matches) > 1:
        raise PlanError(f"duplicate file_contexts entries for {path}")
    if exact_matches or regex_coverage:
        return False
    lines.append(f"{re.escape(path)} {label}")
    entries.append([re.escape(path), label])
    return True


def remove_fc_path(lines: list[str], entries: list[list[str]], path: str) -> int:
    wanted_variants = literal_variants(path)
    kept_lines = []
    kept_entries = []
    removed = 0
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            kept_lines.append(line)
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            kept_lines.append(line)
            continue
        pattern, label = parts[0], parts[1].strip()
        literal = raw_literal_fc_path(pattern)
        is_exact = pattern in wanted_variants
        is_descendant = literal is not None and literal.startswith(path.rstrip("/") + "/")
        if is_exact or is_descendant:
            removed += 1
            continue
        kept_lines.append(line)
        kept_entries.append([pattern, label])
    lines[:] = kept_lines
    entries[:] = kept_entries
    return removed


def validate_no_conflicts(fs_entries: list[list[str]], fc_entries: list[list[str]], required_paths: set[str], fs_prefix: str, fc_prefix: str) -> None:
    for relative in sorted(required_paths):
        fs_path = join_prefix(fs_prefix, relative)
        fc_path = join_prefix(fc_prefix, relative)
        matching_fs = [entry for entry in fs_entries if entry[0].rstrip("/") == fs_path.rstrip("/")]
        if len(matching_fs) != 1:
            raise PlanError(f"required exact fs_config entry is missing or duplicated: {fs_path}")
        if len(matching_fs[0]) != 4:
            raise PlanError(f"capabilities in required fs_config entry need reviewed handling: {fs_path}")
        matching_fc = [entry for entry in fc_entries if entry[0] in literal_variants(fc_path)]
        if len(matching_fc) != 1:
            raise PlanError(f"required exact file_contexts entry is missing or duplicated: {fc_path}")
