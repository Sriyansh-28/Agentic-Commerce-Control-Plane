"""Everything that moves money, or records that it moved.

Execution runs in three steps so that no database lock is held during the
network call, and a crash at any point leaves something we can recover from:

    1. In one DB transaction: lock, re-check policy, hold budget and stock,
       mark EXECUTING, commit.
    2. Call the provider.
    3. In a second DB transaction: save the order, or release the hold.

If the process dies between 1 and 3, the hold stays and reconcile() resolves it.
"""

import json
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.auth.api_keys import Principal
from backend.data import repository as repo
from backend.data.database import transaction as db_transaction
from backend.data.tables import transactions, webhook_events
from backend.errors import AgentGuardError, Conflict, PaymentRejected
from backend.guardrails.policy import evaluate_transaction
from backend.guardrails.schemas import (
    AuthorityEnvelope,
    MerchantProduct,
    PolicyDecision,
    Transaction,
    to_paise,
)
from backend.guardrails.transaction import TransactionState as S
from backend.ledger.audit_log import record_event
from backend.payments.provider import (
    PaymentProvider,
    ProviderRejected,
    ProviderUnknown,
    signature_matches,
)
from backend.services.purchases import authority_stream

logger = logging.getLogger(__name__)

# Longer than the provider timeout, so a call in progress is never reconciled.
RECONCILE_AFTER = timedelta(minutes=2)


def _lock(
    connection: Connection, transaction_id: str
) -> tuple[AuthorityEnvelope, MerchantProduct, Transaction]:
    """Lock the three rows a payment touches, always in the same order."""
    unlocked = repo.get_transaction(connection, transaction_id)
    authority = repo.get_authority(connection, unlocked.authority_id, lock=True)
    product = repo.get_product(connection, unlocked.proposal.product_id, lock=True)
    return (
        authority,
        product,
        repo.get_transaction(connection, transaction_id, lock=True),
    )


def _audit(
    connection: Connection, tx: Transaction, event_type: str, actor: str, **details
) -> None:
    record_event(
        connection,
        stream=authority_stream(tx.authority_id),
        event_type=event_type,
        actor=actor,
        transaction_id=tx.transaction_id,
        details=details,
    )


def _fail_and_release(
    connection: Connection, tx: Transaction, actor: str, reason: str
) -> Transaction:
    tx = repo.move_to(connection, tx, S.FAILED)
    repo.change_inventory(connection, tx.proposal.product_id, tx.proposal.quantity)
    _audit(connection, tx, "PAYMENT_FAILED", actor, reason=reason)
    return tx


def _save_order(
    connection: Connection, tx: Transaction, order: dict, actor: str
) -> Transaction:
    if order["amount"] != to_paise(tx.proposal.amount):
        tx = repo.move_to(connection, tx, S.REVIEW, razorpay_order_id=order["id"])
        _audit(connection, tx, "ORDER_AMOUNT_MISMATCH", actor, order=order)
        return tx
    if tx.state == S.PAYMENT_UNKNOWN.value:
        tx = repo.move_to(connection, tx, S.EXECUTING, razorpay_order_id=order["id"])
    else:
        connection.execute(
            update(transactions)
            .where(transactions.c.transaction_id == tx.transaction_id)
            .values(razorpay_order_id=order["id"], updated_at=func.now())
        )
        tx = repo.get_transaction(connection, tx.transaction_id)
    _audit(connection, tx, "ORDER_CREATED", actor, order_id=order["id"])
    return tx


def _order_response(tx: Transaction, provider: PaymentProvider) -> dict:
    return {
        "transaction_id": tx.transaction_id,
        "state": tx.state,
        "order_id": tx.razorpay_order_id,
        "amount": to_paise(tx.proposal.amount),
        "currency": tx.proposal.currency,
        "provider": provider.name,
        "message": "Payment order created. Checkout can now be opened.",
    }


