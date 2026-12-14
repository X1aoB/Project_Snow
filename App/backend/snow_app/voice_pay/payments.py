"""Offline fake gateway and a Stripe test webhook adapter. No payment network client is installed."""
from __future__ import annotations

import hashlib
import hmac
import json
import time

from .pricing import LedgerError, integer


def _event_hash(channel, event_id):
    if not isinstance(event_id, str) or not 1 <= len(event_id) <= 200:
        raise LedgerError("invalid_payment_event")
    return hashlib.sha256((channel + ":" + event_id).encode()).hexdigest()


def _signature(secret, body):
    return hmac.new(secret, body, hashlib.sha256).hexdigest()


class FakePayments:
    def __init__(self, ledger, secret: bytes):
        if not isinstance(secret, bytes) or len(secret) < 16:
            raise LedgerError("weak_callback_secret")
        self.ledger = ledger
        self._secret = secret

    def pay(self, code, order_id):
        order = self.ledger.get_order(code, order_id)
        if order["channel"] != "fake":
            raise LedgerError("invalid_payment_channel")
        body = json.dumps(
            {
                "event": "paid-" + order_id,
                "order": order_id,
                "gross_micro": order["gross_micro"],
                "currency": "CNY",
                "state": "paid",
                "gateway": "fake",
            },
            sort_keys=True,
        ).encode()
        return self.callback(body, _signature(self._secret, body))

    def callback(self, body: bytes, signature: str):
        if (
            not isinstance(signature, str)
            or not signature.isascii()
            or len(body) > 4096
            or not hmac.compare_digest(signature, _signature(self._secret, body))
        ):
            raise LedgerError("invalid_callback_signature")
        try:
            data = json.loads(body)
            if data["currency"] != "CNY" or data["gateway"] != "fake" or data["state"] != "paid":
                raise LedgerError("invalid_payment_event")
            return self.ledger.credit_verified(
                "fake", data["order"], _event_hash("fake", data["event"]), data["gross_micro"]
            )
        except (KeyError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
            raise LedgerError("invalid_payment_event") from None

    def refund(self, code, order_id, refund_id, amount_micro):
        # The only route in this gateway is the original fake payment. A database rollback
        # rolls back the simulated refund and the local account adjustment together.
        return self.ledger.refund_fake(code, order_id, refund_id, amount_micro)


class StripeTestWebhook:
    """Only a signed, paid, test-mode Checkout event can credit an existing stripe_test order.

    This is an integration seam for a future test checkout, never a real-money endpoint.
    """

    def __init__(self, ledger, test_key: str, webhook_secret: bytes, *, clock=time.time):
        if (
            not isinstance(test_key, str)
            or not test_key.startswith("sk_test_")
            or not isinstance(webhook_secret, bytes)
            or not webhook_secret.startswith(b"whsec_")
        ):
            raise LedgerError("stripe_test_credentials_required")
        self.ledger = ledger
        self._secret = webhook_secret
        self.clock = clock

    def callback(self, body: bytes, stripe_signature: str):
        if len(body) > 64 * 1024 or not isinstance(stripe_signature, str) or len(stripe_signature) > 2048:
            raise LedgerError("invalid_callback_signature")
        parts = [part.split("=", 1) for part in stripe_signature.split(",")]
        timestamps = [p[1] for p in parts if len(p) == 2 and p[0] == "t"]
        signatures = [p[1] for p in parts if len(p) == 2 and p[0] == "v1" and p[1].isascii()]
        if len(timestamps) != 1 or not timestamps[0].isascii() or not timestamps[0].isdigit():
            raise LedgerError("invalid_callback_signature")
        timestamp = timestamps[0]
        expected = _signature(self._secret, timestamp.encode() + b"." + body)
        if abs(int(self.clock()) - int(timestamp)) > 300 or not any(
            hmac.compare_digest(expected, v) for v in signatures
        ):
            raise LedgerError("invalid_callback_signature")
        try:
            event = json.loads(body)
            obj = event["data"]["object"]
            if (
                event["livemode"] is not False
                or obj["livemode"] is not False
                or obj["mode"] != "payment"
                or obj["object"] != "checkout.session"
                or obj["currency"] != "cny"
                or obj["payment_status"] != "paid"
                or event["type"]
                not in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}
            ):
                raise LedgerError("invalid_payment_event")
            amount = integer(obj["amount_total"], minimum=1, maximum=2 * 10**11) * 10000
            return self.ledger.credit_verified(
                "stripe_test", obj["client_reference_id"], _event_hash("stripe_test", event["id"]), amount
            )
        except (TypeError, KeyError, json.JSONDecodeError, UnicodeDecodeError):
            raise LedgerError("invalid_payment_event") from None
