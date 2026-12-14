"""Legacy e-commerce order finite state machine."""

from __future__ import annotations

from typing import Dict, Set


class InvalidTransitionError(ValueError):
    """Raised when an order attempts an illegal state transition."""


ALLOWED_TRANSITIONS: Dict[str, Set[str]] = {
    "CREATED": {"PAID", "CANCELLED"},
    "PAID": {"SHIPPED", "CANCELLED", "REFUNDED"},
    "SHIPPED": {"DELIVERED"},
    "DELIVERED": {"REFUNDED"},
    "CANCELLED": set(),
    "REFUNDED": set(),
}


class Order:
    """Order lifecycle state machine with refund window rules."""

    def __init__(self, order_id: str, amount: float) -> None:
        if not order_id or not order_id.strip():
            raise ValueError("order_id must be non-empty")
        if amount <= 0:
            raise ValueError("amount must be positive")
        self.order_id = order_id.strip()
        self.amount = amount
        self.status = "CREATED"
        self.history = ["CREATED"]

    def _transition(self, target: str) -> None:
        if target not in ALLOWED_TRANSITIONS.get(self.status, set()):
            raise InvalidTransitionError(f"Cannot transition from {self.status} to {target}")
        self.status = target
        self.history.append(target)

    def pay(self) -> None:
        self._transition("PAID")

    def ship(self) -> None:
        self._transition("SHIPPED")

    def deliver(self) -> None:
        self._transition("DELIVERED")

    def cancel(self) -> bool:
        """Cancel order; returns False idempotently if already cancelled."""
        if self.status == "CANCELLED":
            return False
        self._transition("CANCELLED")
        return True

    def refund(self, days_since_delivery: int = 0) -> None:
        if days_since_delivery < 0:
            raise ValueError("days_since_delivery must be non-negative")
        if self.status == "DELIVERED" and days_since_delivery > 7:
            raise InvalidTransitionError("Refund window expired (max 7 days)")
        self._transition("REFUNDED")
