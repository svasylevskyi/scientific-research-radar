"""Record first occurrences independently of opt-in Measurement Protocol delivery."""
from alembic import op
import sqlalchemy as sa

revision = "20261007_0039"
down_revision = "20261006_0038"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "account_milestones",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("name", sa.String(32), primary_key=True),
    )
    op.create_table(
        "analytics_grants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("version", sa.String(8), nullable=False),
        sa.Column("choice_ms", sa.BigInteger(), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("client_id", sa.String(32), nullable=False),
        sa.Column("session_id", sa.BigInteger()),
        sa.Column("checkout_id", sa.Uuid()),
    )
    op.create_table(
        "analytics_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("grant_id", sa.Uuid(), sa.ForeignKey("analytics_grants.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("session_id", sa.BigInteger()),
        sa.Column("run_trigger", sa.String(12)),
        sa.Column("source_id", sa.String(255), unique=True),
        sa.Column("payment_id", sa.String(255), unique=True),
        sa.Column("purchase_id", sa.Uuid(), index=True),
        sa.Column("tier", sa.String(24)),
        sa.Column("interval", sa.String(8)),
        sa.Column("gross_minor", sa.Integer()),
        sa.Column("tax_minor", sa.Integer()),
    )
    op.create_index("ix_analytics_ready", "analytics_events", ["status", "occurred_at"])
    # Suppress historical firsts without generating events or inferring consent.
    op.execute("""INSERT INTO account_milestones
        SELECT DISTINCT owner_id, 'first_digest_created' FROM digests""")
    op.execute("""INSERT INTO account_milestones
        SELECT DISTINCT r.owner_id, 'first_digest_completed'
        FROM digest_runs r JOIN digest_run_briefings b ON b.run_id = r.id
        WHERE r.status = 'completed' AND NOT r.quality_delivery_blocked
        AND r.quality_status <> 'hold' AND trim(b.executive_summary) <> ''
        AND trim(b.content_markdown) <> ''""")
    op.execute("""INSERT INTO account_milestones
        SELECT DISTINCT c.user_id, 'purchase'
        FROM sandbox_checkouts c JOIN billing_invoices i ON c.id = i.checkout_id
        WHERE c.parameters->>'metadata[radar_mode]' = 'live' AND i.status = 'paid'
        AND i.amount_paid > 0 AND i.paid_at IS NOT NULL AND i.issue IS NULL""")


def downgrade():
    op.drop_table("analytics_events")
    op.drop_table("analytics_grants")
    op.drop_table("account_milestones")
