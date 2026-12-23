# AgentGuard

Read README.md first. It has the design, the guarantees and the known limits.

## Commands

- Database: `docker compose up -d db`, then `docker compose exec db createdb -U agentguard agentguard_test` once
- Tests: `pytest` (real Postgres, never SQLite)
- Lint: `ruff check . && ruff format --check .`
- Frontend: `cd frontend && npm run lint && npm run build`
- New migration: `alembic revision --autogenerate -m "..."`, then read it before applying

## Rules that must not break

- The LLM never decides whether money moves. That is `guardrails/policy.py`, with no model calls.
- Lock rows in this order: authority, product, transaction, audit head.
- Never call the payment provider while a database transaction is open.
- An unclear provider answer keeps the budget held. Only a definite "no" releases it.
- Every state change goes through `repo.move_to`, and writes its audit event in the same transaction.
- A new route needs an entry in `tests/test_auth.py`.
- Reproduce a bug with a failing test before fixing it.
- Never put a number in the README that a script in this repo did not produce.

## Working with Sriyansh

He has to defend this code in interviews. After each change, write in `NOTES.md` what changed, why, one alternative that was rejected, and the questions an interviewer would ask, with good answers. Keep `NOTES.md` out of git.

## Next milestones

1. **MCP server.** Expose `propose_purchase`, `execute_purchase`, `get_transaction` and `read_audit` over MCP, using an agent key. Done when Claude Code can complete a purchase through it, and a test shows an agent key still cannot pass its limit that way.
2. **General policy.** Move from purchases only to any tool call: rules per tool with argument limits, rate limits, and a "needs human approval" result. Done when a second, non-payment tool is guarded with no change to the engine.
3. **Attack suite.** 50+ prompt-injection and limit-dodging attempts run against a real model. Report how many reached the policy layer and how many got past it, including failures.
4. **Expiry job.** Release holds on abandoned orders after checking the provider. Done when a late payment on an expired order ends in REVIEW.
5. **Tracing.** OpenTelemetry spans across API, database and provider.
