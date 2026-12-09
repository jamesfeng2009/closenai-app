"""Q1/Q2/Q5/Q6/Q10 · 对话参考留痕与记忆控制字段

Revision ID: d6e8f0a2c4b7
Revises: b4d6f8a0c2e4
Create Date: 2026-12-07

只加可空列或带默认值的非空列；旧 chat_messages.context_memory_ids 保持 NULL，
不伪造历史注入集合。所有 archive/inject/source 字段均不删除用户数据。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d6e8f0a2c4b7"
down_revision: Union[str, Sequence[str], None] = "b4d6f8a0c2e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("context_memory_ids", sa.Text(), nullable=True))
    op.add_column(
        "memories",
        sa.Column("inject_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column("memories", sa.Column("source_message_id", sa.String(length=36), nullable=True))
    op.add_column("memories", sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memories", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "ix_memories_source_message_id", "memories", ["source_message_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_memories_source_message_id", table_name="memories")
    op.drop_column("memories", "archived_at")
    op.drop_column("memories", "occurred_at")
    op.drop_column("memories", "source_message_id")
    op.drop_column("memories", "inject_enabled")
    op.drop_column("chat_messages", "context_memory_ids")
