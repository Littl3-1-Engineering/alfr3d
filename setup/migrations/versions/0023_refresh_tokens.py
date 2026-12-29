"""Auth + RBAC: refresh_tokens table

This once also repaired the password hash of an account seeded by createTables.sql. No account is
seeded any more, so that step is gone; databases that already ran it are unaffected.

Revision ID: 0023
Revises: 0022
Create Date: 2026-08-22
"""

import logging

from alembic import op

from run_sql import run_sql_file, sql_path, table_exists

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.migration")

_SQL_FILE = sql_path("migration_022_refresh_tokens.sql")


def upgrade():
    if table_exists(op, "refresh_tokens"):
        logger.info("refresh_tokens already present; skipping")
    else:
        run_sql_file(op, _SQL_FILE)


def downgrade():
    op.execute("DROP TABLE IF EXISTS refresh_tokens;")
