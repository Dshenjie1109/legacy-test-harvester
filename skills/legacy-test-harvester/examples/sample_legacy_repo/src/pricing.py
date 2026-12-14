"""Legacy tiered pricing and discount calculator."""

from __future__ import annotations

MAX_DISCOUNT_RATE = 0.40


def calculate_discount_rate(subtotal: float, is_vip: bool = False, coupon_pct: float = 0.0) -> float:
    """Compute combined discount rate capped at 40%."""
    if subtotal < 0:
        raise ValueError("subtotal must be non-negative")
    if coupon_pct < 0 or coupon_pct > 0.30:
        raise ValueError("coupon_pct must be between 0.0 and 0.30")

    if subtotal >= 500.0:
        tier_rate = 0.15
    elif subtotal >= 100.0:
        tier_rate = 0.10
    else:
        tier_rate = 0.0

    vip_bonus = 0.05 if is_vip and subtotal > 0 else 0.0
    combined = tier_rate + vip_bonus + coupon_pct
    if combined > MAX_DISCOUNT_RATE:
        return MAX_DISCOUNT_RATE
    return round(combined, 4)


def calculate_order_total(
    unit_price: float,
    quantity: int,
    is_vip: bool = False,
    coupon_pct: float = 0.0,
    tax_rate: float = 0.08,
) -> float:
    """Compute final order total after tiered discounts and tax."""
    if unit_price < 0:
        raise ValueError("unit_price must be non-negative")
    if quantity < 0:
        raise ValueError("quantity must be non-negative")
    if tax_rate < 0 or tax_rate > 0.50:
        raise ValueError("tax_rate must be between 0.0 and 0.50")

    if quantity == 0:
        return 0.0

    subtotal = unit_price * quantity
    discount_rate = calculate_discount_rate(subtotal, is_vip=is_vip, coupon_pct=coupon_pct)
    discounted = subtotal * (1.0 - discount_rate)
    total = discounted * (1.0 + tax_rate)
    return round(total, 2)
