"""Add `voice_usage_daily` table for AssemblyAI daily cost-guard quotas."""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_voice_usage_and_telegram"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE voice_usage_daily (
            usage_date DATE PRIMARY KEY,
            stt_seconds_used INTEGER NOT NULL DEFAULT 0,
            tts_chars_used INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT ck_voice_usage_daily_stt_seconds_nonneg CHECK (stt_seconds_used >= 0),
            CONSTRAINT ck_voice_usage_daily_tts_chars_nonneg CHECK (tts_chars_used >= 0)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS voice_usage_daily")

