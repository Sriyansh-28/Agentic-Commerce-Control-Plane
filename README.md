# AgentGuard

**AI proposes. Deterministic systems control money.**

AgentGuard sits between an AI agent and a payment provider. The agent can suggest a purchase in plain language, but a rule-based check decides whether money may move, and it checks again right before payment.

Live demo: https://agentguard-ochre.vercel.app

## The problem

An agent that can pay can also pay the wrong amount, pay twice, or act on a price that changed a minute ago. A prompt telling it to be careful is not a control. AgentGuard gives the agent a limited *authority* (this merchant, this product, at most ₹4,000 in total, until this time) and enforces it outside the model.

## How a purchase works

```
"Buy size-9 running shoes under ₹4,000"
        │
        ▼
  LLM reads intent ──► rules match a product ──► proposal saved
        │
        ▼
  execute, step 1   one DB transaction: lock authority, product, purchase
                    re-check policy, hold budget and stock, mark EXECUTING
  execute, step 2   call Razorpay with no locks held
  execute, step 3   save the order, or release the hold
        │
        ▼
  checkout signature verified ──► webhook confirms capture
```

If the process dies between steps 1 and 3, the hold stays and `reconcile` finds out what happened. If Razorpay times out, the budget also stays held, because an order might exist.

## Guarantees, and the test for each

| Guarantee | Test |
|---|---|
| Parallel purchases cannot pass the authority's limit | `test_parallel_purchases_cannot_overspend` |
| Parallel purchases cannot oversell stock | `test_parallel_purchases_cannot_oversell` |
| One purchase creates at most one order, however often it is retried | `test_same_transaction_in_parallel_creates_one_order` |
| A price change after approval blocks payment | `test_price_change_after_approval_is_blocked_cleanly` |
| A forged checkout reply cannot cancel or complete a payment | `test_forged_checkout_cannot_change_the_transaction` |
| A webhook takes effect once, and a failed one can be retried | `test_duplicate_is_ignored`, `test_webhook_before_the_order_is_saved_can_be_retried` |
| Edited, removed or reordered audit events are detected | `test_tampering_is_found` |
| An agent cannot use another agent's authority or grant itself one | `test_auth.py` |
| A runaway key is limited in both the number and the size of its requests | `test_one_key_cannot_flood_the_database`, `test_oversized_text_is_refused_before_it_is_stored` |
| The public demo refuses to start with live Razorpay keys | `test_public_demo_refuses_live_payment_keys` |

## Run it

With Docker:

```bash
docker compose up --build          # API on :8000, Postgres on :5432
python scripts/smoke.py http://127.0.0.1:8000
cd frontend && npm ci && npm run dev   # UI on :5173
```

Tests need Postgres, because row locks are what most of them check:

```bash
pip install -r requirements-dev.txt
docker compose up -d db
docker compose exec db createdb -U agentguard agentguard_test
pytest
```

## Access control

Send `Authorization: Bearer <key>`. Only a hash of each key is stored. A key can make 60 requests a minute (`REQUESTS_PER_MINUTE`).

| Role | Can do |
|---|---|
| `admin` | Issue keys, create products, delegate and revoke authority |
| `agent` | Propose and execute under its own authorities |
| `merchant` | Change prices of its own products |
| `auditor` | Read and verify the audit log, read metrics |

Create the first admin with `python -m backend.cli create-admin --name you`. Visitors to the public demo each get a private sandbox and a key that expires after an hour.

## Use it from an AI agent (MCP)

`agentguard_mcp.py` gives an agent four tools: `propose_purchase`, `execute_purchase`, `get_transaction` and `read_audit`. It only forwards calls to the API, so there is one copy of the rules. It refuses any key that has more than the `agent` role.

```bash
pip install -r requirements-mcp.txt
claude mcp add agentguard --env AGENTGUARD_URL=http://127.0.0.1:8000 --env AGENTGUARD_API_KEY=<agent key> -- python /full/path/to/agentguard_mcp.py
```

To try it, call `POST /demo/session` and use its `agent_api_key`. Then give the agent the authority ID and product ID from the same reply. The tests are in `tests/test_mcp.py`.

## Deploy for free (Vercel + Neon)

1. Link the project with `vercel link`, then add the database:
   `vercel integration add neon --billing-plan free_v3 --meta region=iad1 --meta auth=false -e production -e preview --no-env-pull`.
   This sets `DATABASE_URL` (pooled) and `DATABASE_URL_UNPOOLED` (direct) in Vercel. `iad1` is where Vercel runs functions by default.
2. In Vercel, also set:
   `ENVIRONMENT=production`, `DATABASE_POOL=false`,
   `AUDIT_HMAC_KEY` (`python -c "import secrets; print(secrets.token_hex(32))"`),
   `DEMO_ENABLED=true`, `TRUSTED_PROXY_HOPS=1`, `PAYMENT_PROVIDER=simulated`.
3. From your machine, with `DATABASE_URL` set to the direct string, run `alembic upgrade head`.
4. Run `vercel deploy --prod`, then `python scripts/smoke.py https://<your-app>.vercel.app/api`.

Careful: `vercel env run` lets a local `.env` override the values from Vercel, so a command can end up using your local database without saying so.

For Razorpay test mode, set `PAYMENT_PROVIDER=razorpay` with its three keys, set `VITE_RAZORPAY_KEY_ID` for the frontend, and point a webhook for `payment.captured` and `payment.failed` at `/api/webhooks/razorpay`.

## Operations

```bash
python -m backend.cli reconcile      # resolve payments with an unknown outcome
python -m backend.cli verify-audit   # check every audit chain, exit 1 if broken
```

Logs are JSON with a request ID, which is also in every error reply. Prometheus metrics are at `/metrics`.

## Load test

`scripts/load_test.py`, 20 seconds per run, simulated payment provider. Each purchase is two API calls. The API (one process), Postgres and the load generator shared one laptop (Core i5-1035G1, 8 GB RAM, Windows 11), so treat these as a floor.

| Run | Purchases/s | p50 | p95 | Errors |
|---|---|---|---|---|
| 1 worker | 25.4 | 33 ms | 77 ms | 0 |
| 16 workers, separate authorities | 16.1 | 921 ms | 1357 ms | 0 |
| 16 workers, one shared authority | 18.1 | 863 ms | 1150 ms | 0 |

Repeat runs differ by about 10%. Sharing one authority is no slower than using separate ones, so the row lock is not the limit. More workers lower the throughput here, and the cause has not been traced yet.

## Known limits

- Someone with full database access could delete the newest audit events and roll the head back to match. Saving the head hash elsewhere and passing it as `expected_head` catches that.
- An order that is never paid keeps its budget and stock held. There is no expiry job yet.
- Revoking an authority stops new orders, but an order that already exists can still be paid.
- Refunds are not handled.
- Amounts are whole rupees.
- The catalogue parser only knows shoes.
- `reconcile` has to be run by hand or by a scheduler.
- `/metrics` counts one process, so on serverless hosts it is only a sample.
