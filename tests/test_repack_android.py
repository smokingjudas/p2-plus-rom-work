import argparse
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from common import PlanError
from repack_android import AndroidRepack, main

UUID = "00112233-4455-6677-8899-aabbccddeeff"
LABEL = "u:object_r:system_file:s0"
ANDROID_HELP = """--fs-config-file=X
--file-contexts=X
--mount-point=X
--mkfs-time
--preserve-mtime
"""


def write(path, text, mode=0o755):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def make_fixture(root, mkfs_help=ANDROID_HELP, expected_blocks=99):
    work = root / "work"
    tree = work / "product"
    tree.mkdir(parents=True)
    fs = write(root / "config/fs", f"product {os.getuid()} {os.getgid()} 0755\n", 0o644)
    fc = write(root / "config/fc", f"/product {LABEL}\n", 0o644)
    output = root / "out"
    dump = write(
        root / "bin/dump.erofs",
        "#!/usr/bin/env python3\n"
        f"print('Filesystem UUID: {UUID}')\n"
        "print('Filesystem created: test time')\n"
        "print('Filesystem blocksize: 4096')\n"
        "print('Filesystem blocks: 99')\n"
        "print('Filesystem features: sb_csum')\n",
    )
    file_tool = write(
        root / "bin/file",
        "#!/usr/bin/env python3\n"
        f"print('EROFS filesystem, uuid={UUID}')\n",
    )
    tool = write(
        root / "bin/imgkit_scuti",
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "args=sys.argv[1:]\n"
        "if args and args[0]=='unpack':\n"
        "    print('product_a')\n"
        "else:\n"
        "    output=args[args.index('-o')+1]\n"
        "    open(output,'wb').write(b'super')\n",
    )
    mkfs = write(
        root / "bin/mkfs.erofs",
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "args=sys.argv[1:]\n"
        "if '--help' in args:\n"
        f"    print({mkfs_help!r})\n"
        "else:\n"
        "    open(args[-2],'wb').write(b'erofs')\n",
    )
    manifest = {
        "work_root": str(work),
        "output_root": str(output),
        "tool": str(tool),
        "file_tool": str(file_tool),
        "dump_erofs": str(dump),
        "block_size": 4096,
        "erofs": {
            "compress": "lz4hc",
            "compress_level": 9,
            "compress_level_option": None,
            "timestamp": None,
            "extra_args": [],
        },
        "partitions": [{
            "name": "product_a",
            "mount": "/product",
            "tree": "product",
            "fs_config": str(fs),
            "file_contexts": str(fc),
            "output": str(output / "product_a.img"),
            "uuid": UUID,
            "slot_size": 4096,
            "max_size": 4096,
            "timestamp": 1234567890,
            "expected": {
                "file_uuid": UUID,
                "dump_uuid": UUID,
                "block_size": 4096,
                "features": ["sb_csum"],
                "created": "test time",
                "blocks": expected_blocks,
            },
        }],
        "base_images": [],
        "super": {
            "output": str(output / "super.img"),
            "device_size": 65536,
            "metadata_size": 4096,
            "slots": 1,
            "alignment": 4096,
            "block_size": 4096,
            "name": "super",
            "groups": [{"name": "main_a", "size": 8192}],
            "partitions": [{"name": "product_a", "group": "main_a", "source": "product_a"}],
            "expected_listing": ["product_a"],
        },
    }
    path = write(root / "repack.json", json.dumps(manifest), 0o644)
    return path, output, manifest


def args(manifest, mkfs, tool, apply=False, replace=False):
    return argparse.Namespace(
        manifest=str(manifest),
        mkfs=str(mkfs),
        img=str(tool),
        layout=None,
        apply=apply,
        replace=replace,
    )


class AndroidRepackTests(unittest.TestCase):
    def test_direct_command_preserves_android_metadata_and_timestamps(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, output, _value = make_fixture(root)
            value = json.loads(manifest.read_text(encoding="utf-8"))
            namespace = args(manifest, root / "bin/mkfs.erofs", root / "bin/imgkit_scuti")
            plan = AndroidRepack(namespace)
            command = plan.erofs_command(plan.partitions[0], output / "product_a.img")
            self.assertEqual(command[command.index("-T") + 1], "1234567890")
            self.assertIn("--mkfs-time", command)
            self.assertIn("--preserve-mtime", command)
            self.assertIn(f"--fs-config-file={value['partitions'][0]['fs_config']}", command)
            self.assertIn(f"--file-contexts={value['partitions'][0]['file_contexts']}", command)
            self.assertEqual(command[command.index("-z") + 1], "lz4hc,9")
            self.assertNotIn("-W", command)
            self.assertFalse(any("dedupe" in str(part) or "fragments" in str(part) for part in command))
            self.assertFalse(output.exists())

    def test_android_metadata_options_are_mandatory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, _output, _value = make_fixture(root, mkfs_help="--file-contexts=X\n--mount-point=X\n--mkfs-time\n")
            with self.assertRaises(PlanError):
                AndroidRepack(args(manifest, root / "bin/mkfs.erofs", root / "bin/imgkit_scuti"))

    def test_experimental_mkfs_arguments_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, _output, value = make_fixture(root)
            value["erofs"]["mkfs_extra_args"] = ["-Ededupe"]
            manifest.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaises(PlanError):
                AndroidRepack(args(manifest, root / "bin/mkfs.erofs", root / "bin/imgkit_scuti"))

    def test_empty_metadata_configs_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, _output, value = make_fixture(root)
            Path(value["partitions"][0]["fs_config"]).write_text("# no entries\n", encoding="utf-8")
            with self.assertRaises(PlanError):
                AndroidRepack(args(manifest, root / "bin/mkfs.erofs", root / "bin/imgkit_scuti"))

    def test_strict_expected_validation_remains_transactional(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, output, _value = make_fixture(root, expected_blocks=100)
            plan = AndroidRepack(args(manifest, root / "bin/mkfs.erofs", root / "bin/imgkit_scuti", apply=True))
            plan.preflight()
            with self.assertRaises(PlanError):
                plan.apply()
            self.assertFalse((output / "product_a.img").exists())
            self.assertFalse((output / "super.img").exists())

    def test_direct_apply_uses_transaction_and_super_packer(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, output, _value = make_fixture(root)
            plan = AndroidRepack(args(manifest, root / "bin/mkfs.erofs", root / "bin/imgkit_scuti", apply=True))
            plan.preflight()
            plan.apply()
            self.assertEqual((output / "product_a.img").read_bytes(), b"erofs")
            self.assertEqual((output / "super.img").read_bytes(), b"super")

    def test_apply_requires_roundtrip_attestation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest, _output, _value = make_fixture(root)
            argv = [
                "repack_android.py", "--manifest", str(manifest),
                "--mkfs", str(root / "bin/mkfs.erofs"),
                "--img", str(root / "bin/imgkit_scuti"), "--apply",
            ]
            with patch("sys.argv", argv), patch("repack_android.AndroidRepack") as plan:
                self.assertEqual(main(), 1)
                plan.assert_not_called()


if __name__ == "__main__":
    unittest.main()
