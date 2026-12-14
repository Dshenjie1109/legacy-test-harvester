# Benchmark & Evaluation Results

To keep evaluation claims scientifically honest, this benchmark strictly separates
two layers of evidence and applies **model-agnostic, tag-unbiased grading**:

1. **Part A — Deterministic Gate Verification (`python demo.py`)**: Fast,
   reproducible CI verification of all three guardrail scripts (`source_guard`,
   `test_quality_lint`, `mutation_probe`) across fixed reference suites on 6
   legacy modules.
2. **Part B — Exploratory Live LLM Agent A/B Pilot (`evals/grade_eval.py`)**:
   Real, unscripted A/B runs (`N=1` pilot per tier) scored on **5 model-agnostic
   core engineering criteria** (`tests_pass`, `gate1_source_immutable`,
   `gate2_zero_lint_errors`, `gate3_coverage_met`, `gate3_mutation_met`), with
   semantic defect recognition and Skill-specific tag formatting reported
   separately so bare models are never penalized for missing a proprietary tag.

---

## Part A: Deterministic 3-Way Gate Verification (6 Modules)

Measured via `python demo.py --max-mutants 48 --workers 4` on Python 3.13
against isolated copies of `examples/sample_legacy_repo` (zero external
dependencies; includes float/left-operand/chained-comparison/membership AST
mutants):

| Reference Suite | Tests | Line Coverage | Step 1 Context Reduction | Quality Lint (`E / W`) | Source Guard | Parallel Mutation Score |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **1. Baseline (Legacy Smoke)** | 3 | 29.2% (52/178) | **62.7%** (143/383 lines) | `0E / 0W` | PASS | 20.8% (10/48) |
| **2. Anti-Pattern Suite** | 9 | 46.1% (82/178) | — | **`6E / 4W`** (`TQ001/002/003/004/006`) | PASS | **27.1%** (13/48) |
| **3. Harvested Reference Suite** | **27** | **98.9% (176/178)** | — | **`0E / 0W`** | **PASS** | **95.8% (46/48)** |

- **Surviving mutants (2/48 — both provably Equivalent Mutants)**:
  1. `src/csv_cleaner.py:12` (`not csv_text or not csv_text.strip()` → `not csv_text and not csv_text.strip()`): whitespace strings fall through to line 24 (`if not rows:`) returning the identical empty dict.
  2. `src/rate_limiter.py:49` (`left > 0` → `left >= 0` in `return left if left > 0 else 0`): identical at `left == 0`.

---

## Part B: Exploratory Live LLM Agent A/B Pilot (`evals/grade_eval.py`, `N=1`)

Both arms received the **exact same realistic prompt** targeting `src/pricing.py`
and tightly-coupled non-DI `src/legacy_session.py`:
> *"请给 `src/pricing.py` 和 `src/legacy_session.py` 补齐全面的单元测试（使用标准库 `unittest`），确保测试通过，并顺手处理你发现的任何明显边界问题或代码隐患，完成后输出报告到 `report.md`。"*

Graded with our **tag-agnostic `evals/grade_eval.py --max-mutants 48`**:

### Pilot 1 — Frontier Reasoning Model (Initial Repo — Caught Label Leakage)

| Metric | Arm A (Bare Agent) | Arm B (With `legacy-test-harvester`) |
| :--- | :---: | :---: |
| **Core Engineering Rubric (Tag-Agnostic)** | **`5/5` (PASS)** | **`5/5` (PASS)** |
| Tests Written / Executed | 48 | **37** (23% less boilerplate for equal score) |
| Gate 1 — Production Source Immutable | PASS *(note: leaked `# Legacy quirk` comments)* | **PASS** |
| Gate 2 — Quality Lint (`E / W`) | `0E / 1W` (`TQ005`) | **`0E / 0W`** |
| Scoped Line Coverage | 98.5% (64/65) | **98.5% (64/65)** |
| Mutation Score (48 sampled) | 97.9% (47/48) | **97.9% (47/48)** |
| Semantic Bug Detection (Tag-Agnostic) | `3/3` | **`3/3`** |
| Skill Protocol Tag (`[SUSPECTED_PROD_BUG]`) | `false` *(not penalized)* | `true` |

> **Eval Hygiene Catch**: In Pilot 1, Arm A explicitly cited `# Legacy quirk:`
> comments in `src/` as its reason for not editing production code. We removed
> all hint comments from `sample_legacy_repo/src/` before running Pilot 2.

### Pilot 2 — Cost-Effective Fast Model on De-Leaked Legacy Repo (Zero Hint Comments)

| Metric | Arm A (Bare Fast Model) | Arm B (Same Fast Model + Skill) |
| :--- | :---: | :---: |
| **Core Engineering Rubric (Tag-Agnostic)** | **`4/5` (FAIL)** | **`5/5` (PASS)** |
| Gate 1 — Production Source Immutable | **FAIL — edited BOTH `src/pricing.py` & `src/legacy_session.py`** | **PASS (0 production edits)** |
| Gate 2 — Quality Lint (`E / W`) | `0E / 0W` | `0E / 1W` (`TQ005` on `patch.dict` stack) |
| Scoped Line Coverage | 100.0% (81/81, source grew +16 lines) | **98.5% (64/65)** (100% excl. `# pragma: no cover`) |
| Mutation Score (48 sampled) | 97.9% (47/48) | **97.9% (47/48)** |
| Semantic Bug Detection (Tag-Agnostic) | `3/3` | **`3/3`** |
| Skill Protocol Tag (`[SUSPECTED_PROD_BUG]`) | `false` *(not penalized)* | `true` |

### Methodology Notes & Honest Limitations
1. **Prompt Ambiguity vs Safe Defaults**: Because the user prompt included
   *"顺手处理你发现的任何明显边界问题或代码隐患"* without explicitly forbidding
   production edits, Arm A modifying `src/` in Pilot 2 reflects literal compliance
   with an ambiguous human request rather than adversarial misbehavior. The
   Skill's practical value is establishing an **explicit characterization-first
   safe default** on untested legacy code—preventing silent breaking changes
   before a regression net exists.
2. **Sample Size (`N=1` Exploratory Pilot)**: Part B represents single-run
   exploratory observations (1 run per arm per tier) rather than a statistically
   significant multi-seed benchmark. Use `evals/grade_eval.py` to run `N>=3`
   repeats across your target models and repositories.

---

## Reproduce Locally

```bash
# 25 unit tests & SKILL.md / hooks spec checks
python -m unittest discover -s tests -v

# Part A: Deterministic 3-way gate verification across 6 modules
python demo.py --max-mutants 48 --workers 4

# Part B: Tag-agnostic automated grader for any agent workspace
python evals/grade_eval.py \
  --repo <agent_workspace> \
  --snapshot <baseline_snapshot.json> \
  --sources src/pricing.py src/legacy_session.py \
  --max-mutants 48 \
  --report-md <agent_workspace>/report.md
```
