"""Tamper-evident audit log.

Events are grouped into streams (one per authority or merchant). Each event's
hash is an HMAC over its content plus the previous event's hash, so editing,
reordering or removing an event breaks every hash after it. The HMAC key lives
outside the database, so write access to the database is not enough to rebuild
a valid chain.

What it cannot detect alone: someone deleting the newest events and rolling
audit_heads back to match. To catch that, store the head hash somewhere else
and pass it to verify_stream(expected_head=...).
"""

import hashlib
import hmac
import json
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import Connection, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.config import get_settings
from backend.data.tables import audit_events, audit_heads
from backend.guardrails.schemas import json_amount

GENESIS = "0" * 64


def _plain(value):
    if isinstance(value, Decimal):
        return json_amount(value)
    raise TypeError(f"{type(value).__name__} cannot go in the audit log.")


def _event_hash(
    prev_hash: str,
    stream: str,
    seq: int,
    transaction_id: str | None,
    event_type: str,
    actor: str,
    details: dict,
    occurred_at: datetime,
) -> str:
    body = json.dumps(
        [
            prev_hash,
            stream,
            seq,
            transaction_id,
            event_type,
            actor,
            details,
            occurred_at.astimezone(UTC).isoformat(),
        ],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    key = get_settings().audit_hmac_key.get_secret_value()
    return hmac.new(key.encode(), body.encode(), hashlib.sha256).hexdigest()


def record_event(
    connection: Connection,
    *,
    stream: str,
    event_type: str,
    actor: str,
    details: dict,
    transaction_id: str | None = None,
) -> str:
    """Append an event in the caller's database transaction.

    The event commits or rolls back together with the change it describes.
    """
    connection.execute(
        pg_insert(audit_heads)
        .values(stream=stream, seq=0, hash=GENESIS)
        .on_conflict_do_nothing()
    )
    # Locking the head makes appends to one stream strictly ordered.
    head = connection.execute(
        select(audit_heads).where(audit_heads.c.stream == stream).with_for_update()
    ).one()

    # Hash what the database will hand back, or the check fails on read.
    details = json.loads(json.dumps(details, default=_plain))
    seq = head.seq + 1
    occurred_at = datetime.now(UTC)
    digest = _event_hash(
        head.hash, stream, seq, transaction_id, event_type, actor, details, occurred_at
    )
    connection.execute(
        insert(audit_events).values(
            stream=stream,
            seq=seq,
            transaction_id=transaction_id,
            event_type=event_type,
            actor=actor,
            details=details,
            occurred_at=occurred_at,
            prev_hash=head.hash,
            hash=digest,
        )
    )
    connection.execute(
        update(audit_heads)
        .where(audit_heads.c.stream == stream)
        .values(seq=seq, hash=digest)
    )
    return digest


def read_stream(connection: Connection, stream: str) -> list[dict]:
    rows = connection.execute(
        select(audit_events)
        .where(audit_events.c.stream == stream)
        .order_by(audit_events.c.seq)
    ).mappings()
    return [dict(row) for row in rows]


def verify_stream(
    connection: Connection, stream: str, expected_head: str | None = None
) -> dict:
    """Recompute the whole chain and report the first problem found."""
    # Shared lock: an append cannot land between reading the head and the events.
    head = connection.execute(
        select(audit_heads)
        .where(audit_heads.c.stream == stream)
        .with_for_update(read=True)
    ).one_or_none()
    events = read_stream(connection, stream)

    prev_hash = GENESIS
    seen = {GENESIS}
    for position, event in enumerate(events, start=1):
        expected = _event_hash(
            prev_hash,
            stream,
            position,
            event["transaction_id"],
            event["event_type"],
            event["actor"],
            event["details"],
            event["occurred_at"],
        )
        if (
            event["seq"] != position
            or event["prev_hash"] != prev_hash
            or not hmac.compare_digest(event["hash"], expected)
        ):
            return {"valid": False, "events": len(events), "broken_at": position}
        prev_hash = event["hash"]
        seen.add(prev_hash)

    if head is None:
        intact = not events
    else:
        intact = head.seq == len(events) and head.hash == prev_hash
    # The caller's saved head may be older than ours, but it must be in the chain.
    if expected_head is not None and expected_head not in seen:
        intact = False

    return {
        "valid": intact,
        "events": len(events),
        "broken_at": None if intact else len(events) + 1,
        "head": prev_hash,
    }
