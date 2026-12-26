"""API-key authentication and role checks.

Key format: ag_<key id>_<secret>. Only a SHA-256 of the secret is stored. A
plain hash is enough here because the secret is 256 random bits, not a password
someone chose, so there is nothing to guess.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum

from fastapi import Depends, Request
from sqlalchemy import Connection, func, insert, select, update

from backend.config import get_settings
from backend.data.database import transaction
from backend.data.tables import api_keys
from backend.errors import Forbidden, NotFound, Unauthenticated
from backend.services.rate_limit import hit


class Role(str, Enum):
    ADMIN = "admin"  # creates keys, authorities and products
    AGENT = "agent"  # proposes and executes under its own authorities
    MERCHANT = "merchant"  # changes its own products
    AUDITOR = "auditor"  # reads and verifies the audit log


@dataclass(frozen=True)
class Principal:
    key_id: str
    name: str
    roles: frozenset[Role]
    agent_id: str | None
    merchant_id: str | None

    @property
    def is_admin(self) -> bool:
        return Role.ADMIN in self.roles

    def must_own_agent(self, agent_id: str) -> None:
        if not self.is_admin and self.agent_id != agent_id:
            raise NotFound()

    def must_own_merchant(self, merchant_id: str) -> None:
        if not self.is_admin and self.merchant_id != merchant_id:
            raise NotFound()


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def create_key(
    connection: Connection,
    *,
    name: str,
    roles: set[Role],
    agent_id: str | None = None,
    merchant_id: str | None = None,
    expires_at: datetime | None = None,
) -> tuple[str, str]:
    """Return (key_id, full key). The full key cannot be recovered later."""
    if Role.AGENT in roles and not agent_id:
        raise ValueError("An agent key needs agent_id.")
    if Role.MERCHANT in roles and not merchant_id:
        raise ValueError("A merchant key needs merchant_id.")

    key_id = secrets.token_hex(6)
    secret = secrets.token_hex(32)
    connection.execute(
        insert(api_keys).values(
            key_id=key_id,
            secret_hash=_hash(secret),
            name=name,
            roles=sorted(role.value for role in roles),
            agent_id=agent_id,
            merchant_id=merchant_id,
            expires_at=expires_at,
        )
    )
    return key_id, f"ag_{key_id}_{secret}"


def list_keys(connection: Connection, limit: int = 200) -> list[dict]:
    """Every key, without anything that could be used to sign in."""
    shown = [c for c in api_keys.c if c.name != "secret_hash"]
    rows = connection.execute(
        select(*shown).order_by(api_keys.c.created_at.desc()).limit(limit)
    )
    return [dict(row) for row in rows.mappings()]


def revoke_key(connection: Connection, key_id: str) -> None:
    result = connection.execute(
        update(api_keys)
        .where(api_keys.c.key_id == key_id)
        .values(revoked_at=func.coalesce(api_keys.c.revoked_at, func.now()))
    )
    if result.rowcount == 0:
        raise NotFound(f"API key '{key_id}' was not found.")


def authenticate(connection: Connection, header: str | None) -> Principal:
    invalid = Unauthenticated("Missing or invalid API key.")

    scheme, _, key = (header or "").partition(" ")
    parts = key.split("_")
    if scheme.lower() != "bearer" or len(parts) != 3 or parts[0] != "ag":
        raise invalid

    row = connection.execute(
        select(api_keys).where(api_keys.c.key_id == parts[1])
    ).one_or_none()
    stored = row.secret_hash if row else "0" * 64
    if not hmac.compare_digest(stored, _hash(parts[2])) or row is None:
        raise invalid
    if row.revoked_at is not None:
        raise invalid
    if row.expires_at is not None and row.expires_at <= datetime.now(UTC):
        raise Unauthenticated("This API key has expired.")

    return Principal(
        key_id=row.key_id,
        name=row.name,
        roles=frozenset(Role(role) for role in row.roles),
        agent_id=row.agent_id,
        merchant_id=row.merchant_id,
    )


def current_principal(request: Request) -> Principal:
    with transaction() as connection:
        principal = authenticate(connection, request.headers.get("Authorization"))
        # Blocked and refused requests are saved too, so writes need a limit.
        limit = get_settings().requests_per_minute
        hit(connection, f"key:{principal.key_id}", limit, 60)
    return principal


def require(*allowed: Role):
    """FastAPI dependency: the caller needs one of these roles, or admin."""

    def dependency(
        principal: Principal = Depends(current_principal),
    ) -> Principal:
        if not principal.is_admin and not principal.roles & set(allowed):
            raise Forbidden("This API key is not allowed to do that.")
        return principal

    return dependency
