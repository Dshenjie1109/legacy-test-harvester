"""Unit tests for `scripts/pre_write_guard.py` hard PreToolUse hook."""

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "legacy-test-harvester"
    / "scripts"
    / "pre_write_guard.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("pre_write_guard", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["pre_write_guard"] = mod
    spec.loader.exec_module(mod)
    return mod


guard_hook = _load_module()


class TestPreWriteGuard(unittest.TestCase):
    def test_blocks_write_to_protected_src_and_allows_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()

            blocked_rc, blocked_res = guard_hook.evaluate_hook_payload(
                {"tool_name": "edit_file", "tool_input": {"Path": str(root / "src" / "pricing.py")}},
                root,
                ["src"],
            )
            self.assertEqual(blocked_rc, 2)
            self.assertFalse(blocked_res["allowed"])

            ok_rc, ok_res = guard_hook.evaluate_hook_payload(
                {"tool_name": "write_file", "tool_input": {"file_path": "tests/test_pricing.py"}},
                root,
                ["src"],
            )
            self.assertEqual(ok_rc, 0)
            self.assertTrue(ok_res["allowed"])

    def test_ignores_read_only_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rc, res = guard_hook.evaluate_hook_payload(
                {"tool_name": "read_file", "tool_input": {"Path": "src/pricing.py"}},
                root,
                ["src"],
            )
            self.assertEqual(rc, 0)
            self.assertTrue(res["allowed"])

    def test_cli_target_file_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rc_block = guard_hook.main(["--root", str(root), "--protect", "src", "--target-file", "src/a.py"])
            rc_allow = guard_hook.main(["--root", str(root), "--protect", "src", "--target-file", "tests/test_a.py"])
            self.assertEqual(rc_block, 2)
            self.assertEqual(rc_allow, 0)


if __name__ == "__main__":
    unittest.main()
