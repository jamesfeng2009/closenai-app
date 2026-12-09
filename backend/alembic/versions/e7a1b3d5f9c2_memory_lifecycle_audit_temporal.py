"""Q5/Q6/Q9/Q10 · extraction jobs, lifecycle audit and temporal memory scope

Revision ID: e7a1b3d5f9c2
Revises: d6e8f0a2c4b7
Create Date: 2026-12-07

No historical row is guessed an expiry: NULL valid_from/valid_to means unknown and
preserves the pre-existing eligibility behaviour. No DELETE or hard cascade is added.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e7a1b3d5f9c2"
down_revision: Union[str, Sequence[str], None] = "d6e8f0a2c4b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("memories", sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("memories", sa.Column("predicate", sa.String(length=64), nullable=True))
    op.add_column("memories", sa.Column("fact_type", sa.String(length=32), nullable=True))
    op.add_column("memories", sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memories", sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memories", sa.Column("scope_type", sa.String(length=32), nullable=False, server_default="global"))
    op.add_column("memories", sa.Column("scope_id", sa.String(length=128), nullable=True))

    op.add_column("personal_facts", sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True))
    op.add_column("personal_facts", sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True))
    op.add_column("personal_facts", sa.Column("scope_type", sa.String(length=32), nullable=False, server_default="global"))
    op.add_column("personal_facts", sa.Column("scope_id", sa.String(length=128), nullable=True))

    op.create_table(
        "memory_audit_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("memory_id", sa.String(length=36), nullable=False),
        sa.Column("operation", sa.String(length=32), nullable=False),
        sa.Column("operation_source", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=512), nullable=True),
        sa.Column("from_revision", sa.Integer(), nullable=True),
        sa.Column("to_revision", sa.Integer(), nullable=False),
        sa.Column("related_memory_id", sa.String(length=36), nullable=True),
        sa.Column("trace_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("request_id", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("memory_id", "to_revision", name="uq_memory_audit_revision"),
    )
    op.create_index("ix_memory_audit_user_created", "memory_audit_events", ["user_id", "created_at"])
    op.create_index("ix_memory_audit_events_user_id", "memory_audit_events", ["user_id"])

    op.create_table(
        "memory_extraction_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("source_message_id", sa.String(length=36), nullable=False),
        sa.Column("history_message_ids", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("language", sa.String(length=16), nullable=False, server_default="en"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("leased_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=512), nullable=True),
        sa.Column("extraction_version", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_message_id", "extraction_version",
            name="uq_memory_extraction_source_version",
        ),
    )
    op.create_index("ix_memory_extraction_claim", "memory_extraction_jobs", ["status", "available_at"])
    op.create_index("ix_memory_extraction_lease", "memory_extraction_jobs", ["status", "leased_until"])
    op.create_index("ix_memory_extraction_user", "memory_extraction_jobs", ["user_id", "created_at"])
    op.create_index("ix_memory_extraction_jobs_user_id", "memory_extraction_jobs", ["user_id"])

    op.add_column("source_event_outbox", sa.Column("operation", sa.String(length=32), nullable=False, server_default="deleted"))
    op.add_column("source_event_outbox", sa.Column("memory_revision", sa.Integer(), nullable=True))

    op.create_table(
        "source_lifecycle_state",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("source_table", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.String(length=128), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("operation", sa.String(length=32), nullable=False),
        sa.Column("retrieval_eligible", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("validity_eligible", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "source_table", "source_id"),
        sa.CheckConstraint("revision > 0", name="ck_source_lifecycle_revision_positive"),
    )
    op.create_index("ix_source_lifecycle_updated", "source_lifecycle_state", ["user_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_source_lifecycle_updated", table_name="source_lifecycle_state")
    op.drop_table("source_lifecycle_state")

    op.drop_column("source_event_outbox", "memory_revision")
    op.drop_column("source_event_outbox", "operation")

    op.drop_index("ix_memory_extraction_jobs_user_id", table_name="memory_extraction_jobs")
    op.drop_index("ix_memory_extraction_user", table_name="memory_extraction_jobs")
    op.drop_index("ix_memory_extraction_lease", table_name="memory_extraction_jobs")
    op.drop_index("ix_memory_extraction_claim", table_name="memory_extraction_jobs")
    op.drop_table("memory_extraction_jobs")

    op.drop_index("ix_memory_audit_events_user_id", table_name="memory_audit_events")
    op.drop_index("ix_memory_audit_user_created", table_name="memory_audit_events")
    op.drop_table("memory_audit_events")

    op.drop_column("personal_facts", "scope_id")
    op.drop_column("personal_facts", "scope_type")
    op.drop_column("personal_facts", "valid_to")
    op.drop_column("personal_facts", "valid_from")

    op.drop_column("memories", "scope_id")
    op.drop_column("memories", "scope_type")
    op.drop_column("memories", "valid_to")
    op.drop_column("memories", "valid_from")
    op.drop_column("memories", "fact_type")
    op.drop_column("memories", "predicate")
    op.drop_column("memories", "revision")
