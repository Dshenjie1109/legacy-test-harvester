#!/usr/bin/env python3
"""Pre-tool-use hard guardrail hook preventing writes to protected source paths.

Upgrades the "Zero Production Source Edits" rule from a soft SKILL.md instruction
into a deterministic hard sandbox block compatible with Agent lifecycle hooks
(Antigravity `hooks.json` / Claude Code PreToolUse hooks).

Reads a JSON hook event from stdin (or `--target-file`), resolves the target
path against `--root`, and exits with code `2` (blocking tool execution) if the
target lies inside any `--protect` directory/file.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WRITE_TOOL_KEYWORDS = ("write", "edit", "replace", "create", "delete", "patch", "multi_replace")


def _extract_target_path(payload: Dict[str, Any]) -> Optional[str]:
    tool_input = payload.get("tool_input") or payload.get("input") or payload.get("arguments") or {}
    if isinstance(tool_input, dict):
        for key in ("Path", "path", "file_path", "TargetFile", "target_file", "filename"):
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    for key in ("Path", "path", "file_path"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _is_write_tool(payload: Dict[str, Any]) -> bool:
    tool_name = str(payload.get("tool_name") or payload.get("tool") or "").lower()
    if not tool_name:
        return True  # Conservative default if tool name omitted
    return any(kw in tool_name for kw in WRITE_TOOL_KEYWORDS)


def _is_under(target: Path, protected: Path) -> bool:
    t_norm = os.path.normcase(str(target.resolve()))
    p_norm = os.path.normcase(str(protected.resolve()))
    if t_norm == p_norm:
        return True
    sep = os.sep
    return t_norm.startswith(p_norm.rstrip(sep) + sep)


def check_write_allowed(
    root: Path,
    protected_rel_paths: List[str],
    target_path_raw: str,
) -> Dict[str, Any]:
    root_res = root.resolve()
    cand = Path(target_path_raw)
    target_abs = cand.resolve() if cand.is_absolute() else (root_res / cand).resolve()

    for rel in protected_rel_paths:
        prot_abs = (root_res / rel).resolve()
        if _is_under(target_abs, prot_abs):
            return {
                "allowed": False,
                "blocked_path": target_abs.as_posix(),
                "matched_protected_prefix": Path(rel).as_posix(),
                "reason": (
                    f"Blocked write to protected production path `{Path(rel).as_posix()}`. "
                    "Per legacy-test-harvester Gate 1, modify test files only and report "
                    "suspected production bugs under [SUSPECTED_PROD_BUG]."
                ),
            }

    return {
        "allowed": True,
        "target_path": target_abs.as_posix(),
    }


def evaluate_hook_payload(
    payload: Dict[str, Any],
    root: Path,
    protected_rel_paths: List[str],
) -> Tuple[int, Dict[str, Any]]:
    if not _is_write_tool(payload):
        return 0, {"allowed": True, "skipped": "non-write tool"}

    target = _extract_target_path(payload)
    if not target:
        return 0, {"allowed": True, "skipped": "no target file in payload"}

    res = check_write_allowed(root, protected_rel_paths, target)
    return (0 if res["allowed"] else 2), res


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hard PreToolUse guardrail blocking edits to protected production source directories."
    )
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root directory.")
    parser.add_argument(
        "--protect",
        nargs="+",
        default=["src"],
        help="Protected production source paths relative to --root (default: src).",
    )
    parser.add_argument(
        "--target-file",
        help="Optional explicit target file path (skips reading hook JSON from stdin).",
    )
    args = parser.parse_args(argv)

    try:
        if args.target_file:
            res = check_write_allowed(args.root, args.protect, args.target_file)
            rc = 0 if res["allowed"] else 2
        else:
            raw = sys.stdin.read().strip()
            payload = json.loads(raw) if raw else {}
            rc, res = evaluate_hook_payload(payload, args.root, args.protect)

        stream = sys.stdout if rc == 0 else sys.stderr
        print(json.dumps(res, indent=2, ensure_ascii=False), file=stream)
        return rc
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"allowed": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
