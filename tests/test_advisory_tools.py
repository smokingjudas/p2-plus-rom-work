import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AdvisoryToolsTests(unittest.TestCase):
    def run_setup(self, root, *arguments):
        environment = os.environ.copy()
        environment["W"] = str(root / "workspace")
        environment["TOOL_ROOT"] = str(root / "tools")
        return subprocess.run(
            [str(ROOT / "setup_advisory_tools.sh"), *arguments],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_all_dry_run_is_pinned_and_non_mutating(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = self.run_setup(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("mode=dry-run", result.stdout)
            self.assertIn("v1.9.4-261112", result.stdout)
            self.assertIn("0f191bc94f8097166a23025ec71665e63622280c", result.stdout)
            self.assertIn("571e7cd73481379123265bbfb76af6c54400c8f6", result.stdout)
            self.assertIn("f6dab1ba9a1c73c91874912998a3b617ab1565aeca6808bdd0afa7d50583f43b", result.stdout)
            self.assertIn("cbd878fae92bc1f6c0fcc914f9cf6003827ef7962fd90ce8f131848868e3aa80", result.stdout)
            self.assertIn("export MAKE_EROFS=", result.stdout)
            self.assertIn("export LPDUMP=", result.stdout)
            self.assertIn("export IMG=", result.stdout)
            self.assertIn("P2_TOOLCHAIN=advisory", result.stdout)
            self.assertFalse((root / "tools").exists())

    def test_erofs_target_does_not_select_lp_or_imgkit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = self.run_setup(root, "--target", "erofs")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("export MAKE_EROFS=", result.stdout)
            self.assertNotIn("export LPDUMP=", result.stdout)
            self.assertNotIn("export IMG=", result.stdout)
            self.assertFalse((root / "tools").exists())

    def test_lp_target_uses_billradar_release(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = self.run_setup(root, "--target", "lp")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("billradar/android-lp-tools", result.stdout)
            self.assertIn("export LPDUMP=", result.stdout)
            self.assertIn("export LPUNPACK=", result.stdout)
            self.assertNotIn("export MAKE_EROFS=", result.stdout)
            self.assertNotIn("export IMG=", result.stdout)
            self.assertFalse((root / "tools").exists())

    def test_invalid_target_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = self.run_setup(Path(temporary), "--target", "invalid")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid target", result.stderr)


if __name__ == "__main__":
    unittest.main()
