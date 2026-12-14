"""Unit tests for `scripts/test_quality_lint.py` covering false positives and bypasses."""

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
    def test_detects_all_rules_and_prevents_skip_and_helper_bypasses(self) -> None:
        sample = (
            "import unittest\n"
            "import pytest\n"
            "from pytest import skip\n"
            "from unittest.mock import patch\n"
            "\n"
            "pytestmark = pytest.mark.skip(reason='module skip')\n"
            "\n"
            "def test_no_assert():\n"
            "    x = 1 + 1\n"
            "\n"
            "def test_tautology():\n"
            "    assert True\n"
            "    assert 1 == 1\n"
            "\n"
            "def test_bare_imported_skip():\n"
            "    skip('dynamic bypass')\n"
            "    assert 2 == 3\n"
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
            "    @unittest.expectedFailure\n"
            "    def test_hidden(self):\n"
            "        self.assertEqual(2 + 2, 4)\n"
            "\n"
            "class TestA(unittest.TestCase):\n"
            "    def _helper(self):\n"
            "        self.assertEqual(1, 1)\n"
            "    def test_calls_bad_helper(self):\n"
            "        self._helper()\n"
            "\n"
            "class TestB(unittest.TestCase):\n"
            "    def _helper(self):\n"
            "        pass\n"
            "    def test_empty_helper_must_not_borrow_from_TestA(self):\n"
            "        self._helper()\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test_bad.py"
            p.write_text(sample, encoding="utf-8")
            res = linter.lint_paths([p])
            rules = {f["rule"] for f in res["findings"]}
            self.assertFalse(res["ok"])
            for code in ("TQ001", "TQ002", "TQ003", "TQ004", "TQ005", "TQ006"):
                self.assertIn(code, rules)

            tq003_tests = {f["test"] for f in res["findings"] if f["rule"] == "TQ003"}
            self.assertIn("<module:pytestmark>", tq003_tests)
            self.assertIn("TestSkippedClass", tq003_tests)
            self.assertIn("TestSkippedClass.test_hidden", tq003_tests)
            self.assertIn("test_bare_imported_skip", tq003_tests)

            # TestA._helper tautology caught AND TestB does NOT borrow TestA._helper!
            tq002_tests = {f["test"] for f in res["findings"] if f["rule"] == "TQ002"}
            tq001_tests = {f["test"] for f in res["findings"] if f["rule"] == "TQ001"}
            self.assertIn("TestA._helper", tq002_tests)
            self.assertIn("TestA.test_calls_bad_helper", tq001_tests)
            self.assertIn("TestB.test_empty_helper_must_not_borrow_from_TestA", tq001_tests)

    def test_no_false_positives_on_idempotency_pytest_fail_http_patch_and_valid_helpers(self) -> None:
        clean = (
            "import unittest\n"
            "import pytest\n"
            "\n"
            "def _custom_validate(val):\n"
            "    assert val == 42\n"
            "\n"
            "class TestGood(unittest.TestCase):\n"
            "    def _inspect_payload(self, d):\n"
            "        self.assertEqual(d['ok'], True)\n"
            "\n"
            "    def test_idempotency_call_comparison(self):\n"
            "        assert compute(1) == compute(1)\n"
            "        self.assertEqual(compute(2), compute(2))\n"
            "\n"
            "    def test_pytest_fail_inside_except(self):\n"
            "        try:\n"
            "            int('10')\n"
            "        except ValueError:\n"
            "            pytest.fail('should not raise')\n"
            "\n"
            "    def test_http_client_patch_is_not_mock_patch(self):\n"
            "        r1 = client.patch('/api/1')\n"
            "        r2 = client.patch('/api/2')\n"
            "        r3 = client.patch('/api/3')\n"
            "        r4 = client.patch('/api/4')\n"
            "        self.assertEqual((r1, r2, r3, r4), (200, 200, 200, 200))\n"
            "\n"
            "    def test_uses_helpers(self):\n"
            "        self._inspect_payload({'ok': True})\n"
            "        _custom_validate(42)\n"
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
