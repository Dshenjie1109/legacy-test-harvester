#!/usr/bin/env python3
"""Lightweight, zero-dependency Python AST mutation testing probe.

Key engineering properties:
  - Single-source-of-truth AST matcher (`_iter_mutation_specs`): discovery and
    single-site mutation share one traversal generator, making index drift impossible.
  - Rich mutation operators: chained relational flips (`<`, `<=`, `>`, `>=`, `==`,
    `!=`, `in`, `not in`, `is`, `is not`), boolean flips (`and`/`or`), arithmetic
    flips (`+`/`-`, `*`/`/`), comparison threshold offsets on BOTH left & right
    operands (`n + 1`, `n - 1`, plus float threshold nudges like `100.0 -> 101.0`
    and `0.30 -> 0.31`), condition negation, and non-None return nulling.
  - Editable-install safe: prepends sandbox root (and `sandbox/src` if present)
    to `PYTHONPATH` so `pip install -e .` / Poetry / uv projects import mutated
    sandbox files rather than unmutated original workspace packages.
  - Windows-safe command parsing (`_split_command`): preserves backslash paths
    while stripping paired outer quotes (`-k "test_a"` -> `['-k', 'test_a']`).
  - Parallel isolated execution: creates `W` symlink-safe sandboxes, reuses
    Worker 0's sandbox for baseline verification (avoiding an extra full copy),
    and runs mutants concurrently via `ThreadPoolExecutor`.
"""

from __future__ import annotations

import argparse
import ast
import concurrent.futures
import copy
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

IGNORE_PATTERNS = shutil.ignore_patterns(
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
    "*.pyc",
    "*.pyo",
)

CMP_SWAPS: Dict[type, type] = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}

BINOP_SWAPS: Dict[type, type] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
}

BOOLOP_SWAPS: Dict[type, type] = {
    ast.And: ast.Or,
    ast.Or: ast.And,
}


@dataclass(frozen=True)
class MutantSite:
    site_id: int
    rel_file: str
    lineno: int
    operator: str
    original: str
    mutated: str


def _split_command(test_cmd: str) -> List[str]:
    """Split a shell command string safely across POSIX and Windows.

    On Windows, `shlex.split(..., posix=False)` preserves backslashes in paths
    like `C:\\Python\\python.exe` but leaves literal outer quotes around
    arguments such as `-k "test_a"`. Stripping matched outer quotes fixes both.
    """
    is_win = os.name == "nt"
    parts = shlex.split(test_cmd, posix=(not is_win))
    if is_win:
        cleaned: List[str] = []
        for tok in parts:
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
                cleaned.append(tok[1:-1])
            else:
                cleaned.append(tok)
        parts = cleaned
    if parts and parts[0].lower() in {"python", "python3"}:
        parts[0] = sys.executable
    return parts


def _parse_line_filters(raw_filters: Optional[List[str]]) -> Dict[str, Set[int]]:
    """Parse filters like `src/pricing.py:10-40,55`."""
    mapping: Dict[str, Set[int]] = {}
    if not raw_filters:
        return mapping
    for entry in raw_filters:
        if ":" not in entry:
            continue
        rel_path, spec = entry.rsplit(":", 1)
        key = rel_path.replace("\\", "/")
        line_set = mapping.setdefault(key, set())
        for part in spec.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                line_set.update(range(int(a), int(b) + 1))
            else:
                line_set.add(int(part))
    return mapping


def _parse_function_filters(raw_filters: Optional[List[str]]) -> Dict[str, Set[str]]:
    """Parse filters like `src/pricing.py:calculate_discount_rate,Order.refund`."""
    mapping: Dict[str, Set[str]] = {}
    if not raw_filters:
        return mapping
    for entry in raw_filters:
        if ":" not in entry:
            continue
        rel_path, spec = entry.rsplit(":", 1)
        key = rel_path.replace("\\", "/")
        fn_set = mapping.setdefault(key, set())
        for part in spec.split(","):
            name = part.strip()
            if name:
                fn_set.add(name)
    return mapping


