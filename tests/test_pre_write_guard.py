"""Unit tests for `scripts/pre_write_guard.py` (fail-closed, env config, shell heuristic)."""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "legacy-test-harvester"
    / "scripts"
    / "pre_write_guard.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("lth_script_pre_write_guard", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["lth_script_pre_write_guard"] = mod
    spec.loader.exec_module(mod)
    return mod


guard_hook = _load_module()


class TestPreWriteGuard(unittest.TestCase):
    def test_blocks_protected_src_including_camelCase_filePath_and_allows_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()

            rc1, res1 = guard_hook.evaluate_hook_payload(
                {"tool_name": "edit_file", "tool_input": {"filePath": str(root / "src" / "pricing.py")}},
                root,
                ["src"],
            )
            self.assertEqual(rc1, 2)
            self.assertFalse(res1["allowed"])

            rc2, res2 = guard_hook.evaluate_hook_payload(
                {"tool_name": "write_file", "tool_input": {"file_path": "tests/test_pricing.py"}},
                root,
                ["src"],
            )
            self.assertEqual(rc2, 0)
            self.assertTrue(res2["allowed"])

    def test_write_tool_with_unknown_path_key_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rc, res = guard_hook.evaluate_hook_payload(
                {"tool_name": "edit_file", "tool_input": {"weird_unknown_key": "src/a.py"}},
                root,
                ["src"],
            )
            self.assertEqual(rc, 2)
            self.assertFalse(res["allowed"])
            self.assertIn("Fail-closed", res["reason"])

    def test_optional_shell_heuristic_blocks_redirect_into_src_and_allows_unittest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rc_blk, res_blk = guard_hook.evaluate_hook_payload(
                {"tool_name": "run_command", "tool_input": {"CommandLine": "sed -i 's/1/2/' src/pricing.py"}},
                root,
                ["src"],
                check_shell=True,
            )
            self.assertEqual(rc_blk, 2)
            self.assertFalse(res_blk["allowed"])

            rc_ok, res_ok = guard_hook.evaluate_hook_payload(
                {"tool_name": "run_command", "tool_input": {"CommandLine": "python -m unittest discover -s tests"}},
                root,
                ["src"],
                check_shell=True,
            )
            self.assertEqual(rc_ok, 0)
            self.assertTrue(res_ok["allowed"])

    def test_env_var_LTH_PROTECT_PATHS_resolution(self) -> None:
        with patch.dict(os.environ, {"LTH_PROTECT_PATHS": "app,lib/core"}, clear=False):
            self.assertEqual(guard_hook._resolve_protected_paths(None), ["app", "lib/core"])

    def test_ignores_read_only_tools_and_cli_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rc_read, _ = guard_hook.evaluate_hook_payload(
                {"tool_name": "read_file", "tool_input": {"Path": "src/pricing.py"}},
                root,
                ["src"],
            )
            self.assertEqual(rc_read, 0)

            rc_block = guard_hook.main(["--root", str(root), "--protect", "src", "--target-file", "src/a.py"])
            rc_allow = guard_hook.main(["--root", str(root), "--protect", "src", "--target-file", "tests/test_a.py"])
            self.assertEqual(rc_block, 2)
            self.assertEqual(rc_allow, 0)


if __name__ == "__main__":
    unittest.main()
