import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from airgap import edit_properties, edit_rc
from common import PlanError, resolve_under, safe_relative
from debloat import Debloat
from fstab import edit_fstab
from image_info import compare_expected, parse_dump_superblock, parse_file_uuid
from install_files import Installer
from metadata import add_fc_entry, add_fs_entry, load_fc, load_fs, remove_fc_path, remove_fs_path
from repack import Repack


UUID = "11111111-1111-1111-1111-111111111111"
LABEL = "u:object_r:system_file:s0"


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def args(manifest, work, backup, apply=False):
    return argparse.Namespace(manifest=str(manifest), work_root=str(work), backup_root=str(backup), apply=apply)


class PathAndMetadataTests(unittest.TestCase):
    def test_traversal_and_symlink_are_refused(self):
        with self.assertRaises(PlanError):
            safe_relative("../escape")
        with self.assertRaises(PlanError):
            safe_relative("/absolute")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "root"
            outside = Path(temporary) / "outside"
            root.mkdir()
            outside.mkdir()
            (root / "link").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(PlanError):
                resolve_under(root, "link/file")

    def test_metadata_parent_entries_and_conflicts(self):
        fs_lines = ["product/app 999 999 0755", "# keep"]
        fs_entries = [["product/app", "999", "999", "0755"]]
        self.assertTrue(add_fs_entry(fs_lines, fs_entries, "product/app/New", 999, 999, 0o755))
        self.assertIn("product/app/New 999 999 0755", fs_lines)
        with self.assertRaises(PlanError):
            add_fs_entry(fs_lines, fs_entries, "product/app/New", 999, 999, 0o644)
        fc_lines = ["/product(/.*)? u:object_r:system_file:s0"]
        fc_entries = [["/product(/.*)?", "u:object_r:system_file:s0"]]
        with self.assertRaises(PlanError):
            add_fc_entry(fc_lines, fc_entries, "/product/app/New", LABEL)
        self.assertFalse(add_fc_entry(fc_lines, fc_entries, "/product/app/New", LABEL, True))

    def test_metadata_removal_preserves_unrelated_lines(self):
        fs_lines = ["# keep", "product/app 999 999 0755", "product/app/Old 999 999 0755", "product/app/Old/file 999 999 0644"]
        fs_entries = [line.split() for line in fs_lines[1:]]
        remove_fs_path(fs_lines, fs_entries, "product/app/Old")
        self.assertEqual(fs_lines, ["# keep", "product/app 999 999 0755"])
        fc_lines = ["/product(/.*)? u:object_r:system_file:s0", "/product/app/Old u:object_r:system_file:s0"]
        fc_entries = [["/product(/.*)?", "u:object_r:system_file:s0"], ["/product/app/Old", "u:object_r:system_file:s0"]]
        remove_fc_path(fc_lines, fc_entries, "/product/app/Old")
        self.assertEqual(fc_lines, ["/product(/.*)? u:object_r:system_file:s0"])


class EditorTests(unittest.TestCase):
    def test_airgap_multiple_services_and_idempotence(self):
        text = "service one /system/bin/one\n    user root\nservice two /system/bin/two\n    user root\non property:x\n    start one\n    start two\n"
        updated, changed, found = edit_rc(text, "one")
        self.assertTrue(changed)
        self.assertTrue(found)
        self.assertIn("    disabled\n", updated)
        self.assertIn("# start one", updated)
        self.assertIn("    start two\n", updated)
        again, changed_again, _ = edit_rc(updated, "one")
        self.assertFalse(changed_again)
        self.assertEqual(again, updated)
        updated_two, _, _ = edit_rc(updated, "two")
        self.assertIn("# start two", updated_two)
        self.assertEqual(edit_properties("a=1\na=2\n", "a", "3"), "a=3\n")

    def test_fstab_preserves_fields_and_comments(self):
        text = "# comment\n/dev/block/sdc58 /data f2fs defaults,fileencryption=ice,forceencrypt=footer,avb=1 0 0\n"
        updated = edit_fstab(text, ["fileencryption", "forceencrypt", "avb"])
        self.assertIn("/data f2fs defaults 0 0", updated)
        self.assertTrue(updated.startswith("# comment\n"))
        with self.assertRaises(PlanError):
            edit_fstab("/dev/x /data f2fs fileencryption=ice 0 0\n", ["fileencryption"])

    def test_fstab_removes_trailing_option_fields(self):
        text = (
            "/dev/x /data f2fs noatime,inlinecrypt 0 0 fileencryption=ice\n"
            "/dev/y /metadata ext4 defaults 0 0 forceencrypt=footer,errors=panic # fileencryption=ice\n"
            "/dev/z /data f2fs defaults 0 0 fileencryption=ice errors=panic\n"
        )
        options = ["fileencryption", "forceencrypt"]
        updated = edit_fstab(text, options)
        self.assertEqual(
            updated,
            "/dev/x /data f2fs noatime,inlinecrypt 0 0\n"
            "/dev/y /metadata ext4 defaults 0 0 errors=panic # fileencryption=ice\n"
            "/dev/z /data f2fs defaults 0 0 errors=panic\n",
        )
        self.assertEqual(edit_fstab(updated, options), updated)

    def test_fstab_option_removal_does_not_interpret_escapes(self):
        text = "/dev/x /data f2fs defaults 0 0 fileencryption=ice\\s\n"
        self.assertEqual(
            edit_fstab(text, ["fileencryption"]),
            "/dev/x /data f2fs defaults 0 0\n",
        )


