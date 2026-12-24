import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from super_layout import analyze


def fixture():
    data = {
        "partitions": [
            {"name": "odm_dlkm_a", "group_name": "main_a", "is_dynamic": True, "size": "348160"},
            {"name": "system_b", "group_name": "main_b", "is_dynamic": True, "size": "580173824"},
            {"name": "product_b", "group_name": "main_b", "is_dynamic": True},
        ],
        "groups": [
            {"name": "default"},
            {"name": "main_a", "maximum_size": "9661579264"},
            {"name": "main_b", "maximum_size": "9661579264"},
        ],
        "block_devices": [{"name": "super", "size": "12884901888", "block_size": "4096", "alignment": "1048576"}],
        "super_device": {"name": "super", "used_size": "580521984", "total_size": "12884901888"},
    }
    text = """Slot 0:
Metadata version: 10.2
Metadata size: 1384 bytes
Metadata max size: 65536 bytes
Metadata slot count: 3
Header flags: virtual_ab_device
Partition table:
------------------------
  Name: odm_dlkm_a
  Group: main_a
  Attributes: readonly
  Extents:
    0 .. 679 linear super 2048
------------------------
  Name: system_b
  Group: main_b
  Attributes: readonly
  Extents:
    0 .. 1133151 linear super 6887424
------------------------
  Name: product_b
  Group: main_b
  Attributes: readonly
  Extents:
------------------------
Super partition layout:
------------------------
super: 2048 .. 2728: odm_dlkm_a (680 sectors)
super: 6887424 .. 8020576: system_b (1133152 sectors)
------------------------
Block device table:
------------------------
Group table:
------------------------
"""
    return data, text


class SuperLayoutTests(unittest.TestCase):
    def test_cross_check_and_imgkit_omission(self):
        data, text = fixture()
        report = analyze(data, text, ["odm_dlkm_a\n"])
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["partition_size_sum"], 580521984)
        self.assertEqual(report["imgkit_list"]["missing_populated"], ["system_b"])
        self.assertIn("system_b", report["warnings"][0])
        self.assertEqual(report["group_totals"]["default"], 0)

    def test_strict_imgkit_list_rejects_omission(self):
        data, text = fixture()
        report = analyze(data, text, ["odm_dlkm_a\n"], strict_imgkit_list=True)
        self.assertEqual(report["status"], "error")
        self.assertTrue(any("incomplete" in error for error in report["errors"]))

    def test_size_mismatch_is_reported(self):
        data, text = fixture()
        data["partitions"][0]["size"] = "348161"
        report = analyze(data, text, [])
        self.assertEqual(report["status"], "error")
        self.assertTrue(any("size mismatch" in error for error in report["errors"]))

    def test_group_overflow_is_reported(self):
        data, text = fixture()
        data["groups"][1]["maximum_size"] = "1"
        report = analyze(data, text, [])
        self.assertEqual(report["status"], "error")
        self.assertTrue(any("exceeds maximum" in error for error in report["errors"]))


if __name__ == "__main__":
    unittest.main()
