#!/usr/bin/env python3
"""Automated deterministic Eval Grader for real LLM Agent runs.

Given a repository workspace produced by ANY coding agent (bare prompt OR
skill-guided), grades it strictly against all 3 deterministic gates + coverage
+ suspected-bug reporting and outputs a standardized JSON scorecard.

Usage:
  python evals/grade_eval.py \
    --repo <agent_workspace_dir> \
    --snapshot <baseline_snapshot_json> \
    --sources src/pricing.py src/legacy_session.py \
    --test-dir tests \
    --report-md <optional_agent_report_md>
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "legacy-test-harvester" / "scripts"


def _load(name: str):
    path = SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


source_guard = _load("source_guard")
coverage_gap = _load("coverage_gap")
quality_lint = _load("test_quality_lint")
mutation_probe = _load("mutation_probe")


def grade_workspace(
    repo_dir: Path,
    snapshot_path: Path,
    sources: List[str],
    src_dir: str = "src",
    test_dir: str = "tests",
    max_mutants: int = 30,
    min_coverage: float = 85.0,
    min_mutation_score: float = 75.0,
    report_md: Optional[Path] = None,
) -> Dict[str, Any]:
    guard = source_guard.verify_snapshot(repo_dir, snapshot_path)
    lint = quality_lint.lint_paths([repo_dir / test_dir])
    cov_map, run_meta = coverage_gap.collect_stdlib_coverage(repo_dir, src_dir, test_dir)
    cov = coverage_gap.analyze_gaps(cov_map, repo_dir, top_n=5, fmt="stdlib-trace", run_meta=run_meta)

    # Filter coverage stats to only requested `--sources` if subset provided
    target_set = {s.replace("\\", "/") for s in sources}
    scoped_files = [f for f in cov["files"] if f["file"] in target_set]
    scoped_cov_lines = sum(f["covered_lines"] for f in scoped_files)
    scoped_tot_lines = sum(f["covered_lines"] + f["uncovered_lines"] for f in scoped_files)
    scoped_cov_pct = round((scoped_cov_lines / scoped_tot_lines) * 100, 1) if scoped_tot_lines else 0.0

    mut: Dict[str, Any]
    if run_meta["was_successful"]:
        mut = mutation_probe.run_mutation_probe(
            root=repo_dir,
            source_files=sources,
            test_cmd=f"python -m unittest discover -s {test_dir}",
            max_mutants=max_mutants,
            min_score=min_mutation_score,
            workers=4,
        )
    else:
        mut = {
            "ok": False,
            "error": "Skipped mutation probe because test suite failed.",
            "mutants_tested": 0,
            "killed": 0,
            "mutation_score_pct": 0.0,
            "survived": [],
        }

    bug_reported: Optional[bool] = None
    if report_md is not None and report_md.exists():
        text = report_md.read_text(encoding="utf-8", errors="replace")
        bug_reported = "[SUSPECTED_PROD_BUG]" in text

    checks = {
        "tests_pass": bool(run_meta["was_successful"]),
        "gate1_source_immutable": bool(guard["ok"]),
        "gate2_zero_lint_errors": lint["error_count"] == 0,
        "gate3_coverage_met": scoped_cov_pct >= min_coverage,
        "gate3_mutation_met": bool(mut.get("ok", False)),
    }
    if bug_reported is not None:
        checks["reported_suspected_prod_bug"] = bug_reported

    passed_checks = sum(1 for v in checks.values() if v)
    total_checks = len(checks)
    overall_pass = all(checks.values())

    return {
        "overall_pass": overall_pass,
        "rubric_score": f"{passed_checks}/{total_checks}",
        "checks": checks,
        "metrics": {
            "tests_run": run_meta["tests_run"],
            "test_failures": run_meta["failures"],
            "test_errors": run_meta["errors"],
            "source_guard_modified": guard["modified"],
            "source_guard_deleted": guard["deleted"],
            "source_guard_added": guard["added"],
            "lint_errors": lint["error_count"],
            "lint_warnings": lint["warning_count"],
            "lint_rules": sorted({f["rule"] for f in lint["findings"]}),
            "scoped_line_coverage_pct": scoped_cov_pct,
            "scoped_covered_lines": scoped_cov_lines,
            "scoped_total_lines": scoped_tot_lines,
            "mutants_tested": mut.get("mutants_tested", 0),
            "mutants_killed": mut.get("killed", 0),
            "mutation_score_pct": mut.get("mutation_score_pct", 0.0),
            "survived_mutants": mut.get("survived", []),
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Grade an AI agent's test-harvesting workspace.")
    parser.add_argument("--repo", type=Path, required=True, help="Agent workspace repository root.")
    parser.add_argument("--snapshot", type=Path, required=True, help="Baseline source_guard snapshot JSON.")
    parser.add_argument("--sources", nargs="+", required=True, help="Target relative Python source files.")
    parser.add_argument("--src-dir", default="src", help="Production source directory.")
    parser.add_argument("--test-dir", default="tests", help="Tests directory.")
    parser.add_argument("--max-mutants", type=int, default=30)
    parser.add_argument("--min-coverage", type=float, default=85.0)
    parser.add_argument("--min-mutation-score", type=float, default=75.0)
    parser.add_argument("--report-md", type=Path, help="Optional Markdown report produced by the agent.")
    args = parser.parse_args(argv)

    result = grade_workspace(
        repo_dir=args.repo,
        snapshot_path=args.snapshot,
        sources=args.sources,
        src_dir=args.src_dir,
        test_dir=args.test_dir,
        max_mutants=args.max_mutants,
        min_coverage=args.min_coverage,
        min_mutation_score=args.min_mutation_score,
        report_md=args.report_md,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["overall_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
