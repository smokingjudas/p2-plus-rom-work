import argparse
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from common import PlanError
from install_files import Installer


LABEL = "u:object_r:system_file:s0"
PAYLOAD_SHA256 = "28f17709a4aaa2de035dc7f8e33d7bb504c32364ef599ce0d1d2c87174571c1a"


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def args(manifest, work, backup, apply=False):
    return argparse.Namespace(manifest=str(manifest), work_root=str(work), backup_root=str(backup), apply=apply)


class HostsInstallerTests(unittest.TestCase):
    def make_fixture(self, root):
        work = root / "work"
        target = write(work / "system/system/etc/hosts", "old hosts\n")
        source = write(root / "payload/hosts", "new hosts\n")
        uid = os.getuid()
        gid = os.getgid()
        fs = write(
            root / "config/fs_config",
            f"system/system {uid} {gid} 0755\n"
            f"system/system/etc {uid} {gid} 0755\n"
            f"system/system/etc/hosts {uid} {gid} 0644\n",
        )
        fc = write(
            root / "config/file_contexts",
            f"/system/system {LABEL}\n/system/etc {LABEL}\n/system/etc/hosts {LABEL}\n",
        )
        manifest = {
            "root": "system/system",
            "fs_config": str(fs),
            "file_contexts": str(fc),
            "fs_prefix": "system/system/",
            "fc_prefix": "/system",
            "root_fs_path": "system/system",
            "root_fc_path": "/system/system",
            "allow_unsupported_xattrs": True,
            "files": [{
                "source": str(source),
                "sha256": digest(source),
                "destination": "etc/hosts",
                "replace": True,
                "expected_existing_sha256": digest(target),
                "uid": uid,
                "gid": gid,
                "mode": 0o644,
                "directory_mode": 0o755,
                "label": LABEL,
            }],
        }
        manifest_path = write(root / "hosts.json", json.dumps(manifest))
        return work, target, source, manifest_path

    def test_verified_replacement_backs_up_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work, target, source, manifest = self.make_fixture(root)
            backup = root / "backup"
            original = target.read_bytes()
            plan = Installer(args(manifest, work, backup))
            plan.preflight()
            self.assertEqual(target.read_bytes(), original)
            self.assertFalse(backup.exists())

            apply = Installer(args(manifest, work, backup, True))
            apply.preflight()
            apply.apply()
            self.assertEqual(target.read_bytes(), source.read_bytes())
            self.assertEqual((backup / "root/etc/hosts").read_bytes(), original)

            repeat = Installer(args(manifest, work, root / "backup-repeat", True))
            repeat.preflight()
            repeat.apply()
            self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_replacement_requires_expected_old_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work, _target, _source, manifest = self.make_fixture(root)
            value = json.loads(manifest.read_text())
            value["files"][0]["expected_existing_sha256"] = "0" * 64
            manifest.write_text(json.dumps(value))
            with self.assertRaises(PlanError):
                Installer(args(manifest, work, root / "backup"))

            value["files"][0]["expected_existing_sha256"] = None
            value["files"][0]["replace"] = False
            manifest.write_text(json.dumps(value))
            with self.assertRaises(PlanError):
                Installer(args(manifest, work, root / "backup-default"))

    def test_target_change_after_preflight_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            work, target, _source, manifest = self.make_fixture(root)
            plan = Installer(args(manifest, work, root / "backup", True))
            plan.preflight()
            target.write_text("changed after preflight\n", encoding="utf-8")
            with self.assertRaises(PlanError):
                plan.apply()
            self.assertEqual(target.read_text(encoding="utf-8"), "changed after preflight\n")

    def test_pinned_payload_and_license(self):
        payload = ROOT / "payload/hosts"
        license_text = (ROOT / "payload/hosts.LICENSE").read_text(encoding="utf-8")
        self.assertEqual(digest(payload), PAYLOAD_SHA256)
        self.assertIn("127.0.0.1 localhost", payload.read_text(encoding="utf-8"))
        self.assertIn("The MIT License", license_text)
        self.assertIn("Steven Black", license_text)


if __name__ == "__main__":
    unittest.main()
