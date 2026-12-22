"""Fixed-window rate limit kept in Postgres, so it holds across instances."""

from datetime import UTC, datetime

from sqlalchemy import Connection, delete
from sqlalchemy.dialects.postgresql import insert

from backend.data.tables import rate_limits
from backend.errors import RateLimited


def hit(connection: Connection, bucket: str, limit: int, window_seconds: int) -> None:
    now = datetime.now(UTC).timestamp()
    window_start = datetime.fromtimestamp(now - now % window_seconds, UTC)

    count = connection.execute(
        insert(rate_limits)
        .values(bucket=bucket, window_start=window_start, count=1)
        .on_conflict_do_update(
            index_elements=["bucket", "window_start"],
            set_={"count": rate_limits.c.count + 1},
        )
        .returning(rate_limits.c.count)
    ).scalar_one()

    if count == 1:
        connection.execute(
            delete(rate_limits).where(
                rate_limits.c.bucket == bucket,
                rate_limits.c.window_start < window_start,
            )
        )
    if count > limit:
        raise RateLimited("Too many requests. Try again later.")
