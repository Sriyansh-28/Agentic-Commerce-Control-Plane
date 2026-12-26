# AgentGuard

**AI proposes. Deterministic systems control money.**

AgentGuard sits between an AI agent and a payment provider. The agent can suggest a purchase in plain language, but a rule-based check decides whether money may move, and it checks again right before payment.

It runs at https://agentguard-ochre.vercel.app. The app is private to its owner, so visitors see the sign-in page. To try it, [run your own](#run-it).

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
| Amounts are exact to the paisa, from ₹1 to ₹1 crore | `tests/test_amounts.py` |
| Nobody gets a key without the owner | `test_nobody_gets_in_without_a_key` |

## Run it

With Docker:

```bash
docker compose up --build          # API on :8000, Postgres on :5432
docker compose exec api python -m backend.cli create-admin --name you
cd frontend && npm ci && npm run dev   # UI on :5173
```

The second command prints your owner key, once. Sign in with it, add a product, then add a limit for an agent. Payments are simulated until you set up Razorpay.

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
| `admin` | The owner. Everything below, plus keys, products and limits |
| `agent` | Propose and execute under its own authorities |
| `merchant` | Change the price and stock of its own products |
| `auditor` | Read and verify the audit log, read metrics |

The first admin key comes from `python -m backend.cli create-admin --name you`. The web app keeps it only until you close the tab.

## Use it from an AI agent (MCP)

`agentguard_mcp.py` gives an agent four tools: `propose_purchase`, `execute_purchase`, `get_transaction` and `read_audit`. It only forwards calls to the API, so there is one copy of the rules. It refuses any key that has more than the `agent` role.

```bash
pip install -r requirements-mcp.txt
claude mcp add agentguard --env AGENTGUARD_URL=http://127.0.0.1:8000 --env AGENTGUARD_API_KEY=<agent key> -- python /full/path/to/agentguard_mcp.py
```

Create the agent key in the web app, under **Agent keys**. The IDs the agent needs are there too. The tests are in `tests/test_mcp.py`.

## Deploy for free (Vercel + Neon)

1. Link the project with `vercel link`, then add the database:
   `vercel integration add neon --billing-plan free_v3 --meta region=iad1 --meta auth=false -e production -e preview --no-env-pull`.
   This sets `DATABASE_URL` (pooled) and `DATABASE_URL_UNPOOLED` (direct) in Vercel. `iad1` is where Vercel runs functions by default.
2. In Vercel, also set:
   `ENVIRONMENT=production`, `DATABASE_POOL=false`,
   `AUDIT_HMAC_KEY` (`python -c "import secrets; print(secrets.token_hex(32))"`),
   `PAYMENT_PROVIDER=simulated`.
3. From your machine, with `DATABASE_URL` set to the direct string, run `alembic upgrade head`, then `python -m backend.cli create-admin --name you`.
4. Run `vercel deploy --prod`, then `python scripts/smoke.py https://<your-app>.vercel.app/api`. With your owner key in `AGENTGUARD_ADMIN_KEY` it also makes a test purchase.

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
| 1 worker | 33.8 | 27 ms | 37 ms | 0 |
| 16 workers, separate authorities | 38.5 | 401 ms | 538 ms | 0 |
| 16 workers, one shared authority | 45.6 | 349 ms | 445 ms | 0 |

Measured on 26 December 2026. Two days earlier the same laptop gave 25.4, 16.1 and 18.1, so read these as a rough size, not a benchmark. The cause of that gap has not been traced. Both times, sharing one authority was no slower than using separate ones, so the row lock is not the limit.

## Known limits

- Someone with full database access could delete the newest audit events and roll the head back to match. Saving the head hash elsewhere and passing it as `expected_head` catches that.
- An order that is never paid keeps its budget and stock held. There is no expiry job yet.
- Revoking an authority stops new orders, but an order that already exists can still be paid.
- Refunds are not handled.
- One purchase can be at most ₹1 crore. Razorpay may set a lower limit for your account.
- Only rupees.
- Without `GEMINI_API_KEY`, a request has to use a word from the product's name or category.
- The web app shows the newest 200 products, limits and keys, and the newest 100 purchases. Products cannot be deleted.
- `reconcile` has to be run by hand or by a scheduler.
- `/metrics` counts one process, so on serverless hosts it is only a sample.
