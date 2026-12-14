#!/usr/bin/env python3
"""Production source immutability guard (zero third-party dependencies).

Takes a SHA-256 snapshot of production source directories before test
generation and verifies afterward that zero production files were modified,
deleted, or added inside production source trees.

Supports `--exclude` glob/path patterns so flat-layout repositories (`--src .`)
can cleanly exclude `tests/**`, snapshot files, and build artifacts.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set

DEFAULT_EXCLUDE_DIRS: Set[str] = {
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "dist",
    "build",
    "target",
    ".tox",
    ".eggs",
}

DEFAULT_EXCLUDE_SUFFIXES: Set[str] = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".so",
    ".dll",
    ".class",
    ".o",
    ".obj",
    ".coverage",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_excluded(rel_posix: str, exclude_patterns: Sequence[str]) -> bool:
    for raw_pat in exclude_patterns:
        pat = raw_pat.replace("\\", "/").strip()
        if not pat:
            continue
        pat_clean = pat.rstrip("/")
        if rel_posix == pat_clean or rel_posix.startswith(pat_clean + "/"):
            return True
        if fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(Path(rel_posix).name, pat):
            return True
    return False


def collect_hashes(
    root: Path,
    src_dirs: Iterable[str],
    exclude_patterns: Sequence[str] = (),
    snapshot_out: Optional[Path] = None,
) -> Dict[str, str]:
    root_res = root.resolve()
    snap_res = snapshot_out.resolve() if snapshot_out is not None else None
    hashes: Dict[str, str] = {}

    for rel_src in src_dirs:
        src_path = (root_res / rel_src).resolve()
        if not src_path.exists():
            raise FileNotFoundError(f"Source path does not exist: {src_path}")
        if src_path.is_file():
            if snap_res is not None and src_path == snap_res:
                continue
            rel = src_path.relative_to(root_res).as_posix()
            if not _is_excluded(rel, exclude_patterns):
                hashes[rel] = sha256_file(src_path)
            continue

        for item in sorted(src_path.rglob("*")):
            if not item.is_file():
                continue
            if snap_res is not None and item.resolve() == snap_res:
                continue
            rel_parts = item.relative_to(root_res).parts
            if any(part in DEFAULT_EXCLUDE_DIRS for part in rel_parts):
                continue
            if item.suffix.lower() in DEFAULT_EXCLUDE_SUFFIXES:
                continue
            rel_key = item.relative_to(root_res).as_posix()
            if _is_excluded(rel_key, exclude_patterns):
                continue
            hashes[rel_key] = sha256_file(item)
    return dict(sorted(hashes.items()))


def create_snapshot(
    root: Path,
    src_dirs: List[str],
    out_path: Path,
    exclude_patterns: Sequence[str] = (),
) -> Dict[str, object]:
    excludes = [p.replace("\\", "/") for p in exclude_patterns]
    hashes = collect_hashes(root, src_dirs, exclude_patterns=excludes, snapshot_out=out_path)
    payload: Dict[str, object] = {
        "schema_version": 2,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "root": root.resolve().as_posix(),
        "src_dirs": [Path(s).as_posix() for s in src_dirs],
        "exclude": excludes,
        "file_count": len(hashes),
        "files": hashes,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload


def verify_snapshot(
    root: Path,
    snapshot_path: Path,
    extra_excludes: Sequence[str] = (),
) -> Dict[str, object]:
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    src_dirs: List[str] = snapshot["src_dirs"]
    saved_excludes: List[str] = list(snapshot.get("exclude", []))
    all_excludes = saved_excludes + [p.replace("\\", "/") for p in extra_excludes]
    expected: Dict[str, str] = snapshot["files"]
    actual = collect_hashes(root, src_dirs, exclude_patterns=all_excludes, snapshot_out=snapshot_path)

    modified: List[str] = []
    deleted: List[str] = []
    added: List[str] = []

    for rel, old_hash in expected.items():
        if rel not in actual:
            deleted.append(rel)
        elif actual[rel] != old_hash:
            modified.append(rel)

    for rel in actual:
        if rel not in expected:
            added.append(rel)

    ok = not (modified or deleted or added)
    return {
        "ok": ok,
        "checked_files": len(expected),
        "current_files": len(actual),
        "modified": sorted(modified),
        "deleted": sorted(deleted),
        "added": sorted(added),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Guard production source files against unintended modification during test generation."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_snap = sub.add_parser("snapshot", help="Record SHA-256 baseline of production source files.")
    p_snap.add_argument("--root", type=Path, default=Path("."), help="Repository root directory.")
    p_snap.add_argument(
        "--src",
        nargs="+",
        required=True,
        help="One or more production source directories/files relative to --root.",
    )
    p_snap.add_argument(
        "--exclude",
        nargs="*",
        default=[],
        help="Relative paths or glob patterns to exclude (e.g. `tests` `*.md` `.lth_snapshot.json`).",
    )
    p_snap.add_argument("--out", type=Path, required=True, help="Output JSON snapshot path.")

    p_ver = sub.add_parser("verify", help="Verify production source files match the saved snapshot.")
    p_ver.add_argument("--root", type=Path, default=Path("."), help="Repository root directory.")
    p_ver.add_argument("--snapshot", type=Path, required=True, help="Path to saved snapshot JSON.")
    p_ver.add_argument(
        "--exclude",
        nargs="*",
        default=[],
        help="Additional exclude patterns merged with those stored in the snapshot.",
    )
    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "snapshot":
            result = create_snapshot(args.root, args.src, args.out, exclude_patterns=args.exclude)
            print(
                json.dumps(
                    {
                        "ok": True,
                        "action": "snapshot",
                        "snapshot_path": args.out.resolve().as_posix(),
                        "file_count": result["file_count"],
                        "src_dirs": result["src_dirs"],
                        "exclude": result["exclude"],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return 0

        result = verify_snapshot(args.root, args.snapshot, extra_excludes=args.exclude)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["ok"] else 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
