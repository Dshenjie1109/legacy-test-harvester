"""Harvested high-rigor tests for `src/pricing.py` following legacy-test-harvester."""

import unittest

from src.pricing import MAX_DISCOUNT_RATE, calculate_discount_rate, calculate_order_total


class TestPricingHarvested(unittest.TestCase):
    def test_discount_rate_exact_tier_boundaries(self) -> None:
        # Below 100, exact 100, below 500, exact 500 -> kills >= vs > mutants
        self.assertEqual(calculate_discount_rate(0.0), 0.0)
        self.assertEqual(calculate_discount_rate(99.99), 0.0)
        self.assertEqual(calculate_discount_rate(100.0), 0.10)
        self.assertEqual(calculate_discount_rate(499.99), 0.10)
        self.assertEqual(calculate_discount_rate(500.0), 0.15)

    def test_vip_bonus_and_zero_subtotal_edge(self) -> None:
        # VIP gets no bonus on zero subtotal; gets +5% when subtotal > 0
        self.assertEqual(calculate_discount_rate(0.0, is_vip=True), 0.0)
        self.assertEqual(calculate_discount_rate(50.0, is_vip=True), 0.05)
        self.assertEqual(calculate_discount_rate(100.0, is_vip=True), 0.15)

    def test_coupon_stacking_and_cap_boundary(self) -> None:
        # Exact 0.40 vs above 0.40 cap -> kills > vs >= and cap return mutants
        self.assertEqual(calculate_discount_rate(500.0, is_vip=True, coupon_pct=0.20), 0.40)
        self.assertEqual(calculate_discount_rate(500.0, is_vip=True, coupon_pct=0.30), MAX_DISCOUNT_RATE)
        self.assertEqual(calculate_discount_rate(10.0, coupon_pct=0.0), 0.0)
        self.assertEqual(calculate_discount_rate(10.0, coupon_pct=0.30), 0.30)

    def test_discount_rate_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "subtotal"):
            calculate_discount_rate(-0.01)
        with self.assertRaisesRegex(ValueError, "coupon_pct"):
            calculate_discount_rate(100.0, coupon_pct=-0.01)
        with self.assertRaisesRegex(ValueError, "coupon_pct"):
            calculate_discount_rate(100.0, coupon_pct=0.31)

    def test_order_total_calculations_and_tax_boundaries(self) -> None:
        # 50 * 2 = 100 -> 10% off = 90 -> +8% tax = 97.20
        self.assertEqual(calculate_order_total(50.0, 2), 97.2)
        # Zero tax rate boundary
        self.assertEqual(calculate_order_total(100.0, 5, is_vip=True, coupon_pct=0.10, tax_rate=0.0), 350.0)
        # Max tax rate boundary (0.50)
        self.assertEqual(calculate_order_total(20.0, 2, tax_rate=0.50), 60.0)
        # Zero unit price
        self.assertEqual(calculate_order_total(0.0, 3), 0.0)

    def test_order_total_zero_quantity_characterization(self) -> None:
        # [SUSPECTED_PROD_BUG]: quantity == 0 returns 0.0 early before validating coupon_pct
        self.assertEqual(calculate_order_total(50.0, 0), 0.0)
        self.assertEqual(calculate_order_total(50.0, 0, coupon_pct=0.99), 0.0)

    def test_order_total_invalid_inputs(self) -> None:
        with self.assertRaisesRegex(ValueError, "unit_price"):
            calculate_order_total(-1.0, 1)
        with self.assertRaisesRegex(ValueError, "quantity"):
            calculate_order_total(10.0, -1)
        with self.assertRaisesRegex(ValueError, "tax_rate"):
            calculate_order_total(10.0, 1, tax_rate=-0.01)
        with self.assertRaisesRegex(ValueError, "tax_rate"):
            calculate_order_total(10.0, 1, tax_rate=0.51)


if __name__ == "__main__":
    unittest.main()
