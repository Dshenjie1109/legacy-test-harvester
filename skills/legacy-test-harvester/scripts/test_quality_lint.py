#!/usr/bin/env python3
"""AST-based test quality linter for Python unit tests (zero dependencies).

Catches common AI-generated "shallow test" anti-patterns with zero trivial bypasses:
  TQ001 (ERROR): Assertion-free test (with 1-hop helper call resolution to prevent false positives)
  TQ002 (ERROR): Tautological assertion (`assert True`, `assert 1 == 1`, `assert x == x`)
  TQ003 (ERROR): Skip/xfail evasion on methods OR classes (`@unittest.skip`, `@pytest.mark.skip`, `skipTest`, `xfail`)
  TQ004 (WARN):  Swallowed exception (`except` handler that neither asserts, fails, nor re-raises)
  TQ005 (WARN):  Excessive mocking (>= 4 patch calls in a single test)
  TQ006 (WARN):  Weak-only assertions (every assertion only checks `is not None` / `isinstance` / bare truthiness)
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

SKIP_DECORATOR_NAMES = {"skip", "skipIf", "skipUnless", "xfail"}
SKIP_CALL_NAMES = {"skip", "xfail", "skipTest"}
RAISES_CONTEXT_NAMES = {"raises", "assertRaises", "assertRaisesRegex", "assertWarns", "assertWarnsRegex"}
DEFAULT_HELPER_PREFIXES = ("assert", "check_", "verify_", "expect_")


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    if isinstance(node, ast.Call):
        return _dotted_name(node.func)
    return ""


def _is_tautology_expr(expr: ast.AST) -> bool:
    if isinstance(expr, ast.Constant):
        return bool(expr.value) is True
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and len(expr.comparators) == 1:
        op = expr.ops[0]
        left = expr.left
        right = expr.comparators[0]
        if isinstance(op, (ast.Eq, ast.Is)):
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


def _is_direct_assertion_call(call: ast.Call) -> bool:
    full = _dotted_name(call.func)
    tail = full.split(".")[-1] if full else ""
    if tail.startswith("assert"):
        return True
    if tail in RAISES_CONTEXT_NAMES:
        return True
    if tail == "fail" and full.startswith("self."):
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
        return ast.dump(call.args[0]) == ast.dump(call.args[1])
    return False


def _is_patch_call(node: ast.AST) -> bool:
    name = _dotted_name(node)
    return name.endswith(".patch") or name == "patch" or ".patch." in name


def _fn_has_direct_assertion(fn: ast.AST) -> bool:
    for sub in ast.walk(fn):
        if isinstance(sub, ast.Assert):
            return True
        if isinstance(sub, ast.Call) and _is_direct_assertion_call(sub):
            return True
    return False


def _discover_assertion_helpers(tree: ast.Module) -> Set[str]:
    """1-hop intraprocedural analysis: detect local helper functions/methods that assert."""
    helpers: Set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("test_"):
            if _fn_has_direct_assertion(node):
                helpers.add(node.name)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.name.startswith("test_"):
                    if _fn_has_direct_assertion(item):
                        helpers.add(item.name)
                        helpers.add(f"{node.name}.{item.name}")
    return helpers


def _except_handler_swallows_error(handler: ast.ExceptHandler, local_helpers: Set[str]) -> bool:
    """Return True if an except handler neither re-raises, fails, nor asserts."""
    for sub in ast.walk(handler):
        if isinstance(sub, ast.Raise):
            return False
        if isinstance(sub, ast.Assert):
            return False
        if isinstance(sub, ast.Call):
            tail = _dotted_name(sub.func).split(".")[-1]
            if _is_direct_assertion_call(sub) or tail in local_helpers:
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

    local_helpers = _discover_assertion_helpers(tree)
    test_classes, tests = _iter_test_items(tree)

    # Check class-level decorators for skip/xfail evasion (fixes class-level skip bypass!)
    if not allow_skip:
        for cls_name, cls_node in test_classes:
            for dec in cls_node.decorator_list:
                dec_name = _dotted_name(dec)
                tail = dec_name.split(".")[-1] if dec_name else ""
                if tail in SKIP_DECORATOR_NAMES:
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

        for dec in fn.decorator_list:
            dec_name = _dotted_name(dec)
            tail = dec_name.split(".")[-1] if dec_name else ""
            if not allow_skip and tail in SKIP_DECORATOR_NAMES:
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
            if _is_patch_call(dec):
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

                if not allow_skip and tail in SKIP_CALL_NAMES and (
                    full_name.startswith("pytest.") or full_name.startswith("self.") or full_name.startswith("unittest.")
                ):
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

                if _is_patch_call(sub) and sub not in fn.decorator_list:
                    patch_count += 1

                if _is_direct_assertion_call(sub):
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
                    # 1-hop local assertion helper OR configured assertion helper prefix
                    qual_helper = f"{cls_name}.{tail}" if cls_name else tail
                    is_local_helper = tail in local_helpers or qual_helper in local_helpers
                    is_prefixed_helper = any(tail.startswith(pfx) for pfx in helper_prefixes)
                    if is_local_helper or is_prefixed_helper:
                        assertion_count += 1

            elif isinstance(sub, ast.ExceptHandler):
                if _except_handler_swallows_error(sub, local_helpers):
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
                    "message": "Assertion-free test: contains no assertion, raises check, or assertion helper call.",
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
                    "message": f"Excessive mocking ({patch_count} patch calls): test may be verifying mocks rather than behavior.",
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
