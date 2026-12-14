# Python `pytest` & `unittest` Testing Patterns

Follow these conventions when writing Python unit tests in **Step 2**:

## Compatibility Rule
- Prefer standard `unittest.TestCase` classes (or plain `pytest` functions if the repo already standardizes on `pytest` fixtures). `unittest.TestCase` runs natively under **both** `python -m unittest discover` (zero dependencies) and `pytest`.

## Assertion Strength
- Assert **exact return values**, dictionary structures, state changes, and exception types + key messages (`assertRaisesRegex` / `pytest.raises(..., match=...)`).
- Never end a test with only `assert result is not None` or `assert isinstance(result, dict)` (`TQ006`).
- When testing arithmetic/pricing, use `assertAlmostEqual(actual, expected, places=2)` or `Decimal` comparisons rather than loose bounds like `assert price > 0`.

## Isolating Side Effects Without Over-Mocking (`TQ005`)
- Prefer dependency injection (passing a fake `clock` or fake `sender` callable) over stacking `@unittest.mock.patch` decorators.
- If patching is required, patch where the symbol is **looked up** (the module under test), keep patch count `<= 3` per test, and always assert observable outputs or exact side-effect call arguments.

## Anti-Patterns Blocked by `test_quality_lint.py`
| Rule | Severity | Anti-Pattern | Fix |
| :--- | :---: | :--- | :--- |
| `TQ001` | ERROR | Test executes code without any assertion | Assert exact output, state, or raised exception |
| `TQ002` | ERROR | `assert True`, `assert x == x` | Assert against independent expected constants |
| `TQ003` | ERROR | `@unittest.skip` / `@pytest.mark.skip` / `xfail` | Fix the test or escalate after 3 repair rounds |
| `TQ004` | WARN | `except Exception: pass` | Use `assertRaises` / `pytest.raises` |
| `TQ005` | WARN | `>= 4` `patch()` calls in one test | Refactor with small fakes/stubs at I/O boundary |
| `TQ006` | WARN | Only `assertIsNotNone` / `isinstance` | Verify concrete fields and values |
