"""dedup fingerprints on jira_tickets and slack_notifications

Revision ID: 0002_dedup_fingerprints
Revises: 51d4e813261c
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_dedup_fingerprints"
down_revision: str | None = "51d4e813261c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("jira_tickets", "slack_notifications"):
        op.add_column(table, sa.Column("fingerprint", sa.String(length=64), nullable=True))
        op.create_index(f"ix_{table}_fingerprint", table, ["fingerprint"])


def downgrade() -> None:
    for table in ("jira_tickets", "slack_notifications"):
        op.drop_index(f"ix_{table}_fingerprint", table_name=table)
        op.drop_column(table, "fingerprint")
