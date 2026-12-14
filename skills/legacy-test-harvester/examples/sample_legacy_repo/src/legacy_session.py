"""Session manager for internal web gateway."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

_SESSION_STORE: Dict[str, Dict[str, Any]] = {}
_BLOCKED_USERS = {"banned_bot", "suspended_ops"}


def _audit_sink(event: Dict[str, Any]) -> None:  # pragma: no cover
    """External audit hook."""
    _ = event


def _resolve_ttl_seconds() -> int:
    raw = os.environ.get("LEGACY_SESSION_TTL_SEC", "1800").strip()
    ttl = int(raw)
    if ttl <= 0:
        return 60
    return ttl


def create_session(user_id: str, token: str) -> Dict[str, Any]:
    """Create and store a session in module-global `_SESSION_STORE`."""
    uid = user_id.strip()
    if not (1 <= len(uid) <= 32):
        raise ValueError("user_id length must be between 1 and 32")
    if uid in _BLOCKED_USERS:
        raise PermissionError(f"user {uid} is blocked")
    if not token or len(token) < 8:
        raise ValueError("token must be at least 8 characters")

    admin_prefix = os.environ.get("LEGACY_ADMIN_PREFIX", "adm_")
    role = "admin" if uid.startswith(admin_prefix) else "member"
    now = datetime.now(timezone.utc)
    ttl = _resolve_ttl_seconds()
    expires_at = now + timedelta(seconds=ttl)

    record: Dict[str, Any] = {
        "user_id": uid,
        "role": role,
        "created_at": now,
        "expires_at": expires_at,
    }
    _SESSION_STORE[token] = record
    _audit_sink({"event": "session_created", "user_id": uid, "role": role})
    return record


def get_active_session(token: str) -> Optional[Dict[str, Any]]:
    """Return active session record or None if missing/expired."""
    record = _SESSION_STORE.get(token)
    if record is None:
        return None
    now = datetime.now(timezone.utc)
    if now >= record["expires_at"]:
        del _SESSION_STORE[token]
        return None
    return record


def purge_expired_sessions() -> List[str]:
    """Remove all expired sessions from global store and return purged tokens."""
    now = datetime.now(timezone.utc)
    expired = [tok for tok, rec in _SESSION_STORE.items() if now >= rec["expires_at"]]
    for tok in expired:
        del _SESSION_STORE[tok]
    return sorted(expired)
