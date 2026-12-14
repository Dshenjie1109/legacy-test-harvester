"""Harvested high-rigor tests for tightly-coupled non-DI `src/legacy_session.py`.

Demonstrates isolating module-level mutable globals, `os.environ`, hardcoded
`datetime.now(timezone.utc)`, and external `_audit_sink` WITHOUT editing
production source code and keeping patch count <= 3 per test (zero TQ005).
"""

import os
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from unittest.mock import patch

import src.legacy_session as legacy_session


class _FrozenDateTime(datetime):
    current: datetime = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):  # type: ignore[override]
        return cls.current if tz is not None else cls.current.replace(tzinfo=None)


class TestLegacySessionHarvested(unittest.TestCase):
    def setUp(self) -> None:
        legacy_session._SESSION_STORE.clear()
        self.addCleanup(legacy_session._SESSION_STORE.clear)
        _FrozenDateTime.current = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.events: List[Dict[str, Any]] = []

        dt_patcher = patch.object(legacy_session, "datetime", _FrozenDateTime)
        sink_patcher = patch.object(legacy_session, "_audit_sink", side_effect=self.events.append)
        dt_patcher.start()
        sink_patcher.start()
        self.addCleanup(dt_patcher.stop)
        self.addCleanup(sink_patcher.stop)

    def test_create_session_boundaries_roles_and_audit_event(self) -> None:
        # Exact length boundaries: 1 char and 32 chars (kills chained 1 <= len <= 32 mutants)
        with patch.dict(os.environ, {"LEGACY_SESSION_TTL_SEC": "120", "LEGACY_ADMIN_PREFIX": "root_"}, clear=False):
            rec_min = legacy_session.create_session("a", "tok_1234")  # exact len 8 token
            self.assertEqual(rec_min["user_id"], "a")
            self.assertEqual(rec_min["role"], "member")
            self.assertEqual(rec_min["expires_at"], _FrozenDateTime.current + timedelta(seconds=120))

            max_uid = "root_" + "x" * 27  # exact length 32
            self.assertEqual(len(max_uid), 32)
            rec_admin = legacy_session.create_session(f"  {max_uid}  ", "tok_admin_99")
            self.assertEqual(rec_admin["user_id"], max_uid)
            self.assertEqual(rec_admin["role"], "admin")

        self.assertEqual(
            self.events,
            [
                {"event": "session_created", "user_id": "a", "role": "member"},
                {"event": "session_created", "user_id": max_uid, "role": "admin"},
            ],
        )

    def test_create_session_validation_and_blocked_users(self) -> None:
        with self.assertRaisesRegex(ValueError, "between 1 and 32"):
            legacy_session.create_session("   ", "tok_1234")
        with self.assertRaisesRegex(ValueError, "between 1 and 32"):
            legacy_session.create_session("u" * 33, "tok_1234")
        with self.assertRaisesRegex(PermissionError, "blocked"):
            legacy_session.create_session("banned_bot", "tok_1234")
        with self.assertRaisesRegex(ValueError, "at least 8"):
            legacy_session.create_session("alice", "1234567")
        with self.assertRaisesRegex(ValueError, "at least 8"):
            legacy_session.create_session("alice", "")

    def test_negative_or_zero_ttl_characterization(self) -> None:
        # [SUSPECTED_PROD_BUG]: TTL <= 0 silently falls back to 60s instead of raising ValueError
        with patch.dict(os.environ, {"LEGACY_SESSION_TTL_SEC": "0"}, clear=False):
            rec0 = legacy_session.create_session("alice", "tok_zero_ttl")
            self.assertEqual(rec0["expires_at"], _FrozenDateTime.current + timedelta(seconds=60))

        with patch.dict(os.environ, {"LEGACY_SESSION_TTL_SEC": "-10"}, clear=False):
            rec_neg = legacy_session.create_session("bob", "tok_neg_ttl_")
            self.assertEqual(rec_neg["expires_at"], _FrozenDateTime.current + timedelta(seconds=60))

        # Positive boundary TTL = 1 second stays 1 second (kills <= vs < mutant)
        with patch.dict(os.environ, {"LEGACY_SESSION_TTL_SEC": "1"}, clear=False):
            rec1 = legacy_session.create_session("carol", "tok_one_sec_")
            self.assertEqual(rec1["expires_at"], _FrozenDateTime.current + timedelta(seconds=1))

    def test_get_active_session_exact_expiry_and_purge(self) -> None:
        self.assertIsNone(legacy_session.get_active_session("nonexistent"))

        with patch.dict(os.environ, {"LEGACY_SESSION_TTL_SEC": "10"}, clear=False):
            legacy_session.create_session("u1", "tok_short_1")
        with patch.dict(os.environ, {"LEGACY_SESSION_TTL_SEC": "30"}, clear=False):
            legacy_session.create_session("u2", "tok_long_02")

        # 9s elapsed: both still active (now < expires_at)
        _FrozenDateTime.current += timedelta(seconds=9)
        active1 = legacy_session.get_active_session("tok_short_1")
        self.assertIsNotNone(active1)
        assert active1 is not None
        self.assertEqual(active1["user_id"], "u1")

        # Exactly 10s elapsed: tok_short_1 expires on exact boundary (kills >= vs >)
        _FrozenDateTime.current += timedelta(seconds=1)
        self.assertIsNone(legacy_session.get_active_session("tok_short_1"))
        self.assertNotIn("tok_short_1", legacy_session._SESSION_STORE)

        # Create another short token and advance to test purge_expired_sessions
        with patch.dict(os.environ, {"LEGACY_SESSION_TTL_SEC": "5"}, clear=False):
            legacy_session.create_session("u3", "tok_batch_b")
            legacy_session.create_session("u4", "tok_batch_a")

        _FrozenDateTime.current += timedelta(seconds=5)
        purged = legacy_session.purge_expired_sessions()
        self.assertEqual(purged, ["tok_batch_a", "tok_batch_b"])
        self.assertIn("tok_long_02", legacy_session._SESSION_STORE)
        self.assertEqual(len(legacy_session._SESSION_STORE), 1)


if __name__ == "__main__":
    unittest.main()
