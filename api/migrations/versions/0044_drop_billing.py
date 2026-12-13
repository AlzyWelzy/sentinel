"""Drop plans and billing: Sentinel is open source and charges no one.

Removes what 0041 added: the billing_events table (Razorpay webhook
deliveries), the tenants plan and subscription columns, their unique index
and sentinel_app's column-level UPDATE grant on them. The downgrade puts
them back as 0041 made them, every organisation on the grandfathered plan.

Revision ID: 0044
Revises: 0043 (released in 0.14.1, one release after the code stopped using these)
Create Date: 2026-12-13
"""

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

COLUMNS = "plan, plan_status, razorpay_subscription_id, plan_renews_at"


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS billing_events")
    op.execute(f"REVOKE UPDATE ({COLUMNS}) ON tenants FROM sentinel_app")
    op.execute("DROP INDEX IF EXISTS tenants_razorpay_subscription")
    op.execute(
        "ALTER TABLE tenants DROP COLUMN IF EXISTS plan, DROP COLUMN IF EXISTS plan_status,"
        " DROP COLUMN IF EXISTS razorpay_subscription_id, DROP COLUMN IF EXISTS plan_renews_at"
    )


def downgrade() -> None:
    op.execute("""
        ALTER TABLE tenants
            ADD COLUMN plan text NOT NULL DEFAULT 'free',
            ADD COLUMN plan_status text NOT NULL DEFAULT 'active'
                CHECK (plan_status IN ('active', 'pending', 'past_due', 'cancelled')),
            ADD COLUMN razorpay_subscription_id text,
            ADD COLUMN plan_renews_at timestamptz
    """)
    op.execute("UPDATE tenants SET plan = 'grandfathered'")
    op.execute(
        "CREATE UNIQUE INDEX tenants_razorpay_subscription"
        " ON tenants (razorpay_subscription_id) WHERE razorpay_subscription_id IS NOT NULL"
    )
    op.execute(f"GRANT UPDATE ({COLUMNS}) ON tenants TO sentinel_app")

    op.execute("""
        CREATE TABLE billing_events (
            id          text PRIMARY KEY,
            tenant_id   uuid REFERENCES tenants (id) ON DELETE SET NULL,
            event       text NOT NULL,
            payload     jsonb NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("GRANT SELECT, INSERT ON billing_events TO sentinel_service")
