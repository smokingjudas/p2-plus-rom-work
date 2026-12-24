import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from apk_audit import audit_apk, classify_permissions, parse_badging


class ApkAuditTests(unittest.TestCase):
    def make_apk(self, root):
        path = root / "Example.apk"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("classes.dex", b"dex")
            archive.writestr("lib/arm64-v8a/libexample.so", b"library")
            archive.writestr("META-INF/CERT.RSA", b"signature")
            archive.writestr("resources.arsc", b"resources")
        return path

    def make_aapt(self, root):
        path = root / "aapt"
        path.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "if 'badging' in sys.argv:\n"
            "    print(\"package: name='com.example.app' versionCode='42' versionName='4.2' platformBuildVersionName='16'\")\n"
            "    print(\"application-label:'Example'\")\n"
            "    print(\"launchable-activity: name='com.example.app.Main'\")\n"
            "elif 'permissions' in sys.argv:\n"
            "    print('android.permission.INTERNET')\n",
            encoding="utf-8",
        )
        path.chmod(0o755)
        return path

    def test_static_apk_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            apk = self.make_apk(root)
            aapt = self.make_aapt(root)
            result = audit_apk(apk, aapt)
            self.assertNotIn("error", result)
            self.assertEqual(result["sha256"], hashlib.sha256(apk.read_bytes()).hexdigest())
            self.assertEqual(result["badging"]["package_name"], "com.example.app")
            self.assertEqual(result["badging"]["version_code"], "42")
            self.assertEqual(result["permissions"], ["android.permission.INTERNET"])
            self.assertEqual(result["zip"]["native_abis"], ["arm64-v8a"])
            self.assertEqual(result["zip"]["dex_files"], ["classes.dex"])
            self.assertIn("META-INF/CERT.RSA", result["zip"]["signature_entries"])
            self.assertTrue(result["zip"]["has_resources_arsc"])

    def test_permission_classes(self):
        classes = classify_permissions([
            "android.permission.INTERNET",
            "android.permission.ACCESS_WIFI_STATE",
            "android.permission.WAKE_LOCK",
            "android.permission.QUERY_ALL_PACKAGES",
            "android.permission.READ_PHONE_STATE",
        ])
        self.assertEqual(classes["background_network"], ["android.permission.INTERNET", "android.permission.WAKE_LOCK"])
        self.assertEqual(classes["any_network"], ["android.permission.ACCESS_WIFI_STATE", "android.permission.INTERNET"])
        self.assertEqual(classes["telemetry_suspect"], ["android.permission.QUERY_ALL_PACKAGES", "android.permission.READ_PHONE_STATE"])

    def test_badging_parser_and_invalid_zip(self):
        parsed = parse_badging("package: name='org.example' versionCode='7' versionName='7.0'\n")
        self.assertEqual(parsed["package_name"], "org.example")
        self.assertEqual(parsed["version_code"], "7")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "broken.apk"
            path.write_text("not a zip", encoding="utf-8")
            result = audit_apk(path)
            self.assertIn("error", result)
            self.assertEqual(result["badging"]["status"], "not_requested")


if __name__ == "__main__":
    unittest.main()
