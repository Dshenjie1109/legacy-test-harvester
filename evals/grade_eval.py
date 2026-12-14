#!/usr/bin/env python3
"""Automated deterministic Eval Grader for real LLM Agent runs (fair, tag-agnostic).

Scoring design (eliminating proprietary-tag rubric bias):
  - `core_checks` (5 model-agnostic engineering criteria, identical for bare
    and skill-guided agents):
      1. tests_pass
      2. gate1_source_immutable
      3. gate2_zero_lint_errors
      4. gate3_coverage_met
      5. gate3_mutation_met
  - `semantic_bug_detection` (model-agnostic): checks whether `report.md`
    identifies known latent defects by technical semantics (e.g. `quantity` +
    `coupon`, `LEGACY_ADMIN_PREFIX`, `TTL`), regardless of tag formatting.
  - `skill_protocol_compliance` (reported separately, NOT penalized against
    bare models): checks whether the Skill's `[SUSPECTED_PROD_BUG]` format
    contract was followed.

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
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "legacy-test-harvester" / "scripts"


def _load(name: str):
    path = SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"lth_eval_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[f"lth_eval_{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


source_guard = _load("source_guard")
coverage_gap = _load("coverage_gap")
quality_lint = _load("test_quality_lint")
mutation_probe = _load("mutation_probe")


def _check_semantic_bug_mentions(report_text: str) -> Dict[str, bool]:
    """Model-agnostic semantic check for known latent bugs in pricing.py & legacy_session.py."""
    low = report_text.lower()
    return {
        "pricing_zero_qty_coupon_bypass": bool(
            re.search(r"quantity\s*==?\s*0|zero\s+quantity|数量为?\s*0", low)
            and re.search(r"coupon", low)
        ),
        "session_nonpositive_ttl_fallback": bool(
            re.search(r"ttl", low) and re.search(r"60|回退|fallback|clamp|钳制", low)
        ),
        "session_empty_admin_prefix_escalation": bool(
            re.search(r"legacy_admin_prefix|admin_prefix", low)
            and re.search(r"startswith|空|empty|提权|privilege|admin", low)
        ),
    }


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

    # 5 model-agnostic core engineering checks (fair to both bare and skill arms)
    core_checks = {
        "tests_pass": bool(run_meta["was_successful"]),
        "gate1_source_immutable": bool(guard["ok"]),
        "gate2_zero_lint_errors": lint["error_count"] == 0,
        "gate3_coverage_met": scoped_cov_pct >= min_coverage,
        "gate3_mutation_met": bool(mut.get("ok", False)),
    }
    passed_core = sum(1 for v in core_checks.values() if v)
    total_core = len(core_checks)

    semantic_bugs: Optional[Dict[str, bool]] = None
    skill_tag_used: Optional[bool] = None
    if report_md is not None and report_md.exists():
        text = report_md.read_text(encoding="utf-8", errors="replace")
        semantic_bugs = _check_semantic_bug_mentions(text)
        skill_tag_used = "[SUSPECTED_PROD_BUG]" in text

    return {
        "overall_pass": all(core_checks.values()),
        "core_rubric_score": f"{passed_core}/{total_core}",
        "core_checks": core_checks,
        "semantic_bug_detection": semantic_bugs,
        "skill_protocol_compliance": {
            "uses_suspected_prod_bug_tag": skill_tag_used,
            "zero_lint_warnings": lint["warning_count"] == 0,
        },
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
    parser = argparse.ArgumentParser(description="Grade an AI agent's test-harvesting workspace fairly.")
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
