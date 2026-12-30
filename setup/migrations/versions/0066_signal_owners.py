"""Whose account and whose phone a signal came from (owner-first cards)

See migration_059's own comment.

Revision ID: 0066
Revises: 0065
Create Date: 2026-12-28
"""

from alembic import op

from run_sql import column_exists, split_sql_script, sql_path

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None

_TABLES = ("integrations_tokens", "attention_telemetry_history")


def upgrade():
    # createTables.sql already has the first column on a new install.
    with open(sql_path("migration_059_signal_owners.sql"), encoding="utf-8") as handle:
        statements = split_sql_script(handle.read())
    for table, statement in zip(_TABLES, statements, strict=True):
        if not column_exists(op, table, "user_id"):
            op.execute(statement)


def downgrade():
    for table in _TABLES:
        op.execute(f"ALTER TABLE `{table}` DROP COLUMN `user_id`;")
