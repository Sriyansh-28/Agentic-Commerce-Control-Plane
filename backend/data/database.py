from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Connection, Engine, NullPool, create_engine

from backend.config import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    options: dict = {
        "connect_args": {
            "connect_timeout": 10,
            # Transaction-mode poolers (Neon, PgBouncer) can hand the next
            # query to a different server connection, which breaks prepared
            # statements.
            "prepare_threshold": None,
        }
    }
    if settings.database_pool:
        options |= {"pool_size": 10, "max_overflow": 10, "pool_pre_ping": True}
    else:
        options["poolclass"] = NullPool
    return create_engine(settings.sqlalchemy_url, **options)


@contextmanager
def transaction() -> Iterator[Connection]:
    """One database transaction: commits on success, rolls back on any error."""
    with get_engine().begin() as connection:
        yield connection
