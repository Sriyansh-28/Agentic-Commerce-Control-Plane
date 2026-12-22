import pytest

from backend.guardrails.transaction import (
    ALLOWED_TRANSITIONS,
    HOLDS_BUDGET,
    InvalidTransition,
    TransactionState,
    check_transition,
)

S = TransactionState


def test_every_state_has_a_rule():
    assert set(ALLOWED_TRANSITIONS) == set(S)


@pytest.mark.parametrize("state", [S.BLOCKED, S.CAPTURED, S.REVIEW])
def test_final_states_cannot_change(state):
    for new in S:
        with pytest.raises(InvalidTransition):
            check_transition(state.value, new)


def test_execution_requires_authorization():
    for state in set(S) - {S.AUTHORIZED, S.PAYMENT_UNKNOWN}:
        with pytest.raises(InvalidTransition):
            check_transition(state.value, S.EXECUTING)


def test_budget_is_released_only_when_no_money_can_move():
    assert set(S) - HOLDS_BUDGET == {S.PROPOSED, S.AUTHORIZED, S.BLOCKED, S.FAILED}
