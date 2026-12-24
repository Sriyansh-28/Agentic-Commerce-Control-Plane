"""Closed-loop load test of the full purchase path.

python scripts/load_test.py http://127.0.0.1:8000 --workers 16 --seconds 20

Each iteration proposes a purchase and executes it: two HTTP calls. Every
worker has its own authority, which is the normal case. --shared makes all
workers fight over one authority's row lock, which is the worst case.

Needs DATABASE_URL, because it creates its own keys and products directly.
Use a throwaway database, and the simulated payment provider. Start the API with
REQUESTS_PER_MINUTE=100000000, or the per-key limit is all this measures.
"""

import argparse
import statistics
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx

from backend.auth.api_keys import Role, create_key
from backend.data import repository as repo
from backend.data.database import transaction
from backend.guardrails.schemas import ActionType, AuthorityEnvelope, MerchantProduct


def make_agent() -> dict:
    tag = uuid.uuid4().hex[:12]
    with transaction() as connection:
        product = MerchantProduct(
            product_id=f"load_{tag}",
            merchant_id=f"load_{tag}",
            name="Load test",
            category="shoes",
            price=1,
            inventory=2_000_000_000,
        )
        authority = AuthorityEnvelope(
            authority_id=f"load_{tag}",
            agent_id=f"load_{tag}",
            allowed_action=ActionType.PURCHASE,
            merchant_id=product.merchant_id,
            product_id=product.product_id,
            max_amount=1,
            total_limit=2_000_000_000,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        repo.add_product(connection, product)
        repo.add_authority(connection, authority)
        _, key = create_key(
            connection, name="load", roles={Role.AGENT}, agent_id=authority.agent_id
        )
    return {
        "headers": {"Authorization": f"Bearer {key}"},
        "body": {
            "authority_id": authority.authority_id,
            "proposal": {
                "action": "PURCHASE",
                "product_id": product.product_id,
                "merchant_id": product.merchant_id,
                "amount": 1,
            },
        },
    }


def worker(base, agent, stop_at, timings, errors):
    with httpx.Client(base_url=base, headers=agent["headers"], timeout=30) as client:
        while time.perf_counter() < stop_at:
            started = time.perf_counter()
            reply = client.post("/transactions/start", json=agent["body"])
            done = client.post(
                "/transactions/execute",
                json={"transaction_id": reply.json().get("transaction_id", "")},
            )
            if done.status_code == 200 and done.json()["state"] == "EXECUTING":
                timings.append(time.perf_counter() - started)
            else:
                errors.append(done.text[:200])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--seconds", type=int, default=20)
    parser.add_argument("--shared", action="store_true")
    args = parser.parse_args()

    one = make_agent()
    agents = [one if args.shared else make_agent() for _ in range(args.workers)]
    timings, errors = [], []
    started = time.perf_counter()
    threads = [
        threading.Thread(
            target=worker, args=(args.base, a, started + args.seconds, timings, errors)
        )
        for a in agents
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.perf_counter() - started

    cuts = statistics.quantiles(timings, n=100)
    print(
        f"workers={args.workers} shared={args.shared} "
        f"purchases={len(timings)} errors={len(errors)} "
        f"rate={len(timings) / elapsed:.1f}/s "
        f"p50={cuts[49] * 1000:.0f}ms p95={cuts[94] * 1000:.0f}ms "
        f"p99={cuts[98] * 1000:.0f}ms"
    )
    if errors:
        print("first error:", errors[0])


if __name__ == "__main__":
    main()
