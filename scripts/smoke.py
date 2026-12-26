"""Check a real deployment. Standard library only.

    python scripts/smoke.py https://your-app.vercel.app/api

Without a key it checks that the app is up and lets nobody in. With an owner key
in AGENTGUARD_ADMIN_KEY it also buys something. That needs simulated payments. It
adds a product called "Smoke test", then revokes the limit and key it used.
"""

import json
import os
import secrets
import sys
import urllib.error
import urllib.request

base = sys.argv[1].rstrip("/")


def call(path, body=None, method="POST", key=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data, headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:  # noqa: S310
            return reply.status, json.load(reply)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def expect(label, actual, wanted):
    if actual != wanted:
        sys.exit(f"FAIL  {label}: got {actual!r}, wanted {wanted!r}")
    print(f"ok    {label}")


expect("database is ready", call("/readyz", method="GET")[0], 200)
expect("no key, no purchase", call("/transactions/execute", {})[0], 401)
expect("no key, no list", call("/admin/products", method="GET")[0], 401)
expect("nobody is handed a key", call("/demo/session")[0], 404)

owner = os.environ.get("AGENTGUARD_ADMIN_KEY")
if not owner:
    print("skip  buying something: AGENTGUARD_ADMIN_KEY is not set")
    sys.exit()

status, me = call("/me", method="GET", key=owner)
expect("the owner key works", (status, me.get("roles")), (200, ["admin"]))
expect("payments are simulated", me["payment_provider"], "simulated")

tag = secrets.token_hex(4)
product_id = f"smoke_{tag}"
status, _ = call(
    "/admin/products",
    {
        "product_id": product_id,
        "merchant_id": "smoke",
        "name": "Smoke test",
        "category": "test",
        "price": 499.5,
        "inventory": 5,
    },
    key=owner,
)
expect("owner adds a product", status, 201)
_, limit = call(
    "/admin/authorities",
    {"agent_id": f"smoke_{tag}", "product_id": product_id, "max_amount": 750.75},
    key=owner,
)
authority_id = limit["authority_id"]
_, issued = call(
    "/admin/keys",
    {
        "name": "smoke",
        "roles": ["agent"],
        "agent_id": f"smoke_{tag}",
        "valid_days": 1,
    },
    key=owner,
)
agent = issued["api_key"]
price_path = f"/merchant/products/{product_id}/price"


def propose():
    _, result = call(
        "/agent/purchase",
        {
            "request": "Buy the smoke test under ₹600",
            "authority_id": authority_id,
            "product_ids": [product_id],
        },
        key=agent,
    )
    expect("agent proposal is authorized", result.get("state"), "AUTHORIZED")
    return {"transaction_id": result["transaction_id"]}


try:
    expect("agent cannot set prices", call(price_path, {"price": 1}, key=agent)[0], 403)

    stale = propose()
    call(price_path, {"price": 500}, key=owner)
    _, blocked = call("/transactions/execute", stale, key=agent)
    expect("changed price is blocked", blocked.get("state"), "BLOCKED")
    call(price_path, {"price": 499.5}, key=owner)

    paid = propose()
    _, order = call("/transactions/execute", paid, key=agent)
    expect(
        "order is for the exact paise",
        (order.get("state"), order.get("amount")),
        ("EXECUTING", 49950),
    )
    _, extra = call(
        "/transactions/start",
        {
            "authority_id": authority_id,
            "proposal": {
                "action": "PURCHASE",
                "product_id": product_id,
                "merchant_id": "smoke",
                "amount": 499.5,
            },
        },
        key=agent,
    )
    expect("budget cannot be spent twice", extra.get("state"), "BLOCKED")

    _, checkout = call("/simulated/checkout", paid, key=agent)
    _, verified = call("/transactions/verify-payment", paid | checkout, key=agent)
    expect("checkout is verified", verified.get("state"), "PAYMENT_VERIFIED")

    _, audit = call(f"/audit/authorities/{authority_id}", method="GET", key=agent)
    expect("audit chain is intact", audit["integrity"]["valid"], True)
finally:
    call(f"/admin/authorities/{authority_id}/revoke", key=owner)
    call(f"/admin/keys/{issued['key_id']}/revoke", key=owner)
    call(f"/merchant/products/{product_id}/stock", {"inventory": 0}, key=owner)
expect("a revoked key is refused", call("/me", method="GET", key=agent)[0], 401)
