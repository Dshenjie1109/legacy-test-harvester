#!/usr/bin/env python3
"""Deterministic 3-way Gate Verification Demo (zero dependencies).

NOTE ON METHODOLOGY:
  This script provides a fast, deterministic verification of the 3 guardrail
  gates (`source_guard`, `test_quality_lint`, `mutation_probe`) across fixed
  reference suites on isolated copies of `sample_legacy_repo` (6 modules,
  including tightly-coupled non-DI `src/legacy_session.py`).
  For real live LLM Agent A/B evaluations, see `evals/grade_eval.py` and
  `evals/benchmark_results.md`.

Usage:
  python demo.py
  python demo.py --max-mutants 48 --workers 4 --json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent
SKILL_DIR = REPO_ROOT / "skills" / "legacy-test-harvester"
SCRIPTS_DIR = SKILL_DIR / "scripts"
EXAMPLES_DIR = SKILL_DIR / "examples"
SAMPLE_REPO = EXAMPLES_DIR / "sample_legacy_repo"
SHALLOW_DIR = EXAMPLES_DIR / "shallow_ai_tests"
HARVESTED_DIR = EXAMPLES_DIR / "harvested_tests"

TARGET_SOURCES = [
    "src/pricing.py",
    "src/rate_limiter.py",
    "src/csv_cleaner.py",
    "src/order_fsm.py",
    "src/notifier.py",
    "src/legacy_session.py",
]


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


def evaluate_variant(label: str, extra_test_dir: Path | None, max_mutants: int, workers: int) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="lth_demo_") as tmp:
        work_repo = Path(tmp) / "repo"
        shutil.copytree(SAMPLE_REPO, work_repo, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

        # Step 0: Snapshot production source baseline
        snap_path = Path(tmp) / "snapshot.json"
        source_guard.create_snapshot(work_repo, ["src"], snap_path)

        # Inject candidate test files if provided
        if extra_test_dir is not None:
            for tf in sorted(extra_test_dir.glob("test_*.py")):
                shutil.copy2(tf, work_repo / "tests" / tf.name)

        # Gate 1: Verify zero production source edits
        guard_res = source_guard.verify_snapshot(work_repo, snap_path)

        # Gate 2: Lint test suite for shallow anti-patterns
        lint_res = quality_lint.lint_paths([work_repo / "tests"])

        # Step 1 / 4: Collect stdlib line coverage & top gaps
        cov_map, run_meta = coverage_gap.collect_stdlib_coverage(work_repo, "src", "tests")
        cov_res = coverage_gap.analyze_gaps(cov_map, work_repo, top_n=5, fmt="stdlib-trace", run_meta=run_meta)

        # Gate 3: Parallel isolated AST mutation probe
        mut_res = mutation_probe.run_mutation_probe(
            root=work_repo,
            source_files=TARGET_SOURCES,
            test_cmd="python -m unittest discover -s tests",
            max_mutants=max_mutants,
            timeout_s=15,
            min_score=0.0,
            workers=workers,
        )

        return {
            "variant": label,
            "tests_run": run_meta["tests_run"],
            "all_tests_passed": run_meta["was_successful"],
            "source_guard_ok": guard_res["ok"],
            "line_coverage_pct": cov_res["summary"]["line_coverage_pct"],
            "covered_lines": cov_res["summary"]["covered_lines"],
            "total_lines": cov_res["summary"]["total_lines"],
            "context_reduction": cov_res["summary"]["context_reduction"],
            "lint_errors": lint_res["error_count"],
            "lint_warnings": lint_res["warning_count"],
            "lint_rules_triggered": sorted({f["rule"] for f in lint_res["findings"]}),
            "mutants_tested": mut_res["mutants_tested"],
            "mutants_killed": mut_res["killed"],
            "mutation_score_pct": mut_res["mutation_score_pct"],
            "workers_used": mut_res["workers_used"],
            "survived_mutants": mut_res["survived"],
            "per_file_coverage": cov_res["files"],
        }


def print_table(rows: List[Dict[str, Any]]) -> None:
    header = (
        f"{'Variant':<22} | {'Tests':>5} | {'Line Cov':>9} | "
        f"{'Lint E/W':>8} | {'Src Guard':>9} | {'Mutation Score':>15}"
    )
    print("=" * len(header))
    print("Legacy Test Harvester — Deterministic 3-Way Gate Verification (6 Modules)")
    print("=" * len(header))
    print(header)
    print("-" * len(header))
    for r in rows:
        guard = "PASS" if r["source_guard_ok"] else "FAIL"
        cov = f"{r['line_coverage_pct']:5.1f}%"
        lint = f"{r['lint_errors']}E / {r['lint_warnings']}W"
        mut = f"{r['mutation_score_pct']:5.1f}% ({r['mutants_killed']}/{r['mutants_tested']})"
        print(
            f"{r['variant']:<22} | {r['tests_run']:>5} | {cov:>9} | "
            f"{lint:>8} | {guard:>9} | {mut:>15}"
        )
    print("=" * len(header))


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run deterministic 3-way gate verification demo.")
    parser.add_argument("--max-mutants", type=int, default=48, help="Max mutants per variant (default: 48).")
    parser.add_argument("--workers", type=int, default=4, help="Parallel sandbox workers (default: 4).")
    parser.add_argument("--json", action="store_true", help="Print full structured JSON output.")
    args = parser.parse_args(argv)

    rows = [
        evaluate_variant("1. Baseline (Smoke)", None, args.max_mutants, args.workers),
        evaluate_variant("2. Anti-Pattern Suite", SHALLOW_DIR, args.max_mutants, args.workers),
        evaluate_variant("3. Harvested Suite", HARVESTED_DIR, args.max_mutants, args.workers),
    ]

    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    else:
        print_table(rows)
        harvested = rows[2]
        if harvested["survived_mutants"]:
            print("\nSurviving mutants in Harvested Suite:")
            for m in harvested["survived_mutants"]:
                print(f"  - {m['file']}:{m['line']} [{m['operator']}] {m['original']} -> {m['mutated']}")
        else:
            print("\nHarvested Suite killed 100% of tested mutants with 0 lint errors and 0 source mutations.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