def _function_lines_for_names(source_code: str, target_names: Set[str]) -> Set[int]:
    tree = ast.parse(source_code)
    allowed: Set[int] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in target_names:
                allowed.update(range(node.lineno, getattr(node, "end_lineno", node.lineno) + 1))
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    qual = f"{node.name}.{item.name}"
                    if item.name in target_names or qual in target_names:
                        allowed.update(range(item.lineno, getattr(item, "end_lineno", item.lineno) + 1))
    return allowed


def _safe_unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node).strip()
    except Exception:  # noqa: BLE001
        return "<expr>"


def _is_main_guard(node: ast.If) -> bool:
    return (
        isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    )


def _numeric_nudges(val: Any) -> List[Any]:
    """Return boundary offset mutations for int/float comparison thresholds (excluding bool/0)."""
    if type(val) is int:
        if val == 0:
            return []
        return [val + 1, val - 1]
    if type(val) is float:
        if val == 0.0:
            return []
        step = 0.01 if abs(val) < 1.0 else 1.0
        return [round(val + step, 6), round(val - step, 6)]
    return []


def _iter_mutation_specs(
    tree: ast.AST,
) -> Iterator[Tuple[int, str, str, str, Callable[[], None]]]:
    """Single-source-of-truth AST mutation specification generator."""
    for node in ast.walk(tree):
        # 1. Relational / membership / identity comparisons (including chained comparisons!)
        if isinstance(node, ast.Compare):
            if isinstance(node.left, ast.Name) and node.left.id == "__name__":
                continue
            for idx, op in enumerate(node.ops):
                op_type = type(op)
                if op_type in CMP_SWAPS:
                    orig = _safe_unparse(node)
                    preview = copy.deepcopy(node)
                    preview.ops[idx] = CMP_SWAPS[op_type]()
                    mut_str = _safe_unparse(preview)

                    def _apply_cmp(n: ast.Compare = node, i: int = idx, new_cls: type = CMP_SWAPS[op_type]) -> None:
                        n.ops[i] = new_cls()

                    yield (node.lineno, "relational_flip", orig, mut_str, _apply_cmp)

            # 1b. Numeric boundary threshold offsets on BOTH `node.left` and `node.comparators`
            if isinstance(node.left, ast.Constant):
                for new_val in _numeric_nudges(node.left.value):
                    orig = _safe_unparse(node)
                    preview = copy.deepcopy(node)
                    preview.left = ast.Constant(value=new_val)
                    mut_str = _safe_unparse(preview)

                    def _apply_left_const(n: ast.Compare = node, val: Any = new_val) -> None:
                        n.left = ast.Constant(value=val)

                    yield (node.lineno, "const_boundary", orig, mut_str, _apply_left_const)

            for idx, comp in enumerate(node.comparators):
                if isinstance(comp, ast.Constant):
                    for new_val in _numeric_nudges(comp.value):
                        orig = _safe_unparse(node)
                        preview = copy.deepcopy(node)
                        preview.comparators[idx] = ast.Constant(value=new_val)
                        mut_str = _safe_unparse(preview)

                        def _apply_const(n: ast.Compare = node, i: int = idx, val: Any = new_val) -> None:
                            n.comparators[i] = ast.Constant(value=val)

                        yield (node.lineno, "const_boundary", orig, mut_str, _apply_const)

        # 2. Boolean operator flip (`and` <-> `or`)
        elif isinstance(node, ast.BoolOp) and type(node.op) in BOOLOP_SWAPS:
            orig = _safe_unparse(node)
            new_cls = BOOLOP_SWAPS[type(node.op)]
            preview = copy.deepcopy(node)
            preview.op = new_cls()
            mut_str = _safe_unparse(preview)

            def _apply_bool(n: ast.BoolOp = node, cls: type = new_cls) -> None:
                n.op = cls()

            yield (node.lineno, "boolop_flip", orig, mut_str, _apply_bool)

        # 3. Arithmetic operator flip (skip literal string concatenation)
        elif isinstance(node, ast.BinOp) and type(node.op) in BINOP_SWAPS:
            is_str_concat = isinstance(node.op, ast.Add) and (
                (isinstance(node.left, ast.Constant) and isinstance(node.left.value, str))
                or (isinstance(node.right, ast.Constant) and isinstance(node.right.value, str))
            )
            if not is_str_concat:
                orig = _safe_unparse(node)
                new_cls = BINOP_SWAPS[type(node.op)]
                preview = copy.deepcopy(node)
                preview.op = new_cls()
                mut_str = _safe_unparse(preview)

                def _apply_binop(n: ast.BinOp = node, cls: type = new_cls) -> None:
                    n.op = cls()

                yield (node.lineno, "arith_flip", orig, mut_str, _apply_binop)

        # 4. If condition negation
        elif isinstance(node, ast.If) and not _is_main_guard(node):
            orig = f"if {_safe_unparse(node.test)}:"
            mut_str = f"if not ({_safe_unparse(node.test)}):"

            def _apply_if(n: ast.If = node) -> None:
                n.test = ast.UnaryOp(op=ast.Not(), operand=n.test)

            yield (node.lineno, "cond_negate", orig, mut_str, _apply_if)

        # 5. Non-None Return mutation
        elif isinstance(node, ast.Return) and node.value is not None:
            is_already_none = isinstance(node.value, ast.Constant) and node.value.value is None
            if not is_already_none:
                orig = _safe_unparse(node)

                def _apply_ret(n: ast.Return = node) -> None:
                    n.value = ast.Constant(value=None)

                yield (node.lineno, "return_none", orig, "return None", _apply_ret)


