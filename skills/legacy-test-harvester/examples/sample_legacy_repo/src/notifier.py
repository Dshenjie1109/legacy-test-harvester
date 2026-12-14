"""Legacy notification dispatcher with retry and fallback channel."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional


class DeliveryError(RuntimeError):
    """Permanent notification delivery error."""


class TransientDeliveryError(DeliveryError):
    """Temporary error eligible for retry."""


SenderFn = Callable[[str, str], None]


class NotificationDispatcher:
    """Dispatches messages via primary sender with retry and optional fallback."""

    def __init__(
        self,
        primary_sender: SenderFn,
        fallback_sender: Optional[SenderFn] = None,
        max_retries: int = 2,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        self.primary_sender = primary_sender
        self.fallback_sender = fallback_sender
        self.max_retries = max_retries

    def send(self, recipient: str, message: str) -> Dict[str, Any]:
        if not recipient or not recipient.strip():
            raise ValueError("recipient must be non-empty")
        if not message or not message.strip():
            raise ValueError("message must be non-empty")

        attempts = 0
        last_error = ""

        while attempts <= self.max_retries:
            attempts += 1
            try:
                self.primary_sender(recipient, message)
                return {
                    "delivered": True,
                    "channel": "primary",
                    "attempts": attempts,
                    "error": None,
                }
            except TransientDeliveryError as exc:
                last_error = str(exc)
            except DeliveryError as exc:
                last_error = str(exc)
                break

        if self.fallback_sender is not None:
            try:
                self.fallback_sender(recipient, message)
                return {
                    "delivered": True,
                    "channel": "fallback",
                    "attempts": attempts + 1,
                    "error": last_error,
                }
            except DeliveryError as exc:
                last_error = f"primary: {last_error}; fallback: {exc}"

        return {
            "delivered": False,
            "channel": None,
            "attempts": attempts,
            "error": last_error,
        }
