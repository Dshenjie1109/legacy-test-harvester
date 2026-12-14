"""Unit tests for `scripts/coverage_gap.py` covering all parsers and edge cases."""

import ast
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
    spec = importlib.util.spec_from_file_location("lth_script_coverage_gap", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["lth_script_coverage_gap"] = mod
    spec.loader.exec_module(mod)
    return mod


coverage_gap = _load_module()


class TestCoverageGapParsers(unittest.TestCase):
    def test_cobertura_sources_resolution_and_branch_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "calc.py").write_text(
                "def gate(a, /, b, *, c=1):\n"
                "    if a > 0 or b > 0:\n"
                "        return c\n"
                "    return 0\n",
                encoding="utf-8",
            )
            # pytest --cov=src emits <source>.../src</source> + filename="calc.py"
            # Also duplicate <class> for the same file must NOT double-count branches!
            xml_path = root / "cov.xml"
            xml_path.write_text(
                '<?xml version="1.0" ?>\n'
                f'<coverage><sources><source>{(root / "src").as_posix()}</source></sources>'
                '<packages><package><classes>\n'
                '  <class name="calc" filename="calc.py"><lines>\n'
                '    <line number="2" hits="1" branch="true" condition-coverage="50% (1/2)"/>\n'
                '    <line number="3" hits="1"/>\n'
                '    <line number="4" hits="1"/>\n'
                '  </lines></class>\n'
                '  <class name="calc_dup" filename="calc.py"><lines>\n'
                '    <line number="2" hits="1" branch="true" condition-coverage="50% (1/2)"/>\n'
                '  </lines></class>\n'
                '</classes></package></packages></coverage>\n',
                encoding="utf-8",
            )
            self.assertEqual(coverage_gap.detect_format(xml_path), "cobertura")
            cov_map = coverage_gap.parse_cobertura(xml_path, root)
            self.assertIn("src/calc.py", cov_map)
            fc = cov_map["src/calc.py"]
            self.assertEqual(fc.covered_branches, 1)
            self.assertEqual(fc.missed_branches, 1)

            res = coverage_gap.analyze_gaps(cov_map, root, top_n=5, fmt="cobertura")
            self.assertEqual(res["summary"]["line_coverage_pct"], 100.0)
            self.assertEqual(res["summary"]["branch_coverage_pct"], 50.0)
            self.assertEqual(len(res["top_gaps"]), 1)
            gap = res["top_gaps"][0]
            # Verifies full signature with posonly (`/`) and kwonly (`*`)
            self.assertEqual(gap["function"], "gate(a, /, b, *, c)")
            self.assertEqual(gap["partial_branch_lines"], [2])
            self.assertIn("if a > 0 or b > 0:", gap["snippet"])

    def test_long_function_snippet_windows_show_deep_uncovered_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            body_lines = ["def long_legacy(x: int) -> int:"]
            for i in range(1, 56):
                body_lines.append(f"    v_{i} = x + {i}")
            body_lines.append("    if x == 999:")
            body_lines.append("        return -999  # deep uncovered branch at line 58")
            body_lines.append("    return v_55")
            (root / "src" / "long_mod.py").write_text("\n".join(body_lines) + "\n", encoding="utf-8")

            cov_map = {
                "src/long_mod.py": coverage_gap.FileCoverage(
                    covered_lines=set(range(2, 58)) | {59},
                    missed_lines={58},
                )
            }
            res = coverage_gap.analyze_gaps(cov_map, root, top_n=5, fmt="cobertura")
            snippet = res["top_gaps"][0]["snippet"]
            self.assertIn("def long_legacy(x: int) -> int:", snippet)
            self.assertIn("return -999", snippet)
            self.assertIn("omitted", snippet)

    def test_nested_class_and_module_level_gaps_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "nested.py").write_text(
                "class Outer:\n"
                "    class Inner:\n"
                "        def run(self, x):\n"
                "            return x * 2\n"
                "\n"
                "FLAG = True\n"
                "if not FLAG:\n"
                "    FALLBACK = 1\n",
                encoding="utf-8",
            )
            cov_map = {
                "src/nested.py": coverage_gap.FileCoverage(
                    covered_lines={6, 7},
                    missed_lines={4, 8},
                )
            }
            res = coverage_gap.analyze_gaps(cov_map, root, top_n=5, fmt="cobertura")
            funcs = {g["function"] for g in res["top_gaps"]}
            self.assertIn("Outer.Inner.run(self, x)", funcs)
            self.assertIn("<module-level>", funcs)

    def test_python311_trystar_and_python310_match_case(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "modern.py"
            p.write_text(
                "def classify(code: int) -> str:\n"
                "    match code:\n"
                "        case 200:\n"
                "            return 'ok'\n"
                "        case _:\n"
                "            return 'other'\n",
                encoding="utf-8",
            )
            lines = coverage_gap._collect_executable_lines(p)
            self.assertTrue({2, 4, 6}.issubset(lines))
            tree = ast.parse(p.read_text(encoding="utf-8"))
            self.assertEqual(coverage_gap._cyclomatic_complexity(tree.body[0]), 3)

            if sys.version_info >= (3, 11):
                p2 = Path(tmp) / "trystar.py"
                p2.write_text(
                    "def handle():\n"
                    "    try:\n"
                    "        x = 1\n"
                    "    except* ValueError:\n"
                    "        x = 2\n"
                    "    return x\n",
                    encoding="utf-8",
                )
                ts_lines = coverage_gap._collect_executable_lines(p2)
                self.assertTrue({3, 4, 5, 6}.issubset(ts_lines))

    def test_coverage_json_jacoco_go_lcov(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            # coverage.py JSON
            cj = t / "coverage.json"
            cj.write_text(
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
            self.assertEqual(coverage_gap.detect_format(cj), "coverage-json")
            self.assertEqual(coverage_gap.parse_coverage_json(cj, t)["src/mod.py"].missed_branches, 1)

            # JaCoCo XML
            jc = t / "jacoco.xml"
            jc.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<report name="demo"><package name="com/acme/pay">'
                '<sourcefile name="BillingService.java">'
                '<line nr="10" mi="0" ci="3" mb="1" cb="1"/>'
                '<line nr="11" mi="4" ci="0" mb="0" cb="0"/>'
                '</sourcefile></package></report>\n',
                encoding="utf-8",
            )
            self.assertEqual(coverage_gap.detect_format(jc), "jacoco")
            fc_j = coverage_gap.parse_jacoco(jc, None)["com/acme/pay/BillingService.java"]
            self.assertEqual((fc_j.covered_branches, fc_j.missed_branches), (1, 1))

            # Go coverprofile
            go = t / "coverage.out"
            go.write_text("mode: set\ngithub.com/acme/svc/a.go:10.1,12.2 2 1\ngithub.com/acme/svc/a.go:13.1,15.2 2 0\n", encoding="utf-8")
            self.assertEqual(coverage_gap.detect_format(go), "go")
            self.assertEqual(coverage_gap.parse_go_coverprofile(go, None)["github.com/acme/svc/a.go"].missed_lines, {13, 14, 15})

            # LCOV with BRDA
            lc = t / "lcov.info"
            lc.write_text("TN:\nSF:src/utils.ts\nDA:1,2\nDA:2,1\nBRDA:2,0,0,1\nBRDA:2,0,1,0\nend_of_record\n", encoding="utf-8")
            self.assertEqual(coverage_gap.detect_format(lc), "lcov")
            fc_l = coverage_gap.parse_lcov(lc, None)["src/utils.ts"]
            self.assertEqual((fc_l.covered_branches, fc_l.missed_branches), (1, 1))

    def test_stdlib_trace_collect_and_context_reduction(self) -> None:
        cov_map, meta = coverage_gap.collect_stdlib_coverage(SAMPLE_REPO, "src", "tests")
        self.assertTrue(meta["was_successful"])
        self.assertEqual(meta["tests_run"], 3)
        res = coverage_gap.analyze_gaps(cov_map, SAMPLE_REPO, top_n=3, fmt="stdlib-trace", run_meta=meta)
        self.assertEqual(res["summary"]["files_analyzed"], 6)
        self.assertGreater(res["summary"]["context_reduction"]["reduction_pct"], 40.0)


if __name__ == "__main__":
    unittest.main()
