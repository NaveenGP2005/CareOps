"""Add `approvals.proposed_action_jsonb` and expand `robot_fleet` status check constraint."""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_approval_action_snapshot"
down_revision: str | None = "0002_voice_usage_and_telegram"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ROBOT_STATUSES_V1 = (
    "'IDLE', 'DOCKED', 'NAVIGATING', 'INSPECTING', 'RETURNING_TO_DOCK', "
    "'CHARGING', 'E_STOP', 'OFFLINE', 'FAULT'"
)
_ROBOT_STATUSES_V1_1 = (
    "'IDLE', 'DOCKED', 'NAVIGATING', 'INSPECTING', 'RETURNING_TO_DOCK', "
    "'CHARGING', 'E_STOP', 'SAFE_HALTED', 'RETURN_FAILED', 'OFFLINE', 'FAULT'"
)


def upgrade() -> None:
    op.execute("ALTER TABLE approvals ADD COLUMN proposed_action_jsonb JSONB NULL")
    op.execute("ALTER TABLE robot_fleet DROP CONSTRAINT IF EXISTS ck_robot_fleet_status_valid")
    op.execute(
        f"ALTER TABLE robot_fleet ADD CONSTRAINT ck_robot_fleet_status_valid "
        f"CHECK (status IN ({_ROBOT_STATUSES_V1_1}))"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE robot_fleet SET status = 'FAULT' "
        "WHERE status IN ('SAFE_HALTED', 'RETURN_FAILED')"
    )
    op.execute("ALTER TABLE robot_fleet DROP CONSTRAINT IF EXISTS ck_robot_fleet_status_valid")
    op.execute(
        f"ALTER TABLE robot_fleet ADD CONSTRAINT ck_robot_fleet_status_valid "
        f"CHECK (status IN ({_ROBOT_STATUSES_V1}))"
    )
    op.execute("ALTER TABLE approvals DROP COLUMN IF EXISTS proposed_action_jsonb")

