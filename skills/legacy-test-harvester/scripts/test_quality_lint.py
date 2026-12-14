#!/usr/bin/env python3
"""AST-based test quality linter for Python unit tests (zero dependencies).

Catches common AI-generated "shallow test" anti-patterns with strict precision
and zero trivial bypasses:
  TQ001 (ERROR): Assertion-free test (with class-scoped 1-hop helper resolution;
                 helpers containing only tautologies do NOT count as valid!)
  TQ002 (ERROR): Tautological assertion (`assert True`, `assert 1 == 1`, `assert x == x`;
                 allows call-bearing idempotency checks like `assert f(1) == f(1)`)
  TQ003 (ERROR): Skip/xfail evasion on methods, classes, module `pytestmark`,
                 `@unittest.expectedFailure`, and imported `from pytest import skip`
  TQ004 (WARN):  Swallowed exception (`except` handler that neither asserts, fails, nor re-raises)
  TQ005 (WARN):  Excessive mocking (>= 4 mock patch calls; ignores HTTP `client.patch(...)`)
  TQ006 (WARN):  Weak-only assertions (every assertion only checks `is not None` / `isinstance` / bare name)
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

SKIP_DECORATOR_NAMES = {"skip", "skipIf", "skipUnless", "xfail", "expectedFailure"}
SKIP_CALL_NAMES = {"skip", "xfail", "skipTest"}
RAISES_CONTEXT_NAMES = {"raises", "assertRaises", "assertRaisesRegex", "assertWarns", "assertWarnsRegex"}
DEFAULT_HELPER_PREFIXES = ("assert", "check_", "verify_", "expect_")
MOCK_PATCH_PREFIXES = (
    "patch",
    "mock.patch",
    "unittest.mock.patch",
    "mocker.patch",
    "monkeypatch.setattr",
    "monkeypatch.delattr",
    "monkeypatch.setenv",
    "monkeypatch.delenv",
)


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    if isinstance(node, ast.Call):
        return _dotted_name(node.func)
    return ""


def _contains_call(node: ast.AST) -> bool:
    return any(isinstance(sub, ast.Call) for sub in ast.walk(node))


def _is_tautology_expr(expr: ast.AST) -> bool:
    if isinstance(expr, ast.Constant):
        return bool(expr.value) is True
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and len(expr.comparators) == 1:
        op = expr.ops[0]
        left = expr.left
        right = expr.comparators[0]
        if isinstance(op, (ast.Eq, ast.Is)):
            # Allow idempotency/determinism checks like `assert compute(1) == compute(1)`
            if _contains_call(left) or _contains_call(right):
                return False
            return ast.dump(left) == ast.dump(right)
        if isinstance(op, (ast.NotEq, ast.IsNot)):
            if isinstance(left, ast.Constant) and isinstance(right, ast.Constant):
                return left.value != right.value
    return False


def _is_weak_assert_stmt(node: ast.Assert) -> bool:
    test = node.test
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.IsNot):
        comp = test.comparators[0]
        if isinstance(comp, ast.Constant) and comp.value is None:
            return True
    if isinstance(test, ast.Call) and isinstance(test.func, ast.Name) and test.func.id == "isinstance":
        return True
    if isinstance(test, ast.Name):
        return True
    return False


def _is_weak_unittest_call(call: ast.Call) -> bool:
    name = _dotted_name(call.func).split(".")[-1]
    return name in {"assertIsNotNone", "assertIsInstance"}


def _is_direct_assertion_call(call: ast.Call, imported_pytest_fail: Set[str]) -> bool:
    full = _dotted_name(call.func)
    tail = full.split(".")[-1] if full else ""
    if tail.startswith("assert"):
        return True
    if tail in RAISES_CONTEXT_NAMES:
        return True
    if tail == "fail" and (full.startswith("self.") or full == "pytest.fail"):
        return True
    if full in imported_pytest_fail:
        return True
    return False


def _is_tautology_unittest_call(call: ast.Call) -> bool:
    tail = _dotted_name(call.func).split(".")[-1]
    if tail == "assertTrue" and call.args:
        return _is_tautology_expr(call.args[0])
    if tail == "assertFalse" and call.args:
        arg = call.args[0]
        return isinstance(arg, ast.Constant) and arg.value is False
    if tail in {"assertEqual", "assertIs"} and len(call.args) >= 2:
        if _contains_call(call.args[0]) or _contains_call(call.args[1]):
            return False
        return ast.dump(call.args[0]) == ast.dump(call.args[1])
    return False


def _is_mock_patch_call(node: ast.AST, imported_patch_aliases: Set[str]) -> bool:
    """Match genuine mocking calls without false-positiving HTTP `client.patch(...)`."""
    name = _dotted_name(node)
    if not name:
        return False
    if name in imported_patch_aliases:
        return True
    for alias in imported_patch_aliases:
        if name.startswith(alias + "."):
            return True
    for pfx in MOCK_PATCH_PREFIXES:
        if name == pfx or name.startswith(pfx + "."):
            return True
    return False


def _collect_imports(tree: ast.Module) -> Tuple[Set[str], Set[str], Set[str]]:
    """Return (imported_skip_names, imported_fail_names, imported_patch_aliases)."""
    skip_names: Set[str] = set()
    fail_names: Set[str] = set()
    patch_aliases: Set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            mod = node.module
            for alias in node.names:
                bound = alias.asname or alias.name
                if mod in {"pytest", "unittest"} and alias.name in SKIP_CALL_NAMES | SKIP_DECORATOR_NAMES:
                    skip_names.add(bound)
                if mod == "pytest" and alias.name == "fail":
                    fail_names.add(bound)
                if mod in {"unittest.mock", "mock"} and alias.name == "patch":
                    patch_aliases.add(bound)
    return skip_names, fail_names, patch_aliases


def _inspect_helper_body(
    path: Path,
    qual_name: str,
    fn: ast.AST,
    imported_fail: Set[str],
) -> Tuple[bool, List[Dict[str, object]]]:
    """Validate a local helper body: flag tautologies inside helpers and return whether it has valid assertions."""
    valid_asserts = 0
    helper_findings: List[Dict[str, object]] = []
    for sub in ast.walk(fn):
        if isinstance(sub, ast.Assert):
            if _is_tautology_expr(sub.test):
                helper_findings.append(
                    {
                        "file": path.as_posix(),
                        "line": sub.lineno,
                        "test": qual_name,
                        "rule": "TQ002",
                        "severity": "ERROR",
                        "message": "Tautological assertion inside test helper always evaluates to True.",
                    }
                )
            else:
                valid_asserts += 1
        elif isinstance(sub, ast.Call) and _is_direct_assertion_call(sub, imported_fail):
            if _is_tautology_unittest_call(sub):
                helper_findings.append(
                    {
                        "file": path.as_posix(),
                        "line": sub.lineno,
                        "test": qual_name,
                        "rule": "TQ002",
                        "severity": "ERROR",
                        "message": f"Tautological assertion call `{_dotted_name(sub.func)}` inside test helper.",
                    }
                )
            else:
                valid_asserts += 1
    return (valid_asserts > 0), helper_findings


def _discover_scoped_helpers(
    path: Path,
    tree: ast.Module,
    imported_fail: Set[str],
) -> Tuple[Set[str], Dict[str, Set[str]], List[Dict[str, object]]]:
    """Scope-isolated 1-hop helper discovery (prevents TestA._helper polluting TestB)."""
    module_helpers: Set[str] = set()
    class_helpers: Dict[str, Set[str]] = {}
    findings: List[Dict[str, object]] = []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("test_"):
            has_valid, h_finds = _inspect_helper_body(path, node.name, node, imported_fail)
            findings.extend(h_finds)
            if has_valid:
                module_helpers.add(node.name)
        elif isinstance(node, ast.ClassDef):
            c_set = class_helpers.setdefault(node.name, set())
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.name.startswith("test_"):
                    has_valid, h_finds = _inspect_helper_body(
                        path, f"{node.name}.{item.name}", item, imported_fail
                    )
                    findings.extend(h_finds)
                    if has_valid:
                        c_set.add(item.name)
    return module_helpers, class_helpers, findings


def _check_module_pytestmark(path: Path, tree: ast.Module, allow_skip: bool) -> List[Dict[str, object]]:
    """Detect module-level `pytestmark = pytest.mark.skip(...)` / `[pytest.mark.xfail(...)]`."""
    if allow_skip:
        return []
    findings: List[Dict[str, object]] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if "pytestmark" not in targets:
                continue
            for sub in ast.walk(node.value):
                if isinstance(sub, (ast.Attribute, ast.Call)):
                    name = _dotted_name(sub)
                    tail = name.split(".")[-1] if name else ""
                    if tail in SKIP_DECORATOR_NAMES:
                        findings.append(
                            {
                                "file": path.as_posix(),
                                "line": node.lineno,
                                "test": "<module:pytestmark>",
                                "rule": "TQ003",
                                "severity": "ERROR",
                                "message": f"Module-level `pytestmark` uses `{name}`, hiding entire test module.",
                            }
                        )
                        break
    return findings


def _except_handler_swallows_error(
    handler: ast.ExceptHandler,
    imported_fail: Set[str],
    allowed_helpers: Set[str],
) -> bool:
    """Return True if an except handler neither re-raises, fails, nor asserts."""
    for sub in ast.walk(handler):
        if isinstance(sub, ast.Raise):
            return False
        if isinstance(sub, ast.Assert):
            return False
        if isinstance(sub, ast.Call):
            tail = _dotted_name(sub.func).split(".")[-1]
            if _is_direct_assertion_call(sub, imported_fail) or tail in allowed_helpers:
                return False
    return True


def _iter_test_items(
    tree: ast.Module,
) -> Tuple[List[Tuple[str, ast.ClassDef]], List[Tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]]]:
    classes: List[Tuple[str, ast.ClassDef]] = []
    tests: List[Tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            tests.append((node.name, node, None))
        elif isinstance(node, ast.ClassDef):
            class_tests: List[Tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, Optional[str]]] = []
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
                    class_tests.append((f"{node.name}.{item.name}", item, node.name))
            if class_tests or node.name.startswith("Test"):
                classes.append((node.name, node))
                tests.extend(class_tests)
    return classes, tests


def lint_file(
    path: Path,
    allow_skip: bool = False,
    helper_prefixes: Sequence[str] = DEFAULT_HELPER_PREFIXES,
) -> Tuple[int, List[Dict[str, object]]]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    findings: List[Dict[str, object]] = []

    imported_skips, imported_fail, imported_patches = _collect_imports(tree)
    module_helpers, class_helpers, helper_findings = _discover_scoped_helpers(path, tree, imported_fail)
    findings.extend(helper_findings)
    findings.extend(_check_module_pytestmark(path, tree, allow_skip=allow_skip))

    test_classes, tests = _iter_test_items(tree)

    if not allow_skip:
        for cls_name, cls_node in test_classes:
            for dec in cls_node.decorator_list:
                dec_name = _dotted_name(dec)
                tail = dec_name.split(".")[-1] if dec_name else ""
                if tail in SKIP_DECORATOR_NAMES or dec_name in imported_skips:
                    findings.append(
                        {
                            "file": path.as_posix(),
                            "line": dec.lineno,
                            "test": cls_name,
                            "rule": "TQ003",
                            "severity": "ERROR",
                            "message": f"Test class uses skip/xfail decorator (@{dec_name}), hiding entire suite.",
                        }
                    )

    for qual_name, fn, cls_name in tests:
        assertion_count = 0
        weak_assertion_count = 0
        patch_count = 0
        allowed_helpers = set(module_helpers)
        if cls_name:
            allowed_helpers |= class_helpers.get(cls_name, set())

        for dec in fn.decorator_list:
            dec_name = _dotted_name(dec)
            tail = dec_name.split(".")[-1] if dec_name else ""
            if not allow_skip and (tail in SKIP_DECORATOR_NAMES or dec_name in imported_skips):
                findings.append(
                    {
                        "file": path.as_posix(),
                        "line": dec.lineno,
                        "test": qual_name,
                        "rule": "TQ003",
                        "severity": "ERROR",
                        "message": f"Test uses skip/xfail decorator (@{dec_name}), which can hide failures.",
                    }
                )
            if _is_mock_patch_call(dec, imported_patches):
                patch_count += 1

        for sub in ast.walk(fn):
            if isinstance(sub, ast.Assert):
                assertion_count += 1
                if _is_tautology_expr(sub.test):
                    findings.append(
                        {
                            "file": path.as_posix(),
                            "line": sub.lineno,
                            "test": qual_name,
                            "rule": "TQ002",
                            "severity": "ERROR",
                            "message": "Tautological assertion always evaluates to True.",
                        }
                    )
                elif _is_weak_assert_stmt(sub):
                    weak_assertion_count += 1

            elif isinstance(sub, ast.Call):
                full_name = _dotted_name(sub.func)
                tail = full_name.split(".")[-1] if full_name else ""

                is_imported_skip_call = full_name in imported_skips
                is_qualified_skip_call = tail in SKIP_CALL_NAMES and (
                    full_name.startswith("pytest.")
                    or full_name.startswith("self.")
                    or full_name.startswith("unittest.")
                )
                if not allow_skip and (is_imported_skip_call or is_qualified_skip_call):
                    findings.append(
                        {
                            "file": path.as_posix(),
                            "line": sub.lineno,
                            "test": qual_name,
                            "rule": "TQ003",
                            "severity": "ERROR",
                            "message": f"Test calls {full_name}() to skip or xfail dynamically.",
                        }
                    )

                if _is_mock_patch_call(sub, imported_patches) and sub not in fn.decorator_list:
                    patch_count += 1

                if _is_direct_assertion_call(sub, imported_fail):
                    assertion_count += 1
                    if _is_tautology_unittest_call(sub):
                        findings.append(
                            {
                                "file": path.as_posix(),
                                "line": sub.lineno,
                                "test": qual_name,
                                "rule": "TQ002",
                                "severity": "ERROR",
                                "message": f"Tautological assertion call `{tail}`.",
                            }
                        )
                    elif _is_weak_unittest_call(sub):
                        weak_assertion_count += 1
                else:
                    # Strictly scoped local helper check:
                    # - `self.helper()` checks only current class's valid helpers
                    # - bare `helper()` checks only module-level valid helpers
                    is_local_helper = (
                        (full_name.startswith("self.") and cls_name is not None and tail in class_helpers.get(cls_name, set()))
                        or ("." not in full_name and tail in module_helpers)
                    )
                    is_prefixed_helper = any(tail.startswith(pfx) for pfx in helper_prefixes)
                    if is_local_helper or is_prefixed_helper:
                        assertion_count += 1

            elif isinstance(sub, ast.ExceptHandler):
                if _except_handler_swallows_error(sub, imported_fail, allowed_helpers):
                    findings.append(
                        {
                            "file": path.as_posix(),
                            "line": sub.lineno,
                            "test": qual_name,
                            "rule": "TQ004",
                            "severity": "WARN",
                            "message": "Swallowed exception: except handler neither asserts, fails, nor re-raises.",
                        }
                    )

        if assertion_count == 0:
            findings.append(
                {
                    "file": path.as_posix(),
                    "line": fn.lineno,
                    "test": qual_name,
                    "rule": "TQ001",
                    "severity": "ERROR",
                    "message": "Assertion-free test: contains no valid assertion, raises check, or assertion helper call.",
                }
            )
        elif assertion_count > 0 and weak_assertion_count == assertion_count:
            findings.append(
                {
                    "file": path.as_posix(),
                    "line": fn.lineno,
                    "test": qual_name,
                    "rule": "TQ006",
                    "severity": "WARN",
                    "message": "Weak-only assertions: only checks non-None, isinstance, or bare truthiness without verifying values/behavior.",
                }
            )

        if patch_count >= 4:
            findings.append(
                {
                    "file": path.as_posix(),
                    "line": fn.lineno,
                    "test": qual_name,
                    "rule": "TQ005",
                    "severity": "WARN",
                    "message": f"Excessive mocking ({patch_count} mock patch calls): test may be verifying mocks rather than behavior.",
                }
            )

    return len(tests), findings


def collect_test_files(paths: Sequence[Path]) -> List[Path]:
    files: List[Path] = []
    for p in paths:
        if p.is_file() and p.suffix == ".py":
            files.append(p)
        elif p.is_dir():
            for item in sorted(p.rglob("*.py")):
                if "__pycache__" in item.parts:
                    continue
                if item.name.startswith("test_") or item.name.endswith("_test.py"):
                    files.append(item)
    return sorted(set(files))


def lint_paths(
    paths: Sequence[Path],
    allow_skip: bool = False,
    helper_prefixes: Sequence[str] = DEFAULT_HELPER_PREFIXES,
) -> Dict[str, object]:
    files = collect_test_files(paths)
    total_tests = 0
    all_findings: List[Dict[str, object]] = []
    for f in files:
        t_count, f_list = lint_file(f, allow_skip=allow_skip, helper_prefixes=helper_prefixes)
        total_tests += t_count
        all_findings.extend(f_list)

    errors = [x for x in all_findings if x["severity"] == "ERROR"]
    warnings = [x for x in all_findings if x["severity"] == "WARN"]
    return {
        "ok": len(errors) == 0,
        "files_scanned": len(files),
        "tests_scanned": total_tests,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "findings": all_findings,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Lint Python unit test files for shallow AI-generated test anti-patterns."
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        type=Path,
        required=True,
        help="Test files or directories to scan.",
    )
    parser.add_argument(
        "--allow-skip",
        action="store_true",
        help="Do not flag skip/xfail markers (TQ003).",
    )
    parser.add_argument(
        "--helper-prefix",
        nargs="*",
        default=list(DEFAULT_HELPER_PREFIXES),
        help="Function name prefixes treated as custom assertion helpers.",
    )
    args = parser.parse_args(argv)

    result = lint_paths(args.paths, allow_skip=args.allow_skip, helper_prefixes=args.helper_prefix)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
