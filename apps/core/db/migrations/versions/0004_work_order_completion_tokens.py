"""Add nullable `completion_token_hash` and `completion_expires_at` on `maintenance_assignments`."""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_wo_completion_tokens"
down_revision: str | None = "0003_approval_action_snapshot"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE maintenance_assignments "
        "ADD COLUMN completion_token_hash VARCHAR(64) NULL"
    )
    op.execute(
        "ALTER TABLE maintenance_assignments "
        "ADD COLUMN completion_expires_at TIMESTAMPTZ NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_maintenance_completion_token_hash "
        "ON maintenance_assignments (completion_token_hash) "
        "WHERE completion_token_hash IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_maintenance_completion_token_hash")
    op.execute("ALTER TABLE maintenance_assignments DROP COLUMN IF EXISTS completion_expires_at")
    op.execute("ALTER TABLE maintenance_assignments DROP COLUMN IF EXISTS completion_token_hash")
