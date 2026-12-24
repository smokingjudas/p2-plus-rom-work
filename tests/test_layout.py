import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from airgap import run as run_airgap
from common import PlanError
from fstab import run as run_fstab
from init_manifest import collect_services
from install_files import Installer
from layout import PARTITION_NAMES, detect_layout, layout_request, parse_layout
from repack import Repack


def write(path, content=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def make_work(root, kind):
    work = root / "work"
    for name in PARTITION_NAMES:
        (work / name).mkdir(parents=True, exist_ok=True)
    if kind == "flat":
        write(work / "system/build.prop", "ro.carrier=stock\n")
        write(work / "system/etc/init/system.rc", "service system.test /system/bin/test\n")
    elif kind == "nested":
        write(work / "system/system/build.prop", "ro.carrier=stock\n")
        write(work / "system/system/etc/init/system.rc", "service system.test /system/bin/test\n")
    elif kind == "sar":
        write(work / "system/init.environ.rc", "# root\n")
        write(work / "system/system/build.prop", "ro.carrier=stock\n")
        write(work / "system/system/etc/init/system.rc", "service system.test /system/bin/test\n")
        write(work / "system/etc/init/root.rc", "service root.test /system/bin/root\n")
        for name in PARTITION_NAMES:
            if name != "system":
                (work / "system" / name).mkdir(parents=True, exist_ok=True)
    else:
        raise ValueError(kind)
    for name in PARTITION_NAMES:
        if name == "system":
            continue
        write(
            work / name / "etc/init" / f"{name}.rc",
            f"service {name}.test /{name}/bin/test\n",
        )
    return work


def sar_etc_symlink(work, target):
    root_etc = work / "system/etc"
    shutil.rmtree(root_etc)
    root_etc.symlink_to(target, target_is_directory=True)


class LayoutTests(unittest.TestCase):
    def test_layout_precedence(self):
        with patch.dict(os.environ, {"P2_WORK_LAYOUT": "environment"}):
            self.assertEqual(layout_request({"layout": "manifest"}), ("manifest", True))
            self.assertEqual(layout_request({"layout": "manifest"}, "cli"), ("cli", True))
            self.assertEqual(layout_request({}), ("environment", True))
        with patch.dict(os.environ, {"P2_WORK_LAYOUT": ""}):
            self.assertEqual(layout_request({}), ("", False))

    def test_flat_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "flat")
            layout = detect_layout(work)
            self.assertEqual(layout.kind, "flat")
            self.assertEqual(
                layout.resolve_android("/system/etc/init/system.rc"),
                work / "system/etc/init/system.rc",
            )
            self.assertEqual(
                layout.resolve_android("/vendor/etc/init/vendor.rc"),
                work / "vendor/etc/init/vendor.rc",
            )
            self.assertEqual(
                layout.android_path(work / "system/etc/init/system.rc"),
                "/system/etc/init/system.rc",
            )
            self.assertEqual(layout.android_path(work / "system"), "/system")
            self.assertEqual(
                layout.metadata_paths("/system", [["/system", "0", "0", "0755"]]),
                ("/system", "/system"),
            )

    def test_legacy_nested_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "nested")
            layout = detect_layout(work)
            self.assertEqual(layout.kind, "nested")
            self.assertEqual(
                layout.resolve_android("/system/etc/init/system.rc"),
                work / "system/system/etc/init/system.rc",
            )
            self.assertIn(("system", "system/system", "/system"), layout.pack_entries())
            self.assertEqual(layout.android_path(work / "system/system"), "/system")

    def test_sar_root_and_nested_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            layout = detect_layout(work)
            self.assertEqual(layout.kind, "sar")
            self.assertIn(("system", "system", "/"), layout.pack_entries())
            self.assertEqual(
                layout.resolve_android("/system/etc/init/system.rc"),
                work / "system/system/etc/init/system.rc",
            )
            self.assertEqual(
                layout.resolve_android("/etc/init/root.rc"),
                work / "system/etc/init/root.rc",
            )
            self.assertEqual(
                layout.resolve_android("/vendor/etc/init/vendor.rc"),
                work / "vendor/etc/init/vendor.rc",
            )
            self.assertEqual(
                layout.android_path(work / "system/system/etc/init/system.rc"),
                "/system/etc/init/system.rc",
            )
            self.assertEqual(
                layout.android_path(work / "system/etc/init/root.rc"),
                "/etc/init/root.rc",
            )
            self.assertEqual(layout.android_path(work / "system"), "/")
            self.assertEqual(
                layout.metadata_paths("/", [["/", "0", "0", "0755"]]),
                ("/", "/"),
            )
            self.assertEqual(
                layout.metadata_paths("/etc/new", [["/", "0", "0", "0755"], ["/etc", "0", "0", "0755"]]),
                ("/etc/new", "/etc/new"),
            )

    def test_ambiguous_nested_tree_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            (work / "system/init.environ.rc").unlink()
            with self.assertRaisesRegex(PlanError, "ambiguous system extraction"):
                detect_layout(work)

    def test_duplicate_partition_content_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            write(work / "system/vendor/etc/init/duplicate.rc", "service duplicate /vendor/bin/test\n")
            with self.assertRaisesRegex(PlanError, "ambiguous vendor extraction"):
                detect_layout(work)

    def test_explicit_layout_can_describe_duplicate_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            write(work / "system/vendor/etc/init/duplicate.rc", "service duplicate /vendor/bin/test\n")
            value = {
                "kind": "sar",
                "partitions": {
                    "system": {"tree": "system", "mount": "/", "android_root": "/"},
                    "product": {"tree": "product", "mount": "/product", "android_root": "/product"},
                    "system_ext": {"tree": "system_ext", "mount": "/system_ext", "android_root": "/system_ext"},
                    "vendor": {"tree": "vendor", "mount": "/vendor", "android_root": "/vendor"},
                },
            }
            layout = parse_layout(work, value)
            self.assertEqual(
                layout.resolve_android("/vendor/etc/init/vendor.rc"),
                work / "vendor/etc/init/vendor.rc",
            )

    def test_airgap_uses_logical_sar_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = make_work(root, "sar")
            manifest = write(root / "airgap.json", json.dumps({
                "properties": [{"file": "/system/build.prop", "key": "ro.carrier", "value": "wifi-only"}],
                "services": [{"name": "vendor.test", "files": ["/vendor/etc/init/vendor.rc"]}],
            }))
            args = argparse.Namespace(
                manifest=str(manifest), work_root=str(work), backup_root=str(root / "backup"), apply=True, layout=None
            )
            with patch("common.copy_xattrs", return_value=None):
                run_airgap(args)
            self.assertIn("ro.carrier=wifi-only", (work / "system/system/build.prop").read_text())
            self.assertIn("    disabled\n", (work / "vendor/etc/init/vendor.rc").read_text())
            self.assertFalse((work / "system/system/etc/build.prop").exists())

    def test_relative_airgap_does_not_require_full_layout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            target = write(work / "system/etc/build.prop", "ro.carrier=stock\n")
            manifest = write(root / "airgap.json", json.dumps({
                "properties": [{"file": "system/etc/build.prop", "key": "ro.carrier", "value": "wifi-only"}],
                "services": [],
            }))
            run_airgap(argparse.Namespace(
                manifest=str(manifest), work_root=str(work), backup_root=str(root / "backup"), apply=False, layout=None
            ))
            self.assertEqual(target.read_text(), "ro.carrier=stock\n")

    def test_init_manifest_preserves_etc_and_sar_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            report = collect_services(work)
            services = {item["name"]: item["files"] for item in report["services"]}
            self.assertEqual(services["vendor.test"], ["/vendor/etc/init/vendor.rc"])
            self.assertEqual(services["system.test"], ["/system/etc/init/system.rc"])
            self.assertEqual(services["root.test"], ["/etc/init/root.rc"])

    def test_installer_derives_sar_metadata_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = make_work(root, "sar")
            label = "u:object_r:system_file:s0"
            fs = write(root / "config/fs", "/system 0 0 0755\n/system/etc 0 0 0755\n")
            fc = write(root / "config/fc", f"/system {label}\n/system/etc {label}\n")
            source = write(root / "payload/hosts", "new hosts\n")
            manifest = write(root / "hosts.json", json.dumps({
                "root": "/system",
                "fs_config": str(fs),
                "file_contexts": str(fc),
                "allow_unsupported_xattrs": True,
                "files": [{
                    "source": str(source),
                    "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                    "destination": "etc/newhosts",
                    "uid": 0,
                    "gid": 0,
                    "mode": 0o644,
                    "directory_mode": 0o755,
                    "label": label,
                }],
            }))
            plan = Installer(argparse.Namespace(
                manifest=str(manifest), work_root=str(work), backup_root=str(root / "backup"), apply=False, layout=None
            ))
            plan.preflight()
            self.assertEqual(plan.root, work / "system/system")
            self.assertEqual(plan.plan["fs_paths"]["etc/newhosts"], "/system/etc/newhosts")
            self.assertEqual(plan.plan["fc_paths"]["etc/newhosts"], "/system/etc/newhosts")
            self.assertEqual(plan.files[0]["target"], work / "system/system/etc/newhosts")
            value = json.loads(manifest.read_text(encoding="utf-8"))
            value["fs_prefix"] = "system/"
            partial = write(root / "hosts-partial.json", json.dumps(value))
            with self.assertRaisesRegex(PlanError, "requires fs_prefix, fc_prefix, root_fs_path, and root_fc_path together"):
                Installer(argparse.Namespace(
                    manifest=str(partial), work_root=str(work), backup_root=str(root / "backup-partial"), apply=False, layout=None
                ))

    def test_repack_uses_whole_sar_system_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = make_work(root, "sar")
            layout_path = root / "layout.json"
            detect_layout(work).write(layout_path)
            fs = write(root / "config/fs", "")
            fc = write(root / "config/fc", "")
            tool = write(root / "bin/tool", "#!/bin/sh\nexit 0\n")
            tool.chmod(0o755)
            uuid = "11111111-1111-1111-1111-111111111111"
            output = root / "out"
            value = {
                "work_root": str(work),
                "output_root": str(output),
                "tool": str(tool),
                "file_tool": str(tool),
                "dump_erofs": str(tool),
                "block_size": 4096,
                "layout": str(layout_path),
                "partitions": [{
                    "name": "system_a",
                    "fs_config": str(fs),
                    "file_contexts": str(fc),
                    "output": str(output / "system_a.img"),
                    "uuid": uuid,
                    "slot_size": 4096,
                    "max_size": 4096,
                    "expected": {
                        "file_uuid": uuid,
                        "dump_uuid": uuid,
                        "block_size": 4096,
                        "features": [],
                        "created": "test",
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
                    "virtual_ab": True,
                    "groups": [{"name": "main_a", "size": 8192}],
                    "partitions": [{"name": "system_a", "group": "main_a", "source": "system_a"}],
                },
            }
            manifest = write(root / "repack.json", json.dumps(value))
            plan = Repack(argparse.Namespace(manifest=str(manifest), apply=False, replace=False, layout=None))
            self.assertEqual(plan.partitions[0]["tree"], work / "system")
            self.assertEqual(plan.partitions[0]["mount"], "/")
            command = plan.erofs_command(plan.partitions[0], output / "system_a.img")
            self.assertEqual(command[command.index("-s") + 1], str(work / "system"))
            self.assertEqual(command[command.index("-m") + 1], "/")
            value["partitions"][0]["tree"] = "system/system"
            conflicting = write(root / "repack-conflict.json", json.dumps(value))
            with self.assertRaisesRegex(PlanError, "does not match the declared layout"):
                Repack(argparse.Namespace(manifest=str(conflicting), apply=False, replace=False, layout=None))

    def test_sar_relative_alias_uses_canonical_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            sar_etc_symlink(work, "system/etc")
            layout = detect_layout(work)
            self.assertEqual(
                layout.resolve("system/etc/init/system.rc"),
                work / "system/system/etc/init/system.rc",
            )

    def test_sar_absolute_android_alias_uses_canonical_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            sar_etc_symlink(work, "/system/etc")
            layout = detect_layout(work)
            self.assertEqual(
                layout.resolve("system/etc/init/system.rc"),
                work / "system/system/etc/init/system.rc",
            )

    def test_sar_alias_rejects_outside_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            sar_etc_symlink(work, "/outside/etc")
            layout = detect_layout(work)
            with self.assertRaisesRegex(PlanError, "symlink in path is refused"):
                layout.resolve("system/etc/init/system.rc")

    def test_sar_alias_rejects_mismatched_internal_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            (work / "system/other").mkdir()
            sar_etc_symlink(work, "system/other")
            layout = detect_layout(work)
            with self.assertRaisesRegex(PlanError, "symlink in path is refused"):
                layout.resolve("system/etc/init/system.rc")

    def test_sar_alias_rejects_final_file_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = make_work(Path(temporary), "sar")
            link = work / "system/etc/init/root.rc"
            link.unlink()
            link.symlink_to("system.rc")
            layout = detect_layout(work)
            with self.assertRaisesRegex(PlanError, "symlink in path is refused"):
                layout.resolve("system/etc/init/root.rc")

    def test_fstab_manifest_retries_sar_alias(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = make_work(root, "sar")
            sar_etc_symlink(work, "/system/etc")
            fstab = write(
                work / "system/system/etc/fstab.test",
                "/dev/x /data f2fs defaults 0 0 fileencryption=ice\n",
            )
            manifest = write(
                root / "dfe.json",
                json.dumps({"files": ["system/etc/fstab.test"], "remove_options": ["fileencryption"]}),
            )
            args = argparse.Namespace(
                work_root=str(work),
                backup_root=str(root / "backup"),
                manifest=str(manifest),
                apply=False,
                layout=None,
            )
            with patch.dict(os.environ, {"P2_WORK_LAYOUT": ""}), patch("sys.stdout", new_callable=io.StringIO) as output:
                run_fstab(args)
            self.assertIn("WOULD UPDATE", output.getvalue())
            self.assertIn("fileencryption=ice", fstab.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
