"""Private sandboxes for the public demo.

Each visitor gets their own merchant, product, authority and short-lived key,
so visitors cannot see or change each other's data.
"""

import secrets
from datetime import UTC, datetime, timedelta

from backend.auth.api_keys import Role, create_key
from backend.config import get_settings
from backend.data import repository as repo
from backend.data.database import transaction
from backend.guardrails.schemas import ActionType, AuthorityEnvelope, MerchantProduct
from backend.ledger.audit_log import record_event
from backend.services.purchases import authority_stream
from backend.services.rate_limit import hit


def create_session(client_bucket: str) -> dict:
    settings = get_settings()
    suffix = secrets.token_hex(6)
    expires_at = datetime.now(UTC) + timedelta(minutes=settings.demo_session_minutes)

    product = MerchantProduct(
        product_id=f"shoe_{suffix}",
        merchant_id=f"merchant_{suffix}",
        name="Running Shoes",
        category="shoes",
        price=3499,
        available_sizes=[8, 9, 10],
        inventory=5,
    )
    authority = AuthorityEnvelope(
        authority_id=f"auth_{suffix}",
        agent_id=f"agent_{suffix}",
        allowed_action=ActionType.PURCHASE,
        merchant_id=product.merchant_id,
        product_id=product.product_id,
        max_amount=4000,
        expires_at=expires_at,
    )
    with transaction() as connection:
        hit(
            connection,
            f"demo:{client_bucket}",
            settings.demo_sessions_per_ip_per_hour,
            3600,
        )
        repo.add_product(connection, product)
        repo.add_authority(connection, authority)
        key_id, api_key = create_key(
            connection,
            name=f"demo {suffix}",
            roles={Role.AGENT, Role.MERCHANT},
            agent_id=authority.agent_id,
            merchant_id=product.merchant_id,
            expires_at=expires_at,
        )
        # For trying the MCP server, which refuses a key that can change prices.
        _, agent_api_key = create_key(
            connection,
            name=f"demo agent {suffix}",
            roles={Role.AGENT},
            agent_id=authority.agent_id,
            expires_at=expires_at,
        )
        record_event(
            connection,
            stream=authority_stream(authority.authority_id),
            event_type="AUTHORITY_CREATED",
            actor=key_id,
            details={"max_amount": 4000, "total_limit": 4000, "demo": True},
        )
    return {
        "api_key": api_key,
        "agent_api_key": agent_api_key,
        "expires_at": expires_at,
        "product": product,
        "authority": authority,
        "provider": settings.payment_provider,
    }
