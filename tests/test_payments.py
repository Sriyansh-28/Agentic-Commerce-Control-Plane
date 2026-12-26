import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from backend.payments import provider as provider_module
from backend.payments.provider import (
    ProviderRejected,
    ProviderUnknown,
    SimulatedProvider,
)
from backend.services import payments


class StubProvider(SimulatedProvider):
    def __init__(self, error=None, existing=None, amount=None):
        self.error, self.existing, self.amount = error, existing, amount
        self.calls = 0
        self.lock = threading.Lock()

    def create_order(self, **kwargs):
        with self.lock:
            self.calls += 1
        if self.error:
            raise self.error
        order = super().create_order(**kwargs)
        return order | ({"amount": self.amount} if self.amount else {})

    def find_order(self, transaction_id):
        return self.existing


@pytest.fixture
def use_provider(monkeypatch):
    def install(stub):
        monkeypatch.setattr("backend.main.get_provider", lambda: stub)
        return stub

    provider_module.get_provider.cache_clear()
    return install


def change_price(client, world, price):
    response = client.post(
        "/merchant/products/shoe_001/price",
        json={"price": price},
        headers=world.merchant,
    )
    assert response.status_code == 200


# --- Bugs in the first version, each reproduced before it was fixed ----------


def test_price_change_after_approval_is_blocked_cleanly(client, world, use_provider):
    """Used to crash with a 500 because of a misspelled function name."""
    stub = use_provider(StubProvider())
    transaction_id = world.start(client)
    change_price(client, world, 4799)

    response = world.execute(client, transaction_id)

    assert response.status_code == 200
    assert response.json()["state"] == "BLOCKED"
    assert "price changed" in " ".join(response.json()["reasons"]).lower()
    assert stub.calls == 0
    assert world.state(transaction_id) == "BLOCKED"


def test_quantity_must_be_paid_for(client, world):
    """Five pairs for the price of one used to be authorized."""
    response = client.post(
        "/transactions/start", json=world.proposal(quantity=5), headers=world.agent
    )
    assert response.json()["state"] == "BLOCKED"


def test_one_authority_cannot_be_spent_repeatedly(client, world, use_provider):
    """Ten orders used to go through on a single ₹4,000 authority."""
    stub = use_provider(StubProvider())
    pending = [world.start(client) for _ in range(10)]
    states = [world.execute(client, t).json()["state"] for t in pending]
    assert states.count("EXECUTING") == 1
    assert states.count("BLOCKED") == 9
    assert stub.calls == 1


# --- Concurrency --------------------------------------------------------------


def test_parallel_purchases_cannot_overspend(client, make_world, use_provider):
    world = make_world(total_limit=3499 * 3, inventory=100)
    stub = use_provider(StubProvider())
    pending = [world.start(client) for _ in range(16)]
    with ThreadPoolExecutor(16) as pool:
        states = list(
            pool.map(lambda t: world.execute(client, t).json()["state"], pending)
        )
    assert states.count("EXECUTING") == 3
    assert stub.calls == 3
    assert world.inventory() == 97


def test_parallel_purchases_cannot_oversell(client, make_world, use_provider):
    world = make_world(total_limit=10**6, inventory=2)
    use_provider(StubProvider())
    pending = [world.start(client) for _ in range(12)]
    with ThreadPoolExecutor(12) as pool:
        states = list(
            pool.map(lambda t: world.execute(client, t).json()["state"], pending)
        )
    assert states.count("EXECUTING") == 2
    assert world.inventory() == 0


def test_same_transaction_in_parallel_creates_one_order(client, world, use_provider):
    stub = use_provider(StubProvider())
    transaction_id = world.start(client)
    with ThreadPoolExecutor(12) as pool:
        codes = list(
            pool.map(
                lambda _: world.execute(client, transaction_id).status_code, range(12)
            )
        )
    assert stub.calls == 1
    assert set(codes) <= {200, 409}
    assert world.inventory() == 4


