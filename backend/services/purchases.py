"""Turning requests into transactions. No money moves in this module."""

import uuid
from decimal import Decimal

from sqlalchemy import Connection

from backend.agent.intent_parser import parse_user_intent
from backend.agent.product_matcher import find_matching_product
from backend.agent.proposal_generator import create_purchase_proposal
from backend.auth.api_keys import Principal
from backend.data import repository as repo
from backend.data.database import transaction as db_transaction
from backend.errors import AgentGuardError
from backend.guardrails.policy import evaluate_transaction
from backend.guardrails.schemas import (
    PolicyDecision,
    PolicyResult,
    Transaction,
    TransactionProposal,
)
from backend.guardrails.transaction import TransactionState
from backend.ledger.audit_log import record_event


def authority_stream(authority_id: str) -> str:
    return f"authority:{authority_id}"


def evaluate(
    connection: Connection,
    principal: Principal,
    authority_id: str,
    proposal: TransactionProposal,
) -> tuple[PolicyResult, Decimal]:
    """Check a proposal without saving anything. Returns (result, unit price)."""
    authority = repo.get_authority(connection, authority_id)
    principal.must_own_agent(authority.agent_id)
    product = repo.get_product(connection, proposal.product_id)
    result = evaluate_transaction(
        proposal, authority, product, repo.spent_under(connection, authority_id)
    )
    return result, product.price


def start(
    connection: Connection,
    principal: Principal,
    authority_id: str,
    proposal: TransactionProposal,
) -> tuple[Transaction, PolicyResult, Decimal]:
    """Save a proposal with its decision. Budget is only held at execution."""
    result, price = evaluate(connection, principal, authority_id, proposal)
    allowed = result.decision == PolicyDecision.ALLOW

    transaction = Transaction(
        transaction_id=f"txn_{uuid.uuid4().hex}",
        authority_id=authority_id,
        proposal=proposal,
        state=(
            TransactionState.AUTHORIZED if allowed else TransactionState.BLOCKED
        ).value,
    )
    repo.add_transaction(connection, transaction)
    record_event(
        connection,
        stream=authority_stream(authority_id),
        event_type="PROPOSAL_AUTHORIZED" if allowed else "PROPOSAL_BLOCKED",
        actor=principal.key_id,
        transaction_id=transaction.transaction_id,
        details={
            "proposal": proposal.model_dump(mode="json"),
            "reasons": result.reasons,
        },
    )
    return transaction, result, price


def propose_from_text(
    principal: Principal, request: str, authority_id: str, product_ids: list[str]
) -> dict:
    # Check access before spending an LLM call on the request.
    with db_transaction() as connection:
        authority = repo.get_authority(connection, authority_id)
        principal.must_own_agent(authority.agent_id)
        catalogue = repo.get_products(connection, product_ids)

    # The LLM call happens with no database transaction open.
    try:
        intent = parse_user_intent(request, catalogue)
    except ValueError as exc:
        raise AgentGuardError(str(exc)) from exc

    with db_transaction() as connection:
        # Read again: a price can change while the model is thinking.
        candidates = repo.get_products(connection, product_ids)
        try:
            product = find_matching_product(intent, candidates)
            proposal = create_purchase_proposal(intent, product)
        except ValueError as exc:
            raise AgentGuardError(str(exc)) from exc
        transaction, result, _ = start(connection, principal, authority_id, proposal)

    return {
        "transaction_id": transaction.transaction_id,
        "state": transaction.state,
        "decision": result.decision,
        "reasons": result.reasons,
        "intent": intent.model_dump(),
        "product": product.model_dump(),
        "proposal": proposal.model_dump(),
        "authority": {
            "authority_id": authority.authority_id,
            "agent_id": authority.agent_id,
            "merchant_id": authority.merchant_id,
            "max_amount": authority.max_amount,
            "total_limit": authority.total_limit,
        },
        "message": (
            "Agent proposal authorized. Payment has not been executed."
            if transaction.state == TransactionState.AUTHORIZED.value
            else "Agent proposal was blocked."
        ),
    }
