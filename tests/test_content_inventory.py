import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from content_inventory import inventory, parse_init


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    path.chmod(mode)
    return path


def make_apk(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("classes.dex", b"dex")
    return path


def make_aapt(root):
    path = write(
        root / "bin/aapt",
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "if 'badging' in sys.argv:\n"
        "    print(\"package: name='com.example.demo' versionCode='1' versionName='1.0'\")\n"
        "elif 'permissions' in sys.argv:\n"
        "    print('android.permission.INTERNET')\n",
        0o755,
    )
    return path


class ContentInventoryTests(unittest.TestCase):
    def test_inventory_is_read_only_and_reports_dependencies(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "rom"
            apk = make_apk(root / "product/app/Demo/Demo.apk")
            aapt = make_aapt(Path(temporary))
            write(
                root / "system/system/etc/init/test.rc",
                "service demo /system/bin/demo\n"
                "    disabled\n"
                "on boot\n"
                "    start demo\n"
                "    setprop demo.enabled 1\n",
            )
            write(
                root / "system/system/etc/permissions/demo.xml",
                "<manifest><package name=\"com.example.demo\" /></manifest>\n",
            )
            write(root / "system/system/etc/hosts", "127.0.0.1 localhost\n")
            write(root / "system/system/etc/build.prop", "ro.demo=com.example.demo\n")
            outside = Path(temporary) / "outside"
            make_apk(outside / "Hidden.apk")
            (root / "system/system/etc/linked").symlink_to(outside, target_is_directory=True)
            before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file() and not path.is_symlink()}

            report = inventory(root, aapt=aapt)

            self.assertEqual(report["errors"], [])
            self.assertEqual(report["apk_count"], 1)
            self.assertEqual(report["apks"][0]["path"], "product/app/Demo/Demo.apk")
            self.assertEqual(report["apks"][0]["badging"]["package_name"], "com.example.demo")
            self.assertEqual(report["apks"][0]["permission_classes"]["any_network"], ["android.permission.INTERNET"])
            self.assertEqual(report["init_file_count"], 1)
            init = next(item for item in report["config_files"] if item["path"].endswith("test.rc"))
            self.assertTrue(init["init"]["services"][0]["disabled"])
            self.assertEqual(init["init"]["triggers"][0]["commands"][0]["command"], "start demo")
            self.assertEqual(
                {(item["package"], item["path"]) for item in report["references"]},
                {
                    ("com.example.demo", "system/system/etc/permissions/demo.xml"),
                    ("com.example.demo", "system/system/etc/build.prop"),
                },
            )
            self.assertEqual(report["symlinks"][0]["path"], "system/system/etc/linked")
            self.assertNotIn("Hidden.apk", [item["path"] for item in report["apks"]])
            after = {path: path.read_bytes() for path in root.rglob("*") if path.is_file() and not path.is_symlink()}
            self.assertEqual(before, after)
            self.assertEqual(hashlib.sha256(apk.read_bytes()).hexdigest(), report["apks"][0]["sha256"])

    def test_init_parser_and_unsafe_xml(self):
        parsed = parse_init("service one /system/bin/one\n    disabled\non property:x\n    start one\n")
        self.assertTrue(parsed["services"][0]["disabled"])
        self.assertEqual(parsed["triggers"][0]["commands"][0]["command"], "start one")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write(root / "bad.xml", "<!DOCTYPE foo [<!ENTITY x 'y'>]><foo />\n")
            report = inventory(root)
            self.assertEqual(report["apk_count"], 0)
            self.assertIn("XML doctypes and entities are refused", report["errors"][0])
            self.assertIn("xml_error", report["config_files"][0])

    def test_command_line_writes_json_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "rom"
            make_apk(root / "product/app/Demo/Demo.apk")
            output = Path(temporary) / "report.json"
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/content_inventory.py"), str(root), "--output", str(output)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["apk_count"], 1)
            self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()
