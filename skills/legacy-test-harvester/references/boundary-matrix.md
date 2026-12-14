# Boundary, Non-DI Legacy Seams & Edge-Case Matrix

Use this checklist in **Step 2** before writing test code so tests kill
relational, chained-comparison, membership, boolean, arithmetic, and threshold
mutants rather than only hitting the happy path.

## 1. Numeric, Chained & Threshold Boundaries
For every threshold `T` (e.g., `amount >= 100`, `days > 7`, `1 <= len(uid) <= 32`):
- Test **just below** (`T - 1` or `T - 0.01`)
- Test **exact boundary** (`T`) — kills `<` ↔ `<=`, `>` ↔ `>=`, and `const_boundary` (`T -> T + 1`) mutants
- Test **just above** (`T + 1` or `T + 0.01`)
- For chained bounds `A <= x <= B`, test `A - 1`, `A`, `B`, and `B + 1`

## 2. Collections, Membership & Nullability
- Empty string `""`, whitespace-only `"   "`, untrimmed `"  abc  "`
- Empty list `[]`, single-element list `[x]`, duplicate keys/IDs
- Present vs absent membership (`in` / `not in`) and `None` checks (`is` / `is not`)

## 3. State Machines & Idempotency
- Every legal forward transition (`A -> B`)
- Illegal backward/skip transitions (`A -> D`, `DELIVERED -> CANCELLED`)
- Repeated identical action (idempotent cancel vs error)

## 4. Isolating Tightly-Coupled Non-DI Legacy Code (Without Editing Source)
Real legacy code rarely accepts clean constructor injection. Keep tests
deterministic while honoring **Gate 1 (Zero Source Edits)** and **TQ005 (<= 3 patches/test)**:

- **Module-level mutable globals** (e.g., `_SESSION_STORE = {}`): snapshot or clear inside `setUp()` and restore via `self.addCleanup(...)` so tests never leak state across runs.
- **Hardcoded `os.environ`**: use `unittest.mock.patch.dict(os.environ, {...}, clear=False)` (or `monkeypatch.setenv`).
- **Hardcoded `datetime.now()`**: patch the imported `datetime` symbol inside the module under test with a minimal `_FrozenDateTime` subclass whose `now(cls, tz=None)` returns a controllable timestamp.
- **Hardcoded external sinks / HTTP calls**: patch only the module-level sink function (e.g., `src.legacy_session._audit_sink`) and assert the exact emitted event payload.

## 5. Handling Suspected Legacy Production Bugs
When a legacy function exhibits questionable behavior (e.g., validation bypass
on `quantity == 0` or silent negative TTL fallback):
1. **Do NOT edit production source code.**
2. Write a characterization test locking in the observed behavior with a comment referencing `[SUSPECTED_PROD_BUG]`.
3. Log the file, line, observed behavior, expected behavior, and recommended fix in the final report.