def execute(
    principal: Principal, transaction_id: str, provider: PaymentProvider
) -> dict:
    # Step 1: decide, and hold the budget and stock.
    with db_transaction() as connection:
        authority, product, tx = _lock(connection, transaction_id)
        principal.must_own_agent(authority.agent_id)

        if tx.state == S.EXECUTING.value and tx.razorpay_order_id:
            return _order_response(tx, provider)  # safe retry, same order
        if tx.state != S.AUTHORIZED.value:
            raise Conflict(f"Transaction is {tx.state}, not AUTHORIZED.")

        result = evaluate_transaction(
            tx.proposal,
            authority,
            product,
            repo.spent_under(connection, authority.authority_id),
        )
        if result.decision != PolicyDecision.ALLOW:
            tx = repo.move_to(connection, tx, S.BLOCKED)
            _audit(
                connection,
                tx,
                "EXECUTION_BLOCKED",
                principal.key_id,
                reasons=result.reasons,
            )
            return {
                "transaction_id": tx.transaction_id,
                "state": tx.state,
                "decision": result.decision,
                "reasons": result.reasons,
                "authorized_price": tx.proposal.amount,
                "current_price": product.price,
                "currency": product.currency,
                "message": (
                    "Final server-side check blocked payment. "
                    "The payment provider was not called."
                ),
            }

        repo.change_inventory(connection, product.product_id, -tx.proposal.quantity)
        tx = repo.move_to(connection, tx, S.EXECUTING)
        _audit(
            connection,
            tx,
            "EXECUTION_STARTED",
            principal.key_id,
            amount=tx.proposal.amount,
        )

    # Step 2: no locks held here.
    order: dict | None = None
    rejected: str | None = None
    try:
        order = provider.create_order(
            amount=tx.proposal.amount,
            currency=tx.proposal.currency,
            transaction_id=tx.transaction_id,
        )
    except ProviderRejected as exc:
        rejected = str(exc)
    except ProviderUnknown as exc:
        logger.error(
            "payment_outcome_unknown",
            extra={"transaction_id": transaction_id, "error_type": str(exc)},
        )

    # Step 3: record what happened.
    with db_transaction() as connection:
        _, _, tx = _lock(connection, transaction_id)
        if tx.state != S.EXECUTING.value:
            raise Conflict(f"Transaction became {tx.state} during execution.")
        if order:
            tx = _save_order(connection, tx, order, principal.key_id)
        elif rejected is not None:
            _fail_and_release(connection, tx, principal.key_id, rejected)
        else:
            tx = repo.move_to(connection, tx, S.PAYMENT_UNKNOWN)
            _audit(connection, tx, "PAYMENT_OUTCOME_UNKNOWN", principal.key_id)

    if rejected is not None:
        raise PaymentRejected("The payment provider rejected the order.")
    if tx.state == S.EXECUTING.value:
        return _order_response(tx, provider)
    return {
        "transaction_id": tx.transaction_id,
        "state": tx.state,
        "message": (
            "The payment needs checking. The budget stays held until it is resolved."
        ),
    }


def verify_checkout(
    principal: Principal,
    transaction_id: str,
    order_id: str,
    payment_id: str,
    signature: str,
    provider: PaymentProvider,
) -> Transaction:
    """Check the browser's checkout result.

    A bad signature is refused without changing the transaction. Otherwise
    anyone with a forged reply could cancel a payment that is really going
    through.
    """
    with db_transaction() as connection:
        authority, _, tx = _lock(connection, transaction_id)
        principal.must_own_agent(authority.agent_id)

        done = {S.PAYMENT_VERIFIED.value, S.CAPTURED.value}
        if tx.state in done and tx.razorpay_payment_id == payment_id:
            return tx
        if tx.state != S.EXECUTING.value or not tx.razorpay_order_id:
            raise Conflict(f"Transaction is {tx.state} and is not awaiting payment.")

        # Verified against the order this server created, never the browser's.
        if order_id == tx.razorpay_order_id and provider.checkout_signature_is_valid(
            tx.razorpay_order_id, payment_id, signature
        ):
            tx = repo.move_to(
                connection, tx, S.PAYMENT_VERIFIED, razorpay_payment_id=payment_id
            )
            _audit(
                connection,
                tx,
                "CHECKOUT_VERIFIED",
                principal.key_id,
                payment_id=payment_id,
            )
            return tx

        _audit(connection, tx, "CHECKOUT_SIGNATURE_REJECTED", principal.key_id)
    raise AgentGuardError("Payment signature or order ID is not valid.")


