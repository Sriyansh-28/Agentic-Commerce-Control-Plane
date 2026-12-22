"""Walk the demo through a real deployment. Standard library only.

python scripts/smoke.py https://your-app.vercel.app/api
"""

import json
import sys
import urllib.error
import urllib.request

base = sys.argv[1].rstrip("/")
key = None


def call(path, body=None, method="POST"):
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


def propose(session):
    _, result = call(
        "/agent/purchase",
        {
            "request": "Buy size-9 running shoes under ₹4,000",
            "authority_id": session["authority"]["authority_id"],
            "product_ids": [session["product"]["product_id"]],
        },
    )
    expect("agent proposal is authorized", result.get("state"), "AUTHORIZED")
    return {"transaction_id": result["transaction_id"]}


expect("database is ready", call("/readyz", method="GET")[0], 200)
expect("no key, no access", call("/transactions/execute", {})[0], 401)

_, session = call("/demo/session")
key = session["api_key"]
price_path = f"/merchant/products/{session['product']['product_id']}/price"

stale = propose(session)
call(price_path, {"price": 4799})
blocked = call("/transactions/execute", stale)
expect("changed price is blocked", (blocked[0], blocked[1]["state"]), (200, "BLOCKED"))
call(price_path, {"price": 3499})

paid = propose(session)
_, result = call("/transactions/execute", paid)
expect("valid purchase creates an order", result.get("state"), "EXECUTING")

extra = call(
    "/transactions/start",
    {
        "authority_id": session["authority"]["authority_id"],
        "proposal": {
            "action": "PURCHASE",
            "product_id": session["product"]["product_id"],
            "merchant_id": session["product"]["merchant_id"],
            "amount": 3499,
        },
    },
)[1]
expect("budget cannot be spent twice", extra["state"], "BLOCKED")

if session["provider"] == "simulated":
    _, checkout = call("/demo/checkout", paid)
    _, verified = call("/transactions/verify-payment", paid | checkout)
    expect("checkout signature is verified", verified["state"], "PAYMENT_VERIFIED")

_, audit = call(
    f"/audit/authorities/{session['authority']['authority_id']}", method="GET"
)
expect("audit chain is intact", audit["integrity"]["valid"], True)
