"""Unit tests for `scripts/test_quality_lint.py`."""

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
    / "test_quality_lint.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("lth_script_test_quality_lint", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["lth_script_test_quality_lint"] = mod
    spec.loader.exec_module(mod)
    return mod


linter = _load_module()


class TestQualityLint(unittest.TestCase):
    def test_detects_all_six_rules_including_class_skip_and_return_swallow(self) -> None:
        sample = (
            "import unittest\n"
            "from unittest.mock import patch\n"
            "\n"
            "def test_no_assert():\n"
            "    x = 1 + 1\n"
            "\n"
            "def test_tautology():\n"
            "    assert True\n"
            "    assert 1 == 1\n"
            "\n"
            "def test_swallowed_via_return_and_weak():\n"
            "    try:\n"
            "        x = 1\n"
            "    except Exception:\n"
            "        return\n"
            "    assert x is not None\n"
            "\n"
            "@patch('a.b')\n"
            "@patch('a.c')\n"
            "@patch('a.d')\n"
            "@patch('a.e')\n"
            "def test_over_mocked(e, d, c, b):\n"
            "    assert e == 1\n"
            "\n"
            "@unittest.skip('entire class skipped')\n"
            "class TestSkippedClass(unittest.TestCase):\n"
            "    def test_hidden(self):\n"
            "        self.assertEqual(2 + 2, 4)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test_bad.py"
            p.write_text(sample, encoding="utf-8")
            res = linter.lint_paths([p])
            rules = {f["rule"] for f in res["findings"]}
            self.assertFalse(res["ok"])
            for code in ("TQ001", "TQ002", "TQ003", "TQ004", "TQ005", "TQ006"):
                self.assertIn(code, rules)
            # Confirm class-level skip was attributed to TestSkippedClass
            tq003_targets = [f["test"] for f in res["findings"] if f["rule"] == "TQ003"]
            self.assertIn("TestSkippedClass", tq003_targets)

    def test_local_assertion_helper_and_asserting_except_no_false_positives(self) -> None:
        clean = (
            "import unittest\n"
            "\n"
            "def _custom_validate(val):\n"
            "    assert val == 42\n"
            "\n"
            "class TestGood(unittest.TestCase):\n"
            "    def _inspect_payload(self, d):\n"
            "        self.assertEqual(d['ok'], True)\n"
            "\n"
            "    def test_uses_method_helper(self):\n"
            "        self._inspect_payload({'ok': True})\n"
            "\n"
            "    def test_uses_module_helper(self):\n"
            "        _custom_validate(42)\n"
            "\n"
            "    def test_except_that_asserts_message(self):\n"
            "        try:\n"
            "            int('bad')\n"
            "        except ValueError as exc:\n"
            "            self.assertIn('invalid literal', str(exc))\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test_good.py"
            p.write_text(clean, encoding="utf-8")
            res = linter.lint_paths([p])
            self.assertTrue(res["ok"])
            self.assertEqual(res["error_count"], 0)
            self.assertEqual(res["warning_count"], 0)


if __name__ == "__main__":
    unittest.main()
