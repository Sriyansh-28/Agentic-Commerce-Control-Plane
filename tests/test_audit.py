from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.cli import main as cli
from backend.data.database import get_engine, transaction
from backend.ledger.audit_log import record_event, verify_stream


def append(n, stream="s"):
    with transaction() as connection:
        return record_event(
            connection,
            stream=stream,
            event_type="TEST",
            actor="t",
            details={"n": n, "text": "₹", "nested": {"b": 1.5, "a": None}},
        )


def check(expected_head=None):
    with transaction() as connection:
        return verify_stream(connection, "s", expected_head)


def attack(*statements):
    """What someone with owner access to the database could do."""
    with get_engine().begin() as connection:
        connection.execute(text("ALTER TABLE audit_events DISABLE TRIGGER USER"))
        for statement in statements:
            connection.execute(text(statement))
        connection.execute(text("ALTER TABLE audit_events ENABLE TRIGGER USER"))


def test_untouched_chain_is_valid(db):
    heads = [append(n) for n in range(5)]
    result = check()
    assert result["valid"] and result["events"] == 5 and result["head"] == heads[-1]
    assert check(expected_head=heads[2])["valid"]


@pytest.mark.parametrize(
    ("statement", "broken_at"),
    [
        ("UPDATE audit_events SET details = '{\"n\": 99}' WHERE seq = 3", 3),
        ("UPDATE audit_events SET actor = 'x' WHERE seq = 2", 2),
        ("UPDATE audit_events SET occurred_at = now() WHERE seq = 4", 4),
        ("DELETE FROM audit_events WHERE seq = 3", 3),
        ("DELETE FROM audit_events WHERE seq = 5", 5),
    ],
)
def test_tampering_is_found(db, statement, broken_at):
    for n in range(5):
        append(n)
    attack(statement)
    result = check()
    assert not result["valid"]
    assert result["broken_at"] == broken_at


def test_rollback_of_the_log_needs_a_saved_head_to_detect(db):
    """States the limit of the design as well as the fix for it."""
    kept = [append(n) for n in range(5)]
    attack(
        "DELETE FROM audit_events WHERE seq = 5",
        f"UPDATE audit_heads SET seq = 4, hash = '{kept[3]}'",
    )
    assert check()["valid"]
    assert not check(expected_head=kept[4])["valid"]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET actor = 'x'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
    ],
)
def test_database_refuses_edits(db, statement):
    append(1)
    with pytest.raises(DBAPIError, match="append-only"), transaction() as connection:
        connection.execute(text(statement))


def test_parallel_appends_keep_one_chain(db):
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(append, range(40)))
    assert check() | {"head": None} == {
        "valid": True,
        "events": 40,
        "broken_at": None,
        "head": None,
    }


def test_purchase_leaves_a_verifiable_trail(client, world):
    world.execute(client, world.start(client))
    body = client.get("/audit/authorities/auth_001", headers=world.auditor).json()
    assert body["integrity"]["valid"]
    assert [e["event_type"] for e in body["events"]] == [
        "PROPOSAL_AUTHORIZED",
        "EXECUTION_STARTED",
        "ORDER_CREATED",
    ]


def test_cli_reports_broken_chains(db, capsys):
    append(1)
    assert cli(["verify-audit"]) == 0
    attack("UPDATE audit_events SET actor = 'x'")
    assert cli(["verify-audit"]) == 1