def _discover_sites(rel_file: str, source_code: str, allowed_lines: Optional[Set[int]]) -> List[MutantSite]:
    tree = ast.parse(source_code, filename=rel_file)
    sites: List[MutantSite] = []
    for site_id, (lineno, op_name, orig, mut_str, _apply_fn) in enumerate(_iter_mutation_specs(tree)):
        if allowed_lines is None or lineno in allowed_lines:
            sites.append(MutantSite(site_id, rel_file, lineno, op_name, orig, mut_str))
    return sites


def _apply_single_mutation(source_code: str, target_site_id: int) -> str:
    tree = ast.parse(source_code)
    for site_id, (_lineno, _op_name, _orig, _mut_str, apply_fn) in enumerate(_iter_mutation_specs(tree)):
        if site_id == target_site_id:
            apply_fn()
            break
    else:
        raise IndexError(f"Mutation site_id {target_site_id} not found")
    ast.fix_missing_locations(tree)
    return ast.unparse(tree) + "\n"


def _build_sandbox_env(work_root: Path, extra_pythonpaths: Sequence[str] = ()) -> Dict[str, str]:
    """Prepend sandbox paths to PYTHONPATH so editable installs import mutated sandbox code."""
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    prepend: List[str] = [str(work_root)]
    src_dir = work_root / "src"
    if src_dir.is_dir():
        prepend.append(str(src_dir))
    for rel in extra_pythonpaths:
        cand = (work_root / rel).resolve()
        if cand.exists():
            prepend.append(str(cand))
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(prepend + ([existing] if existing else []))
    return env


