import hashlib
import hmac
import json

import pytest

SECRET = "webhook-test-secret"


def send(client, payload, event_id="evt_1", signature=None):
    body = json.dumps(payload).encode()
    signature = signature or hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        "/webhooks/razorpay",
        content=body,
        headers={"X-Razorpay-Signature": signature, "x-razorpay-event-id": event_id},
    )


def event(order_id, kind="payment.captured", **changes):
    entity = {
        "id": "pay_1",
        "order_id": order_id,
        "amount": 349900,
        "currency": "INR",
        "notes": [],  # Razorpay sends an empty list when there are no notes
    }
    return {"event": kind, "payload": {"payment": {"entity": entity | changes}}}


@pytest.fixture
def paid(client, world):
    transaction_id = world.start(client)
    order_id = world.execute(client, transaction_id).json()["order_id"]
    return transaction_id, order_id


def test_capture_is_recorded(client, world, paid):
    transaction_id, order_id = paid
    assert send(client, event(order_id)).json()["status"] == "processed"
    assert world.state(transaction_id) == "CAPTURED"


def test_duplicate_is_ignored(client, world, paid):
    transaction_id, order_id = paid
    send(client, event(order_id))
    assert send(client, event(order_id)).json() == {"status": "duplicate"}
    assert world.state(transaction_id) == "CAPTURED"


def test_capture_after_checkout_verification(client, world, paid):
    """Used to be refused, so a paid order never reached CAPTURED cleanly."""
    transaction_id, order_id = paid
    result = client.post(
        "/simulated/checkout",
        json={"transaction_id": transaction_id},
        headers=world.agent,
    ).json()
    client.post(
        "/transactions/verify-payment",
        json={"transaction_id": transaction_id} | result,
        headers=world.agent,
    )
    response = send(client, event(order_id, id=result["razorpay_payment_id"]))
    assert response.json()["state"] == "CAPTURED"


def test_bad_signature_is_refused(client, world, paid):
    transaction_id, order_id = paid
    assert send(client, event(order_id), signature="0" * 64).status_code == 400
    assert world.state(transaction_id) == "EXECUTING"


def test_non_ascii_signature_is_refused_not_a_crash(client, world, paid):
    response = client.post(
        "/webhooks/razorpay",
        content=b"{}",
        headers={"X-Razorpay-Signature": b"\xff\xfe", "x-razorpay-event-id": "e"},
    )
    assert response.status_code == 400


@pytest.mark.parametrize("change", [{"amount": 100}, {"currency": "USD"}])
def test_capture_that_does_not_match_needs_review(client, world, paid, change):
    transaction_id, order_id = paid
    send(client, event(order_id, **change))
    assert world.state(transaction_id) == "REVIEW"


def test_failed_attempt_keeps_the_hold(client, world, paid):
    """The customer can retry the same order, so the budget is still in use."""
    transaction_id, order_id = paid
    send(client, event(order_id, "payment.failed"))
    assert world.state(transaction_id) == "EXECUTING"
    assert world.inventory() == 4
    send(client, event(order_id, id="pay_2"), event_id="evt_2")
    assert world.state(transaction_id) == "CAPTURED"


def test_unknown_order_is_ignored(client, world):
    assert send(client, event("order_other")).json() == {"status": "ignored"}


def test_webhook_before_the_order_is_saved_can_be_retried(client, world, monkeypatch):
    from backend.payments.provider import ProviderUnknown, SimulatedProvider

    class TimesOut(SimulatedProvider):
        def create_order(self, **_):
            raise ProviderUnknown("timeout")

    monkeypatch.setattr("backend.main.get_provider", TimesOut)
    transaction_id = world.start(client)
    world.execute(client, transaction_id)
    early = event("order_early", notes={"transaction_id": transaction_id})
    assert send(client, early).status_code == 409
    assert send(client, early).status_code == 409  # not swallowed as a duplicate


@pytest.mark.parametrize("payload", [[], {}, "text", {"event": "x", "payload": []}])
def test_unexpected_payload_is_refused(client, payload):
    assert send(client, payload).status_code == 400
