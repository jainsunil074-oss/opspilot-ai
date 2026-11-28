from __future__ import annotations

import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from backend.core.config import Settings
from database.models import Base

config = context.config
# Allow `-x db_url=...` (used by tests) to override the env-configured database.
db_url = (
    context.get_x_argument(as_dictionary=True).get("db_url")
    or Settings(database_url=os.environ.get("DATABASE_URL", Settings().database_url)).database_url
)
config.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=db_url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
