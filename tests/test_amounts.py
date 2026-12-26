"""Any amount from ₹1 to ₹1 crore, to the paisa, end to end."""

import json
from decimal import Decimal

import pytest
from sqlalchemy import text

from backend.agent.intent_parser import parse_user_intent
from backend.data.database import transaction

AMOUNTS = [1, 1.01, 499.5, 999.99, 3499, 123456.78, 9999999.99, 10_000_000]


def set_up(client, world, price, limit, total=None, name="Desk Lamp"):
    """A product and a limit made through the admin API, like a real owner."""
    product = {
        "product_id": f"p_{price}_{limit}",
        "merchant_id": "shop",
        "name": name,
        "category": "lamps",
        "price": price,
        "inventory": 5,
    }
    reply = client.post("/admin/products", json=product, headers=world.admin)
    assert reply.status_code == 201, reply.text
    body = {
        "agent_id": "agent_001",
        "product_id": product["product_id"],
        "max_amount": limit,
    }
    if total:
        body["total_limit"] = total
    reply = client.post("/admin/authorities", json=body, headers=world.admin)
    assert reply.status_code == 201, reply.text
    return {
        "authority_id": reply.json()["authority_id"],
        "proposal": {
            "action": "PURCHASE",
            "product_id": product["product_id"],
            "merchant_id": "shop",
            "amount": price,
        },
    }


@pytest.mark.parametrize("amount", AMOUNTS)
def test_any_amount_can_be_bought(client, world, amount):
    body = set_up(client, world, amount, amount)
    started = client.post("/transactions/start", json=body, headers=world.agent).json()
    assert started["state"] == "AUTHORIZED", started
    assert started["authorized_price"] == amount

    order = world.execute(client, started["transaction_id"]).json()
    assert order["state"] == "EXECUTING"
    # The provider is asked for whole paise. A float would turn 999.99 into 99998.
    assert order["amount"] == round(amount * 100)
    assert isinstance(order["amount"], int)

    trail = client.get(
        f"/audit/authorities/{body['authority_id']}", headers=world.admin
    ).json()
    assert trail["integrity"]["valid"]
    assert trail["events"][1]["details"]["proposal"]["amount"] == amount


def test_one_paisa_over_the_limit_is_blocked(client, world):
    body = set_up(client, world, 500.01, 500)
    result = client.post("/transactions/start", json=body, headers=world.agent).json()
    assert result["state"] == "BLOCKED"
    assert "₹500.01 exceeds authorized maximum ₹500." in result["reasons"][0]


def test_paise_add_up_exactly(client, world):
    """0.1 + 0.2 is more than 0.3 in floats. Three at 33.10 must fit in 99.30."""
    body = set_up(client, world, 33.1, 33.1, total=99.3)
    states = []
    for _ in range(4):
        started = client.post(
            "/transactions/start", json=body, headers=world.agent
        ).json()
        states.append(started["state"])
        if started["state"] == "AUTHORIZED":
            world.execute(client, started["transaction_id"])
    assert states == ["AUTHORIZED"] * 3 + ["BLOCKED"]


@pytest.mark.parametrize("amount", [0, 0.99, -1, 10.001, 10_000_000.01, 1e30, "NaN"])
def test_amounts_that_cannot_be_charged_are_refused(client, world, amount):
    price = client.post(
        "/merchant/products/shoe_001/price",
        json={"price": amount},
        headers=world.merchant,
    )
    assert price.status_code == 422
    limit = client.post(
        "/admin/authorities",
        json={
            "agent_id": "agent_001",
            "product_id": "shoe_001",
            "max_amount": amount,
        },
        headers=world.admin,
    )
    assert limit.status_code == 422


def test_whole_amounts_still_look_the_same(client, world):
    """Old clients and old audit events use plain whole numbers."""
    reply = client.post(
        "/merchant/products/shoe_001/price",
        json={"price": 4799},
        headers=world.merchant,
    )
    assert '"current_price":4799,' in reply.text
    with transaction() as connection:
        details = connection.execute(
            text("SELECT details::text FROM audit_events WHERE event_type = :type"),
            {"type": "PRICE_CHANGED"},
        ).scalar_one()
    assert json.loads(details)["new_price"] == 4799
    assert "4799.0" not in details


@pytest.mark.parametrize(
    ("words", "rupees"),
    [
        ("under ₹499.50", "499.5"),
        ("under 1.5k", "1500"),
        ("under 2 lakh", "200000"),
        ("below ₹1.25 lakhs", "125000"),
        ("max 1 crore", "10000000"),
        ("under Rs. 750", "750"),
        ("under INR 750", "750"),
        ("up to 5 thousand", "5000"),
        ("less than ₹2,00,000", "200000"),
        ("within 900", "900"),
        ("under ₹600 for kids", "600"),
        ("under 199.999", "199.99"),
        ("under " + "9" * 300, "1000000000000"),
    ],
)
def test_budget_wording(words, rupees):
    assert parse_user_intent(f"Buy shoes {words}").max_amount == Decimal(rupees)
