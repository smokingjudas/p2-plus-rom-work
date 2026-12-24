import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from common import PlanError
from gen_metadata import generate_metadata, normalize_mount_point, parse_capability

LABEL = b"u:object_r:system_file:s0\x00"


class GeneratedMetadataTests(unittest.TestCase):
    def make_tree(self, root):
        tree = root / "tree"
        tree.mkdir()
        tree.chmod(0o755)
        binary = tree / "bin"
        binary.mkdir()
        binary.chmod(0o755)
        tool = binary / "tool"
        tool.write_bytes(b"tool")
        tool.chmod(0o644)
        (binary / "link").symlink_to("tool")
        return tree

    def test_exact_metadata_and_mount_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.make_tree(Path(temporary))
            fs_text, fc_text, entries = generate_metadata(
                tree, "/product/", lambda path: {"security.selinux": LABEL}
            )
            self.assertEqual(len(entries), 4)
            self.assertIn(f"/product {os.getuid()} {os.getgid()} 0755\n", fs_text)
            self.assertIn(f"/product/bin/tool {os.getuid()} {os.getgid()} 0644\n", fs_text)
            self.assertIn(f"/product/bin/link {os.getuid()} {os.getgid()} 0777\n", fs_text)
            self.assertIn("/product/bin/tool u:object_r:system_file:s0\n", fc_text)
            self.assertNotIn("(/.*)?", fc_text)
            self.assertNotIn("default_label", fs_text + fc_text)

    def test_root_mount_uses_absolute_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.make_tree(Path(temporary))
            fs_text, fc_text, _ = generate_metadata(
                tree, "/", lambda path: {"security.selinux": LABEL}
            )
            self.assertIn("/bin/tool ", fs_text)
            self.assertIn("/bin/tool u:object_r:system_file:s0\n", fc_text)
            self.assertNotIn("/product", fs_text + fc_text)

    def test_missing_label_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.make_tree(Path(temporary))
            with self.assertRaisesRegex(PlanError, "missing security.selinux"):
                generate_metadata(tree, "/product", lambda path: {})

    def test_unsupported_xattr_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.make_tree(Path(temporary))
            with self.assertRaisesRegex(PlanError, "unsupported xattrs"):
                generate_metadata(
                    tree,
                    "/product",
                    lambda path: {"security.selinux": LABEL, "user.example": b"value"},
                )

    def test_whitespace_filename_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            tree = self.make_tree(Path(temporary))
            (tree / "bad name").write_bytes(b"bad")
            with self.assertRaisesRegex(PlanError, "whitespace"):
                generate_metadata(tree, "/product", lambda path: {"security.selinux": LABEL})

    def test_capability_round_trip_format(self):
        value = struct.pack("<I4I", 0x02000001, 1, 0, 2, 0)
        self.assertEqual(parse_capability(value, Path("tool")), "capabilities=0X200000001")
        with self.assertRaisesRegex(PlanError, "inheritable"):
            parse_capability(struct.pack("<I4I", 0x02000001, 1, 1, 0, 0), Path("tool"))

    def test_mount_point_validation(self):
        self.assertEqual(normalize_mount_point("/product/"), "/product")
        self.assertEqual(normalize_mount_point("/"), "/")
        for value in ("product", "/product/../vendor", "/product//vendor", "/bad path"):
            with self.assertRaises(PlanError):
                normalize_mount_point(value)


if __name__ == "__main__":
    unittest.main()
