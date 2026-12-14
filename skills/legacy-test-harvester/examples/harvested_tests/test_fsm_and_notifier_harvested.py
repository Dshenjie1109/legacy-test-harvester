"""Harvested high-rigor tests for `src/order_fsm.py` and `src/notifier.py`."""

import unittest
from typing import List

from src.notifier import DeliveryError, NotificationDispatcher, TransientDeliveryError
from src.order_fsm import InvalidTransitionError, Order


class TestOrderFsmHarvested(unittest.TestCase):
    def test_init_validation(self) -> None:
        with self.assertRaisesRegex(ValueError, "order_id"):
            Order("", 10.0)
        with self.assertRaisesRegex(ValueError, "order_id"):
            Order("   ", 10.0)
        with self.assertRaisesRegex(ValueError, "amount"):
            Order("ORD-1", 0.0)
        with self.assertRaisesRegex(ValueError, "amount"):
            Order("ORD-1", -15.0)

        order = Order("  ORD-9  ", 25.0)
        self.assertEqual(order.order_id, "ORD-9")
        self.assertEqual(order.status, "CREATED")
        self.assertEqual(order.history, ["CREATED"])

    def test_full_happy_lifecycle_and_refund_window_boundaries(self) -> None:
        order = Order("ORD-2", 99.0)
        order.pay()
        order.ship()
        order.deliver()
        # Exact boundary: 7 days is allowed (kills > vs >= mutant)
        order.refund(days_since_delivery=7)
        self.assertEqual(order.status, "REFUNDED")
        self.assertEqual(order.history, ["CREATED", "PAID", "SHIPPED", "DELIVERED", "REFUNDED"])

        # Expired boundary: 8 days is rejected
        expired = Order("ORD-3", 50.0)
        expired.pay()
        expired.ship()
        expired.deliver()
        with self.assertRaisesRegex(InvalidTransitionError, "expired"):
            expired.refund(days_since_delivery=8)
        self.assertEqual(expired.status, "DELIVERED")

        # Negative days rejected
        with self.assertRaisesRegex(ValueError, "non-negative"):
            expired.refund(days_since_delivery=-1)

    def test_cancel_idempotency_and_illegal_transitions(self) -> None:
        order = Order("ORD-4", 40.0)
        self.assertTrue(order.cancel())
        self.assertEqual(order.status, "CANCELLED")
        # Second cancel returns False idempotently
        self.assertFalse(order.cancel())
        self.assertEqual(order.history, ["CREATED", "CANCELLED"])

        # Cannot pay a cancelled order
        with self.assertRaises(InvalidTransitionError):
            order.pay()

        # Cannot skip PAID to SHIPPED
        fresh = Order("ORD-5", 10.0)
        with self.assertRaises(InvalidTransitionError):
            fresh.ship()

        # Refund from PAID is allowed even if days_since_delivery > 7 (not yet delivered)
        paid = Order("ORD-6", 30.0)
        paid.pay()
        paid.refund(days_since_delivery=10)
        self.assertEqual(paid.status, "REFUNDED")


class TestNotifierHarvested(unittest.TestCase):
    def test_init_and_input_validation(self) -> None:
        with self.assertRaisesRegex(ValueError, "max_retries"):
            NotificationDispatcher(lambda r, m: None, max_retries=-1)

        disp = NotificationDispatcher(lambda r, m: None, max_retries=0)
        with self.assertRaisesRegex(ValueError, "recipient"):
            disp.send("  ", "hello")
        with self.assertRaisesRegex(ValueError, "message"):
            disp.send("alice@example.com", "   ")

    def test_primary_immediate_success_and_retry_recovery(self) -> None:
        calls: List[str] = []

        def flaky_primary(recipient: str, message: str) -> None:
            calls.append(f"{recipient}:{message}")
            if len(calls) < 3:
                raise TransientDeliveryError("temp network blip")

        # max_retries=2 -> up to 3 total attempts -> succeeds on 3rd attempt (kills <= vs <)
        disp = NotificationDispatcher(flaky_primary, max_retries=2)
        res = disp.send("user@test.com", "otp=1234")
        self.assertEqual(
            res,
            {"delivered": True, "channel": "primary", "attempts": 3, "error": None},
        )
        self.assertEqual(len(calls), 3)

    def test_permanent_error_skips_retries_and_uses_fallback(self) -> None:
        primary_calls = [0]
        fallback_calls = [0]

        def permanent_fail(r: str, m: str) -> None:
            primary_calls[0] += 1
            raise DeliveryError("invalid recipient")

        def ok_fallback(r: str, m: str) -> None:
            fallback_calls[0] += 1

        disp = NotificationDispatcher(permanent_fail, fallback_sender=ok_fallback, max_retries=3)
        res = disp.send("bob", "alert")
        self.assertEqual(primary_calls[0], 1)
        self.assertEqual(fallback_calls[0], 1)
        self.assertEqual(
            res,
            {"delivered": True, "channel": "fallback", "attempts": 2, "error": "invalid recipient"},
        )

    def test_both_channels_fail_and_no_fallback_exhausted(self) -> None:
        def always_transient(r: str, m: str) -> None:
            raise TransientDeliveryError("503")

        def fallback_fail(r: str, m: str) -> None:
            raise DeliveryError("sms down")

        disp = NotificationDispatcher(always_transient, fallback_sender=fallback_fail, max_retries=1)
        res = disp.send("bob", "alert")
        self.assertEqual(res["delivered"], False)
        self.assertIsNone(res["channel"])
        self.assertEqual(res["attempts"], 2)
        self.assertEqual(res["error"], "primary: 503; fallback: sms down")

        no_fb = NotificationDispatcher(always_transient, fallback_sender=None, max_retries=0)
        res2 = no_fb.send("bob", "alert")
        self.assertEqual(
            res2,
            {"delivered": False, "channel": None, "attempts": 1, "error": "503"},
        )


if __name__ == "__main__":
    unittest.main()
