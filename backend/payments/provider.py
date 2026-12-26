"""The only code that talks to a payment provider.

The important distinction is between "the provider said no" (safe to release
the budget) and "we did not get a clear answer" (an order may exist, so the
budget has to stay held until reconciliation).
"""

import hashlib
import hmac
from decimal import Decimal
from functools import lru_cache
from typing import Protocol

import razorpay
from razorpay.errors import BadRequestError

from backend.config import get_settings
from backend.guardrails.schemas import to_paise


class ProviderRejected(Exception):
    """The provider definitely did not create the order."""


class ProviderUnknown(Exception):
    """No clear answer. The order may or may not exist."""


class PaymentProvider(Protocol):
    name: str

    def create_order(
        self, *, amount: Decimal, currency: str, transaction_id: str
    ) -> dict:
        """Create an order. `amount` is in rupees; returns {id, amount in paise}."""

    def find_order(self, transaction_id: str) -> dict | None: ...

    def checkout_signature_is_valid(
        self, order_id: str, payment_id: str, signature: str
    ) -> bool: ...


def signature_matches(secret: str, message: bytes, signature: str) -> bool:
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


class RazorpayProvider:
    name = "razorpay"

    def __init__(self, key_id: str, key_secret: str, timeout: float):
        self._secret = key_secret
        self._timeout = timeout
        self._client = razorpay.Client(auth=(key_id, key_secret))

    def create_order(
        self, *, amount: Decimal, currency: str, transaction_id: str
    ) -> dict:
        try:
            order = self._client.order.create(
                data={
                    "amount": to_paise(amount),
                    "currency": currency,
                    "receipt": transaction_id,
                    "notes": {"transaction_id": transaction_id},
                },
                timeout=self._timeout,
            )
        except BadRequestError as exc:
            raise ProviderRejected(str(exc)) from exc
        except Exception as exc:
            # Timeouts, 5xx and unreadable replies all leave the outcome open.
            raise ProviderUnknown(type(exc).__name__) from exc
        return {"id": order["id"], "amount": order["amount"], "status": order["status"]}

    def find_order(self, transaction_id: str) -> dict | None:
        try:
            result = self._client.order.all(
                {"receipt": transaction_id}, timeout=self._timeout
            )
        except Exception as exc:
            raise ProviderUnknown(type(exc).__name__) from exc
        for order in result.get("items", []):
            if order.get("receipt") == transaction_id:
                return {
                    "id": order["id"],
                    "amount": order["amount"],
                    "status": order["status"],
                }
        return None

    def checkout_signature_is_valid(
        self, order_id: str, payment_id: str, signature: str
    ) -> bool:
        return signature_matches(
            self._secret, f"{order_id}|{payment_id}".encode(), signature
        )


class SimulatedProvider:
    """No network and no money. Used by the public demo, tests and load tests."""

    name = "simulated"
    secret = "simulated-provider-secret"  # noqa: S105  protects nothing

    def create_order(
        self, *, amount: Decimal, currency: str, transaction_id: str
    ) -> dict:
        return {
            "id": f"order_sim_{transaction_id.removeprefix('txn_')}",
            "amount": to_paise(amount),
            "status": "created",
        }

    def find_order(self, transaction_id: str) -> dict | None:
        return None  # create_order cannot fail here, so nothing is ever lost

    def sign_checkout(self, order_id: str, payment_id: str) -> str:
        return hmac.new(
            self.secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256
        ).hexdigest()

    def checkout_signature_is_valid(
        self, order_id: str, payment_id: str, signature: str
    ) -> bool:
        return signature_matches(
            self.secret, f"{order_id}|{payment_id}".encode(), signature
        )


@lru_cache
def get_provider() -> PaymentProvider:
    settings = get_settings()
    if settings.payment_provider == "razorpay":
        return RazorpayProvider(
            settings.razorpay_key_id,
            settings.razorpay_key_secret.get_secret_value(),
            settings.payment_timeout_seconds,
        )
    return SimulatedProvider()