def test_retrying_execute_returns_the_same_order(client, world, use_provider):
    stub = use_provider(StubProvider())
    transaction_id = world.start(client)
    first = world.execute(client, transaction_id).json()
    second = world.execute(client, transaction_id).json()
    assert first == second
    assert stub.calls == 1


# --- Provider failures --------------------------------------------------------


def test_rejected_order_releases_budget_and_stock(client, world, use_provider):
    use_provider(StubProvider(error=ProviderRejected("bad currency")))
    transaction_id = world.start(client)
    assert world.execute(client, transaction_id).status_code == 502
    assert world.state(transaction_id) == "FAILED"
    assert world.inventory() == 5

    use_provider(StubProvider())
    assert world.execute(client, world.start(client)).json()["state"] == "EXECUTING"


def test_timeout_keeps_the_budget_held(client, world, use_provider):
    use_provider(StubProvider(error=ProviderUnknown("timeout")))
    first, second = world.start(client), world.start(client)
    assert world.execute(client, first).json()["state"] == "PAYMENT_UNKNOWN"

    use_provider(StubProvider())
    assert world.execute(client, second).json()["state"] == "BLOCKED"


@pytest.mark.parametrize(
    ("existing", "state", "stock"),
    [
        ({"id": "order_9", "amount": 349900, "status": "created"}, "EXECUTING", 4),
        (None, "FAILED", 5),
        ({"id": "order_9", "amount": 1, "status": "created"}, "REVIEW", 4),
    ],
)
def test_reconcile_resolves_unknown_payments(
    client, world, use_provider, monkeypatch, existing, state, stock
):
    use_provider(StubProvider(error=ProviderUnknown("timeout")))
    transaction_id = world.start(client)
    world.execute(client, transaction_id)

    assert payments.reconcile(StubProvider(existing=existing)) == {}  # too recent
    monkeypatch.setattr(payments, "RECONCILE_AFTER", timedelta(0))
    result = payments.reconcile(StubProvider(existing=existing))

    assert result == {transaction_id: state}
    assert world.inventory() == stock


def test_reconcile_recovers_a_crash_before_the_order_was_saved(
    client, world, use_provider, monkeypatch
):
    use_provider(StubProvider(error=SystemError("process died")))
    transaction_id = world.start(client)
    assert world.execute(client, transaction_id).status_code == 500
    assert world.state(transaction_id) == "EXECUTING"

    monkeypatch.setattr(payments, "RECONCILE_AFTER", timedelta(0))
    payments.reconcile(StubProvider(existing=None))
    assert world.state(transaction_id) == "FAILED"
    assert world.inventory() == 5


def test_order_for_the_wrong_amount_needs_review(client, world, use_provider):
    use_provider(StubProvider(amount=100))
    response = world.execute(client, world.start(client))
    assert response.json()["state"] == "REVIEW"


# --- Checkout verification ----------------------------------------------------


def checkout(client, world, transaction_id):
    return client.post(
        "/simulated/checkout",
        json={"transaction_id": transaction_id},
        headers=world.agent,
    ).json()


def verify(client, world, transaction_id, result):
    return client.post(
        "/transactions/verify-payment",
        json={"transaction_id": transaction_id} | result,
        headers=world.agent,
    )


def test_genuine_checkout_is_verified_once(client, world):
    transaction_id = world.start(client)
    world.execute(client, transaction_id)
    result = checkout(client, world, transaction_id)
    for _ in range(2):
        response = verify(client, world, transaction_id, result)
        assert response.status_code == 200
        assert response.json()["state"] == "PAYMENT_VERIFIED"


@pytest.mark.parametrize("field", ["razorpay_signature", "razorpay_order_id"])
def test_forged_checkout_cannot_change_the_transaction(client, world, field):
    transaction_id = world.start(client)
    world.execute(client, transaction_id)
    result = checkout(client, world, transaction_id)

    forged = verify(client, world, transaction_id, result | {field: "forged"})
    assert forged.status_code == 400
    assert world.state(transaction_id) == "EXECUTING"
    assert verify(client, world, transaction_id, result).status_code == 200
