---
name: legacy-test-harvester
description: >-
  Safely add high-signal unit tests to legacy or under-tested codebases using a
  strict zero-source-mutation closed loop. Use when the user asks to increase
  unit/branch test coverage, write regression or characterization tests for
  tightly-coupled legacy code, audit weak AI-generated tests, or run
  mutation-verified test harvesting.
---

# Legacy Test Harvester

A deterministic + agentic workflow for adding high-value unit tests to legacy
codebases **without modifying production source code** and **without producing
shallow, assertion-weak tests**.

## Hard Guardrails (Non-Negotiable)

1. **Zero Production Source Edits (Soft Rule + Hard Hook)**: Never modify
   production source files to make a test pass. Pair this Skill with
   [hooks.json](./examples/hooks.json) (`pre_write_guard.py`) to physically
   block writes to protected `src/` paths at the tool-lifecycle layer.
2. **Bounded Self-Repair**: Limit automated test-fix retries to **at most 3
   iterations** per target batch. If a test still fails after 3 attempts, stop
   and report the blocker with exact error diagnostics.
3. **No Silent Evasion**: Never silence failures with method- or class-level
   `@skip` / `xfail`, swallowed `except` blocks, or tautological assertions.
4. **Minimal Context Only**: Never ingest raw coverage dumps or full multi-file
   codebases at once. Rank gaps via `coverage_gap.py` first (`priority =
   (uncovered_lines + partial_branches * 2) * complexity`) and work in Top-N
   function batches.

## Progressive Disclosure References

Read these on demand only when relevant:

- Boundary, non-DI legacy seams & bug protocol: [boundary-matrix.md](./references/boundary-matrix.md)
- Python `pytest` & `unittest` patterns: [python-pytest.md](./references/python-pytest.md)
- Java / Go / JS line + branch adapters: [multi-lang-adapters.md](./references/multi-lang-adapters.md)

## 5-Step Closed-Loop Workflow

### Step 0: Snapshot Production Source Baseline

```bash
python skills/legacy-test-harvester/scripts/source_guard.py snapshot \
  --root <repo_root> \
  --src <src_dir> \
  --out <snapshot_json>
```

### Step 1: Discover Prioritized Line & Branch Gaps

- **Existing report** (Cobertura XML, `coverage.py` JSON, JaCoCo XML, Go
  `coverprofile`, or LCOV — with automatic branch parsing where supported):
  ```bash
  python skills/legacy-test-harvester/scripts/coverage_gap.py \
    --report <coverage_report_path> \
    --format auto \
    --root <repo_root> \
    --top 5
  ```
- **Zero-dependency Python mode**:
  ```bash
  python skills/legacy-test-harvester/scripts/coverage_gap.py \
    --collect \
    --root <repo_root> \
    --src <src_dir> \
    --test-dir <tests_dir> \
    --top 5
  ```

### Step 2: Design Boundary Matrix Before Writing Tests

Read [boundary-matrix.md](./references/boundary-matrix.md) and the language
guide. Enumerate happy paths, exact thresholds (`T-1`, `T`, `T+1`), invalid
inputs, and isolation seams (for tightly-coupled non-DI code using globals,
`os.environ`, or hardcoded `datetime.now()`, isolate via `patch.dict` / module
patching + `addCleanup` state reset without refactoring production code).

### Step 3: Run Tests & Bounded Repair (Max 3 Rounds)

Run the target test command (`pytest` or `python -m unittest discover`).

- Test bug → fix **only the test file** (max 3 rounds).
- Legacy production anomaly → characterize current behavior and log under
  `[SUSPECTED_PROD_BUG]` without touching production source.

### Step 4: Three-Gate Verification (All 3 Must Pass)

1. **Gate 1 — Zero Source Mutation**:
   ```bash
   python skills/legacy-test-harvester/scripts/source_guard.py verify \
     --root <repo_root> \
     --snapshot <snapshot_json>
   ```
2. **Gate 2 — Test Quality Anti-Pattern Lint**:
   ```bash
   python skills/legacy-test-harvester/scripts/test_quality_lint.py \
     --paths <new_or_updated_test_paths>
   ```
   Must exit `0` (`error_count == 0`). Supports 1-hop local assertion helper
   resolution and blocks class-level skips (`TQ003`).
3. **Gate 3 — Coverage Delta & Parallel Surgical Mutation Probe**:
   Re-run `coverage_gap.py`, then run isolated parallel AST mutation probing
   scoped to touched files/functions:
   ```bash
   python skills/legacy-test-harvester/scripts/mutation_probe.py \
     --root <repo_root> \
     --source <rel_source_files...> \
     --test-cmd "<targeted_test_command>" \
     --max-mutants 40 \
     --workers 4 \
     --min-score 75
   ```
   Perform **1 focused strengthening pass** for non-equivalent surviving
   mutants, then re-verify Gates 1–3.

### Step 5: Deliver Structured Harvest Report

Include: (1) Metrics table (Tests, Line/Branch Coverage Δ, Lint E/W, Source
Guard, Mutation Score), (2) Added cases & isolation seams, (3) Equivalent
mutants / unreachable dead code classified honestly, and (4) `[SUSPECTED_PROD_BUG]`
findings for human follow-up.
