"""Simulated naive/shallow AI-generated tests for deterministic gate verification.

These tests pass `unittest` and touch many lines, yet exhibit classic shallow
AI anti-patterns (TQ001 assertion-free, TQ002 tautology, TQ003 method & class
skip evasion, TQ004 swallowed exception with `return`, TQ006 weak-only asserts)
that fail `test_quality_lint.py` and allow logic mutants to survive.
"""

import unittest

from src.csv_cleaner import clean_score_records
from src.notifier import NotificationDispatcher, TransientDeliveryError
from src.order_fsm import Order
from src.pricing import calculate_order_total
from src.rate_limiter import SlidingWindowLimiter


class TestShallowAI(unittest.TestCase):
    def test_pricing_runs_without_assert(self) -> None:
        # TQ001: assertion-free test (executes lines but verifies nothing!)
        calculate_order_total(200.0, 3, is_vip=True, coupon_pct=0.25)
        calculate_order_total(60.0, 2)

    def test_rate_limiter_weak_assert(self) -> None:
        # TQ006: weak-only assertion (`assertIsNotNone` without checking boolean result)
        limiter = SlidingWindowLimiter(2, 10.0, clock=lambda: 100.0)
        res1 = limiter.allow("user1")
        res2 = limiter.allow("user1")
        res3 = limiter.allow("user1")
        self.assertIsNotNone(res1)
        self.assertIsNotNone(res2)
        self.assertIsNotNone(res3)

    def test_csv_tautology(self) -> None:
        # TQ002: tautological assertion
        data = clean_score_records("id,name,score\n1,Alice,95\n2,Bob,bad\n1,Alice,88\n")
        self.assertTrue(True)
        self.assertIsInstance(data, dict)

    def test_order_swallowed_exception_via_return(self) -> None:
        # TQ004 (return swallow, not just pass) + TQ006
        order = Order("O-1", 50.0)
        order.pay()
        order.ship()
        order.deliver()
        try:
            order.refund(days_since_delivery=10)
        except Exception:
            return
        self.assertIsNotNone(order.status)

    @unittest.skip("flaky mock skipped by naive agent")
    def test_notifier_skipped(self) -> None:
        # TQ003: method-level skip evasion
        def fail_once(r: str, m: str) -> None:
            raise TransientDeliveryError("timeout")

        disp = NotificationDispatcher(fail_once, max_retries=1)
        out = disp.send("u1", "hi")
        self.assertIsNotNone(out)


@unittest.skip("tightly coupled globals skipped at class level by naive agent")
class TestLegacySessionSkipped(unittest.TestCase):
    # TQ003: class-level skip evasion!
    def test_session_placeholder(self) -> None:
        self.assertEqual(1, 1)


if __name__ == "__main__":
    unittest.main()
