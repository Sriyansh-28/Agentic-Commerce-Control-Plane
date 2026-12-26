"""store amounts to the paisa

Values keep their meaning: 3499 becomes 3499.00.
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

COLUMNS = [
    ("products", "price"),
    ("authorities", "max_amount"),
    ("authorities", "total_limit"),
    ("transactions", "amount"),
]


def upgrade():
    for table, column in COLUMNS:
        op.alter_column(
            table, column, type_=sa.Numeric(12, 2), existing_type=sa.BigInteger()
        )


def downgrade():
    # Whole rupees cannot hold paise, and rounding money quietly is worse than
    # stopping here.
    for table, column in COLUMNS:
        if op.get_bind().scalar(
            sa.text(f"SELECT 1 FROM {table} WHERE {column} % 1 <> 0 LIMIT 1")  # noqa: S608
        ):
            raise RuntimeError(f"{table}.{column} has amounts with paise.")
    for table, column in COLUMNS:
        op.alter_column(
            table, column, type_=sa.BigInteger(), existing_type=sa.Numeric(12, 2)
        )
