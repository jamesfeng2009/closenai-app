"""User-scoped projection of the latest legacy memory lifecycle revision."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class SourceLifecycleState(Base):
    __tablename__ = "source_lifecycle_state"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_table: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    retrieval_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    validity_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
