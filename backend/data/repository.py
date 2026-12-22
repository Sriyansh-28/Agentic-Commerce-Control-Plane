"""Reads and writes for products, authorities and transactions.

Every function takes the caller's connection, so the caller decides what
belongs in one database transaction. Code that locks more than one row must do
it in this order, or two requests can deadlock:

    authority -> product -> transaction -> audit head
"""

from datetime import UTC, datetime

from sqlalchemy import Connection, Table, func, insert, select, update

from backend.data.tables import authorities, products, transactions
from backend.errors import NotFound
from backend.guardrails.schemas import (
    AuthorityEnvelope,
    MerchantProduct,
    Transaction,
    TransactionProposal,
)
from backend.guardrails.transaction import (
    HOLDS_BUDGET,
    TransactionState,
    check_transition,
)


def _one(connection: Connection, table: Table, key: str, label: str, lock: bool):
    query = select(table).where(list(table.primary_key)[0] == key)
    if lock:
        query = query.with_for_update()
    row = connection.execute(query).mappings().one_or_none()
    if row is None:
        raise NotFound(f"{label} '{key}' was not found.")
    return row


def add_product(connection: Connection, product: MerchantProduct) -> None:
    connection.execute(insert(products).values(**product.model_dump()))


def get_product(
    connection: Connection, product_id: str, lock: bool = False
) -> MerchantProduct:
    row = _one(connection, products, product_id, "Product", lock)
    return MerchantProduct(**row)


def get_products(
    connection: Connection, product_ids: list[str]
) -> list[MerchantProduct]:
    rows = connection.execute(
        select(products)
        .where(products.c.product_id.in_(product_ids))
        .order_by(products.c.product_id)
    ).mappings()
    return [MerchantProduct(**row) for row in rows]


def set_price(connection: Connection, product_id: str, price: int) -> None:
    connection.execute(
        update(products).where(products.c.product_id == product_id).values(price=price)
    )


def change_inventory(connection: Connection, product_id: str, delta: int) -> None:
    connection.execute(
        update(products)
        .where(products.c.product_id == product_id)
        .values(inventory=products.c.inventory + delta)
    )


def add_authority(connection: Connection, authority: AuthorityEnvelope) -> None:
    connection.execute(insert(authorities).values(**authority.model_dump()))


def get_authority(
    connection: Connection, authority_id: str, lock: bool = False
) -> AuthorityEnvelope:
    row = _one(connection, authorities, authority_id, "Authority", lock)
    return AuthorityEnvelope(**row)


def revoke_authority(connection: Connection, authority_id: str) -> None:
    connection.execute(
        update(authorities)
        .where(authorities.c.authority_id == authority_id)
        .values(revoked_at=datetime.now(UTC))
    )


def spent_under(connection: Connection, authority_id: str) -> int:
    """Money already committed. Only reliable while the authority is locked."""
    return connection.execute(
        select(func.coalesce(func.sum(transactions.c.amount), 0)).where(
            transactions.c.authority_id == authority_id,
            transactions.c.state.in_([s.value for s in HOLDS_BUDGET]),
        )
    ).scalar_one()


def _to_transaction(row) -> Transaction:
    return Transaction(
        transaction_id=row["transaction_id"],
        authority_id=row["authority_id"],
        proposal=TransactionProposal(
            action=row["action"],
            product_id=row["product_id"],
            merchant_id=row["merchant_id"],
            amount=row["amount"],
            currency=row["currency"],
            quantity=row["quantity"],
        ),
        state=row["state"],
        razorpay_order_id=row["razorpay_order_id"],
        razorpay_payment_id=row["razorpay_payment_id"],
        updated_at=row["updated_at"],
    )


def add_transaction(connection: Connection, transaction: Transaction) -> None:
    connection.execute(
        insert(transactions).values(
            transaction_id=transaction.transaction_id,
            authority_id=transaction.authority_id,
            state=transaction.state,
            **transaction.proposal.model_dump(),
        )
    )


def get_transaction(
    connection: Connection, transaction_id: str, lock: bool = False
) -> Transaction:
    return _to_transaction(
        _one(connection, transactions, transaction_id, "Transaction", lock)
    )


def find_by_order(connection: Connection, order_id: str) -> Transaction | None:
    row = (
        connection.execute(
            select(transactions).where(transactions.c.razorpay_order_id == order_id)
        )
        .mappings()
        .one_or_none()
    )
    return _to_transaction(row) if row else None


def move_to(
    connection: Connection,
    transaction: Transaction,
    state: TransactionState,
    **changes,
) -> Transaction:
    """Change state. The caller must hold the row lock."""
    check_transition(transaction.state, state)
    connection.execute(
        update(transactions)
        .where(transactions.c.transaction_id == transaction.transaction_id)
        .values(state=state.value, updated_at=func.now(), **changes)
    )
    return get_transaction(connection, transaction.transaction_id)
