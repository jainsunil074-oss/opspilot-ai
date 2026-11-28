"""Persistent LangGraph checkpointing in the application's PostgreSQL database."""

from __future__ import annotations

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from backend.core.config import Settings


def create_postgres_checkpointer(settings: Settings) -> tuple[PostgresSaver, ConnectionPool]:
    pool = ConnectionPool(
        conninfo=settings.checkpoint_db_url,
        min_size=1,
        max_size=5,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=True,
    )
    saver = PostgresSaver(pool)  # type: ignore[arg-type]
    saver.setup()  # creates/migrates the checkpoint tables (idempotent)
    return saver, pool
