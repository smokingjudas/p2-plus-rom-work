from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path, PurePosixPath


class PlanError(Exception):
    pass


def absolute(value: str | os.PathLike[str]) -> Path:
    if not isinstance(value, (str, os.PathLike)) or not os.fspath(value):
        raise PlanError(f"path must be a non-empty string, got {value!r}")
    return Path(os.path.abspath(os.fspath(value)))


def resolved(value: str | os.PathLike[str]) -> Path:
    return absolute(value).resolve()


def reject_symlink_path(value: str | os.PathLike[str]) -> Path:
    path = absolute(value)
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise PlanError(f"symlink in path is refused: {current}")
    return path


def require_regular_file(value: str | os.PathLike[str]) -> Path:
    path = reject_symlink_path(value)
    try:
        mode = path.stat().st_mode
    except FileNotFoundError as exc:
        raise PlanError(f"file does not exist: {path}") from exc
    if not stat.S_ISREG(mode):
        raise PlanError(f"not a regular file: {path}")
    return path


def require_directory(value: str | os.PathLike[str]) -> Path:
    path = reject_symlink_path(value)
    try:
        mode = path.stat().st_mode
    except FileNotFoundError as exc:
        raise PlanError(f"directory does not exist: {path}") from exc
    if not stat.S_ISDIR(mode):
        raise PlanError(f"not a directory: {path}")
    return path


def require_executable(value: str | os.PathLike[str]) -> Path:
    path = absolute(value).resolve()
    require_regular_file(path)
    if not os.access(path, os.X_OK):
        raise PlanError(f"not executable: {path}")
    return path


def under(root: str | os.PathLike[str], value: str | os.PathLike[str]) -> Path:
    root_path = absolute(root)
    path = absolute(value)
    reject_symlink_path(path)
    root_resolved = root_path.resolve()
    path_resolved = path.resolve()
    if path_resolved != root_resolved and root_resolved not in path_resolved.parents:
        raise PlanError(f"path escapes root {root_path}: {path}")
    return path


def resolve_under(root: str | os.PathLike[str], relative: str) -> Path:
    relative_path = safe_relative(relative)
    root_path = absolute(root)
    candidate = absolute(root_path / relative_path)
    return under(root_path, candidate)


def disjoint(first: str | os.PathLike[str], second: str | os.PathLike[str]) -> bool:
    first_resolved = resolved(first)
    second_resolved = resolved(second)
    return first_resolved != second_resolved and first_resolved not in second_resolved.parents and second_resolved not in first_resolved.parents


def safe_relative(value: str | os.PathLike[str]) -> PurePosixPath:
    if not isinstance(value, (str, os.PathLike)) or not os.fspath(value):
        raise PlanError(f"relative path must be a non-empty string, got {value!r}")
    raw = os.fspath(value).replace("\\", "/")
    path = PurePosixPath(raw)
    if path.is_absolute() or not path.parts or any(part in ("", ".", "..") for part in path.parts):
        raise PlanError(f"unsafe relative path: {value!r}")
    return path


