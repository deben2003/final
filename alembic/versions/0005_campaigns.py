"""Campaigns, segment links, A/B variants and the audience snapshot.

Revision ID: 0005_campaigns
Revises: 0004_segments_templates
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_campaigns"
down_revision: str | None = "0004_segments_templates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = "'draft', 'scheduled', 'running', 'paused', 'completed', 'cancelled', 'failed'"


def upgrade() -> None:
    op.create_table(
        "campaigns",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("channel", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("launched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "channel IN ('email', 'sms', 'push')", name="ck_campaigns_channel_valid"
        ),
        sa.CheckConstraint(f"status IN ({STATUSES})", name="ck_campaigns_status_valid"),
        sa.PrimaryKeyConstraint("id", name="pk_campaigns"),
        sa.UniqueConstraint("name", name="uq_campaigns_name"),
    )
    op.create_index("ix_campaigns_status", "campaigns", ["status"])
    op.create_index("ix_campaigns_created_at", "campaigns", ["created_at"])

    op.create_table(
        "campaign_segments",
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("segment_id", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.String(length=10), nullable=False),
        sa.CheckConstraint(
            "mode IN ('include', 'exclude')", name="ck_campaign_segments_mode_valid"
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id"],
            ["campaigns.id"],
            name="fk_campaign_segments_campaign_id_campaigns",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["segment_id"],
            ["segments.id"],
            name="fk_campaign_segments_segment_id_segments",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("campaign_id", "segment_id", "mode", name="pk_campaign_segments"),
    )
    op.create_index("ix_campaign_segments_segment", "campaign_segments", ["segment_id"])

    op.create_table(
        "campaign_variants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column("template_version_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "weight > 0 AND weight <= 100", name="ck_campaign_variants_weight_valid"
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id"],
            ["campaigns.id"],
            name="fk_campaign_variants_campaign_id_campaigns",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_version_id"],
            ["template_versions.id"],
            name="fk_campaign_variants_template_version_id_template_versions",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_campaign_variants"),
        sa.UniqueConstraint("campaign_id", "name", name="uq_campaign_variants_campaign_id_name"),
    )
    op.create_index("ix_campaign_variants_campaign", "campaign_variants", ["campaign_id"])

    op.create_table(
        "campaign_recipients",
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["campaign_id"],
            ["campaigns.id"],
            name="fk_campaign_recipients_campaign_id_campaigns",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name="fk_campaign_recipients_customer_id_customers",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["variant_id"],
            ["campaign_variants.id"],
            name="fk_campaign_recipients_variant_id_campaign_variants",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("campaign_id", "customer_id", name="pk_campaign_recipients"),
    )
    op.create_index(
        "ix_campaign_recipients_campaign_variant",
        "campaign_recipients",
        ["campaign_id", "variant_id"],
    )


def downgrade() -> None:
    op.drop_table("campaign_recipients")
    op.drop_table("campaign_variants")
    op.drop_table("campaign_segments")
    op.drop_table("campaigns")
