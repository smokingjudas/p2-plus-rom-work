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

from common import PlanError, absolute, disjoint, require_directory, require_executable, require_regular_file, reject_symlink_path, sha256_file, under, write_text_atomic
from gen_metadata import generate_metadata
from layout import parse_layout
from super_layout import LP_SECTOR_SIZE, analyze

CONFIG_FILES = (
    "product_fs_config",
    "product_file_contexts",
    "system_fs_config",
    "system_file_contexts",
    "system_ext_fs_config",
    "system_ext_file_contexts",
    "vendor_fs_config",
    "vendor_file_contexts",
)
BASE_IMAGES = {
    "odm_dlkm_a": "odm_dlkm.img",
    "system_dlkm_a": "system_dlkm.img",
    "vendor_dlkm_a": "vendor_dlkm.img",
    "system_b": "system_b.img",
}
TREE_IMAGES = {
    "product": "product_a",
    "system": "system_a",
    "system_ext": "system_ext_a",
    "vendor": "vendor_a",
}
NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
LP_FALLBACK_PARTITIONS = {"system_b"}


def is_drvfs(path):
    return any(root == path or root in path.parents for root in (Path("/mnt/c"), Path("/mnt/f")))


def executable(value, field):
    if not isinstance(value, str) or not value:
        raise PlanError(f"{field} must be a non-empty path")
    if value.startswith("/"):
        path = absolute(value)
    else:
        resolved = shutil.which(value)
        if resolved is None:
            raise PlanError(f"{field} was not found on PATH: {value}")
        path = absolute(resolved)
    return require_executable(path)


def parse_superblock(text):
    block_size = re.search(r"(?m)^Filesystem blocksize:\s*(\d+)\s*$", text)
    blocks = re.search(r"(?m)^Filesystem blocks:\s*(\d+)\s*$", text)
    magic = re.search(r"(?m)^Filesystem magic number:\s*(0x[0-9A-Fa-f]+)\s*$", text)
    if not block_size or not blocks or not magic:
        raise PlanError("dump.erofs superblock output is incomplete")
    if magic.group(1).lower() != "0xe0f5e1e2":
        raise PlanError(f"unexpected EROFS magic: {magic.group(1)}")
    block_size_value = int(block_size.group(1))
    blocks_value = int(blocks.group(1))
    if block_size_value <= 0 or blocks_value <= 0:
        raise PlanError("EROFS block size and block count must be positive")
    return block_size_value, blocks_value, block_size_value * blocks_value


def copy_lp_extent(super_img, report, partition_name, expected_size, destination):
    text_partition = report["text_partitions"].get(partition_name)
    if not text_partition:
        raise PlanError(f"LP text dump has no partition entry for {partition_name}")
    if expected_size <= 0 or expected_size % LP_SECTOR_SIZE:
        raise PlanError(f"LP partition size is not sector-aligned for {partition_name}")
    expected_sectors = expected_size // LP_SECTOR_SIZE
    extents = text_partition["extents"]
    if not extents:
        raise PlanError(f"LP partition has no extents for {partition_name}")
    ranges = []
    for extent in extents:
        first, last = extent["first"], extent["last"]
        if first < 0 or last < first or last >= expected_sectors:
            raise PlanError(f"LP extent is outside the partition for {partition_name}")
        sectors = last - first + 1
        start = extent["linear_sector"] * LP_SECTOR_SIZE
        length = sectors * LP_SECTOR_SIZE
        if start < 0 or start + length > super_img.stat().st_size:
            raise PlanError(f"LP extent is outside the super image for {partition_name}")
        ranges.append((first, last, start, length))
    if sum(last - first + 1 for first, last, _, _ in ranges) != expected_sectors:
        raise PlanError(f"LP extent count mismatch for {partition_name}")
    ranges.sort()
    previous_last = -1
    for first, last, _, _ in ranges:
        if first <= previous_last:
            raise PlanError(f"overlapping LP extents for {partition_name}")
        previous_last = last
    if len(ranges) == 1:
        layout = report["super_layout"].get(partition_name)
        extent = extents[0]
        if not layout or layout["start_sector"] != extent["linear_sector"] or layout["sectors"] != expected_sectors:
            raise PlanError(f"LP layout mismatch for {partition_name}")
    created = False
    try:
        with super_img.open("rb") as source:
            with destination.open("xb") as output:
                created = True
                output.truncate(expected_size)
                for first, _, start, length in ranges:
                    source.seek(start)
                    output.seek(first * LP_SECTOR_SIZE)
                    remaining = length
                    while remaining:
                        chunk = source.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise PlanError(f"unexpected end of super image for {partition_name}")
                        output.write(chunk)
                        remaining -= len(chunk)
                output.flush()
                os.fsync(output.fileno())
    except Exception:
        if created:
            destination.unlink(missing_ok=True)
        raise
    if destination.stat().st_size != expected_size:
        raise PlanError(f"LP fallback produced the wrong size for {partition_name}")
    print(f"LP extent fallback: {partition_name} ({len(ranges)} extent(s), {expected_size} bytes)")


