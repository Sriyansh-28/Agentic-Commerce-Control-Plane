from enum import Enum


class TransactionState(str, Enum):
    PROPOSED = "PROPOSED"
    AUTHORIZED = "AUTHORIZED"
    BLOCKED = "BLOCKED"
    # Budget and stock are held. A provider order exists or is being created.
    EXECUTING = "EXECUTING"
    # The provider did not answer, so an order may or may not exist.
    # The hold stays until reconciliation finds out.
    PAYMENT_UNKNOWN = "PAYMENT_UNKNOWN"
    # Checkout signature is genuine. Capture is not confirmed yet.
    PAYMENT_VERIFIED = "PAYMENT_VERIFIED"
    CAPTURED = "CAPTURED"
    FAILED = "FAILED"
    # Provider and AgentGuard disagree about the money. Needs a person.
    REVIEW = "REVIEW"


S = TransactionState

ALLOWED_TRANSITIONS: dict[S, frozenset[S]] = {
    S.PROPOSED: frozenset({S.AUTHORIZED, S.BLOCKED}),
    S.AUTHORIZED: frozenset({S.EXECUTING, S.BLOCKED}),
    S.EXECUTING: frozenset(
        {S.PAYMENT_UNKNOWN, S.PAYMENT_VERIFIED, S.CAPTURED, S.FAILED, S.REVIEW}
    ),
    S.PAYMENT_UNKNOWN: frozenset({S.EXECUTING, S.CAPTURED, S.FAILED, S.REVIEW}),
    S.PAYMENT_VERIFIED: frozenset({S.CAPTURED, S.REVIEW}),
    # Money can still arrive for an order we gave up on.
    S.FAILED: frozenset({S.REVIEW}),
    S.BLOCKED: frozenset(),
    S.CAPTURED: frozenset(),
    S.REVIEW: frozenset(),
}

# States that count against an authority's total limit.
HOLDS_BUDGET = frozenset(
    {S.EXECUTING, S.PAYMENT_UNKNOWN, S.PAYMENT_VERIFIED, S.CAPTURED, S.REVIEW}
)


class InvalidTransition(Exception):
    pass


def check_transition(current: str, new: S) -> None:
    if new not in ALLOWED_TRANSITIONS[S(current)]:
        raise InvalidTransition(f"{current} -> {new.value} is not allowed.")
