#!/usr/bin/env python3
"""Multi-format line + branch coverage gap analyzer and prioritizer (zero dependencies).

Normalizes 5 industry coverage formats into one unified JSON schema:
  - cobertura      (pytest-cov / coverage.py XML — line + condition-coverage branch parsing)
  - coverage-json  (coverage.py JSON — line + executed/missing branch arcs)
  - jacoco         (Java Maven/Gradle JaCoCo XML — line ci/mi + branch cb/mb)
  - go             (Go `go test -coverprofile`)
  - lcov           (JS/TS Vitest/Jest/c8/NYC & C/C++ lcov.info — DA + BRDA branch parsing)

Also provides zero-dependency `--collect` mode using Python's stdlib `trace` +
`ast` (including Python 3.10+ `match/case`) and reports context-compression
savings (`context_reduction`) achieved by Top-N snippet extraction.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


@dataclass
class FileCoverage:
    covered_lines: Set[int] = field(default_factory=set)
    missed_lines: Set[int] = field(default_factory=set)
    covered_branches: int = 0
    missed_branches: int = 0
    partial_branch_lines: Set[int] = field(default_factory=set)


FileCovMap = Dict[str, FileCoverage]


def _collapse_ranges(lines: Sequence[int]) -> List[str]:
    if not lines:
        return []
    ordered = sorted(set(lines))
    ranges: List[str] = []
    start = prev = ordered[0]
    for ln in ordered[1:]:
        if ln == prev + 1:
            prev = ln
        else:
            ranges.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = prev = ln
    ranges.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ranges


def _normalize_path(raw: str, root: Optional[Path]) -> str:
    p = raw.replace("\\", "/")
    if root is not None:
        root_res = root.resolve()
        try:
            cand = Path(raw)
            if cand.is_absolute():
                return cand.resolve().relative_to(root_res).as_posix()
        except ValueError:
            pass
        if p.startswith("./"):
            p = p[2:]
    return p


def detect_format(report_path: Path) -> str:
    text = report_path.read_text(encoding="utf-8", errors="replace")
    stripped = text.lstrip()
    if stripped.startswith("{"):
        return "coverage-json"
    if stripped.startswith("mode:"):
        return "go"
    if "TN:" in text[:200] or "\nSF:" in text[:400] or stripped.startswith("SF:"):
        return "lcov"
    if stripped.startswith("<"):
        if "<report" in text[:500] and ("<package" in text[:1500] or "jacoco" in text[:500].lower()):
            return "jacoco"
        return "cobertura"
    raise ValueError(f"Unable to auto-detect coverage format for: {report_path}")


def parse_cobertura(report_path: Path, root: Optional[Path]) -> FileCovMap:
    tree = ET.parse(report_path)
    elem_root = tree.getroot()
    data: FileCovMap = {}
    branch_re = re.compile(r"\((\d+)/(\d+)\)")

    for cls in elem_root.findall(".//class"):
        filename = cls.attrib.get("filename")
        if not filename:
            continue
        key = _normalize_path(filename, root)
        fc = data.setdefault(key, FileCoverage())
        for line in cls.findall("./lines/line"):
            ln = int(line.attrib["number"])
            hits = int(line.attrib.get("hits", "0"))
            if hits > 0:
                fc.covered_lines.add(ln)
                fc.missed_lines.discard(ln)
            elif ln not in fc.covered_lines:
                fc.missed_lines.add(ln)

            # Parse branch coverage attributes: branch="true" condition-coverage="50% (1/2)"
            if line.attrib.get("branch", "").lower() == "true":
                cond = line.attrib.get("condition-coverage", "")
                m = branch_re.search(cond)
                if m:
                    covered_b, total_b = int(m.group(1)), int(m.group(2))
                    missed_b = max(0, total_b - covered_b)
                    fc.covered_branches += covered_b
                    fc.missed_branches += missed_b
                    if missed_b > 0:
                        fc.partial_branch_lines.add(ln)
    return data


def parse_coverage_json(report_path: Path, root: Optional[Path]) -> FileCovMap:
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    files = payload.get("files", {})
    data: FileCovMap = {}
    for fname, info in files.items():
        key = _normalize_path(fname, root)
        fc = FileCoverage()
        fc.covered_lines = {int(x) for x in info.get("executed_lines", [])}
        fc.missed_lines = {int(x) for x in info.get("missing_lines", [])} - fc.covered_lines

        exec_branches = info.get("executed_branches", [])
        miss_branches = info.get("missing_branches", [])
        fc.covered_branches = len(exec_branches)
        fc.missed_branches = len(miss_branches)
        for arc in miss_branches:
            if isinstance(arc, (list, tuple)) and arc and isinstance(arc[0], int) and arc[0] > 0:
                fc.partial_branch_lines.add(arc[0])
        data[key] = fc
    return data


def parse_jacoco(report_path: Path, root: Optional[Path]) -> FileCovMap:
    tree = ET.parse(report_path)
    elem_root = tree.getroot()
    data: FileCovMap = {}
    for pkg in elem_root.findall(".//package"):
        pkg_name = pkg.attrib.get("name", "")
        for sf in pkg.findall("./sourcefile"):
            sf_name = sf.attrib.get("name", "")
            rel = f"{pkg_name}/{sf_name}" if pkg_name else sf_name
            key = _normalize_path(rel, root)
            fc = data.setdefault(key, FileCoverage())
            for line in sf.findall("./line"):
                ln = int(line.attrib["nr"])
                ci = int(line.attrib.get("ci", "0"))
                mi = int(line.attrib.get("mi", "0"))
                cb = int(line.attrib.get("cb", "0"))
                mb = int(line.attrib.get("mb", "0"))
                if ci > 0:
                    fc.covered_lines.add(ln)
                    fc.missed_lines.discard(ln)
                elif mi > 0 and ln not in fc.covered_lines:
                    fc.missed_lines.add(ln)
                if cb + mb > 0:
                    fc.covered_branches += cb
                    fc.missed_branches += mb
                    if mb > 0:
                        fc.partial_branch_lines.add(ln)
    return data


def parse_go_coverprofile(report_path: Path, root: Optional[Path]) -> FileCovMap:
    pattern = re.compile(r"^(.+?):(\d+)\.\d+,(\d+)\.\d+\s+\d+\s+(\d+)$")
    data: FileCovMap = {}
    for raw_line in report_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("mode:"):
            continue
        m = pattern.match(line)
        if not m:
            continue
        fname, start_s, end_s, count_s = m.groups()
        key = _normalize_path(fname, root)
        fc = data.setdefault(key, FileCoverage())
        start_ln, end_ln, count = int(start_s), int(end_s), int(count_s)
        for ln in range(start_ln, end_ln + 1):
            if count > 0:
                fc.covered_lines.add(ln)
                fc.missed_lines.discard(ln)
            elif ln not in fc.covered_lines:
                fc.missed_lines.add(ln)
    return data


def parse_lcov(report_path: Path, root: Optional[Path]) -> FileCovMap:
    data: FileCovMap = {}
    current_key: Optional[str] = None
    for raw_line in report_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if line.startswith("SF:"):
            current_key = _normalize_path(line[3:], root)
            data.setdefault(current_key, FileCoverage())
        elif line.startswith("DA:") and current_key is not None:
            parts = line[3:].split(",")
            if len(parts) >= 2:
                ln = int(parts[0])
                hits = int(parts[1])
                fc = data[current_key]
                if hits > 0:
                    fc.covered_lines.add(ln)
                    fc.missed_lines.discard(ln)
                elif ln not in fc.covered_lines:
                    fc.missed_lines.add(ln)
        elif line.startswith("BRDA:") and current_key is not None:
            # BRDA:<line>,<block>,<branch>,<taken> ('-' means never executed)
            parts = line[5:].split(",")
            if len(parts) >= 4:
                ln = int(parts[0])
                taken_raw = parts[3].strip()
                taken = 0 if taken_raw == "-" else int(taken_raw)
                fc = data[current_key]
                if taken > 0:
                    fc.covered_branches += 1
                else:
                    fc.missed_branches += 1
                    fc.partial_branch_lines.add(ln)
        elif line == "end_of_record":
            current_key = None
    return data


def _is_docstring_stmt(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _collect_executable_lines(py_path: Path) -> Set[int]:
    """Return executable statement line numbers inside a Python source file (3.10+ match supported)."""
    source = py_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(py_path))
    lines: Set[int] = set()
    match_cls = getattr(ast, "Match", None)

    def visit_block(stmts: Sequence[ast.stmt], is_body_start: bool = False) -> None:
        for idx, stmt in enumerate(stmts):
            if is_body_start and idx == 0 and _is_docstring_stmt(stmt):
                continue
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(stmt, ast.If):
                if (
                    isinstance(stmt.test, ast.Compare)
                    and isinstance(stmt.test.left, ast.Name)
                    and stmt.test.left.id == "__name__"
                ):
                    continue
                lines.add(stmt.lineno)
                visit_block(stmt.body)
                visit_block(stmt.orelse)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit_block(stmt.body, is_body_start=True)
            elif isinstance(stmt, ast.ClassDef):
                visit_block(stmt.body, is_body_start=True)
            elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                lines.add(stmt.lineno)
                visit_block(stmt.body)
                visit_block(stmt.orelse)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                lines.add(stmt.lineno)
                visit_block(stmt.body)
            elif isinstance(stmt, ast.Try):
                visit_block(stmt.body)
                for handler in stmt.handlers:
                    if handler.lineno:
                        lines.add(handler.lineno)
                    visit_block(handler.body)
                visit_block(stmt.orelse)
                visit_block(stmt.finalbody)
            elif match_cls is not None and isinstance(stmt, match_cls):
                lines.add(stmt.lineno)
                for case in stmt.cases:
                    visit_block(case.body)
            else:
                lines.add(stmt.lineno)

    visit_block(tree.body, is_body_start=True)
    return lines


def collect_stdlib_coverage(root: Path, src_dir: str, test_dir: str) -> Tuple[FileCovMap, Dict[str, Any]]:
    """Run unittest under stdlib `trace.Trace` in an isolated subprocess."""
    root_res = root.resolve()
    src_abs = (root_res / src_dir).resolve()
    if not src_abs.exists():
        raise FileNotFoundError(f"Source directory not found: {src_abs}")

    helper_code = (
        "import json, os, sys, trace, unittest\n"
        "root = sys.argv[1]\n"
        "test_dir = sys.argv[2]\n"
        "sys.path.insert(0, root)\n"
        "tracer = trace.Trace(count=True, trace=False)\n"
        "def _run():\n"
        "    loader = unittest.TestLoader()\n"
        "    suite = loader.discover(start_dir=test_dir, top_level_dir=root)\n"
        "    runner = unittest.TextTestRunner(stream=sys.stderr, verbosity=0)\n"
        "    return runner.run(suite)\n"
        "res = tracer.runfunc(_run)\n"
        "counts = tracer.results().counts\n"
        "by_file = {}\n"
        "for (fname, lineno), cnt in counts.items():\n"
        "    if cnt > 0:\n"
        "        norm = os.path.normcase(os.path.abspath(fname))\n"
        "        by_file.setdefault(norm, set()).add(int(lineno))\n"
        "out = {\n"
        "    'tests_run': res.testsRun,\n"
        "    'failures': len(res.failures),\n"
        "    'errors': len(res.errors),\n"
        "    'was_successful': res.wasSuccessful(),\n"
        "    'executed': {k: sorted(v) for k, v in by_file.items()},\n"
        "}\n"
        "print('__COV_JSON_START__')\n"
        "print(json.dumps(out))\n"
    )

    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", helper_code, str(root_res), test_dir],
        cwd=str(root_res),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    marker = "__COV_JSON_START__"
    if marker not in proc.stdout:
        raise RuntimeError(
            f"Failed to collect stdlib trace coverage (exit={proc.returncode}): {proc.stderr.strip()}"
        )
    json_blob = proc.stdout.split(marker, 1)[1].strip()
    payload = json.loads(json_blob)
    executed_by_norm: Dict[str, List[int]] = payload["executed"]

    data: FileCovMap = {}
    for py_file in sorted(src_abs.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        exec_lines = _collect_executable_lines(py_file)
        if not exec_lines:
            continue
        norm_key = os.path.normcase(os.path.abspath(str(py_file)))
        hit_lines = set(executed_by_norm.get(norm_key, [])) & exec_lines
        missed_lines = exec_lines - hit_lines
        rel_posix = py_file.relative_to(root_res).as_posix()
        data[rel_posix] = FileCoverage(covered_lines=hit_lines, missed_lines=missed_lines)

    meta = {
        "tests_run": payload["tests_run"],
        "failures": payload["failures"],
        "errors": payload["errors"],
        "was_successful": payload["was_successful"],
    }
    return data, meta


def _cyclomatic_complexity(fn_node: ast.AST) -> int:
    complexity = 1
    match_case_cls = getattr(ast, "match_case", None)
    for node in ast.walk(fn_node):
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)):
            complexity += 1
        elif isinstance(node, ast.BoolOp):
            complexity += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            complexity += 1 + len(node.ifs)
        elif match_case_cls is not None and isinstance(node, match_case_cls):
            complexity += 1
    return complexity


def _format_signature(fn: ast.FunctionDef | ast.AsyncFunctionDef, cls_name: Optional[str]) -> str:
    args = [a.arg for a in fn.args.args]
    if fn.args.vararg:
        args.append(f"*{fn.args.vararg.arg}")
    if fn.args.kwarg:
        args.append(f"**{fn.args.kwarg.arg}")
    prefix = f"{cls_name}." if cls_name else ""
    return f"{prefix}{fn.name}({', '.join(args)})"


def _extract_python_gaps(
    rel_file: str,
    abs_file: Path,
    fc: FileCoverage,
) -> Tuple[int, List[Dict[str, Any]]]:
    source_lines = abs_file.read_text(encoding="utf-8").splitlines()
    tree = ast.parse("\n".join(source_lines), filename=str(abs_file))
    gaps: List[Dict[str, Any]] = []

    def inspect_fn(fn: ast.FunctionDef | ast.AsyncFunctionDef, cls_name: Optional[str]) -> None:
        start = fn.lineno
        end = getattr(fn, "end_lineno", start)
        fn_range = set(range(start, end + 1))
        fn_missed = sorted(fc.missed_lines & fn_range)
        fn_partial = sorted(fc.partial_branch_lines & fn_range)
        if not fn_missed and not fn_partial:
            return
        fn_cov = sorted(fc.covered_lines & fn_range)
        fn_total = len(fn_cov) + len(fn_missed)
        complexity = _cyclomatic_complexity(fn)
        # Partial branches get 2x weight because they hide bugs behind 100% line coverage
        priority = (len(fn_missed) + len(fn_partial) * 2) * complexity

        excerpt_end = min(end, start + 44)
        snippet = "\n".join(
            f"{ln:>4}: {source_lines[ln - 1]}"
            for ln in range(start, excerpt_end + 1)
            if 1 <= ln <= len(source_lines)
        )
        if excerpt_end < end:
            snippet += f"\n... ({end - excerpt_end} more lines)"

        gaps.append(
            {
                "file": rel_file,
                "function": _format_signature(fn, cls_name),
                "start_line": start,
                "end_line": end,
                "covered_lines": len(fn_cov),
                "uncovered_lines": len(fn_missed),
                "partial_branch_lines": fn_partial,
                "line_coverage_pct": round((len(fn_cov) / fn_total) * 100, 1) if fn_total else 100.0,
                "cyclomatic_complexity": complexity,
                "priority_score": priority,
                "missing_line_ranges": _collapse_ranges(fn_missed),
                "missing_lines": fn_missed,
                "snippet": snippet,
            }
        )

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inspect_fn(node, None)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    inspect_fn(item, node.name)

    return len(source_lines), gaps


def analyze_gaps(
    cov_map: FileCovMap,
    root: Optional[Path],
    top_n: int,
    fmt: str,
    run_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    total_covered = 0
    total_missed = 0
    total_cov_branches = 0
    total_miss_branches = 0
    total_source_lines = 0
    file_summaries: List[Dict[str, Any]] = []
    targets: List[Dict[str, Any]] = []

    for rel_file, fc in sorted(cov_map.items()):
        c_cnt = len(fc.covered_lines)
        m_cnt = len(fc.missed_lines)
        total = c_cnt + m_cnt
        total_covered += c_cnt
        total_missed += m_cnt
        total_cov_branches += fc.covered_branches
        total_miss_branches += fc.missed_branches

        pct = round((c_cnt / total) * 100, 1) if total else 100.0
        b_total = fc.covered_branches + fc.missed_branches
        b_pct = round((fc.covered_branches / b_total) * 100, 1) if b_total else None

        f_entry: Dict[str, Any] = {
            "file": rel_file,
            "covered_lines": c_cnt,
            "uncovered_lines": m_cnt,
            "line_coverage_pct": pct,
            "missing_line_ranges": _collapse_ranges(sorted(fc.missed_lines)),
        }
        if b_pct is not None:
            f_entry["covered_branches"] = fc.covered_branches
            f_entry["missed_branches"] = fc.missed_branches
            f_entry["branch_coverage_pct"] = b_pct
            f_entry["partial_branch_lines"] = sorted(fc.partial_branch_lines)
        file_summaries.append(f_entry)

        abs_file = (root / rel_file) if root is not None else Path(rel_file)
        if abs_file.exists():
            try:
                total_source_lines += len(abs_file.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                pass

        if m_cnt == 0 and not fc.partial_branch_lines:
            continue

        if rel_file.endswith(".py") and abs_file.exists():
            _sl, py_gaps = _extract_python_gaps(rel_file, abs_file, fc)
            if py_gaps:
                targets.extend(py_gaps)
                continue

        gap_lines = sorted(fc.missed_lines | fc.partial_branch_lines)
        targets.append(
            {
                "file": rel_file,
                "function": "<file-level>",
                "start_line": min(gap_lines),
                "end_line": max(gap_lines),
                "covered_lines": c_cnt,
                "uncovered_lines": m_cnt,
                "partial_branch_lines": sorted(fc.partial_branch_lines),
                "line_coverage_pct": pct,
                "cyclomatic_complexity": 1,
                "priority_score": m_cnt + len(fc.partial_branch_lines) * 2,
                "missing_line_ranges": _collapse_ranges(sorted(fc.missed_lines)),
                "missing_lines": sorted(fc.missed_lines),
                "snippet": "",
            }
        )

    targets.sort(key=lambda item: (-item["priority_score"], -item["uncovered_lines"], item["file"], item["start_line"]))
    top_targets = targets[:top_n]

    grand_total = total_covered + total_missed
    overall_pct = round((total_covered / grand_total) * 100, 1) if grand_total else 100.0
    grand_branches = total_cov_branches + total_miss_branches
    branch_pct = round((total_cov_branches / grand_branches) * 100, 1) if grand_branches else None

    emitted_snippet_lines = sum(
        len(t["snippet"].splitlines()) for t in top_targets if t.get("snippet")
    )
    reduction_pct = (
        round((1.0 - (emitted_snippet_lines / total_source_lines)) * 100, 1)
        if total_source_lines > 0 and emitted_snippet_lines < total_source_lines
        else 0.0
    )

    summary: Dict[str, Any] = {
        "files_analyzed": len(file_summaries),
        "covered_lines": total_covered,
        "uncovered_lines": total_missed,
        "total_lines": grand_total,
        "line_coverage_pct": overall_pct,
        "covered_branches": total_cov_branches,
        "missed_branches": total_miss_branches,
        "branch_coverage_pct": branch_pct,
        "context_reduction": {
            "full_source_lines": total_source_lines,
            "emitted_snippet_lines": emitted_snippet_lines,
            "reduction_pct": reduction_pct,
        },
    }

    result: Dict[str, Any] = {
        "ok": True,
        "format": fmt,
        "summary": summary,
        "files": file_summaries,
        "top_gaps": top_targets,
    }
    if run_meta is not None:
        result["test_run"] = run_meta
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Parse line + branch coverage reports (or collect stdlib trace) and rank Top-N gaps."
    )
    parser.add_argument("--report", type=Path, help="Path to coverage report file.")
    parser.add_argument(
        "--format",
        choices=["auto", "cobertura", "coverage-json", "jacoco", "go", "lcov"],
        default="auto",
        help="Coverage report format (default: auto).",
    )
    parser.add_argument(
        "--collect",
        action="store_true",
        help="Collect Python coverage directly via stdlib `trace` + `unittest` (zero dependencies).",
    )
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root directory.")
    parser.add_argument("--src", default="src", help="Relative source directory for --collect mode.")
    parser.add_argument("--test-dir", default="tests", help="Relative test directory for --collect mode.")
    parser.add_argument("--top", type=int, default=5, help="Maximum prioritized gap targets to return.")
    args = parser.parse_args(argv)

    try:
        run_meta: Optional[Dict[str, Any]] = None
        if args.collect:
            cov_map, run_meta = collect_stdlib_coverage(args.root, args.src, args.test_dir)
            fmt = "stdlib-trace"
        else:
            if not args.report:
                parser.error("Either --report <path> or --collect is required.")
            fmt = detect_format(args.report) if args.format == "auto" else args.format
            parsers = {
                "cobertura": parse_cobertura,
                "coverage-json": parse_coverage_json,
                "jacoco": parse_jacoco,
                "go": parse_go_coverprofile,
                "lcov": parse_lcov,
            }
            cov_map = parsers[fmt](args.report, args.root)

        result = analyze_gaps(cov_map, args.root, args.top, fmt, run_meta=run_meta)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