def inventory_images(images):
    entries = []
    for directory, dirnames, filenames in os.walk(images, followlinks=False):
        directory_path = Path(directory)
        for dirname in dirnames:
            if (directory_path / dirname).is_symlink():
                raise PlanError(f"symlink in image output is refused: {directory_path / dirname}")
        for filename in filenames:
            path = directory_path / filename
            if path.is_symlink():
                raise PlanError(f"symlink in image output is refused: {path}")
            if path.is_file():
                entries.append((path, path.relative_to(images).as_posix(), path.stat().st_size))
    return sorted(entries, key=lambda entry: entry[1])


def locate_image(images, partition_name, expected_size):
    entries = inventory_images(images)
    accepted_names = {partition_name, partition_name + ".img", partition_name + ".fs.img"}
    if partition_name.endswith(("_a", "_b")):
        base_name = partition_name[:-2]
        accepted_names.update({base_name, base_name + ".img", base_name + ".fs.img"})
    candidates = [entry for entry in entries if entry[0].name in accepted_names]
    details = ", ".join(f"{relative} ({size} bytes)" for _, relative, size in entries) or "none"
    if not candidates:
        raise PlanError(f"image not found for {partition_name}; output files: {details}")
    if len(candidates) != 1:
        raise PlanError(f"ambiguous image paths for {partition_name}; output files: {details}")
    path, _, actual_size = candidates[0]
    if actual_size != expected_size:
        raise PlanError(f"image size mismatch for {partition_name}: {path} has {actual_size}, expected {expected_size}")
    return path