def handle_webhook(event_id: str, payload: bytes, signature: str, secret: str) -> dict:
    """Process a Razorpay webhook exactly once.

    The event ID is stored in the same DB transaction as its effect. If
    processing fails, both roll back and Razorpay's retry gets a clean run.
    """
    if not signature_matches(secret, payload, signature):
        raise AgentGuardError("Invalid webhook signature.")
    try:
        body = json.loads(payload)
        event_type = body["event"]
        payment = body.get("payload", {}).get("payment", {}).get("entity", {})
        order_id = payment.get("order_id")
        hint = (payment.get("notes") or {}).get("transaction_id")
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise AgentGuardError("Webhook payload is not in the expected format.") from exc

    with db_transaction() as connection:
        is_new = connection.execute(
            pg_insert(webhook_events)
            .values(event_id=event_id, event_type=event_type)
            .on_conflict_do_nothing()
            .returning(webhook_events.c.event_id)
        ).scalar_one_or_none()
        if is_new is None:
            return {"status": "duplicate"}

        found = repo.find_by_order(connection, order_id) if order_id else None
        if found is None:
            if hint and _is_waiting_for_order(connection, hint):
                # Arrived before step 3 of execute() saved the order. Rolling
                # back and answering 409 makes Razorpay send it again.
                raise Conflict("Order is not recorded yet.")
            return {"status": "ignored"}  # an order AgentGuard did not create

        _, _, tx = _lock(connection, found.transaction_id)
        connection.execute(
            update(webhook_events)
            .where(webhook_events.c.event_id == event_id)
            .values(transaction_id=tx.transaction_id)
        )

        if event_type == "payment.captured":
            tx = _record_capture(connection, tx, payment)
        elif event_type == "payment.failed":
            # One failed attempt. The customer can retry on the same order, so
            # the hold stays. Releasing it here would allow overspending.
            _audit(
                connection,
                tx,
                "PAYMENT_ATTEMPT_FAILED",
                "razorpay",
                payment_id=payment.get("id"),
            )
        return {
            "status": "processed",
            "transaction_id": tx.transaction_id,
            "state": tx.state,
        }


def _is_waiting_for_order(connection: Connection, transaction_id: str) -> bool:
    row = connection.execute(
        select(transactions.c.state, transactions.c.razorpay_order_id).where(
            transactions.c.transaction_id == transaction_id
        )
    ).one_or_none()
    waiting = {S.EXECUTING.value, S.PAYMENT_UNKNOWN.value}
    return row is not None and row.razorpay_order_id is None and row.state in waiting


def _record_capture(
    connection: Connection, tx: Transaction, payment: dict
) -> Transaction:
    payment_id = payment.get("id")
    details = {
        "payment_id": payment_id,
        "amount": payment.get("amount"),
        "currency": payment.get("currency"),
    }
    if tx.state == S.CAPTURED.value and tx.razorpay_payment_id == payment_id:
        return tx
    if tx.state in {S.CAPTURED.value, S.REVIEW.value}:
        _audit(connection, tx, "EXTRA_CAPTURE", "razorpay", **details)
        logger.error("extra_capture", extra={"transaction_id": tx.transaction_id})
        return tx

    as_expected = (
        payment.get("amount") == to_paise(tx.proposal.amount)
        and payment.get("currency") == tx.proposal.currency
        and tx.state != S.FAILED.value
        and tx.razorpay_payment_id in (None, payment_id)
    )
    new_state = S.CAPTURED if as_expected else S.REVIEW
    tx = repo.move_to(connection, tx, new_state, razorpay_payment_id=payment_id)
    _audit(
        connection,
        tx,
        "PAYMENT_CAPTURED" if as_expected else "CAPTURE_MISMATCH",
        "razorpay",
        **details,
    )
    if not as_expected:
        logger.error("capture_mismatch", extra={"transaction_id": tx.transaction_id})
    return tx


def reconcile(provider: PaymentProvider, limit: int = 50) -> dict[str, str]:
    """Resolve payments that were left without a recorded order."""
    cutoff = datetime.now(UTC) - RECONCILE_AFTER
    needs_order = transactions.c.razorpay_order_id.is_(None)
    with db_transaction() as connection:
        stuck = (
            connection.execute(
                select(transactions.c.transaction_id)
                .where(
                    needs_order,
                    or_(
                        transactions.c.state == S.EXECUTING.value,
                        transactions.c.state == S.PAYMENT_UNKNOWN.value,
                    ),
                    transactions.c.updated_at < cutoff,
                )
                .order_by(transactions.c.updated_at)
                .limit(limit)
            )
            .scalars()
            .all()
        )

    outcome: dict[str, str] = {}
    for transaction_id in stuck:
        try:
            order = provider.find_order(transaction_id)
        except ProviderUnknown:
            outcome[transaction_id] = "still unknown"
            continue
        with db_transaction() as connection:
            _, _, tx = _lock(connection, transaction_id)
            if tx.razorpay_order_id or tx.state not in {
                S.EXECUTING.value,
                S.PAYMENT_UNKNOWN.value,
            }:
                continue  # someone else resolved it first
            if order:
                tx = _save_order(connection, tx, order, "reconciler")
            else:
                tx = _fail_and_release(
                    connection, tx, "reconciler", "No order exists at the provider."
                )
            outcome[transaction_id] = tx.state
    return outcome
