import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from prepare_stock import CONFIG_FILES, PrepareStock, copy_lp_extent, is_drvfs, locate_image, parse_superblock
from common import PlanError, require_executable
from layout import detect_layout
from super_layout import analyze

PARTITION_SIZES = {
    "odm_dlkm_a": 512,
    "product_a": 1024,
    "system_a": 1536,
    "system_dlkm_a": 2048,
    "system_ext_a": 2560,
    "vendor_a": 3072,
    "vendor_dlkm_a": 3584,
    "system_b": 4096,
}


def layout_fixture():
    partitions = []
    table = []
    layout = []
    start = 2048
    for name, size in PARTITION_SIZES.items():
        sectors = size // 512
        group = "main_b" if name.endswith("_b") else "main_a"
        partitions.append({"name": name, "group_name": group, "is_dynamic": True, "size": str(size)})
        table.append(
            f"  Name: {name}\n  Group: {group}\n  Attributes: readonly\n  Extents:\n"
            f"    0 .. {sectors - 1} linear super {start}\n"
        )
        layout.append(f"super: {start} .. {start + sectors}: {name} ({sectors} sectors)")
        start += sectors + 2048
    total_bytes = (start + 2048) * 512
    used = sum(PARTITION_SIZES.values())
    data = {
        "partitions": partitions,
        "groups": [
            {"name": "default"},
            {"name": "main_a", "maximum_size": str(total_bytes)},
            {"name": "main_b", "maximum_size": str(total_bytes)},
        ],
        "block_devices": [{"name": "super", "size": str(total_bytes), "block_size": "4096", "alignment": "512"}],
        "super_device": {"name": "super", "used_size": str(used), "total_size": str(total_bytes)},
    }
    text = "Slot 0:\nPartition table:\n" + "\n".join(table)
    text += "Super partition layout:\n" + "\n".join(layout)
    text += "\nBlock device table:\nGroup table:\n"
    return data, text


