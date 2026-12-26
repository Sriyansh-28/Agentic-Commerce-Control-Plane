"""What the owner's screen needs: lists, stock, and the simulated checkout."""

import pytest

from backend.auth.api_keys import Role
from backend.config import get_settings


def test_owner_sees_products_limits_and_purchases(client, world):
    bought = world.start(client)
    world.start(client)  # approved but never paid, so it holds no budget
    world.execute(client, bought)

    products = client.get("/admin/products", headers=world.admin).json()
    assert [(p["product_id"], p["inventory"]) for p in products] == [("shoe_001", 4)]

    limits = client.get("/admin/authorities", headers=world.admin).json()
    assert len(limits) == 1
    assert limits[0]["authority_id"] == "auth_001"
    assert limits[0]["product_name"] == "Running Shoes"
    assert limits[0]["spent"] == 3499
    assert limits[0]["total_limit"] == 4000

    purchases = client.get("/admin/transactions", headers=world.admin).json()
    assert [p["state"] for p in purchases] == ["AUTHORIZED", "EXECUTING"]  # new first
    assert purchases[1]["transaction_id"] == bought


def test_a_limit_nobody_used_shows_nothing_spent(client, world):
    limits = client.get("/admin/authorities", headers=world.admin).json()
    assert limits[0]["spent"] == 0


def test_key_list_never_shows_a_secret(client, world):
    reply = client.get("/admin/keys", headers=world.admin)
    assert {tuple(k["roles"]) for k in reply.json()} == {
        ("admin",),
        ("agent",),
        ("auditor",),
        ("merchant",),
    }
    assert "secret" not in reply.text
    for headers in (world.agent, world.admin):
        assert headers["Authorization"].split("_")[-1] not in reply.text


def test_stock_can_be_refilled(client, make_world):
    world = make_world(inventory=0)
    blocked = client.post(
        "/transactions/start", json=world.proposal(), headers=world.agent
    )
    assert blocked.json()["state"] == "BLOCKED"

    reply = client.post(
        "/merchant/products/shoe_001/stock",
        json={"inventory": 3},
        headers=world.merchant,
    )
    assert reply.json() == {"product_id": "shoe_001", "inventory": 3}
    world.start(client)


@pytest.mark.parametrize("inventory", [-1, 3_000_000_000, 1.5])
def test_impossible_stock_is_refused(client, world, inventory):
    reply = client.post(
        "/merchant/products/shoe_001/stock",
        json={"inventory": inventory},
        headers=world.merchant,
    )
    assert reply.status_code == 422


def test_only_the_products_merchant_can_change_its_stock(client, world):
    path = "/merchant/products/shoe_001/stock"
    other = world.key({Role.MERCHANT}, merchant_id="merchant_002")
    body = {"inventory": 1}
    assert client.post(path, json=body, headers=other).status_code == 404
    assert client.post(path, json=body, headers=world.agent).status_code == 403


def test_changed_price_is_blocked_from_request_to_payment(client, world):
    proposed = client.post(
        "/agent/purchase",
        json={
            "request": "Buy size-9 running shoes under ₹4,000",
            "authority_id": "auth_001",
            "product_ids": ["shoe_001"],
        },
        headers=world.agent,
    ).json()
    assert proposed["state"] == "AUTHORIZED"
    client.post(
        "/merchant/products/shoe_001/price",
        json={"price": 3999.5},
        headers=world.merchant,
    )
    assert world.execute(client, proposed["transaction_id"]).json()["state"] == (
        "BLOCKED"
    )


def test_simulated_checkout_does_not_exist_with_a_real_provider(
    client, world, monkeypatch
):
    transaction_id = world.start(client)
    world.execute(client, transaction_id)
    monkeypatch.setattr("backend.main.get_provider", lambda: object())
    reply = client.post(
        "/simulated/checkout",
        json={"transaction_id": transaction_id},
        headers=world.agent,
    )
    assert reply.status_code == 404


def test_nobody_gets_in_without_a_key(client):
    """The old public demo handed a key to anyone who asked."""
    assert client.post("/demo/session").status_code == 404
    assert not hasattr(get_settings(), "demo_enabled")


def test_owner_can_see_whether_payments_are_real(client, world):
    me = client.get("/me", headers=world.admin).json()
    assert me["payment_provider"] == "simulated"
