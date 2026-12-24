import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from common import PlanError
from layout import PARTITION_NAMES
from repack_manifest import generate_manifest, timestamp_from_created, write_manifest

UUID = "00112233-4455-6677-8899-aabbccddeeff"
FILE_UUID = "ffeeddcc-bbaa-9988-7766-554433221100"


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def make_fixture(root):
    work = root / "work"
    dump = root / "dump"
    output = root / "out"
    config = dump / "config"
    images = dump / "images"
    for base in PARTITION_NAMES:
        (work / base).mkdir(parents=True, exist_ok=True)
        config.mkdir(parents=True, exist_ok=True)
        (config / f"{base}_fs_config").write_text("# fs\n", encoding="utf-8")
        (config / f"{base}_file_contexts").write_text("# fc\n", encoding="utf-8")
    layout = {
        "version": 1,
        "kind": "flat",
        "partitions": {
            base: {"tree": base, "mount": f"/{base}", "android_root": f"/{base}"}
            for base in PARTITION_NAMES
        },
    }
    (config / "layout.json").write_text(json.dumps(layout), encoding="utf-8")
    sizes = {
        "product_a": 4096,
        "system_a": 8192,
        "system_ext_a": 0,
        "vendor_a": 2048,
        "system_b": 1024,
        "odm_dlkm_a": 512,
    }
    groups = {"product_a": "main_a", "system_a": "main_a", "system_ext_a": "main_a", "vendor_a": "main_a", "system_b": "main_b", "odm_dlkm_a": "main_a"}
    partitions = [{"name": name, "group": groups[name], "size": size} for name, size in sizes.items()]
    used = sum(sizes.values())
    report = {
        "status": "ok",
        "errors": [],
        "metadata": {"size": "128", "max_size": "256", "slot_count": "2", "header_flags": "virtual_ab_device"},
        "block_device": {"name": "super", "size": 65536, "block_size": 4096, "alignment": 4096},
        "super_device": {"name": "super", "used_size": used, "total_size": 65536},
        "groups": [
            {"name": "default", "maximum_size": 0},
            {"name": "main_a", "maximum_size": 65536},
            {"name": "main_b", "maximum_size": 65536},
        ],
        "partitions": partitions,
    }
    logs = dump / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "layout_report.json").write_text(json.dumps(report), encoding="utf-8")
    inventory = []
    for name, size in sizes.items():
        if not size:
            continue
        image = images / name / f"{name}.img"
        image.parent.mkdir(parents=True, exist_ok=True)
        image.write_bytes(b"x" * size)
        inventory.append({"partition": name, "path": f"{name}/{name}.img", "size": size})
    (logs / "image_inventory.json").write_text(json.dumps(inventory), encoding="utf-8")
    tools = {
        "tool": executable(root / "bin/imgkit_scuti"),
        "file_tool": executable(root / "bin/file"),
        "dump_erofs": executable(root / "bin/dump.erofs"),
    }
    return work, dump, output, config, tools


def metadata():
    return {
        "file_uuid": FILE_UUID,
        "dump_uuid": UUID,
        "block_size": 4096,
        "features": ["sb_csum", "mtime"],
        "created": time.ctime(1234567890),
    }


class RepackManifestTests(unittest.TestCase):
    def generate(self, root, selected=None, sar=False):
        work, dump, output, config, tools = make_fixture(root)
        selected = ["product"] if selected is None else selected
        if sar:
            layout_path = config / "layout.json"
            layout = json.loads(layout_path.read_text(encoding="utf-8"))
            layout["kind"] = "sar"
            layout["partitions"]["system"] = {"tree": "system", "mount": "/", "android_root": "/"}
            layout_path.write_text(json.dumps(layout), encoding="utf-8")
        with patch("repack_manifest.inspect_image", return_value=metadata()):
            manifest = generate_manifest(
                dump,
                work,
                output,
                config,
                selected,
                tool=str(tools["tool"]),
                file_tool=str(tools["file_tool"]),
                dump_erofs=str(tools["dump_erofs"]),
            )
        return manifest, work, dump, output

    def test_generates_editable_partition_and_preserves_bases(self):
        with tempfile.TemporaryDirectory() as temporary:
            manifest, _work, _dump, _output = self.generate(Path(temporary))
            self.assertEqual(len(manifest["partitions"]), 1)
            partition = manifest["partitions"][0]
            self.assertEqual(partition["name"], "product_a")
            self.assertEqual(partition["tree"], "product")
            self.assertEqual(partition["mount"], "/product")
            self.assertEqual(partition["uuid"], UUID)
            self.assertEqual(partition["expected"]["file_uuid"], FILE_UUID)
            self.assertEqual(partition["expected"]["dump_uuid"], UUID)
            self.assertEqual(partition["timestamp"], 1234567890)
            self.assertEqual(partition["slot_size"], 4096)
            self.assertEqual(partition["max_size"], 4096)
            self.assertEqual(
                {item["name"] for item in manifest["base_images"]},
                {"system_a", "vendor_a", "system_b", "odm_dlkm_a"},
            )
            super_partitions = {item["name"]: item for item in manifest["super"]["partitions"]}
            self.assertEqual(super_partitions["product_a"]["source"], "product_a")
            self.assertEqual(super_partitions["system_b"]["source"], "system_b")
            self.assertEqual(super_partitions["system_ext_a"]["size"], 0)
            self.assertNotIn("source", super_partitions["system_ext_a"])
            self.assertEqual(manifest["super"]["metadata_size"], 256)
            self.assertEqual(manifest["super"]["slots"], 2)
            self.assertTrue(manifest["super"]["virtual_ab"])
            self.assertEqual(manifest["layout"]["kind"], "flat")

    def test_sar_layout_is_embedded(self):
        with tempfile.TemporaryDirectory() as temporary:
            manifest, _work, _dump, _output = self.generate(Path(temporary), selected=["system"], sar=True)
            partition = manifest["partitions"][0]
            self.assertEqual(partition["name"], "system_a")
            self.assertEqual(partition["tree"], "system")
            self.assertEqual(partition["mount"], "/")
            self.assertEqual(manifest["layout"]["kind"], "sar")

    def test_manifest_output_is_protected_and_replace_is_explicit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, work, _dump, _output = self.generate(root)
            output = root / "cfg/repack.json"
            write_manifest(manifest, output, protected_roots=(work,))
            with self.assertRaises(PlanError):
                write_manifest(manifest, output, protected_roots=(work,))
            write_manifest(manifest, output, replace=True, protected_roots=(work,))
            with self.assertRaises(PlanError):
                write_manifest(manifest, work / "repack.json", protected_roots=(work,))

    def test_requires_an_explicit_edited_partition(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(PlanError):
                self.generate(Path(temporary), selected=[])

    def test_unreproducible_created_timestamp_fails_closed(self):
        with self.assertRaises(PlanError):
            timestamp_from_created("not-a-timestamp")


if __name__ == "__main__":
    unittest.main()
