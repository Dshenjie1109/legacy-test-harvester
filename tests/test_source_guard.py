"""Unit tests for `scripts/source_guard.py`."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "legacy-test-harvester"
    / "scripts"
    / "source_guard.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("source_guard", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


source_guard = _load_module()


class TestSourceGuard(unittest.TestCase):
    def test_snapshot_and_clean_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
            snap = root / "snap.json"

            source_guard.create_snapshot(root, ["src"], snap)
            # Adding test files must NOT trip source_guard
            (root / "tests" / "test_app.py").write_text("assert True\n", encoding="utf-8")

            res = source_guard.verify_snapshot(root, snap)
            self.assertTrue(res["ok"])
            self.assertEqual(res["checked_files"], 1)
            self.assertEqual(res["modified"], [])
            self.assertEqual(res["deleted"], [])
            self.assertEqual(res["added"], [])

    def test_detects_modified_deleted_and_added_production_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
            (root / "src" / "b.py").write_text("b = 2\n", encoding="utf-8")
            snap = root / "snap.json"

            source_guard.create_snapshot(root, ["src"], snap)

            (root / "src" / "a.py").write_text("a = 999\n", encoding="utf-8")
            (root / "src" / "b.py").unlink()
            (root / "src" / "c.py").write_text("c = 3\n", encoding="utf-8")

            res = source_guard.verify_snapshot(root, snap)
            self.assertFalse(res["ok"])
            self.assertEqual(res["modified"], ["src/a.py"])
            self.assertEqual(res["deleted"], ["src/b.py"])
            self.assertEqual(res["added"], ["src/c.py"])

    def test_cli_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "m.py").write_text("v = 1\n", encoding="utf-8")
            snap = root / "snap.json"

            rc_snap = source_guard.main(["snapshot", "--root", str(root), "--src", "src", "--out", str(snap)])
            self.assertEqual(rc_snap, 0)

            rc_ok = source_guard.main(["verify", "--root", str(root), "--snapshot", str(snap)])
            self.assertEqual(rc_ok, 0)

            (root / "src" / "m.py").write_text("v = 2\n", encoding="utf-8")
            rc_fail = source_guard.main(["verify", "--root", str(root), "--snapshot", str(snap)])
            self.assertEqual(rc_fail, 1)


if __name__ == "__main__":
    unittest.main()
