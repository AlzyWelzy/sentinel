"""A verification link carries the password chosen with it.

Signing up again with an address that was never confirmed used to send a
new link but keep the first password, so whoever signed up first (anyone
who knew the address) could sign in once the real owner confirmed it.
Now each sign-up's link holds that sign-up's password hash, and following
the link sets it: the person with the inbox decides the password.

auth_tokens.password_hash is empty for every other link. The previous
release ignores the column, so a rollback is safe.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-14
"""

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE auth_tokens ADD COLUMN password_hash text")


def downgrade() -> None:
    op.execute("ALTER TABLE auth_tokens DROP COLUMN password_hash")