def executable(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


class PrepareStockTests(unittest.TestCase):
    def test_superblock_size_and_magic(self):
        text = """Filesystem magic number:                      0xE0F5E1E2
Filesystem blocksize:                         4096
Filesystem blocks:                            10
"""
        self.assertEqual(parse_superblock(text), (4096, 10, 40960))

    def test_superblock_rejects_wrong_magic(self):
        text = """Filesystem magic number:                      0x12345678
Filesystem blocksize:                         4096
Filesystem blocks:                            10
"""
        with self.assertRaises(PlanError):
            parse_superblock(text)

    def test_drvfs_workspace_is_refused(self):
        self.assertTrue(is_drvfs(Path("/mnt/c/Users/Example/work")))
        self.assertTrue(is_drvfs(Path("/mnt/f/stock")))
        self.assertFalse(is_drvfs(Path("/home/end/work")))

    def test_executable_symlink_is_resolved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            real_dir = root / "real-tools"
            real_dir.mkdir()
            tool = real_dir / "tool"
            executable(tool, "#!/bin/sh\nexit 0\n")
            link = root / "linked-tools"
            link.symlink_to(real_dir, target_is_directory=True)
            self.assertEqual(require_executable(link / "tool"), tool.resolve())

    def test_lp_extent_fallback_copies_exact_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data, text = layout_fixture()
            report = analyze(data, text, [])
            total = int(data["block_devices"][0]["size"])
            payload = bytes(index % 251 for index in range(total))
            super_img = root / "super.img"
            super_img.write_bytes(payload)
            partition = next(item for item in data["partitions"] if item["name"] == "system_b")
            size = int(partition["size"])
            destination = root / "system_b.img"
            copy_lp_extent(super_img, report, "system_b", size, destination)
            start = report["text_partitions"]["system_b"]["extents"][0]["linear_sector"] * 512
            self.assertEqual(destination.read_bytes(), payload[start:start + size])
            existing = root / "existing.img"
            existing.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                copy_lp_extent(super_img, report, "system_b", size, existing)
            self.assertEqual(existing.read_bytes(), b"keep")

    def test_nested_image_path_detection(self):
        with tempfile.TemporaryDirectory() as temporary:
            images = Path(temporary) / "images"
            nested = images / "nested"
            nested.mkdir(parents=True)
            image = nested / "odm_dlkm_a.img"
            image.write_bytes(b"x" * 512)
            self.assertEqual(locate_image(images, "odm_dlkm_a", 512), image)
            with self.assertRaisesRegex(PlanError, "output files"):
                locate_image(images, "product_a", 512)

    def test_slot_stripped_image_alias(self):
        with tempfile.TemporaryDirectory() as temporary:
            images = Path(temporary) / "images"
            images.mkdir()
            image = images / "odm_dlkm.img"
            image.write_bytes(b"x" * 512)
            self.assertEqual(locate_image(images, "odm_dlkm_a", 512), image)

    def test_multiple_lp_extents(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = bytes(index % 251 for index in range(40 * 512))
            super_img = root / "super.img"
            super_img.write_bytes(payload)
            report = {
                "text_partitions": {
                    "system_b": {
                        "extents": [
                            {"first": 0, "last": 1, "linear_sector": 10},
                            {"first": 2, "last": 3, "linear_sector": 20},
                        ],
                        "extent_sectors": 4,
                    }
                },
                "super_layout": {},
            }
            destination = root / "system_b.img"
            copy_lp_extent(super_img, report, "system_b", 4 * 512, destination)
            expected = payload[10 * 512:12 * 512] + payload[20 * 512:22 * 512]
            self.assertEqual(destination.read_bytes(), expected)

    def test_generated_configs_use_pack_source_and_mount(self):
        with tempfile.TemporaryDirectory() as temporary:
            staging = Path(temporary) / "staging"
            staging.mkdir()
            for name in ("product", "system", "system_ext", "vendor"):
                (staging / name).mkdir(parents=True, exist_ok=True)
            (staging / "system/etc").mkdir(parents=True, exist_ok=True)
            layout = detect_layout(staging)
            plan = PrepareStock.__new__(PrepareStock)
            plan.config_paths = {}
            with patch("prepare_stock.generate_metadata", return_value=("# fs\\n", "# fc\\n", [])) as generate:
                plan.prepare_configs(staging)
            self.assertEqual(generate.call_count, len(layout.pack_entries()))
            for tree_name, source_relative, mount_point in layout.pack_entries():
                generate.assert_any_call(staging / source_relative, mount_point)
                self.assertEqual((staging / "config" / f"{tree_name}_fs_config").read_text(), "# fs\\n")
                self.assertEqual((staging / "config" / f"{tree_name}_file_contexts").read_text(), "# fc\\n")

    def test_sar_configs_use_whole_system_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            staging = Path(temporary) / "staging"
            for name in ("product", "system_ext", "vendor"):
                (staging / name).mkdir(parents=True, exist_ok=True)
            (staging / "system/system/etc").mkdir(parents=True, exist_ok=True)
            (staging / "system/init.environ.rc").write_text("# root\n", encoding="utf-8")
            for name in ("product", "system_ext", "vendor"):
                (staging / "system" / name).mkdir(parents=True, exist_ok=True)
            plan = PrepareStock.__new__(PrepareStock)
            plan.config_paths = {}
            plan.layout_value = None
            with patch("prepare_stock.generate_metadata", return_value=("# fs\\n", "# fc\\n", [])) as generate:
                plan.prepare_configs(staging)
            generate.assert_any_call(staging / "system", "/")
            self.assertIn(
                '"kind": "sar"',
                (staging / "config/layout.json").read_text(encoding="utf-8"),
            )

    def test_full_dry_run_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stock = root / "stock"
            stock.mkdir()
            (stock / "super.img").write_bytes(b"stock")
            config = root / "config"
            config.mkdir()
            for filename in CONFIG_FILES:
                (config / filename).write_text(filename, encoding="utf-8")
            data, text = layout_fixture()
            (root / "layout.json").write_text(json.dumps(data), encoding="utf-8")
            (root / "layout.txt").write_text(text, encoding="utf-8")
            lp_dump = root / "lpdumps"
            executable(
                lp_dump,
                "#!/usr/bin/env python3\n"
                "import pathlib, sys\n"
                "root = pathlib.Path(__file__).parent\n"
                "name = 'layout.json' if '-j' in sys.argv else 'layout.txt'\n"
                "sys.stdout.write((root / name).read_text())\n",
            )
            imgkit = root / "imgkit_scuti"
            names = ", ".join(repr(name) for name in PARTITION_SIZES)
            executable(
                imgkit,
                "#!/usr/bin/env python3\n"
                "import sys\n"
                "if '--list' in sys.argv:\n"
                f"    print('\\n'.join([{names}]))\n",
            )
            fsck = root / "fsck.erofs"
            executable(fsck, "#!/bin/sh\nexit 0\n")
            dump_erofs = root / "dump.erofs"
            executable(dump_erofs, "#!/bin/sh\nexit 0\n")
            dump = root / "prepared"
            command = [
                sys.executable,
                str(ROOT / "scripts/prepare_stock.py"),
                "--workspace", str(root / "workspace"),
                "--stock-rom", str(stock),
                "--super-img", str(stock / "super.img"),
                "--dump", str(dump),
                "--config-src", str(config),
                "--tool", str(imgkit),
                "--lp-dump", str(lp_dump),
                "--fsck-erofs", str(fsck),
                "--dump-erofs", str(dump_erofs),
            ]
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Dry run only", result.stdout)
            self.assertIn("system_b", result.stdout)
            self.assertFalse(dump.exists())
            generated_command = command.copy()
            config_index = generated_command.index("--config-src")
            del generated_command[config_index:config_index + 2]
            generated_command[generated_command.index("--dump") + 1] = str(root / "generated-prepared")
            generated_result = subprocess.run(generated_command, capture_output=True, text=True, check=False)
            self.assertEqual(generated_result.returncode, 0, generated_result.stderr)
            self.assertIn("generated-from-extracted-trees", generated_result.stdout)


if __name__ == "__main__":
    unittest.main()