class PrepareStock:
    def __init__(self, args):
        self.apply_mode = args.apply
        self.workspace = absolute(args.workspace)
        reject_symlink_path(self.workspace)
        if is_drvfs(self.workspace):
            raise PlanError("workspace must be on Linux-native storage, not /mnt/c or /mnt/f")
        self.stock = require_directory(absolute(args.stock_rom))
        self.super_img = require_regular_file(absolute(args.super_img))
        under(self.stock, self.super_img)
        self.dump = absolute(args.dump)
        reject_symlink_path(self.dump)
        if self.dump == Path("/") or is_drvfs(self.dump):
            raise PlanError("DUMP must be a new directory on Linux-native storage")
        if not disjoint(self.stock, self.dump):
            raise PlanError("DUMP must be disjoint from STOCK_ROM")
        if self.dump.exists():
            raise PlanError(f"DUMP already exists; choose a new path: {self.dump}")
        self.config_src = absolute(args.config_src) if args.config_src else None
        self.layout_value = args.layout
        self.config_paths = {}
        if self.config_src is not None:
            self.config_src = require_directory(self.config_src)
            if not disjoint(self.config_src, self.dump):
                raise PlanError("CONFIG_SRC and DUMP must be disjoint")
            for filename in CONFIG_FILES:
                self.config_paths[filename] = require_regular_file(self.config_src / filename)
        self.tool = executable(args.tool, "imgkit_scuti")
        self.lp_dump = executable(args.lp_dump, "lpdumps")
        self.fsck = executable(args.fsck_erofs, "fsck.erofs")
        self.dump_erofs = executable(args.dump_erofs, "dump.erofs")
        self.space_confirmed = os.environ.get("P2_SPACE_CONFIRMED") == "1"
        self.json_text = ""
        self.text_output = ""
        self.list_output = ""
        self.report = None
        self.populated = {}

    def run(self, command, timeout=3600):
        print("+", shlex.join(str(part) for part in command))
        try:
            result = subprocess.run(
                [str(part) for part in command],
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise PlanError(f"command timed out: {command[0]}") from exc
        except OSError as exc:
            raise PlanError(f"cannot run {command[0]}: {exc}") from exc
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise PlanError(f"command failed ({result.returncode}): {command[0]}: {detail}")
        return result

    def inspect(self):
        json_result = self.run([self.lp_dump, "-j", self.super_img], timeout=120)
        text_result = self.run([self.lp_dump, self.super_img], timeout=120)
        list_result = self.run([self.tool, "unpack", "--list", "-i", self.super_img], timeout=120)
        self.json_text = json_result.stdout
        self.text_output = text_result.stdout
        self.list_output = list_result.stdout
        try:
            json_data = json.loads(self.json_text)
        except json.JSONDecodeError as exc:
            raise PlanError(f"invalid lpdumps JSON: {exc}") from exc
        self.report = analyze(json_data, self.text_output, self.list_output.splitlines())
        if self.report["errors"]:
            raise PlanError("; ".join(self.report["errors"]))
        for warning in self.report["warnings"]:
            print("WARNING:", warning)
        self.populated = {
            item["name"]: item for item in self.report["partitions"] if item["size"] > 0
        }
        required = set(BASE_IMAGES) | set(TREE_IMAGES.values())
        missing = required - set(self.populated)
        if missing:
            raise PlanError(f"stock super is missing required populated partitions: {sorted(missing)}")
        for partition_name in self.populated:
            if not NAME_PATTERN.fullmatch(partition_name) or partition_name in (".", ".."):
                raise PlanError(f"unsafe partition name: {partition_name!r}")

    def print_plan(self):
        print(f"workspace={self.workspace}")
        print(f"stock_rom={self.stock}")
        print(f"dump={self.dump}")
        print(f"config_src={self.config_src or 'generated-from-extracted-trees'}")
        for name in sorted(self.populated):
            print(f"partition {name}: {self.populated[name]['size']} bytes")
        print("base images:", ", ".join(BASE_IMAGES.values()))
        print("tree extractions:", ", ".join(TREE_IMAGES))
        if not self.apply_mode:
            print("Dry run only; pass --apply after checking physical free space and setting P2_SPACE_CONFIRMED=1.")

    def write_logs(self, staging):
        logs = staging / "logs"
        logs.mkdir()
        (logs / "super_lpdump.json").write_text(self.json_text, encoding="utf-8")
        (logs / "super_lpdump.txt").write_text(self.text_output, encoding="utf-8")
        (logs / "imgkit_list.txt").write_text(self.list_output, encoding="utf-8")
        (logs / "layout_report.json").write_text(
            json.dumps(self.report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    def unpack_images(self, staging):
        images = staging / "images"
        images.mkdir()
        image_paths = {}
        standard_names = sorted(set(self.populated) - LP_FALLBACK_PARTITIONS)
        for name in standard_names:
            partition_dir = images / name
            partition_dir.mkdir()
            command = [self.tool, "unpack", "-i", self.super_img, "-o", partition_dir, "-l", "1", "-p", name]
            result = self.run(command)
            (staging / f"logs/imgkit_{name}.log").write_text(result.stdout + result.stderr, encoding="utf-8")
            image_paths[name] = locate_image(partition_dir, name, self.populated[name]["size"])
        for name in sorted(set(self.populated) & LP_FALLBACK_PARTITIONS):
            partition_dir = images / name
            partition_dir.mkdir(exist_ok=True)
            command = [self.tool, "unpack", "-i", self.super_img, "-o", partition_dir, "-l", "1", "-p", name]
            try:
                result = self.run(command)
                (staging / f"logs/imgkit_{name}.log").write_text(result.stdout + result.stderr, encoding="utf-8")
                image_paths[name] = locate_image(partition_dir, name, self.populated[name]["size"])
            except PlanError as exc:
                message = str(exc)
                fallback_allowed = "not found in super image" in message or message.startswith("image not found")
                if not fallback_allowed:
                    raise
                print(f"WARNING: {exc}")
                destination = partition_dir / f"{name}.img"
                copy_lp_extent(self.super_img, self.report, name, self.populated[name]["size"], destination)
                image_paths[name] = destination
        for name, item in self.populated.items():
            path = image_paths.get(name) or locate_image(images / name, name, item["size"])
            if path.stat().st_size != item["size"]:
                raise PlanError(f"extracted {name} size {path.stat().st_size} != LP size {item['size']}")
            image_paths[name] = path
        inventory = [
            {"partition": name, "path": path.relative_to(images).as_posix(), "size": path.stat().st_size}
            for name, path in sorted(image_paths.items())
        ]
        (staging / "logs/image_inventory.json").write_text(
            json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return image_paths

    def copy_base_images(self, staging, image_paths):
        for source_name, destination_name in BASE_IMAGES.items():
            source = image_paths[source_name]
            destination = staging / destination_name
            shutil.copy2(source, destination)
            if sha256_file(source) != sha256_file(destination):
                raise PlanError(f"hash mismatch while copying {destination_name}")

    def prepare_configs(self, staging):
        destination_dir = staging / "config"
        destination_dir.mkdir()
        layout = parse_layout(staging, getattr(self, "layout_value", None))
        layout.write(destination_dir / "layout.json")
        print(f"detected {layout.kind} extraction layout")
        if self.config_paths:
            for filename, source in self.config_paths.items():
                destination = destination_dir / filename
                shutil.copy2(source, destination)
                if sha256_file(source) != sha256_file(destination):
                    raise PlanError(f"hash mismatch while copying {filename}")
            return
        for tree_name, source_relative, mount_point in layout.pack_entries():
            source = staging / source_relative
            if not source.is_dir():
                raise PlanError(f"metadata source is missing for {tree_name}: {source}")
            fs_text, fc_text, _ = generate_metadata(source, mount_point)
            write_text_atomic(
                destination_dir / f"{tree_name}_fs_config",
                fs_text,
                allow_unsupported_xattrs=True,
            )
            write_text_atomic(
                destination_dir / f"{tree_name}_file_contexts",
                fc_text,
                allow_unsupported_xattrs=True,
            )
            print(f"generated metadata for {tree_name}: source={source_relative} mount={mount_point}")

    def extract_trees(self, staging, image_paths):
        inventory = []
        temporary = staging / "tmp"
        temporary.mkdir()
        for tree_name, image_name in TREE_IMAGES.items():
            full_image = image_paths[image_name]
            superblock = self.run([self.dump_erofs, "-s", full_image], timeout=120)
            superblock_text = superblock.stdout + superblock.stderr
            (staging / f"logs/{image_name}.superblock.txt").write_text(superblock_text, encoding="utf-8")
            block_size, blocks, pure_size = parse_superblock(superblock_text)
            if pure_size > full_image.stat().st_size:
                raise PlanError(f"EROFS size exceeds LP image size for {image_name}")
            trimmed = temporary / f"{image_name}.img"
            shutil.copyfile(full_image, trimmed)
            os.truncate(trimmed, pure_size)
            target = staging / tree_name
            result = self.run(
                [self.fsck, f"--extract={target}", "--preserve", "--xattrs", trimmed],
                timeout=3600,
            )
            (staging / f"logs/{image_name}.fsck.log").write_text(
                result.stdout + result.stderr, encoding="utf-8"
            )
            require_directory(target)
            if not any(target.iterdir()):
                raise PlanError(f"extracted tree is empty: {tree_name}")
            inventory.append({
                "tree": tree_name,
                "image": image_name,
                "block_size": block_size,
                "blocks": blocks,
                "pure_erofs_size": pure_size,
                "lp_image_size": full_image.stat().st_size,
            })
            trimmed.unlink()
        temporary.rmdir()
        (staging / "logs/erofs_inventory.json").write_text(
            json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    def apply(self):
        if not self.space_confirmed:
            raise PlanError("set P2_SPACE_CONFIRMED=1 after checking physical free space on the Windows volume")
        if os.geteuid() != 0:
            raise PlanError("run preparation as root so ownership and xattrs can be preserved")
        self.dump.parent.mkdir(parents=True, exist_ok=True)
        reject_symlink_path(self.dump.parent)
        staging = Path(tempfile.mkdtemp(prefix=f".{self.dump.name}.tmp-", dir=self.dump.parent))
        try:
            stock_hash = sha256_file(self.super_img)
            self.write_logs(staging)
            image_paths = self.unpack_images(staging)
            self.copy_base_images(staging, image_paths)
            self.extract_trees(staging, image_paths)
            self.prepare_configs(staging)
            (staging / "logs/stock_super.sha256").write_text(
                f"{stock_hash}  {self.super_img.name}\n", encoding="utf-8"
            )
            if sha256_file(self.super_img) != stock_hash:
                raise PlanError("stock super image changed during preparation")
            os.replace(staging, self.dump)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        print(f"prepared={self.dump}")
        print("next: review the extracted trees, then run ./setup_2nd.sh")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--stock-rom", required=True)
    parser.add_argument("--super-img", required=True)
    parser.add_argument("--dump", required=True)
    parser.add_argument("--config-src")
    parser.add_argument("--layout", help="layout JSON file, or auto/flat/nested/sar")
    parser.add_argument("--tool", required=True)
    parser.add_argument("--lp-dump", required=True)
    parser.add_argument("--fsck-erofs", required=True)
    parser.add_argument("--dump-erofs", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        prepare = PrepareStock(args)
        prepare.inspect()
        prepare.print_plan()
        if prepare.apply_mode:
            prepare.apply()
        return 0
    except (PlanError, OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
