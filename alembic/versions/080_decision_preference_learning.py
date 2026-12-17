"""Decision preference heads and feedback events (ADR-121626-ebe5).

Revision ID: 080
Revises: 079
"""

from __future__ import annotations

from alembic import op

revision = "080"
down_revision = "079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS decision_preference_heads (
            user_id TEXT PRIMARY KEY,
            state_json JSONB NOT NULL,
            version INTEGER NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS decision_feedback_events (
            event_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            family TEXT NOT NULL,
            option_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            reward DOUBLE PRECISION NOT NULL,
            propensity DOUBLE PRECISION NOT NULL,
            features_json JSONB NOT NULL,
            recorded_at TIMESTAMPTZ NOT NULL,
            metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_decision_feedback_events_user_recorded
        ON decision_feedback_events (user_id, recorded_at DESC)
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS decision_feedback_events")
    op.execute("DROP TABLE IF EXISTS decision_preference_heads")
