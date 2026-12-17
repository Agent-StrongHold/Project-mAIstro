"""Add normalized PostgreSQL tables for multi-pod hive-conductor durable state and shared rate limiting.

Revision ID: 080
Revises: 079

Moves hive-conductor durable truth (users, sessions, profiles, settings,
registration policy, and remaining KV namespaces) plus shared rate-limit
window buckets onto PostgreSQL when ``DATABASE_URL=postgresql://...`` is
configured, enabling stateless multi-pod replicas without losing single-node
SQLite parity on laptops and mini-PCs.

All DDL is guarded with ``CREATE TABLE IF NOT EXISTS`` / ``CREATE INDEX IF NOT
EXISTS`` so both fresh migrations and stamp-back re-adoption remain idempotent.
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
        CREATE TABLE IF NOT EXISTS conductor_users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            payload JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_conductor_users_username_lower "
        "ON conductor_users (LOWER(username))"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS conductor_sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            payload JSONB NOT NULL,
            last_activity_at DOUBLE PRECISION NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_conductor_sessions_user_id ON conductor_sessions (user_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_conductor_sessions_expires_at "
        "ON conductor_sessions (expires_at)"
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS conductor_profiles (
            user_id TEXT PRIMARY KEY,
            payload JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS conductor_settings (
            key TEXT PRIMARY KEY,
            payload JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS conductor_registration_policy (
            key TEXT PRIMARY KEY,
            payload JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS conductor_kv_records (
            namespace TEXT NOT NULL,
            record_key TEXT NOT NULL,
            payload JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (namespace, record_key)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS conductor_rate_limit_windows (
            bucket_key TEXT NOT NULL,
            window_start DOUBLE PRECISION NOT NULL,
            count INTEGER NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (bucket_key, window_start)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_conductor_rate_limit_windows_expires_at "
        "ON conductor_rate_limit_windows (expires_at)"
    )


def downgrade() -> None:
    op.drop_index(
        "idx_conductor_rate_limit_windows_expires_at",
        table_name="conductor_rate_limit_windows",
    )
    op.drop_table("conductor_rate_limit_windows")
    op.drop_table("conductor_kv_records")
    op.drop_table("conductor_registration_policy")
    op.drop_table("conductor_settings")
    op.drop_table("conductor_profiles")
    op.drop_index("idx_conductor_sessions_expires_at", table_name="conductor_sessions")
    op.drop_index("idx_conductor_sessions_user_id", table_name="conductor_sessions")
    op.drop_table("conductor_sessions")
    op.drop_index("idx_conductor_users_username_lower", table_name="conductor_users")
    op.drop_table("conductor_users")
