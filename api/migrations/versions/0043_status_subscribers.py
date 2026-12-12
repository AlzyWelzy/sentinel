"""Status page subscriptions: visitors get the page's updates by email.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-12

- status_pages.allow_subscriptions: the owner turns the subscribe form on.
- status_subscribers: one row per address and page, confirmed by an
  emailed link (double opt-in) before anything else is sent. The links
  carry the row's id signed with AUTH_SECRET, so nothing secret is stored.
- status_page_updates.notify_at: set when an update is posted or its state
  changes; the jobs worker emails the page's subscribers and clears it.
- account_emails carries the new kinds.
"""

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
KINDS = "'verify_email', 'reset_password', 'invitation', 'password_changed', 'new_sign_in'"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE status_pages ADD COLUMN allow_subscriptions boolean NOT NULL DEFAULT false"
    )
    op.execute("ALTER TABLE status_page_updates ADD COLUMN notify_at timestamptz")
    op.execute(
        "CREATE INDEX status_page_updates_notify ON status_page_updates (notify_at) "
        "WHERE notify_at IS NOT NULL"
    )
    op.execute("""
        CREATE TABLE status_subscribers (
            id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            page_id       uuid NOT NULL REFERENCES status_pages(id) ON DELETE CASCADE,
            email         text NOT NULL,
            confirmed_at  timestamptz,
            created_at    timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX status_subscribers_page_email "
        "ON status_subscribers (page_id, lower(email))"
    )
    op.execute("ALTER TABLE status_subscribers ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON status_subscribers "
        f"USING (tenant_id = {CURRENT_TENANT}) WITH CHECK (tenant_id = {CURRENT_TENANT})"
    )
    # Owners see and remove subscribers; visitors subscribe through the
    # service role (public routes), which also sends.
    op.execute("GRANT SELECT, DELETE ON status_subscribers TO sentinel_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON status_subscribers TO sentinel_service")
    op.execute("GRANT UPDATE (notify_at) ON status_page_updates TO sentinel_service")
    op.execute("ALTER TABLE account_emails DROP CONSTRAINT account_emails_kind_check")
    op.execute(
        "ALTER TABLE account_emails ADD CONSTRAINT account_emails_kind_check "
        f"CHECK (kind IN ({KINDS}, 'status_subscribe', 'status_update'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM account_emails WHERE kind IN ('status_subscribe', 'status_update')")
    op.execute("ALTER TABLE account_emails DROP CONSTRAINT account_emails_kind_check")
    op.execute(
        f"ALTER TABLE account_emails ADD CONSTRAINT account_emails_kind_check CHECK (kind IN ({KINDS}))"
    )
    op.execute("REVOKE UPDATE (notify_at) ON status_page_updates FROM sentinel_service")
    op.execute("DROP TABLE status_subscribers")
    op.execute("DROP INDEX status_page_updates_notify")
    op.execute("ALTER TABLE status_page_updates DROP COLUMN notify_at")
    op.execute("ALTER TABLE status_pages DROP COLUMN allow_subscriptions")
