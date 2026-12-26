"""Database schema. Migrations in /migrations are the source of truth for DDL."""

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()


def _now():
    return Column(
        "created_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


api_keys = Table(
    "api_keys",
    metadata,
    Column("key_id", Text, primary_key=True),
    # SHA-256 of a 256-bit random secret. The secret itself is never stored.
    Column("secret_hash", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("roles", ARRAY(Text), nullable=False),
    Column("agent_id", Text),
    Column("merchant_id", Text),
    Column("expires_at", DateTime(timezone=True)),
    Column("revoked_at", DateTime(timezone=True)),
    _now(),
)

products = Table(
    "products",
    metadata,
    Column("product_id", Text, primary_key=True),
    Column("merchant_id", Text, nullable=False, index=True),
    Column("name", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("price", Numeric(12, 2), nullable=False),
    Column("currency", Text, nullable=False),
    Column("available_sizes", ARRAY(Integer), nullable=False),
    Column("inventory", Integer, nullable=False),
    _now(),
    CheckConstraint("price > 0", name="ck_products_price_positive"),
    CheckConstraint("inventory >= 0", name="ck_products_inventory_not_negative"),
)

authorities = Table(
    "authorities",
    metadata,
    Column("authority_id", Text, primary_key=True),
    Column("agent_id", Text, nullable=False, index=True),
    Column("allowed_action", Text, nullable=False),
    Column("merchant_id", Text, nullable=False),
    Column("product_id", Text, ForeignKey("products.product_id"), nullable=False),
    Column("max_amount", Numeric(12, 2), nullable=False),
    Column("total_limit", Numeric(12, 2), nullable=False),
    Column("currency", Text, nullable=False),
    Column("requires_inventory", Boolean, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True)),
    _now(),
    CheckConstraint("max_amount > 0", name="ck_authorities_max_positive"),
    CheckConstraint(
        "total_limit >= max_amount", name="ck_authorities_total_covers_max"
    ),
)

transactions = Table(
    "transactions",
    metadata,
    Column("transaction_id", Text, primary_key=True),
    Column(
        "authority_id",
        Text,
        ForeignKey("authorities.authority_id"),
        nullable=False,
        index=True,
    ),
    Column("action", Text, nullable=False),
    Column("product_id", Text, nullable=False),
    Column("merchant_id", Text, nullable=False),
    Column("amount", Numeric(12, 2), nullable=False),
    Column("currency", Text, nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("state", Text, nullable=False),
    Column("razorpay_order_id", Text, unique=True),
    Column("razorpay_payment_id", Text, unique=True),
    _now(),
    Column(
        "updated_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    ),
    CheckConstraint("amount > 0", name="ck_transactions_amount_positive"),
    CheckConstraint("quantity > 0", name="ck_transactions_quantity_positive"),
)

webhook_events = Table(
    "webhook_events",
    metadata,
    Column("event_id", Text, primary_key=True),
    Column("event_type", Text, nullable=False),
    Column("transaction_id", Text),
    _now(),
)

audit_heads = Table(
    "audit_heads",
    metadata,
    Column("stream", Text, primary_key=True),
    Column("seq", BigInteger, nullable=False),
    Column("hash", Text, nullable=False),
)

audit_events = Table(
    "audit_events",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("stream", Text, nullable=False),
    Column("seq", BigInteger, nullable=False),
    Column("transaction_id", Text),
    Column("event_type", Text, nullable=False),
    Column("actor", Text, nullable=False),
    Column("details", JSONB, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("prev_hash", Text, nullable=False),
    Column("hash", Text, nullable=False),
    UniqueConstraint("stream", "seq", name="uq_audit_events_stream_seq"),
    Index("ix_audit_events_transaction_id", "transaction_id"),
)

rate_limits = Table(
    "rate_limits",
    metadata,
    Column("bucket", Text, primary_key=True),
    Column("window_start", DateTime(timezone=True), primary_key=True),
    Column("count", Integer, nullable=False),
)
