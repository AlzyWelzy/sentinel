"""Sign in with Google or GitHub.

- user_identities: an account at a sign-in provider (provider, its
  subject) linked to one user; one per provider per user. Like users, not
  tenant-scoped: only the auth service (service role) reads it.
- users.password_hash may be empty: an account made by signing in with a
  provider has no password until its owner sets one (the reset link).
  The previous release already treats a missing hash as a wrong password.

The downgrade drops the links and gives passwordless accounts an unusable
hash, so they can still get in through a password reset.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-14
"""

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE user_identities (
            id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            provider      text NOT NULL CHECK (provider IN ('google', 'github')),
            subject       text NOT NULL,
            email         text,
            created_at    timestamptz NOT NULL DEFAULT now(),
            last_used_at  timestamptz,
            UNIQUE (provider, subject),
            UNIQUE (user_id, provider)
        )
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON user_identities TO sentinel_service")
    op.execute("ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL")


def downgrade() -> None:
    # Not a valid argon2 hash: no password matches it.
    op.execute("UPDATE users SET password_hash = '!' WHERE password_hash IS NULL")
    op.execute("ALTER TABLE users ALTER COLUMN password_hash SET NOT NULL")
    op.execute("DROP TABLE user_identities")
