from datetime import UTC, datetime, timedelta

import pytest

from backend.auth.api_keys import Role
from backend.data.database import transaction
from backend.data.tables import api_keys

PROTECTED = [
    ("POST", "/agent/purchase"),
    ("POST", "/transactions/evaluate"),
    ("POST", "/transactions/start"),
    ("POST", "/transactions/revalidate"),
    ("POST", "/transactions/execute"),
    ("POST", "/transactions/verify-payment"),
    ("GET", "/transactions/txn_x"),
    ("POST", "/merchant/products/shoe_001/price"),
    ("POST", "/merchant/products/shoe_001/stock"),
    ("GET", "/admin/keys"),
    ("POST", "/admin/keys"),
    ("POST", "/admin/keys/x/revoke"),
    ("GET", "/admin/products"),
    ("POST", "/admin/products"),
    ("GET", "/admin/authorities"),
    ("POST", "/admin/authorities"),
    ("GET", "/admin/transactions"),
    ("POST", "/admin/authorities/auth_001/revoke"),
    ("GET", "/audit/authorities/auth_001"),
    ("POST", "/simulated/checkout"),
    ("GET", "/metrics"),
    ("GET", "/me"),
]
PUBLIC = {
    ("GET", "/"),
    ("GET", "/readyz"),
    ("POST", "/webhooks/razorpay"),  # authenticated by signature
}


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_no_key_is_refused(client, method, path):
    assert client.request(method, path, json={}).status_code == 401


def test_every_route_is_listed_as_protected_or_public(client):
    """A new route fails here until someone decides who may call it."""
    documented = {
        (method.upper(), path)
        for path, item in client.get("/openapi.json").json()["paths"].items()
        for method in item
    }
    assert len(documented) == len(PROTECTED) + len(PUBLIC)
    assert PUBLIC <= documented


@pytest.mark.parametrize(
    "header",
    ["Bearer nope", "Bearer ag_x_y", "Basic abc", "Bearer ag_1_2_3", "Bearer "],
)
def test_malformed_keys_are_refused(client, header):
    response = client.get("/metrics", headers={"Authorization": header})
    assert response.status_code == 401


def test_right_id_with_wrong_secret_is_refused(client, world):
    key = world.agent["Authorization"]
    tampered = key[:-1] + ("0" if key[-1] != "0" else "1")
    response = client.post(
        "/transactions/start",
        json=world.proposal(),
        headers={"Authorization": tampered},
    )
    assert response.status_code == 401


def test_secret_is_not_stored(world):
    secret = world.agent["Authorization"].split("_")[-1]
    with transaction() as connection:
        rows = connection.execute(api_keys.select()).all()
    assert all(secret not in str(row) for row in rows)


def test_expired_key_is_refused(client, world):
    past = datetime.now(UTC) - timedelta(seconds=1)
    headers = world.key({Role.AUDITOR}, expires_at=past)
    assert client.get("/metrics", headers=headers).status_code == 401


def test_revoked_key_stops_working(client, world):
    issued = client.post(
        "/admin/keys",
        json={"name": "temp", "roles": ["auditor"]},
        headers=world.admin,
    ).json()
    headers = {"Authorization": f"Bearer {issued['api_key']}"}
    assert client.get("/metrics", headers=headers).status_code == 200
    client.post(f"/admin/keys/{issued['key_id']}/revoke", headers=world.admin)
    assert client.get("/metrics", headers=headers).status_code == 401


@pytest.mark.parametrize("who", ["agent", "merchant", "auditor"])
@pytest.mark.parametrize("path", ["keys", "products", "authorities", "transactions"])
def test_only_an_admin_can_list_everything(client, world, who, path):
    reply = client.get(f"/admin/{path}", headers=getattr(world, who))
    assert reply.status_code == 403


def test_agent_cannot_change_prices_or_grant_itself_authority(client, world):
    price = client.post(
        "/merchant/products/shoe_001/price", json={"price": 1}, headers=world.agent
    )
    authority = client.post(
        "/admin/authorities",
        json={"agent_id": "agent_001", "product_id": "shoe_001", "max_amount": 10**6},
        headers=world.agent,
    )
    assert price.status_code == 403
    assert authority.status_code == 403


def test_agent_cannot_use_another_agents_authority(client, world):
    other = world.key({Role.AGENT}, agent_id="agent_002")
    transaction_id = world.start(client)
    calls = [
        ("/transactions/start", world.proposal()),
        ("/transactions/evaluate", world.proposal()),
        ("/transactions/execute", {"transaction_id": transaction_id}),
        ("/transactions/revalidate", {"transaction_id": transaction_id}),
    ]
    for path, body in calls:
        assert client.post(path, json=body, headers=other).status_code == 404, path
    for path in (
        f"/transactions/{transaction_id}",
        "/audit/authorities/auth_001",
    ):
        assert client.get(path, headers=other).status_code == 404, path
    assert world.state(transaction_id) == "AUTHORIZED"


def test_another_agents_records_look_like_missing_ones(client, world):
    """Different wording used to tell a caller which IDs exist."""
    other = world.key({Role.AGENT, Role.MERCHANT}, agent_id="a_2", merchant_id="m_2")
    transaction_id = world.start(client)
    pairs = [
        (f"/transactions/{transaction_id}", "/transactions/txn_missing", None),
        ("/audit/authorities/auth_001", "/audit/authorities/auth_missing", None),
        (
            "/merchant/products/shoe_001/price",
            "/merchant/products/shoe_missing/price",
            {"price": 1},
        ),
    ]
    for real, missing, body in pairs:
        method = "POST" if body else "GET"
        answers = [
            client.request(method, path, json=body, headers=other)
            for path in (real, missing)
        ]
        assert [a.status_code for a in answers] == [404, 404], real
        assert answers[0].json()["detail"] == answers[1].json()["detail"], real


def test_merchant_cannot_change_another_merchants_price(client, world):
    other = world.key({Role.MERCHANT}, merchant_id="merchant_002")
    response = client.post(
        "/merchant/products/shoe_001/price", json={"price": 1}, headers=other
    )
    assert response.status_code == 404


def test_scoped_key_needs_an_owner(client, world):
    response = client.post(
        "/admin/keys", json={"name": "x", "roles": ["agent"]}, headers=world.admin
    )
    assert response.status_code == 422
