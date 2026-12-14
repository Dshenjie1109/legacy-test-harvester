#!/usr/bin/env python3
"""Pre-tool-use hard guardrail hook preventing writes to protected source paths.

Security properties:
  - Fail-closed for write tools: if a recognized file-writing tool payload lacks
    a parseable target path, execution is BLOCKED (exit code 2) rather than
    silently allowed.
  - Configurable protected paths via `--protect` or `LTH_PROTECT_PATHS` env var
    (comma/semicolon separated, default: `src`).
  - Optional `--check-shell` heuristic flags common shell redirections or
    in-place edits targeting protected paths (`>`, `sed -i`, `Set-Content`, etc.).
    Note: shell command heuristics deter accidental edits, not adversarial bypass;
    enforce OS read-only mounts or containers for untrusted sandboxing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WRITE_TOOL_KEYWORDS = (
    "write",
    "edit",
    "replace",
    "create",
    "delete",
    "patch",
    "multi_replace",
    "notebook",
)
SHELL_TOOL_KEYWORDS = ("bash", "shell", "command", "terminal", "exec")
PATH_KEYS = (
    "Path",
    "path",
    "file_path",
    "filePath",
    "filepath",
    "TargetFile",
    "target_file",
    "targetFile",
    "filename",
    "fileName",
    "dest",
    "destination",
    "notebook_path",
)
CMD_KEYS = ("command", "CommandLine", "cmd", "script")
SHELL_WRITE_HINTS = re.compile(
    r"(>>?\s*\S|\bsed\s+-i|\btee\b|\brm\b|\bmv\b|\bcp\b|\bSet-Content\b|\bOut-File\b|\bRemove-Item\b|\bMove-Item\b)",
    re.IGNORECASE,
)


def _resolve_protected_paths(cli_protect: Optional[List[str]]) -> List[str]:
    if cli_protect:
        return cli_protect
    env_val = os.environ.get("LTH_PROTECT_PATHS", "").strip()
    if env_val:
        parts = [p.strip() for p in re.split(r"[,;]", env_val) if p.strip()]
        if parts:
            return parts
    return ["src"]


def _extract_target_path(payload: Dict[str, Any]) -> Optional[str]:
    tool_input = payload.get("tool_input") or payload.get("input") or payload.get("arguments") or {}
    if isinstance(tool_input, dict):
        for key in PATH_KEYS:
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    for key in PATH_KEYS:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _extract_shell_command(payload: Dict[str, Any]) -> Optional[str]:
    tool_input = payload.get("tool_input") or payload.get("input") or payload.get("arguments") or {}
    if isinstance(tool_input, dict):
        for key in CMD_KEYS:
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    for key in CMD_KEYS:
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _tool_name_lower(payload: Dict[str, Any]) -> str:
    return str(payload.get("tool_name") or payload.get("tool") or "").lower()


def _is_write_tool(payload: Dict[str, Any]) -> bool:
    name = _tool_name_lower(payload)
    if not name:
        return True  # Conservative default when tool name is omitted
    return any(kw in name for kw in WRITE_TOOL_KEYWORDS)


def _is_shell_tool(payload: Dict[str, Any]) -> bool:
    name = _tool_name_lower(payload)
    return bool(name) and any(kw in name for kw in SHELL_TOOL_KEYWORDS)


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


def _check_shell_command_allowed(
    cmd: str,
    protected_rel_paths: List[str],
) -> Dict[str, Any]:
    if not SHELL_WRITE_HINTS.search(cmd):
        return {"allowed": True, "checked_shell": True}

    norm_cmd = cmd.replace("\\", "/")
    for rel in protected_rel_paths:
        clean = Path(rel).as_posix().rstrip("/")
        # Match standalone path token like `src/` or `src` followed by path sep / whitespace / quote
        pattern = rf"(^|[\s\"'=/>]){re.escape(clean)}(/|[\s\"']|$)"
        if re.search(pattern, norm_cmd, re.IGNORECASE):
            return {
                "allowed": False,
                "checked_shell": True,
                "matched_protected_prefix": clean,
                "reason": (
                    f"Blocked shell command that appears to write to protected path `{clean}`: "
                    "modify test files only per Gate 1."
                ),
            }
    return {"allowed": True, "checked_shell": True}


def evaluate_hook_payload(
    payload: Dict[str, Any],
    root: Path,
    protected_rel_paths: List[str],
    check_shell: bool = False,
) -> Tuple[int, Dict[str, Any]]:
    if check_shell and _is_shell_tool(payload):
        cmd = _extract_shell_command(payload)
        if not cmd:
            return 0, {"allowed": True, "skipped": "empty shell command"}
        res = _check_shell_command_allowed(cmd, protected_rel_paths)
        return (0 if res["allowed"] else 2), res

    if not _is_write_tool(payload):
        return 0, {"allowed": True, "skipped": "non-write tool"}

    target = _extract_target_path(payload)
    if not target:
        # Fail-closed for write tools whose path parameter could not be parsed!
        return 2, {
            "allowed": False,
            "reason": (
                "Fail-closed: recognized write tool payload did not contain a parseable target path key. "
                f"Supported keys: {', '.join(PATH_KEYS)}."
            ),
        }

    res = check_write_allowed(root, protected_rel_paths, target)
    return (0 if res["allowed"] else 2), res


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail-closed PreToolUse guardrail blocking edits to protected production source directories."
    )
    parser.add_argument("--root", type=Path, default=Path("."), help="Repository root directory.")
    parser.add_argument(
        "--protect",
        nargs="+",
        default=None,
        help="Protected production paths relative to --root (fallback: LTH_PROTECT_PATHS env or `src`).",
    )
    parser.add_argument(
        "--check-shell",
        action="store_true",
        help="Also heuristically block shell write/redirect commands targeting protected paths.",
    )
    parser.add_argument(
        "--target-file",
        help="Optional explicit target file path (skips reading hook JSON from stdin).",
    )
    args = parser.parse_args(argv)
    protected = _resolve_protected_paths(args.protect)

    try:
        if args.target_file:
            res = check_write_allowed(args.root, protected, args.target_file)
            rc = 0 if res["allowed"] else 2
        else:
            raw = sys.stdin.read().strip()
            payload = json.loads(raw) if raw else {}
            rc, res = evaluate_hook_payload(payload, args.root, protected, check_shell=args.check_shell)

        stream = sys.stdout if rc == 0 else sys.stderr
        print(json.dumps(res, indent=2, ensure_ascii=False), file=stream)
        return rc
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"allowed": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
