"""Transactional durable memory-extraction jobs.

Only IDs and short error *types* are stored here.  Message text stays in
``chat_messages`` and is re-read with both user ownership and role checks in the
worker.  The unique ``(source_message_id, extraction_version)`` key is the final
idempotency guard for retries and duplicate client messages.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.time_utils import utc_now
from backend.models.memory_audit import MemoryExtractionJob
from backend.repositories import chat_repository

logger = logging.getLogger("closenai.memory_extraction")

# Bounded context: the current message is passed separately as the only source.
HISTORY_LIMIT = 8
EXTRACTION_VERSION = "memory-extract-v2"
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_LEASE_SECONDS = 180


def as_utc(value: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes for TIMESTAMP(timezone=True); normalize."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _eligible(now: datetime):
    return or_(
        (MemoryExtractionJob.status == "pending")
        & (MemoryExtractionJob.available_at <= now),
        # A running row whose owner crashed / exceeded its lease is recoverable.
        (MemoryExtractionJob.status == "running")
        & MemoryExtractionJob.leased_until.is_not(None)
        & (MemoryExtractionJob.leased_until <= now),
    )


async def enqueue_for_message(
    db: AsyncSession,
    *,
    user_id: str,
    message,
    language: str = "en",
    history_limit: int = HISTORY_LIMIT,
    extraction_version: str = "memory-extract-v2",
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> MemoryExtractionJob:
    """Create the job in the caller's transaction, after ``message`` is flushed.

    History query failure degrades to an empty context; it must not prevent the
    current user message from being saved.  Job insertion itself is intentionally
    allowed to fail and roll back the message transaction: the job is part of the
    durable write guarantee.
    """
    history_ids: list[str] = []
    try:
        rows = await chat_repository.get_context_history(
            db,
            user_id,
            limit=max(0, min(history_limit, HISTORY_LIMIT)),
            exclude_message_id=message.id,
        )
        history_ids = [row.id for row in rows]
    except Exception as exc:  # noqa: BLE001 - context only, never source authority
        logger.warning("抽取历史 ID 读取失败，按空历史继续 user=%s error=%s", user_id, type(exc).__name__)

    job = MemoryExtractionJob(
        id=str(uuid4()),
        user_id=user_id,
        source_message_id=message.id,
        history_message_ids=json.dumps(history_ids),
        language=(language or "en")[:16],
        status="pending",
        attempt_count=0,
        max_attempts=max(1, max_attempts),
        available_at=utc_now(),
        extraction_version=extraction_version,
    )
    try:
        async with db.begin_nested():
            db.add(job)
            await db.flush()
        return job
    except IntegrityError:
        # Concurrent duplicate client replay / backfill.  Do not reset an existing
        # running/failed/succeeded job: replay is not a reason to spend another LLM call.
        existing = await get_for_source(db, message.id, extraction_version)
        if existing is None:
            raise
        return existing


async def get_for_source(
    db: AsyncSession, source_message_id: str, extraction_version: str
) -> MemoryExtractionJob | None:
    result = await db.execute(
        select(MemoryExtractionJob).where(
            MemoryExtractionJob.source_message_id == source_message_id,
            MemoryExtractionJob.extraction_version == extraction_version,
        )
    )
    return result.scalar_one_or_none()


async def claim_next(
    db: AsyncSession,
    *,
    owner: str,
    now: datetime | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> MemoryExtractionJob | None:
    """Atomically claim one pending or expired-running job.

    The SELECT uses ``FOR UPDATE SKIP LOCKED`` on PostgreSQL; the conditional
    UPDATE then rechecks eligibility as a portable fencing guard (SQLite ignores
    the locking clause).  A race that loses the update simply returns no job in
    this tick rather than executing the same row twice concurrently.
    """
    now = now or utc_now()
    stmt = (
        select(MemoryExtractionJob.id)
        .where(_eligible(now))
        .order_by(MemoryExtractionJob.available_at, MemoryExtractionJob.created_at, MemoryExtractionJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job_id = (await db.execute(stmt)).scalar_one_or_none()
    if job_id is None:
        return None

    claimed = await db.execute(
        update(MemoryExtractionJob)
        .execution_options(synchronize_session=False)
        .where(MemoryExtractionJob.id == job_id, _eligible(now))
        .values(
            status="running",
            attempt_count=MemoryExtractionJob.attempt_count + 1,
            lease_owner=owner[:128],
            leased_until=now + timedelta(seconds=max(1, lease_seconds)),
            updated_at=now,
        )
    )
    if (claimed.rowcount or 0) != 1:
        return None
    result = await db.execute(
        select(MemoryExtractionJob)
        .where(MemoryExtractionJob.id == job_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def renew_lease(
    db: AsyncSession, *, job_id: str, owner: str, now: datetime | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> bool:
    now = now or utc_now()
    result = await db.execute(
        update(MemoryExtractionJob)
        .execution_options(synchronize_session=False)
        .where(
            MemoryExtractionJob.id == job_id,
            MemoryExtractionJob.lease_owner == owner,
            MemoryExtractionJob.status == "running",
        )
        .values(leased_until=now + timedelta(seconds=max(1, lease_seconds)), updated_at=now)
    )
    return (result.rowcount or 0) == 1


async def mark_succeeded(
    db: AsyncSession, *, job_id: str, owner: str, now: datetime | None = None
) -> bool:
    now = now or utc_now()
    result = await db.execute(
        update(MemoryExtractionJob)
        .execution_options(synchronize_session=False)
        .where(
            MemoryExtractionJob.id == job_id,
            MemoryExtractionJob.lease_owner == owner,
            MemoryExtractionJob.status == "running",
        )
        .values(
            status="succeeded", lease_owner=None, leased_until=None,
            finished_at=now, updated_at=now,
        )
    )
    return (result.rowcount or 0) == 1


async def mark_cancelled(
    db: AsyncSession, *, job_id: str, owner: str, reason: str, now: datetime | None = None
) -> bool:
    """Terminal success-with-no-work: deleted source / logged-out or missing user."""
    now = now or utc_now()
    result = await db.execute(
        update(MemoryExtractionJob)
        .execution_options(synchronize_session=False)
        .where(
            MemoryExtractionJob.id == job_id,
            MemoryExtractionJob.lease_owner == owner,
            MemoryExtractionJob.status == "running",
        )
        .values(
            status="cancelled", lease_owner=None, leased_until=None,
            finished_at=now, updated_at=now, last_error=reason[:512],
        )
    )
    return (result.rowcount or 0) == 1


def error_type(exc: BaseException) -> str:
    """Store the exception *type*, never provider response text or user content."""
    name = type(exc).__name__
    return name[:512]


def retry_delay_seconds(attempt_count: int, *, base: int = 30, maximum: int = 900) -> int:
    return min(maximum, max(1, base) * (2 ** max(0, attempt_count - 1)))


async def mark_failed(
    db: AsyncSession,
    *,
    job: MemoryExtractionJob,
    owner: str,
    error: str | BaseException,
    now: datetime | None = None,
    base_backoff_seconds: int = 30,
    max_backoff_seconds: int = 900,
) -> datetime | None:
    """Retry with exponential backoff, or dead-letter (``failed``) at max attempts.

    Returns the next availability time for a retry, otherwise ``None``.  The
    conditional owner predicate prevents a stale worker from overwriting the row
    after lease recovery.
    """
    now = now or utc_now()
    # Never persist provider/exception text: callers sometimes pass "Type: detail".
    message = error_type(error) if isinstance(error, BaseException) else str(error).split(":", 1)[0][:512]
    attempts = int(job.attempt_count or 1)
    max_attempts = int(job.max_attempts or DEFAULT_MAX_ATTEMPTS)
    terminal = attempts >= max_attempts
    retry_at = None if terminal else now + timedelta(
        seconds=retry_delay_seconds(
            attempts, base=base_backoff_seconds, maximum=max_backoff_seconds
        )
    )
    values = {
        "status": "failed" if terminal else "pending",
        "lease_owner": None,
        "leased_until": None,
        "last_error": message[:512],
        "updated_at": now,
    }
    if terminal:
        values["finished_at"] = now
    else:
        values["available_at"] = retry_at
    result = await db.execute(
        update(MemoryExtractionJob)
        .execution_options(synchronize_session=False)
        .where(
            MemoryExtractionJob.id == job.id,
            MemoryExtractionJob.lease_owner == owner,
            MemoryExtractionJob.status == "running",
        )
        .values(**values)
    )
    if (result.rowcount or 0) != 1:
        return None
    return retry_at
