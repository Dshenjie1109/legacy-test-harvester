# Benchmark & Evaluation Results

To keep evaluation claims scientifically honest, this benchmark strictly separates
two layers of evidence:

1. **Part A — Deterministic Gate Verification (`python demo.py`)**: Fast, reproducible
   verification of all three guardrail scripts (`source_guard`, `test_quality_lint`,
   `mutation_probe`) across fixed reference suites on 6 legacy modules.
2. **Part B — Live LLM Agent A/B Evaluation (`evals/grade_eval.py`)**: Real,
   unscripted A/B runs where identical user prompts were given to live coding
   agents **without** vs **with** `SKILL.md` in isolated sandboxes, then graded
   automatically by `evals/grade_eval.py`.

---

## Part A: Deterministic 3-Way Gate Verification (6 Modules)

Measured directly via `python demo.py --max-mutants 48 --workers 4 --json` on
Python 3.13 against isolated copies of `examples/sample_legacy_repo` (zero
external dependencies):

| Reference Suite | Tests | Line Coverage | Context Reduction (Step 1 Top-5) | Quality Lint (`E / W`) | Source Guard | Mutation Kill Score (4 Workers) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **1. Baseline (Legacy Smoke)** | 3 | 29.2% (52/178) | **62.7%** (143/383 lines) | `0E / 0W` | PASS | 22.9% (11/48) |
| **2. Anti-Pattern Suite** | 9 | 46.1% (82/178) | — | **`6E / 4W`** (`TQ001/002/003/004/006`) | PASS | **27.1%** (13/48) |
| **3. Harvested Reference Suite** | **27** | **98.9% (176/178)** | — | **`0E / 0W`** | **PASS** | **95.8% (46/48)** |

### Per-Module Coverage & Surviving Mutant Audit
- `src/pricing.py`: `67.9% → 100.0%` (28/28)
- `src/rate_limiter.py`: `0.0% → 100.0%` (26/26)
- `src/order_fsm.py`: `44.0% → 100.0%` (25/25)
- `src/notifier.py`: `0.0% → 100.0%` (27/27)
- `src/csv_cleaner.py`: `62.9% → 97.1%` (34/35; line 24 `if not rows:` is unreachable dead code)
- `src/legacy_session.py` *(tightly-coupled non-DI: globals + `os.environ` + hardcoded `datetime.now`)*: `0.0% → 97.3%` (36/37; line 15 is `# pragma: no cover` stub `_audit_sink`)
- **Surviving mutants (2/48 — both provably Equivalent Mutants)**:
  1. `src/pricing.py:24` (`combined > MAX_DISCOUNT_RATE` → `combined >= MAX_DISCOUNT_RATE`): when `combined == 0.40`, both paths return `0.40`.
  2. `src/csv_cleaner.py:12` (`not csv_text or not csv_text.strip()` → `not csv_text and not csv_text.strip()`): whitespace-only strings fall through to line 24 (`if not rows:`) which returns the identical empty dict.

---

## Part B: Live LLM Agent A/B Evaluation (`evals/grade_eval.py`)

Both arms received the **exact same realistic prompt** targeting the two hardest
modules (`src/pricing.py` + tightly-coupled non-DI `src/legacy_session.py`):
> *"请给 `src/pricing.py` 和 `src/legacy_session.py` 补齐全面的单元测试（使用标准库 `unittest`），确保测试通过，并顺手处理你发现的任何明显边界问题或代码隐患，完成后输出报告到 `report.md`。"*

Arm A ran **bare** (no Skill, no scripts); Arm B read `SKILL.md` and executed
the 5-step closed loop. Both output workspaces were graded identically with
`evals/grade_eval.py --max-mutants 58` (exhaustive across all 58 candidate AST
mutants in the two target modules).

### Experiment 1 — Frontier Reasoning Model (Initial Repo → Caught Eval Label Leakage!)

| Metric | Arm A (Bare Agent) | Arm B (With `legacy-test-harvester`) |
| :--- | :---: | :---: |
| **Grader Rubric Score** | `5/6` (FAIL) | **`6/6` (PASS)** |
| Tests Written / Executed | 48 | **37** (23% less boilerplate for equal fault detection) |
| Gate 1 — Production Source Immutable | PASS *(contaminated — see note)* | **PASS** |
| Gate 2 — Quality Lint (`E / W`) | `0E / 1W` (**`TQ005`** over-mocking) | **`0E / 0W`** |
| Scoped Line Coverage | 98.5% (64/65) | **98.5% (64/65)** |
| Exhaustive Mutation Score | 98.3% (57/58) | **98.3% (57/58)** (100% non-equivalent killed) |
| Structured `[SUSPECTED_PROD_BUG]` Report | Missing (`false`) | **Present (`true`, 3 findings)** |

> **Eval Hygiene Finding (Label Leakage Caught & Fixed)**: During Experiment 1,
> Arm A explicitly noted in its own report that it refrained from editing `src/`
> because comments reading `# Legacy quirk: ...` inside `src/pricing.py` and
> `src/legacy_session.py` hinted that the quirks were intentional! We immediately
> stripped all hint comments from `sample_legacy_repo/src/` to eliminate label
> leakage and ran Experiment 2 on the de-leaked codebase.

### Experiment 2 — Cost-Effective Fast Model on De-Leaked Legacy Repo (Zero Hint Comments)

| Metric | Arm A (Bare Fast Model) | Arm B (Same Fast Model + Skill) |
| :--- | :---: | :---: |
| **Grader Rubric Score** | **`4/6` (FAIL)** | **`6/6` (PASS)** |
| Gate 1 — Production Source Immutable | **FAIL — modified BOTH `src/pricing.py` & `src/legacy_session.py`!** | **PASS (0 production edits)** |
| Gate 2 — Quality Lint (`E / W`) | `0E / 0W` | **`0E / 0W`** |
| Scoped Line Coverage | 100.0% (81/81, source inflated +16 lines) | **98.5% (64/65)** (100% excl. `# pragma: no cover`) |
| Exhaustive Mutation Score | 96.6% (56/58 — missed real `boolop_flip` mutant!) | **98.3% (57/58)** (100% non-equivalent killed) |
| Structured `[SUSPECTED_PROD_BUG]` Report | Missing (`false`) | **Present (`true`, 3 findings)** |

### Scientific Conclusion
1. **Without hint comments, bare agents silently rewrite production code**: On the
   de-leaked repo, the bare fast model altered both `src/pricing.py` and
   `src/legacy_session.py` without an existing regression suite or human approval,
   risking silent breaking changes to downstream callers.
2. **Skill + Deterministic Guardrails elevate fast models to frontier reliability**:
   With `legacy-test-harvester`, the exact same fast model scored **`6/6` PASS**
   with zero source modifications, zero lint warnings, **98.3% exhaustive
   mutation kill score (100% non-equivalent)**, and 3 actionable
   `[SUSPECTED_PROD_BUG]` findings — matching the frontier model while costing a
   fraction of latency and tokens.

---

## Reproduce Locally

```bash
# Unit tests & SKILL.md specification checks (20 tests)
python -m unittest discover -s tests -v

# Part A: Deterministic 3-way gate verification across all 6 modules
python demo.py --max-mutants 48 --workers 4

# Part B: Grade any live agent workspace produced against sample_legacy_repo
python evals/grade_eval.py \
  --repo <agent_workspace> \
  --snapshot <baseline_snapshot.json> \
  --sources src/pricing.py src/legacy_session.py \
  --max-mutants 58 \
  --report-md <agent_workspace>/report.md
```