def load_json(path: str | os.PathLike[str]) -> dict:
    source = require_regular_file(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except json.JSONDecodeError as exc:
        raise PlanError(f"invalid JSON in {source}: {exc}") from exc
    if not isinstance(value, dict):
        raise PlanError(f"JSON root must be an object: {source}")
    return value


def read_text_file(path: str | os.PathLike[str]) -> str:
    source = require_regular_file(path)
    return source.read_text(encoding="utf-8")


def sha256_file(path: str | os.PathLike[str]) -> str:
    source = require_regular_file(path)
    digest = hashlib.sha256()
    with source.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_xattrs(source: Path, destination: Path, allow_unsupported: bool = False) -> None:
    unsupported_errnos = {getattr(os, "ENOTSUP", 95), getattr(os, "EOPNOTSUPP", 95)}
    try:
        names = os.listxattr(source, follow_symlinks=False)
    except OSError as exc:
        if allow_unsupported and exc.errno in unsupported_errnos:
            return
        raise PlanError(f"cannot read xattrs for {source}: {exc}") from exc
    for name in names:
        try:
            value = os.getxattr(source, name, follow_symlinks=False)
            os.setxattr(destination, name, value, follow_symlinks=False)
        except OSError as exc:
            if allow_unsupported and exc.errno in unsupported_errnos:
                continue
            raise PlanError(f"cannot preserve xattr {name!r} from {source} to {destination}: {exc}") from exc


def preserve_metadata(source: Path, destination: Path, allow_unsupported_xattrs: bool = False) -> None:
    shutil.copystat(source, destination, follow_symlinks=False)
    source_stat = source.stat()
    destination_stat = destination.stat()
    if (source_stat.st_uid, source_stat.st_gid) != (destination_stat.st_uid, destination_stat.st_gid):
        os.chown(destination, source_stat.st_uid, source_stat.st_gid)
    copy_xattrs(source, destination, allow_unsupported_xattrs)


def backup_file(source: str | os.PathLike[str], backup_root: str | os.PathLike[str], relative: str, allow_unsupported_xattrs: bool = False) -> Path:
    source_path = require_regular_file(source)
    destination = resolve_under(backup_root, relative)
    destination.parent.mkdir(parents=True, exist_ok=True)
    reject_symlink_path(destination)
    if destination.exists():
        raise PlanError(f"backup already exists: {destination}")
    shutil.copy2(source_path, destination)
    preserve_metadata(source_path, destination, allow_unsupported_xattrs)
    return destination


def write_text_atomic(path: str | os.PathLike[str], content: str, allow_unsupported_xattrs: bool = False) -> Path:
    destination = absolute(path)
    reject_symlink_path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    reject_symlink_path(destination)
    original = None
    if destination.exists():
        original = require_regular_file(destination)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if original is not None:
            preserve_metadata(original, temporary, allow_unsupported_xattrs)
        os.replace(temporary, destination)
    finally:
        if temporary.exists() or temporary.is_symlink():
            temporary.unlink()
    return destination


def apply_fs_metadata(path: str | os.PathLike[str], entries: list[str]) -> None:
    target = absolute(path)
    reject_symlink_path(target)
    if not target.exists():
        raise PlanError(f"metadata target does not exist: {target}")
    for line in entries:
        parts = line.split()
        if len(parts) < 4:
            raise PlanError(f"invalid fs_config entry: {line!r}")
        if len(parts) != 4:
            raise PlanError(f"capabilities require explicit reviewed handling: {line!r}")
        uid, gid = int(parts[1]), int(parts[2])
        mode = int(parts[3], 8)
        current = target.stat()
        if (current.st_uid, current.st_gid) != (uid, gid):
            os.chown(target, uid, gid)
        if stat.S_IMODE(current.st_mode) != mode:
            os.chmod(target, mode)


def copy_file_atomic(source: str | os.PathLike[str], destination: str | os.PathLike[str], fs_entries: list[str] | None = None, allow_unsupported_xattrs: bool = False) -> Path:
    source_path = require_regular_file(source)
    destination_path = absolute(destination)
    reject_symlink_path(destination_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    reject_symlink_path(destination_path)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination_path.name}.", dir=destination_path.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copyfile(source_path, temporary)
        preserve_metadata(source_path, temporary, allow_unsupported_xattrs)
        if fs_entries:
            apply_fs_metadata(temporary, fs_entries)
        os.replace(temporary, destination_path)
    finally:
        if temporary.exists() or temporary.is_symlink():
            temporary.unlink()
    return destination_path


def print_json(value: object) -> None:
    print(json.dumps(value, indent=2, sort_keys=True))


def main(function) -> int:
    try:
        function()
        return 0
    except (PlanError, OSError, ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
