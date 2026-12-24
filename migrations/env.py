from alembic import context
from sqlalchemy import NullPool, create_engine

from backend.config import get_settings
from backend.data.tables import metadata

if context.is_offline_mode():
    context.configure(
        url=get_settings().sqlalchemy_url,
        target_metadata=metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(get_settings().sqlalchemy_url, poolclass=NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata)
        with context.begin_transaction():
            context.run_migrations()
