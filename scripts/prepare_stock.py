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

from common import PlanError, absolute, disjoint, require_directory, require_executable, require_regular_file, reject_symlink_path, sha256_file, under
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
    extents = text_partition["extents"]
    if len(extents) != 1 or extents[0]["first"] != 0:
        raise PlanError(f"LP fallback requires one extent starting at zero for {partition_name}")
    extent = extents[0]
    sectors = extent["last"] - extent["first"] + 1
    if sectors <= 0 or sectors * LP_SECTOR_SIZE != expected_size:
        raise PlanError(f"LP extent size does not match {partition_name}")
    if text_partition["extent_sectors"] != sectors:
        raise PlanError(f"LP extent count mismatch for {partition_name}")
    layout = report["super_layout"].get(partition_name)
    if not layout or layout["start_sector"] != extent["linear_sector"] or layout["sectors"] != sectors:
        raise PlanError(f"LP layout mismatch for {partition_name}")
    start = extent["linear_sector"] * LP_SECTOR_SIZE
    if start < 0 or start + expected_size > super_img.stat().st_size:
        raise PlanError(f"LP extent is outside the super image for {partition_name}")
    created = False
    try:
        with super_img.open("rb") as source:
            with destination.open("xb") as output:
                created = True
                source.seek(start)
                remaining = expected_size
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
    print(f"LP extent fallback: {partition_name} at sector {extent['linear_sector']} ({sectors} sectors)")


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
        self.config_src = require_directory(absolute(args.config_src))
        if not disjoint(self.config_src, self.dump):
            raise PlanError("CONFIG_SRC and DUMP must be disjoint")
        self.config_paths = {}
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
        print(f"config_src={self.config_src}")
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
        standard_names = sorted(set(self.populated) - LP_FALLBACK_PARTITIONS)
        if standard_names:
            command = [self.tool, "unpack", "-i", self.super_img, "-o", images, "-l", "1"]
            for name in standard_names:
                command += ["-p", name]
            result = self.run(command)
            (staging / "logs/imgkit_unpack.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        for name in sorted(set(self.populated) & LP_FALLBACK_PARTITIONS):
            image = images / f"{name}.img"
            if not image.exists():
                command = [self.tool, "unpack", "-i", self.super_img, "-o", images, "-l", "1", "-p", name]
                try:
                    result = self.run(command)
                    (staging / f"logs/imgkit_{name}.log").write_text(result.stdout + result.stderr, encoding="utf-8")
                except PlanError as exc:
                    if "not found in super image" not in str(exc):
                        raise
                    print(f"WARNING: {exc}")
                if not image.exists():
                    copy_lp_extent(self.super_img, self.report, name, self.populated[name]["size"], image)
        for name, item in self.populated.items():
            image = images / f"{name}.img"
            require_regular_file(image)
            actual = image.stat().st_size
            if actual != item["size"]:
                raise PlanError(f"extracted {name} size {actual} != LP size {item['size']}")
        return images

    def copy_base_images(self, staging, images):
        for source_name, destination_name in BASE_IMAGES.items():
            source = images / f"{source_name}.img"
            destination = staging / destination_name
            shutil.copy2(source, destination)
            if sha256_file(source) != sha256_file(destination):
                raise PlanError(f"hash mismatch while copying {destination_name}")

    def copy_configs(self, staging):
        destination_dir = staging / "config"
        destination_dir.mkdir()
        for filename, source in self.config_paths.items():
            destination = destination_dir / filename
            shutil.copy2(source, destination)
            if sha256_file(source) != sha256_file(destination):
                raise PlanError(f"hash mismatch while copying {filename}")

    def extract_trees(self, staging, images):
        inventory = []
        temporary = staging / "tmp"
        temporary.mkdir()
        for tree_name, image_name in TREE_IMAGES.items():
            full_image = images / f"{image_name}.img"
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
            images = self.unpack_images(staging)
            self.copy_base_images(staging, images)
            self.copy_configs(staging)
            self.extract_trees(staging, images)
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
    parser.add_argument("--config-src", required=True)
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
