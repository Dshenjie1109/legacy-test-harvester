---
name: legacy-test-harvester
description: >-
  Safely add high-signal unit tests to legacy or under-tested codebases using a
  strict zero-source-mutation closed loop. Full 3-gate loop (source guard, AST
  quality lint, parallel AST mutation probe) targets Python; Gate 1 + line/branch
  coverage gap ranking also support Java (JaCoCo), Go, and JS/TS (LCOV).
---

# Legacy Test Harvester

A deterministic + agentic workflow for adding high-value unit tests to legacy
codebases **without modifying production source code** and **without producing
shallow, assertion-weak tests**.

> **Portable Script Resolution**: Let `<SKILL_DIR>` be the directory containing
> this `SKILL.md` (whether installed in `.agents/skills/legacy-test-harvester`,
> `.claude/skills/legacy-test-harvester`, or a global skill folder). Always
> invoke scripts via `<SKILL_DIR>/scripts/...`:
> [source_guard.py](./scripts/source_guard.py),
> [coverage_gap.py](./scripts/coverage_gap.py),
> [test_quality_lint.py](./scripts/test_quality_lint.py),
> [mutation_probe.py](./scripts/mutation_probe.py),
> [pre_write_guard.py](./scripts/pre_write_guard.py).

## Hard Guardrails (Non-Negotiable)

1. **Zero Production Source Edits (Soft Rule + Optional Hard Hook)**: Never
   modify production source files to make a test pass. Pair this Skill with the
   fail-closed template [hooks.json](./examples/hooks.json) (`pre_write_guard.py`,
   configurable via `--protect` or `LTH_PROTECT_PATHS`). *Note: editor-hook
   guards prevent accidental tool edits; enforce OS/container read-only mounts
   for untrusted shell isolation.*
2. **Bounded Self-Repair**: Limit automated test-fix retries to **at most 3
   iterations** per target batch. If still failing after 3 rounds, stop and
   report exact diagnostics.
3. **No Silent Evasion**: Never silence failures with method-, class-, or
   module-level (`pytestmark`) skip/xfail, `@unittest.expectedFailure`,
   swallowed `except` blocks, or tautological assertions.
4. **Minimal Context Only**: Rank gaps via `coverage_gap.py` first (`priority =
   (uncovered_lines + partial_branches * 2) * complexity`) and work in Top-N
   batches. Long functions automatically emit gap-centered `±4`-line windows.

## Progressive Disclosure References

- Boundary, non-DI legacy seams & bug protocol: [boundary-matrix.md](./references/boundary-matrix.md)
- Python `pytest` & `unittest` patterns: [python-pytest.md](./references/python-pytest.md)
- Java / Go / JS coverage adapters & scope: [multi-lang-adapters.md](./references/multi-lang-adapters.md)

## 5-Step Closed-Loop Workflow

### Step 0: Snapshot Production Source Baseline

```bash
python <SKILL_DIR>/scripts/source_guard.py snapshot \
  --root <repo_root> \
  --src <src_dir> \
  --exclude tests .lth_snapshot.json \
  --out <snapshot_json>
```
*(For flat repositories where code lives at root, pass `--src . --exclude tests ...`.)*

### Step 1: Discover Prioritized Line & Branch Gaps

- **Existing report** (Cobertura XML with `<sources>` resolution, `coverage.py`
  JSON, JaCoCo XML, Go `coverprofile`, or LCOV):
  ```bash
  python <SKILL_DIR>/scripts/coverage_gap.py \
    --report <coverage_report_path> --format auto --root <repo_root> --top 5
  ```
- **Zero-dependency Python mode** (`--runner auto|unittest|pytest`):
  ```bash
  python <SKILL_DIR>/scripts/coverage_gap.py \
    --collect --root <repo_root> --src <src_dir> --test-dir <tests_dir> --top 5
  ```

### Step 2: Design Boundary Matrix Before Writing Tests

Read [boundary-matrix.md](./references/boundary-matrix.md) and the language
guide. Enumerate happy paths, exact thresholds (`T-1`, `T`, `T+1`), chained
bounds, invalid inputs, and non-DI isolation seams (`patch.dict`, frozen
`datetime` subclass, `addCleanup` state reset) without editing production code.

### Step 3: Run Tests & Bounded Repair (Max 3 Rounds)

Run the target test command (`pytest` or `python -m unittest discover`).
- Test bug → fix **only the test file** (max 3 rounds).
- Legacy anomaly → lock current behavior with a characterization test and
  document it under `[SUSPECTED_PROD_BUG]` in the final report.

### Step 4: Three-Gate Verification (Full Loop on Python)

1. **Gate 1 — Zero Source Mutation (All Languages)**:
   ```bash
   python <SKILL_DIR>/scripts/source_guard.py verify \
     --root <repo_root> --snapshot <snapshot_json>
   ```
2. **Gate 2 — Test Quality Anti-Pattern Lint (Python)**:
   ```bash
   python <SKILL_DIR>/scripts/test_quality_lint.py --paths <test_paths>
   ```
   Must exit `0` (`error_count == 0`).
3. **Gate 3 — Coverage Delta & Parallel Isolated Mutation Probe (Python)**:
   Re-run `coverage_gap.py`, then run surgical AST mutation probing scoped to
   touched files/functions (auto-prepends sandbox `PYTHONPATH` for editable installs):
   ```bash
   python <SKILL_DIR>/scripts/mutation_probe.py \
     --root <repo_root> \
     --source <rel_source_files...> \
     --test-cmd "<targeted_test_command>" \
     --max-mutants 40 --workers 4 --min-score 75
   ```
   Perform **1 focused strengthening pass** for non-equivalent survivors, then
   re-verify Gates 1–3.

### Step 5: Deliver Structured Harvest Report

Include: (1) Metrics table (Tests, Line/Branch Coverage Δ, Lint E/W, Source
Guard, Mutation Score), (2) Added cases & isolation seams, (3) Equivalent
mutants / dead code classified honestly, and (4) `[SUSPECTED_PROD_BUG]`
findings for human review.
