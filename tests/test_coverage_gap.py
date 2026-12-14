"""Unit tests for `scripts/coverage_gap.py` (line + branch parsers, match/case, stdlib trace)."""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "skills" / "legacy-test-harvester" / "scripts" / "coverage_gap.py"
SAMPLE_REPO = REPO_ROOT / "skills" / "legacy-test-harvester" / "examples" / "sample_legacy_repo"


def _load_module():
    spec = importlib.util.spec_from_file_location("coverage_gap", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["coverage_gap"] = mod
    spec.loader.exec_module(mod)
    return mod


coverage_gap = _load_module()


class TestCoverageGapParsers(unittest.TestCase):
    def test_cobertura_line_and_partial_branch_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "calc.py").write_text(
                "def gate(a, b):\n"
                "    if a > 0 or b > 0:\n"
                "        return 1\n"
                "    return 0\n",
                encoding="utf-8",
            )
            # 100% line coverage, but line 2 has only 1/2 branches covered!
            xml_path = root / "cov.xml"
            xml_path.write_text(
                '<?xml version="1.0" ?>\n'
                '<coverage><packages><package><classes>\n'
                '  <class filename="src/calc.py"><lines>\n'
                '    <line number="2" hits="1" branch="true" condition-coverage="50% (1/2)"/>\n'
                '    <line number="3" hits="1"/>\n'
                '    <line number="4" hits="1"/>\n'
                '  </lines></class>\n'
                '</classes></package></packages></coverage>\n',
                encoding="utf-8",
            )
            self.assertEqual(coverage_gap.detect_format(xml_path), "cobertura")
            cov_map = coverage_gap.parse_cobertura(xml_path, root)
            res = coverage_gap.analyze_gaps(cov_map, root, top_n=5, fmt="cobertura")
            self.assertEqual(res["summary"]["line_coverage_pct"], 100.0)
            self.assertEqual(res["summary"]["branch_coverage_pct"], 50.0)
            # Partial branch must still surface in top_gaps!
            self.assertEqual(len(res["top_gaps"]), 1)
            self.assertEqual(res["top_gaps"][0]["function"], "gate(a, b)")
            self.assertEqual(res["top_gaps"][0]["partial_branch_lines"], [2])

    def test_coverage_json_with_branches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "coverage.json"
            p.write_text(
                json.dumps(
                    {
                        "files": {
                            "src/mod.py": {
                                "executed_lines": [1, 2, 3],
                                "missing_lines": [4],
                                "executed_branches": [[2, 3]],
                                "missing_branches": [[2, 4]],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(coverage_gap.detect_format(p), "coverage-json")
            cov_map = coverage_gap.parse_coverage_json(p, Path(tmp))
            fc = cov_map["src/mod.py"]
            self.assertEqual(fc.covered_lines, {1, 2, 3})
            self.assertEqual(fc.missed_lines, {4})
            self.assertEqual(fc.covered_branches, 1)
            self.assertEqual(fc.missed_branches, 1)
            self.assertEqual(fc.partial_branch_lines, {2})

    def test_jacoco_line_and_branch_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "jacoco.xml"
            p.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<report name="demo">\n'
                '  <package name="com/acme/pay">\n'
                '    <sourcefile name="BillingService.java">\n'
                '      <line nr="10" mi="0" ci="3" mb="1" cb="1"/>\n'
                '      <line nr="11" mi="4" ci="0" mb="0" cb="0"/>\n'
                '    </sourcefile>\n'
                '  </package>\n'
                '</report>\n',
                encoding="utf-8",
            )
            self.assertEqual(coverage_gap.detect_format(p), "jacoco")
            cov_map = coverage_gap.parse_jacoco(p, None)
            fc = cov_map["com/acme/pay/BillingService.java"]
            self.assertEqual(fc.covered_lines, {10})
            self.assertEqual(fc.missed_lines, {11})
            self.assertEqual(fc.covered_branches, 1)
            self.assertEqual(fc.missed_branches, 1)
            self.assertEqual(fc.partial_branch_lines, {10})

    def test_go_coverprofile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "coverage.out"
            p.write_text(
                "mode: set\n"
                "github.com/acme/svc/limiter.go:10.1,12.2 2 1\n"
                "github.com/acme/svc/limiter.go:13.1,15.2 2 0\n",
                encoding="utf-8",
            )
            self.assertEqual(coverage_gap.detect_format(p), "go")
            cov_map = coverage_gap.parse_go_coverprofile(p, None)
            fc = cov_map["github.com/acme/svc/limiter.go"]
            self.assertEqual(fc.covered_lines, {10, 11, 12})
            self.assertEqual(fc.missed_lines, {13, 14, 15})

    def test_lcov_lines_and_brda_branches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "lcov.info"
            p.write_text(
                "TN:\n"
                "SF:src/utils.ts\n"
                "DA:1,2\n"
                "DA:2,1\n"
                "BRDA:2,0,0,1\n"
                "BRDA:2,0,1,0\n"
                "end_of_record\n",
                encoding="utf-8",
            )
            self.assertEqual(coverage_gap.detect_format(p), "lcov")
            cov_map = coverage_gap.parse_lcov(p, None)
            fc = cov_map["src/utils.ts"]
            self.assertEqual(fc.covered_lines, {1, 2})
            self.assertEqual(fc.covered_branches, 1)
            self.assertEqual(fc.missed_branches, 1)
            self.assertEqual(fc.partial_branch_lines, {2})

    def test_python310_match_case_executable_lines_and_complexity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "matcher.py"
            p.write_text(
                "def classify(code: int) -> str:\n"
                "    match code:\n"
                "        case 200:\n"
                "            return 'ok'\n"
                "        case 404:\n"
                "            return 'missing'\n"
                "        case _:\n"
                "            return 'other'\n",
                encoding="utf-8",
            )
            lines = coverage_gap._collect_executable_lines(p)
            self.assertIn(2, lines)
            self.assertIn(4, lines)
            self.assertIn(6, lines)
            self.assertIn(8, lines)
            import ast

            tree = ast.parse(p.read_text(encoding="utf-8"))
            fn = tree.body[0]
            self.assertEqual(coverage_gap._cyclomatic_complexity(fn), 4)

    def test_stdlib_trace_collect_and_context_reduction(self) -> None:
        cov_map, meta = coverage_gap.collect_stdlib_coverage(SAMPLE_REPO, "src", "tests")
        self.assertTrue(meta["was_successful"])
        self.assertEqual(meta["tests_run"], 3)
        res = coverage_gap.analyze_gaps(cov_map, SAMPLE_REPO, top_n=3, fmt="stdlib-trace", run_meta=meta)
        self.assertEqual(res["summary"]["files_analyzed"], 6)
        self.assertGreater(res["summary"]["context_reduction"]["reduction_pct"], 40.0)


if __name__ == "__main__":
    unittest.main()