class DebloatTests(unittest.TestCase):
    def make_fixture(self, temporary):
        root = Path(temporary)
        work = root / "work"
        product = work / "product"
        write(product / "app/Old/Old.apk", "old")
        (product / "priv-app").mkdir(parents=True, exist_ok=True)
        fs = write(root / "config/fs_config", f"product/app {os.getuid()} {os.getgid()} 0755\nproduct/app/Old {os.getuid()} {os.getgid()} 0755\n")
        fc = write(root / "config/file_contexts", f"/product/app {LABEL}\n/product/app/Old {LABEL}\n")
        source = write(root / "source/New.apk", "new")
        aapt = write(root / "bin/aapt", "#!/bin/sh\nprintf \"package: name='com.example.new' versionCode='1'\\n\"\n", 0o755)
        manifest = {
            "product_tree": "product",
            "fs_config": str(fs),
            "file_contexts": str(fc),
            "fs_prefix": "product/",
            "fc_prefix": "/product",
            "aapt": str(aapt),
            "allow_unsupported_xattrs": True,
            "remove": [{"path": "app/Old"}],
            "install": [{
                "source": str(source), "sha256": digest(source), "destination": "app/New/New.apk",
                "package": "com.example.new", "uid": os.getuid(), "gid": os.getgid(),
                "mode": 0o644, "directory_mode": 0o755, "label": LABEL,
            }],
        }
        manifest_path = write(root / "debloat.json", json.dumps(manifest))
        return root, work, product, fs, fc, manifest_path

    def test_debloat_dry_run_apply_and_repeat(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, work, product, fs, fc, manifest = self.make_fixture(temporary)
            backup = root / "backup"
            original_fs = fs.read_text()
            original_fc = fc.read_text()
            plan = Debloat(args(manifest, work, backup))
            plan.preflight()
            self.assertTrue((product / "app/Old/Old.apk").exists())
            self.assertFalse((product / "app/New/New.apk").exists())
            self.assertEqual(fs.read_text(), original_fs)
            self.assertEqual(fc.read_text(), original_fc)
            apply = Debloat(args(manifest, work, backup, True))
            apply.preflight()
            apply.apply()
            self.assertFalse((product / "app/Old/Old.apk").exists())
            self.assertEqual((product / "app/New/New.apk").read_text(), "new")
            self.assertTrue((backup / "product_tree/app/Old/Old.apk").exists())
            self.assertIn("product/app/New", fs.read_text())
            repeat = Debloat(args(manifest, work, backup, True))
            repeat.preflight()
            repeat.apply()
            self.assertEqual((product / "app/New/New.apk").read_text(), "new")

    def test_debloat_rejects_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, work, product, fs, fc, manifest_path = self.make_fixture(temporary)
            manifest = json.loads(manifest_path.read_text())
            manifest["install"][0]["sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaises(PlanError):
                Debloat(args(manifest_path, work, root / "backup"))


class InstallerTests(unittest.TestCase):
    def test_install_and_hash_refusal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            system = work / "system/system"
            system.mkdir(parents=True)
            fs = write(root / "config/fs", f"system/system {os.getuid()} {os.getgid()} 0755\n")
            fc = write(root / "config/fc", f"/system/system {LABEL}\n")
            source = write(root / "payload/file", "payload")
            manifest = {
                "root": "system/system", "fs_config": str(fs), "file_contexts": str(fc),
                "fs_prefix": "system/system/", "fc_prefix": "/system",
                "root_fs_path": "system/system", "root_fc_path": "/system/system",
                "allow_unsupported_xattrs": True,
                "files": [{"source": str(source), "sha256": digest(source), "destination": "bin/test.sh", "uid": os.getuid(), "gid": os.getgid(), "mode": 0o755, "label": LABEL}],
            }
            manifest_path = write(root / "install.json", json.dumps(manifest))
            backup = root / "backup"
            plan = Installer(args(manifest_path, work, backup))
            plan.preflight()
            self.assertFalse((system / "bin/test.sh").exists())
            apply = Installer(args(manifest_path, work, backup, True))
            apply.preflight()
            apply.apply()
            self.assertEqual((system / "bin/test.sh").read_text(), "payload")
            self.assertTrue((system / "bin/test.sh").stat().st_mode & stat.S_IXUSR)
            manifest["files"][0]["sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaises(PlanError):
                Installer(args(manifest_path, work, root / "backup2"))


class PayloadTests(unittest.TestCase):
    def test_firstboot_payload_has_no_triggers(self):
        rc = (ROOT / "payload/firstboot_setup.rc").read_text()
        self.assertIn("    disabled\n", rc)
        self.assertNotIn("on property", rc)
        self.assertNotIn("    start firstboot_setup", rc)


class ImageAndRepackTests(unittest.TestCase):
    def test_uuid_and_superblock_mismatch(self):
        file_output = f"EROFS filesystem, uuid={UUID.upper()}"
        self.assertEqual(parse_file_uuid(file_output), UUID.upper())
        dump = f"Filesystem UUID: {UUID}\nFilesystem created: test time\nFilesystem blocksize: 4096\nFilesystem blocks: 99\nFilesystem root nid: 1\nFilesystem inode count: 1\nFilesystem features: sb_csum mtime\n"
        actual = parse_dump_superblock(dump)
        actual["file_uuid"] = UUID
        compare_expected(actual, {"dump_uuid": UUID, "blocks": 99, "features": ["mtime", "sb_csum"]})
        with self.assertRaises(PlanError):
            compare_expected(actual, {"file_uuid": "22222222-2222-2222-2222-222222222222"})
        with self.assertRaises(PlanError):
            compare_expected(actual, {"blocks": 100})

    def make_repack_fixture(self, temporary, expected_blocks=99):
        root = Path(temporary)
        work = root / "work"
        tree = work / "product"
        tree.mkdir(parents=True)
        fs = write(root / "config/fs", f"product/app {os.getuid()} {os.getgid()} 0755\n")
        fc = write(root / "config/fc", f"/product/app {LABEL}\n")
        output = root / "out"
        dump = root / "bin/dump.erofs"
        file_tool = root / "bin/file"
        tool = root / "bin/imgkit_scuti"
        write(dump, "#!/usr/bin/env python3\nprint('Filesystem UUID: " + UUID + "')\nprint('Filesystem created: test time')\nprint('Filesystem blocksize: 4096')\nprint('Filesystem blocks: 99')\nprint('Filesystem root nid: 1')\nprint('Filesystem inode count: 1')\nprint('Filesystem features: sb_csum')\n", 0o755)
        write(file_tool, "#!/usr/bin/env python3\nprint('EROFS filesystem, uuid=" + UUID + "')\n", 0o755)
        write(tool, "#!/usr/bin/env python3\nimport sys\nargs=sys.argv[1:]\nif args and args[0]=='unpack':\n    print('product_a')\nelse:\n    output=args[args.index('-o')+1]\n    open(output,'wb').write(b'image')\n", 0o755)
        manifest = {
            "work_root": str(work), "output_root": str(output), "tool": str(tool),
            "file_tool": str(file_tool), "dump_erofs": str(dump), "block_size": 4096,
            "erofs": {"compress": "lz4"},
            "partitions": [{
                "name": "product_a", "mount": "/product", "tree": "product",
                "fs_config": str(fs), "file_contexts": str(fc), "output": str(output / "product_a.img"),
                "uuid": UUID, "slot_size": 4096, "max_size": 4096,
                "expected": {"file_uuid": UUID, "dump_uuid": UUID, "block_size": 4096, "features": ["sb_csum"], "created": "test time", "blocks": expected_blocks},
            }],
            "base_images": [],
            "super": {
                "output": str(output / "super.img"), "device_size": 65536, "metadata_size": 4096,
                "slots": 1, "alignment": 4096, "block_size": 4096, "name": "super",
                "groups": [{"name": "main_a", "size": 8192}],
                "partitions": [{"name": "product_a", "group": "main_a", "source": "product_a"}],
                "expected_listing": ["product_a"],
            },
        }
        manifest_path = write(root / "repack.json", json.dumps(manifest))
        return root, output, manifest_path

    def test_repack_base_image_reference(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, output, manifest = self.make_repack_fixture(temporary)
            base = write(root / "base/odm_dlkm.img", "base")
            value = json.loads(manifest.read_text())
            value["base_images"] = [{"name": "odm_dlkm_a", "image": str(base), "size": 4096}]
            value["super"]["partitions"].append({"name": "odm_dlkm_a", "group": "main_a", "source": "odm_dlkm_a"})
            path = write(root / "repack-base.json", json.dumps(value))
            plan = Repack(argparse.Namespace(manifest=str(path), apply=False, replace=False))
            command = plan.super_command(output / "super.img")
            self.assertIn(f"odm_dlkm_a={base}", command)
            self.assertIn("odm_dlkm_a:readonly:4096:main_a", command)

    def test_repack_default_group_and_listing_omission(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, output, manifest = self.make_repack_fixture(temporary)
            value = json.loads(manifest.read_text())
            value["super"]["groups"].insert(0, {"name": "default", "size": 0})
            base = write(root / "base/system_b.img", "base")
            value["base_images"] = [{"name": "system_b", "image": str(base), "size": 4096}]
            value["super"]["groups"].append({"name": "main_b", "size": 4096})
            value["super"]["partitions"].append({"name": "system_b", "group": "main_b", "source": "system_b"})
            value["super"].pop("expected_listing")
            path = write(root / "repack-omission.json", json.dumps(value))
            plan = Repack(argparse.Namespace(manifest=str(path), apply=False, replace=False))
            self.assertNotIn("default:0", plan.super_command(output / "super.img"))
            apply = Repack(argparse.Namespace(manifest=str(path), apply=True, replace=False))
            apply.preflight()
            apply.apply()
            self.assertTrue((output / "super.img").exists())
            value["super"]["expected_listing"] = ["product_a", "system_b"]
            strict_path = write(root / "repack-strict.json", json.dumps(value))
            strict = Repack(argparse.Namespace(manifest=str(strict_path), apply=True, replace=True))
            strict.preflight()
            with self.assertRaises(PlanError):
                strict.apply()

    def test_repack_rejects_group_overflow(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, output, manifest = self.make_repack_fixture(temporary)
            value = json.loads(manifest.read_text())
            value["super"]["groups"][0]["size"] = 1
            path = write(root / "repack-overflow.json", json.dumps(value))
            with self.assertRaises(PlanError):
                Repack(argparse.Namespace(manifest=str(path), apply=False, replace=False))

    def test_repack_dry_run_and_transactional_apply(self):
        with tempfile.TemporaryDirectory() as temporary:
            root, output, manifest = self.make_repack_fixture(temporary)
            namespace = argparse.Namespace(manifest=str(manifest), apply=False, replace=False)
            plan = Repack(namespace)
            plan.preflight()
            self.assertFalse((output / "product_a.img").exists())
            command = plan.super_command(output / "super.img")
            self.assertIn("product_a:readonly:4096:main_a", command)
            failing_manifest = json.loads(manifest.read_text())
            failing_manifest["partitions"][0]["expected"]["blocks"] = 100
            failing_path = write(root / "repack-fail.json", json.dumps(failing_manifest))
            failing = Repack(argparse.Namespace(manifest=str(failing_path), apply=True, replace=False))
            failing.preflight()
            with self.assertRaises(PlanError):
                failing.apply()
            self.assertFalse((output / "product_a.img").exists())
            self.assertFalse((output / "super.img").exists())
            apply = Repack(argparse.Namespace(manifest=str(manifest), apply=True, replace=False))
            apply.preflight()
            apply.apply()
            self.assertEqual((output / "product_a.img").read_bytes(), b"image")
            self.assertEqual((output / "super.img").read_bytes(), b"image")


if __name__ == "__main__":
    unittest.main()
