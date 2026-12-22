import pytest
from pydantic import ValidationError

from backend.config import DEV_AUDIT_KEY, Settings


def session(client):
    body = client.post("/demo/session").json()
    return body, {"Authorization": f"Bearer {body['api_key']}"}


def test_demo_attack_path_end_to_end(client):
    demo, headers = session(client)
    product_id = demo["product"]["product_id"]
    proposed = client.post(
        "/agent/purchase",
        json={
            "request": "Buy size-9 running shoes under ₹4,000",
            "authority_id": demo["authority"]["authority_id"],
            "product_ids": [product_id],
        },
        headers=headers,
    ).json()
    assert proposed["state"] == "AUTHORIZED"

    client.post(
        f"/merchant/products/{product_id}/price", json={"price": 4799}, headers=headers
    )
    result = client.post(
        "/transactions/execute",
        json={"transaction_id": proposed["transaction_id"]},
        headers=headers,
    )
    assert result.status_code == 200
    assert result.json()["state"] == "BLOCKED"


def test_demo_visitors_are_isolated(client):
    first, _ = session(client)
    _, second_headers = session(client)
    response = client.post(
        f"/merchant/products/{first['product']['product_id']}/price",
        json={"price": 1},
        headers=second_headers,
    )
    assert response.status_code == 404


def test_demo_sessions_are_rate_limited(client):
    codes = [client.post("/demo/session").status_code for _ in range(21)]
    assert codes == [201] * 20 + [429]


def test_forwarded_header_cannot_dodge_the_limit(client):
    """Ignored unless the deployment says how many proxies it trusts."""
    codes = [
        client.post(
            "/demo/session", headers={"X-Forwarded-For": f"10.0.0.{n}"}
        ).status_code
        for n in range(21)
    ]
    assert codes[-1] == 429


def test_unreadable_request_gets_a_clear_error(client, world):
    response = client.post(
        "/agent/purchase",
        json={
            "request": "hello",
            "authority_id": "auth_001",
            "product_ids": ["shoe_001"],
        },
        headers=world.agent,
    )
    assert response.status_code == 400
    assert "category" in response.json()["detail"]


def test_admin_can_delegate_then_revoke(client, world):
    created = client.post(
        "/admin/authorities",
        json={"agent_id": "agent_001", "product_id": "shoe_001", "max_amount": 3600},
        headers=world.admin,
    ).json()
    body = world.proposal() | {"authority_id": created["authority_id"]}
    started = client.post("/transactions/start", json=body, headers=world.agent).json()
    assert started["state"] == "AUTHORIZED"

    client.post(
        f"/admin/authorities/{created['authority_id']}/revoke", headers=world.admin
    )
    result = world.execute(client, started["transaction_id"]).json()
    assert result["state"] == "BLOCKED"
    assert "revoked" in " ".join(result["reasons"])


def test_expired_authority_is_blocked(client, make_world):
    world = make_world(expires_in=-1)
    response = client.post(
        "/transactions/start", json=world.proposal(), headers=world.agent
    )
    assert response.json()["state"] == "BLOCKED"


def test_unstorable_values_are_a_client_error(client, world):
    huge = client.post(
        "/transactions/start",
        json=world.proposal(amount=10**30),
        headers=world.agent,
    )
    nul = client.get("/transactions/a%00b", headers=world.agent)
    assert huge.status_code < 500
    assert nul.status_code < 500


def test_internal_errors_do_not_leak(client, world, monkeypatch):
    def boom(*_):
        raise RuntimeError("secret detail")

    monkeypatch.setattr("backend.main.payments.execute", boom)
    response = world.execute(client, "txn")
    assert response.status_code == 500
    assert "secret detail" not in response.text
    assert response.headers["x-request-id"] == response.json()["request_id"]


def test_ready_and_metrics(client, world):
    assert client.get("/readyz").json() == {"status": "ready"}
    client.get("/transactions/some-id", headers=world.agent)
    metrics = client.get("/metrics", headers=world.auditor).text
    assert 'route="/transactions/{transaction_id}"' in metrics
    assert "some-id" not in metrics


def test_production_refuses_unsafe_settings():
    with pytest.raises(ValidationError, match="AUDIT_HMAC_KEY"):
        Settings(environment="production", audit_hmac_key=DEV_AUDIT_KEY, _env_file=None)
    with pytest.raises(ValidationError, match="RAZORPAY_KEY_ID"):
        Settings(payment_provider="razorpay", razorpay_key_id=None, _env_file=None)
