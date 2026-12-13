"""Domain event outbox, webhook inbox and sequences.

Revision ID: 0008_events_sequences
Revises: 0007_tasks
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_events_sequences"
down_revision: str | None = "0007_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DELIVERY_STATUSES = (
    "'queued', 'sent', 'delivered', 'opened', 'clicked', 'bounced', 'unsubscribed'"
)


def upgrade() -> None:
    op.add_column("messages", sa.Column("delivery_status", sa.String(length=16), nullable=True))
    op.add_column("messages", sa.Column("delivery_rank", sa.Integer(), nullable=True))
    op.add_column(
        "messages", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("messages", sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("messages", sa.Column("clicked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_messages_delivery_status_valid",
        "messages",
        f"delivery_status IS NULL OR delivery_status IN ({DELIVERY_STATUSES})",
    )

    op.create_table(
        "domain_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("aggregate_type", sa.String(length=40), nullable=False),
        sa.Column("aggregate_id", sa.Uuid(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'dispatched', 'failed')", name="ck_domain_events_status_valid"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_domain_events"),
    )
    op.create_index("ix_domain_events_pending", "domain_events", ["status", "available_at"])
    op.create_index(
        "ix_domain_events_aggregate", "domain_events", ["aggregate_type", "aggregate_id"]
    )
    op.create_index("ix_domain_events_created_at", "domain_events", ["created_at"])

    op.create_table(
        "webhook_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("event_id", sa.String(length=120), nullable=False),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        # No foreign key on purpose: an event about an unknown message must
        # still be stored and answered.
        sa.PrimaryKeyConstraint("id", name="pk_webhook_events"),
        sa.UniqueConstraint("event_id", name="uq_webhook_events_event_id"),
    )
    op.create_index("ix_webhook_events_pending", "webhook_events", ["processed_at"])
    op.create_index("ix_webhook_events_message", "webhook_events", ["message_id"])

    op.create_table(
        "sequences",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_sequences"),
        sa.UniqueConstraint("name", name="uq_sequences_name"),
    )

    op.create_table(
        "sequence_steps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("sequence_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(length=10), nullable=False),
        sa.Column("delay_days", sa.Integer(), nullable=False),
        sa.Column("template_version_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "channel IN ('email', 'sms', 'push')", name="ck_sequence_steps_channel_valid"
        ),
        sa.CheckConstraint(
            "delay_days >= 0 AND delay_days <= 365", name="ck_sequence_steps_delay_valid"
        ),
        sa.ForeignKeyConstraint(
            ["sequence_id"],
            ["sequences.id"],
            name="fk_sequence_steps_sequence_id_sequences",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["template_version_id"],
            ["template_versions.id"],
            name="fk_sequence_steps_template_version_id_template_versions",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sequence_steps"),
        sa.UniqueConstraint(
            "sequence_id", "position", name="uq_sequence_steps_sequence_id_position"
        ),
    )

    op.create_table(
        "sequence_enrollments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("sequence_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("current_step", sa.Integer(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "enrolled_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_reason", sa.String(length=200), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'completed', 'stopped')",
            name="ck_sequence_enrollments_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["sequence_id"],
            ["sequences.id"],
            name="fk_sequence_enrollments_sequence_id_sequences",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name="fk_sequence_enrollments_customer_id_customers",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sequence_enrollments"),
        sa.UniqueConstraint(
            "sequence_id",
            "customer_id",
            name="uq_sequence_enrollments_sequence_id_customer_id",
        ),
    )
    op.create_index(
        "ix_sequence_enrollments_due", "sequence_enrollments", ["status", "next_run_at"]
    )
    op.create_index(
        "ix_sequence_enrollments_customer", "sequence_enrollments", ["customer_id"]
    )


def downgrade() -> None:
    op.drop_table("sequence_enrollments")
    op.drop_table("sequence_steps")
    op.drop_table("sequences")
    op.drop_table("webhook_events")
    op.drop_table("domain_events")
    op.drop_constraint("ck_messages_delivery_status_valid", "messages", type_="check")
    op.drop_column("messages", "clicked_at")
    op.drop_column("messages", "opened_at")
    op.drop_column("messages", "delivered_at")
    op.drop_column("messages", "delivery_rank")
    op.drop_column("messages", "delivery_status")
