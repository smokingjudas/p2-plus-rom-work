import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class EnvSetupTests(unittest.TestCase):
    def run_envsetup(self, root, dump, stock):
        workspace = root / "workspace"
        super_img = stock / "super.img"
        command = f"""
set -euo pipefail
source {shlex.quote(str(ROOT / 'envsetup.sh'))}
p2_env_check
printf 'DUMP=%s\\nSUPER_IMG=%s\\n' "$DUMP" "$SUPER_IMG"
"""
        environment = os.environ.copy()
        for key in ("P2_TOOLCHAIN", "P2_ADVISORY_ENV"):
            environment.pop(key, None)
        environment.update({
            "W": str(workspace),
            "STOCK_ROM": str(stock),
            "DUMP": str(dump),
            "SUPER_IMG": str(super_img),
        })
        return subprocess.run(
            ["bash", "-c", command],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        ), workspace

    def test_source_separates_raw_stock_and_prepared_dump(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stock = root / "stock"
            stock.mkdir()
            (stock / "super.img").write_bytes(b"stock")
            dump = root / "prepared"
            result, workspace = self.run_envsetup(root, dump, stock)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"DUMP={dump}", result.stdout)
            self.assertIn(f"SUPER_IMG={stock / 'super.img'}", result.stdout)
            self.assertFalse(workspace.exists())
            self.assertFalse(dump.exists())

    def test_stock_paths_are_required(self):
        with tempfile.TemporaryDirectory() as temporary:
            environment = os.environ.copy()
            for key in ("STOCK_ROM", "SUPER_IMG", "DUMP"):
                environment.pop(key, None)
            environment["W"] = str(Path(temporary) / "workspace")
            result = subprocess.run(
                ["bash", "-c", f"source {shlex.quote(str(ROOT / 'envsetup.sh'))}; p2_env_check"],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("STOCK_ROM must", result.stderr)

    def test_raw_stock_cannot_be_used_as_prepared_dump(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stock = root / "stock"
            stock.mkdir()
            (stock / "super.img").write_bytes(b"stock")
            result, _ = self.run_envsetup(root, stock, stock)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("prepared extraction directory", result.stderr)

    def test_advisory_toolchain_is_opt_in(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stock = root / "stock"
            stock.mkdir()
            (stock / "super.img").write_bytes(b"stock")
            advisory = root / "advisory-env.sh"
            advisory.write_text("export IMG=/advisory/imgkit_scuti\nexport LPDUMP=/advisory/lpdump\n", encoding="utf-8")
            environment = os.environ.copy()
            environment.update({
                "W": str(root / "workspace"),
                "STOCK_ROM": str(stock),
                "SUPER_IMG": str(stock / "super.img"),
                "DUMP": str(root / "prepared"),
                "P2_TOOLCHAIN": "advisory",
                "P2_ADVISORY_ENV": str(advisory),
            })
            result = subprocess.run(
                ["bash", "-c", f"source {shlex.quote(str(ROOT / 'envsetup.sh'))}; printf 'IMG=%s\\nLPDUMP=%s\\n' \"$IMG\" \"$LPDUMP\""],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("IMG=/advisory/imgkit_scuti", result.stdout)
            self.assertIn("LPDUMP=/advisory/lpdump", result.stdout)

    def test_advisory_environment_is_required_when_selected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            environment = os.environ.copy()
            environment.update({
                "W": str(root / "workspace"),
                "P2_TOOLCHAIN": "advisory",
                "P2_ADVISORY_ENV": str(root / "missing.env"),
            })
            result = subprocess.run(
                ["bash", "-c", f"source {shlex.quote(str(ROOT / 'envsetup.sh'))}"],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("advisory toolchain environment not found", result.stderr)


if __name__ == "__main__":
    unittest.main()