def _run_test_cmd(
    cmd_parts: Sequence[str],
    cwd: Path,
    timeout_s: int,
    extra_pythonpaths: Sequence[str] = (),
) -> Tuple[str, int]:
    env = _build_sandbox_env(cwd, extra_pythonpaths)
    try:
        proc = subprocess.run(
            list(cmd_parts),
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return ("PASS" if proc.returncode == 0 else "FAIL"), proc.returncode
    except subprocess.TimeoutExpired:
        return "TIMEOUT", -1


def _evenly_sample(sites: List[MutantSite], limit: int) -> List[MutantSite]:
    if limit <= 0 or len(sites) <= limit:
        return sites
    step = len(sites) / limit
    return [sites[int(i * step)] for i in range(limit)]


def _copy_sandbox(root_res: Path, dst_root: Path) -> None:
    shutil.copytree(
        root_res,
        dst_root,
        ignore=IGNORE_PATTERNS,
        symlinks=True,
        ignore_dangling_symlinks=True,
    )


def _evaluate_chunk_in_existing_sandbox(
    work_root: Path,
    chunk: List[MutantSite],
    originals: Dict[str, str],
    cmd_parts: Sequence[str],
    timeout_s: int,
    extra_pythonpaths: Sequence[str],
) -> Tuple[int, int, List[Dict[str, Any]]]:
    killed = 0
    timed_out = 0
    survived: List[Dict[str, Any]] = []
    for site in chunk:
        target_path = work_root / site.rel_file
        orig_code = originals[site.rel_file]
        try:
            mutated_code = _apply_single_mutation(orig_code, site.site_id)
            target_path.write_text(mutated_code, encoding="utf-8")
            status, _ = _run_test_cmd(cmd_parts, work_root, timeout_s, extra_pythonpaths)
            if status == "FAIL":
                killed += 1
            elif status == "TIMEOUT":
                killed += 1
                timed_out += 1
            else:
                survived.append(
                    {
                        "file": site.rel_file,
                        "line": site.lineno,
                        "operator": site.operator,
                        "original": site.original,
                        "mutated": site.mutated,
                    }
                )
        finally:
            target_path.write_text(orig_code, encoding="utf-8")
    return killed, timed_out, survived


def _evaluate_chunk_with_new_sandbox(
    root_res: Path,
    chunk: List[MutantSite],
    originals: Dict[str, str],
    cmd_parts: Sequence[str],
    timeout_s: int,
    extra_pythonpaths: Sequence[str],
) -> Tuple[int, int, List[Dict[str, Any]]]:
    with tempfile.TemporaryDirectory(prefix="lth_worker_") as tmp_dir:
        work_root = Path(tmp_dir) / "repo"
        _copy_sandbox(root_res, work_root)
        return _evaluate_chunk_in_existing_sandbox(
            work_root, chunk, originals, cmd_parts, timeout_s, extra_pythonpaths
        )


def run_mutation_probe(
    root: Path,
    source_files: List[str],
    test_cmd: str,
    line_filters: Optional[List[str]] = None,
    function_filters: Optional[List[str]] = None,
    extra_pythonpaths: Sequence[str] = (),
    max_mutants: int = 30,
    timeout_s: int = 15,
    min_score: float = 0.0,
    workers: int = 0,
) -> Dict[str, Any]:
    root_res = root.resolve()
    cmd_parts = _split_command(test_cmd)
    parsed_line_filters = _parse_line_filters(line_filters)
    parsed_fn_filters = _parse_function_filters(function_filters)

    # 1. Discover candidate mutation sites from original files (read-only)
    all_sites: List[MutantSite] = []
    originals: Dict[str, str] = {}
    for rel in source_files:
        rel_posix = rel.replace("\\", "/")
        src_path = root_res / rel_posix
        if not src_path.exists():
            raise FileNotFoundError(f"Source file not found: {rel_posix}")
        code = src_path.read_text(encoding="utf-8")
        originals[rel_posix] = code

        allowed: Optional[Set[int]] = None
        if rel_posix in parsed_line_filters:
            allowed = set(parsed_line_filters[rel_posix])
        if rel_posix in parsed_fn_filters:
            fn_lines = _function_lines_for_names(code, parsed_fn_filters[rel_posix])
            allowed = fn_lines if allowed is None else (allowed & fn_lines)

        all_sites.extend(_discover_sites(rel_posix, code, allowed))

    selected = _evenly_sample(all_sites, max_mutants)
    if workers <= 0:
        workers = min(4, os.cpu_count() or 1)
    effective_workers = max(1, min(workers, len(selected))) if selected else 1

    # 2. Create Worker 0 sandbox ONCE and reuse it for BOTH baseline check and Chunk 0
    with tempfile.TemporaryDirectory(prefix="lth_primary_") as primary_tmp:
        primary_root = Path(primary_tmp) / "repo"
        _copy_sandbox(root_res, primary_root)

        base_status, base_rc = _run_test_cmd(cmd_parts, primary_root, timeout_s * 2, extra_pythonpaths)
        if base_status != "PASS":
            return {
                "ok": False,
                "error": f"Baseline test command failed in isolated copy (status={base_status}, rc={base_rc}).",
                "test_cmd": test_cmd,
            }

        chunks: List[List[MutantSite]] = [[] for _ in range(effective_workers)]
        for idx, site in enumerate(selected):
            chunks[idx % effective_workers].append(site)

        killed = 0
        timed_out = 0
        survived: List[Dict[str, Any]] = []

        if effective_workers == 1:
            k, t, s = _evaluate_chunk_in_existing_sandbox(
                primary_root, chunks[0] if chunks else [], originals, cmd_parts, timeout_s, extra_pythonpaths
            )
            killed, timed_out, survived = k, t, s
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=effective_workers) as pool:
                futures = [
                    pool.submit(
                        _evaluate_chunk_in_existing_sandbox,
                        primary_root,
                        chunks[0],
                        originals,
                        cmd_parts,
                        timeout_s,
                        extra_pythonpaths,
                    )
                ]
                for chunk in chunks[1:]:
                    if chunk:
                        futures.append(
                            pool.submit(
                                _evaluate_chunk_with_new_sandbox,
                                root_res,
                                chunk,
                                originals,
                                cmd_parts,
                                timeout_s,
                                extra_pythonpaths,
                            )
                        )
                for fut in concurrent.futures.as_completed(futures):
                    k, t, s = fut.result()
                    killed += k
                    timed_out += t
                    survived.extend(s)

    survived.sort(key=lambda m: (m["file"], m["line"], m["operator"]))
    tested_count = len(selected)
    score = round((killed / tested_count) * 100, 1) if tested_count else 100.0
    return {
        "ok": score >= min_score,
        "isolated_execution": True,
        "workers_used": effective_workers,
        "test_cmd": test_cmd,
        "candidates_found": len(all_sites),
        "mutants_tested": tested_count,
        "killed": killed,
        "timed_out_as_killed": timed_out,
        "survived_count": len(survived),
        "mutation_score_pct": score,
        "min_score_pct": min_score,
        "survived": survived,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run isolated, parallel surgical AST mutation testing on Python source files."
    )
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root directory.")
    parser.add_argument(
        "--source",
        nargs="+",
        required=True,
        help="Relative Python source file(s) to mutate.",
    )
    parser.add_argument(
        "--lines",
        nargs="*",
        help="Optional line filters like `src/pricing.py:10-35,48`.",
    )
    parser.add_argument(
        "--functions",
        nargs="*",
        help="Optional function filters like `src/pricing.py:calculate_discount_rate,Order.refund`.",
    )
    parser.add_argument(
        "--pythonpath",
        nargs="*",
        default=[],
        help="Additional relative paths inside --root to prepend to PYTHONPATH in the sandbox.",
    )
    parser.add_argument(
        "--test-cmd",
        default="python -m unittest discover -s tests",
        help="Command to execute the test suite.",
    )
    parser.add_argument("--max-mutants", type=int, default=30, help="Maximum mutants to execute.")
    parser.add_argument("--timeout", type=int, default=15, help="Timeout per mutant run in seconds.")
    parser.add_argument("--min-score", type=float, default=0.0, help="Minimum mutation score threshold (0-100).")
    parser.add_argument(
        "--workers",
        type=int,
        default=0,
        help="Parallel isolated sandbox workers (0 = auto up to 4).",
    )
    args = parser.parse_args(argv)

    try:
        result = run_mutation_probe(
            root=args.root,
            source_files=args.source,
            test_cmd=args.test_cmd,
            line_filters=args.lines,
            function_filters=args.functions,
            extra_pythonpaths=args.pythonpath,
            max_mutants=args.max_mutants,
            timeout_s=args.timeout,
            min_score=args.min_score,
            workers=args.workers,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["ok"] else 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
