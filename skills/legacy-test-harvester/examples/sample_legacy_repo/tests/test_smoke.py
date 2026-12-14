"""Minimal baseline smoke tests simulating an under-tested legacy repository."""

import unittest

from src.csv_cleaner import clean_score_records
from src.order_fsm import Order
from src.pricing import calculate_order_total


class TestLegacySmoke(unittest.TestCase):
    def test_basic_order_total(self) -> None:
        total = calculate_order_total(50.0, 1)
        self.assertAlmostEqual(total, 54.0, places=2)

    def test_basic_order_pay(self) -> None:
        order = Order("ORD-1", 120.0)
        order.pay()
        self.assertEqual(order.status, "PAID")

    def test_basic_csv_clean(self) -> None:
        res = clean_score_records("id,name,score\n1,Alice,80\n")
        self.assertEqual(res["valid_count"], 1)


if __name__ == "__main__":
    unittest.main()
