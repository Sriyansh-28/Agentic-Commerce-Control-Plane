from datetime import UTC, datetime
from decimal import Decimal

from .schemas import (
    AuthorityEnvelope,
    MerchantProduct,
    PolicyDecision,
    PolicyResult,
    TransactionProposal,
    rupees,
)


def evaluate_transaction(
    proposal: TransactionProposal,
    authority: AuthorityEnvelope,
    product: MerchantProduct,
    already_spent: Decimal = Decimal(0),
) -> PolicyResult:
    """
    Deterministically evaluates whether a proposed transaction
    is within the authority delegated to the AI agent.

    This function does not use an LLM.
    """

    reasons: list[str] = []

    # Check whether the requested action is authorized.
    if proposal.action != authority.allowed_action:
        reasons.append(f"Action '{proposal.action.value}' is not authorized.")

    # Check merchant binding.
    if proposal.merchant_id != authority.merchant_id:
        reasons.append("Transaction merchant does not match authorized merchant.")

    # Check product binding.
    if proposal.product_id != authority.product_id:
        reasons.append("Transaction product does not match authorized product.")

    # Check currency.
    if proposal.currency != authority.currency:
        reasons.append("Transaction currency does not match authorized currency.")

    # Check spending limit.
    if proposal.amount > authority.max_amount:
        reasons.append(
            f"Transaction amount {rupees(proposal.amount)} exceeds "
            f"authorized maximum {rupees(authority.max_amount)}."
        )

    # Check the running total, so many small purchases cannot add up past it.
    if already_spent + proposal.amount > authority.total_limit:
        reasons.append(
            f"Total spend would be {rupees(already_spent + proposal.amount)}, "
            f"above the authority's {rupees(authority.total_limit)} limit."
        )

    if authority.revoked_at is not None:
        reasons.append("Authorization has been revoked.")

    # Check authorization expiry.
    now = datetime.now(UTC)

    if now >= authority.expires_at:
        reasons.append("Authorization has expired.")

    # Revalidate merchant-side product state.
    if product.product_id != proposal.product_id:
        reasons.append("Current merchant product does not match the proposal.")

    if product.merchant_id != proposal.merchant_id:
        reasons.append("Current merchant does not match the proposal.")

    if product.currency != proposal.currency:
        reasons.append("Merchant currency does not match the proposal.")

    # Revalidate current price for the full quantity.
    current_total = product.price * proposal.quantity
    if current_total != proposal.amount:
        reasons.append(
            f"Product price changed: proposed {rupees(proposal.amount)}, "
            f"current price {rupees(current_total)}."
        )

    # Check inventory.
    if authority.requires_inventory and product.inventory < proposal.quantity:
        reasons.append(
            f"Insufficient inventory: requested {proposal.quantity}, "
            f"available {product.inventory}."
        )

    # Fail closed: any failed check blocks the transaction.
    if reasons:
        return PolicyResult(
            decision=PolicyDecision.BLOCK,
            reasons=reasons,
        )

    return PolicyResult(
        decision=PolicyDecision.ALLOW,
        reasons=["All authorization and merchant-state checks passed."],
    )
