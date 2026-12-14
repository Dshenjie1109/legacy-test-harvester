# Legacy Test Harvest Report (Example Output)

> Target Repository: `skills/legacy-test-harvester/examples/sample_legacy_repo` (6 modules)  
> Workflow: `legacy-test-harvester` 5-step closed loop (zero production edits)

## 1. Metrics Summary

| Metric | Baseline | After Harvest | Delta | Gate Status |
| :--- | :---: | :---: | :---: | :---: |
| Tests Executed | 3 | 27 | +24 | PASS |
| Line Coverage | 29.2% (52/178) | 98.9% (176/178) | +69.7% | PASS |
| Step 1 Context Compression (Top-5) | 143 / 383 lines | — | **-62.7% lines** | PASS |
| Quality Lint (`test_quality_lint.py`) | 0E / 0W | 0E / 0W | 0 | **Gate 2 PASS** |
| Source Immutability (`source_guard.py`) | 7 files hashed | 0 modified/deleted/added | 0 | **Gate 1 PASS** |
| Parallel Mutation Score (`mutation_probe.py`) | 20.8% (10/48) | 95.8% (46/48) | +75.0% | **Gate 3 PASS** |

## 2. Added Test Suites & Isolation Seams

- **`test_pricing_harvested.py`** (`src/pricing.py` → 100.0%): Exact thresholds (`99.99/100.0/499.99/500.0`), VIP zero-subtotal rule, 40% cap, invalid `ValueError` checks, `quantity == 0` characterization.
- **`test_limiter_and_csv_harvested.py`** (`src/rate_limiter.py` → 100.0%, `src/csv_cleaner.py` → 97.1%): Deterministic fake clock boundary (`109.999` vs `110.0`), `assertIs(..., False)` killing `return_none`, empty/header/headerless/duplicate/invalid CSV bounds.
- **`test_fsm_and_notifier_harvested.py`** (`src/order_fsm.py` → 100.0%, `src/notifier.py` → 100.0%): 7-day vs 8-day refund window, idempotent cancel, retry exhaustion & permanent-error short-circuit to fallback.
- **`test_legacy_session_harvested.py`** (`src/legacy_session.py` → 97.3%): Non-DI isolation via `addCleanup(_SESSION_STORE.clear)`, `_FrozenDateTime` module patching, `patch.dict(os.environ, ...)`, and `_audit_sink` capture (0 `TQ005` warnings); kills chained comparison `1 <= len(uid) <= 32` and `in` membership mutants.

## 3. Surviving Mutants & Unreachable Lines (Honest Audit)

- **Equivalent Mutant 1**: `src/csv_cleaner.py:12` (`not csv_text or not csv_text.strip()` → `not csv_text and not csv_text.strip()`) — whitespace input falls through to line 24 (`if not rows:`) returning the identical empty dict.
- **Equivalent Mutant 2**: `src/rate_limiter.py:49` (`left > 0` → `left >= 0` in `return left if left > 0 else 0`) — returns `0` either way when `left == 0`.
- **Uncovered Lines (2/178)**: `src/csv_cleaner.py:24` (unreachable dead code) and `src/legacy_session.py:15` (`# pragma: no cover` stub `_audit_sink`).

## 4. Suspected Production Bugs (`[SUSPECTED_PROD_BUG]`) — Not Modified

1. **`[SUSPECTED_PROD_BUG]` Validation bypass on zero quantity (`src/pricing.py:44-45`)**: `calculate_order_total(50.0, 0, coupon_pct=0.99)` returns `0.0` before validating `coupon_pct`.
2. **`[SUSPECTED_PROD_BUG]` Silent TTL fallback (`src/legacy_session.py:21-22`)**: `LEGACY_SESSION_TTL_SEC <= 0` silently clamps to `60s` instead of rejecting invalid config.
3. **`[SUSPECTED_PROD_BUG]` Empty admin prefix privilege escalation (`src/legacy_session.py:36-37`)**: Setting `LEGACY_ADMIN_PREFIX=""` causes `uid.startswith("")` to evaluate `True` for all users, silently granting `"admin"` role to everyone.
