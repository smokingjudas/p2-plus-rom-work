import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class UpstreamToolsTests(unittest.TestCase):
    def run_setup(self, root, *arguments):
        environment = os.environ.copy()
        environment["W"] = str(root / "workspace")
        environment["TOOL_ROOT"] = str(root / "tools")
        return subprocess.run(
            [str(ROOT / "setup_upstream_tools.sh"), *arguments],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_erofs_dry_run_is_non_mutating(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = self.run_setup(root, "--target", "erofs")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("mode=dry-run", result.stdout)
            self.assertIn("git/xiang/erofs-utils.git", result.stdout)
            self.assertIn("export MAKE_EROFS=", result.stdout)
            self.assertNotIn("export LPDUMP=", result.stdout)
            self.assertIn("WITH_ANDROID", result.stdout)
            self.assertFalse((root / "tools").exists())

    def test_android_tools_dry_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = self.run_setup(root, "--target", "android-tools")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("cmake -S", result.stdout)
            self.assertIn("export LPDUMP=", result.stdout)
            self.assertNotIn("export MAKE_EROFS=", result.stdout)
            self.assertFalse((root / "tools").exists())

    def test_invalid_target_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = self.run_setup(Path(temporary), "--target", "invalid")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid target", result.stderr)


if __name__ == "__main__":
    unittest.main()
