"""DB-polling worker for durable chat-memory extraction jobs.

Start explicitly (the API process never starts this as an asyncio task)::

    CLOSEN_MEMORY_EXTRACTION_WORKER=1 \
      python -m backend.services.memory_extraction_worker

The default switch is off and the supplied compose/k8s examples are separate
opt-in deployments.  This module performs **legacy memory extraction only**.  It
does not publish V3 FactCandidate and has no "admitted" marker: the current V3
candidate contract cannot carry the Q5 validity/scope fields and source-record
IDs needed for an honest proposal, so claiming admission would be false.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import socket
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Sequence
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.logging import setup_logging
from backend.core.time_utils import utc_now
from backend.models.chat import ChatMessage
from backend.repositories import chat_repository, user_repository
from backend.services import memory_extraction_job_service as jobs
from backend.services.memory_service import memory_service

logger = logging.getLogger("closenai.memory_extraction.worker")

EXTRACTION_VERSION = jobs.EXTRACTION_VERSION
V3_CANDIDATES_ADMITTED = False
V3_CANDIDATE_BRIDGE_AVAILABLE = False


def candidate_publisher_enabled() -> bool:
    """V3 admission/publishing is intentionally not wired in this task slice."""
    return False


@dataclass(frozen=True)
class WorkerConfig:
    poll_seconds: float = 2.0
    lease_seconds: int = jobs.DEFAULT_LEASE_SECONDS
    batch_size: int = 10
    base_backoff_seconds: int = 30
    max_backoff_seconds: int = 900


@dataclass(frozen=True)
class ProcessOutcome:
    action: str
    stored: int = 0
    reason: str | None = None
    duration_ms: int = 0


async def _history_for_job(db: AsyncSession, job, source_id: str) -> list[dict]:
    """Reload only bounded IDs, scoped to this user; never trust supplied content."""
    try:
        raw_ids = jobs.json.loads(job.history_message_ids or "[]")
        ids = [mid for mid in raw_ids if isinstance(mid, str) and mid != source_id][:8]
        if not ids:
            return []
        result = await db.execute(
            select(ChatMessage).where(
                ChatMessage.user_id == job.user_id,
                ChatMessage.id.in_(ids),
                ChatMessage.role.in_(["user", "assistant"]),
            )
        )
        by_id = {row.id: row for row in result.scalars().all()}
        return [
            {"role": by_id[mid].role, "content": by_id[mid].content}
            for mid in ids if mid in by_id
        ]
    except Exception as exc:  # noqa: BLE001 - malformed context must not block current source
        logger.warning("抽取历史读取降级为空 job=%s error=%s", job.id, type(exc).__name__)
        return []


async def process_job(db: AsyncSession, job, *, now: datetime | None = None) -> ProcessOutcome:
    """Execute one claimed job and fence success by the current lease owner.

    Success/cancellation metadata and memory writes share the caller's
    transaction.  On an exception the caller must roll back; no partial batch is
    marked successful.  A lost lease raises instead of committing stale writes.
    """
    started = utc_now()
    now = now or started
    owner = job.lease_owner or ""
    source = await chat_repository.get_by_id(db, job.source_message_id, job.user_id)
    user = await user_repository.get_user(db, job.user_id)
    if user is None:
        changed = await jobs.mark_cancelled(
            db, job_id=job.id, owner=owner, reason="user_unavailable", now=now
        )
        if not changed:
            raise RuntimeError("extraction lease lost")
        return ProcessOutcome("cancelled", reason="user_unavailable")
    if source is None or source.role != "user" or not (source.content or "").strip():
        changed = await jobs.mark_cancelled(
            db, job_id=job.id, owner=owner, reason="source_missing", now=now
        )
        if not changed:
            raise RuntimeError("extraction lease lost")
        return ProcessOutcome("cancelled", reason="source_missing")

    history = await _history_for_job(db, job, source.id)
    stored = await memory_service.extract_and_store(
        db,
        job.user_id,
        source.content,
        job.language or "en",
        source_message_id=source.id,
        history=history,
        now=source.created_at or now,
        require_evidence_excerpt=True,
        strict_errors=True,
    )
    finished = utc_now()
    changed = await jobs.mark_succeeded(db, job_id=job.id, owner=owner, now=finished)
    if not changed:
        # Another worker recovered an expired lease.  Do not commit this worker's
        # memories/source reinforcement under the old ownership.
        raise RuntimeError("extraction lease lost")
    duration_ms = int((utc_now() - started).total_seconds() * 1000)
    queue_age = None
    created = jobs.as_utc(job.created_at)
    if created is not None:
        queue_age = max(0.0, (finished - created).total_seconds())
    logger.info(
        "memory_extraction job=%s user=%s action=succeeded stored=%d "
        "duration_ms=%d queue_age_s=%.1f attempt=%d",
        job.id, job.user_id, stored, duration_ms, queue_age or 0.0, job.attempt_count,
    )
    return ProcessOutcome("succeeded", stored=stored, duration_ms=duration_ms)


def _lease_snapshot(job) -> SimpleNamespace:
    return SimpleNamespace(
        id=job.id,
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
    )


async def run_once(
    db: AsyncSession,
    *,
    worker_id: str,
    now: datetime | None = None,
    config: WorkerConfig | None = None,
) -> SimpleNamespace:
    """Claim and process at most one job using the supplied session (test/CLI)."""
    config = config or WorkerConfig()
    stats = SimpleNamespace(
        claimed=0, succeeded=0, cancelled=0, failed=0, retried=0, dead_lettered=0
    )
    current = await jobs.claim_next(
        db, owner=worker_id, now=now, lease_seconds=config.lease_seconds
    )
    if current is None:
        await db.rollback()
        return stats

    stats.claimed = 1
    snapshot = _lease_snapshot(current)
    await db.commit()
    try:
        outcome = await process_job(db, current, now=now)
        await db.commit()
        if outcome.action == "succeeded":
            stats.succeeded += 1
        else:
            stats.cancelled += 1
        return stats
    except Exception as exc:  # noqa: BLE001 - worker must classify and continue
        await db.rollback()
        stats.failed += 1
        retry_at = await jobs.mark_failed(
            db,
            job=snapshot,
            owner=worker_id,
            error=exc,
            now=now,
            base_backoff_seconds=config.base_backoff_seconds,
            max_backoff_seconds=config.max_backoff_seconds,
        )
        await db.commit()
        if retry_at is None:
            stats.dead_lettered += 1
            logger.error(
                "memory_extraction job=%s action=dead_letter attempt=%d error=%s",
                snapshot.id, snapshot.attempt_count, type(exc).__name__,
            )
        else:
            stats.retried += 1
            logger.warning(
                "memory_extraction job=%s action=retry attempt=%d error=%s retry_at=%s",
                snapshot.id, snapshot.attempt_count, type(exc).__name__, retry_at.isoformat(),
            )
        return stats


class ExtractionWorker:
    def __init__(self, *, session_factory, worker_id: str | None = None,
                 config: WorkerConfig | None = None) -> None:
        self._session_factory = session_factory
        self.worker_id = worker_id or f"{socket.gethostname()}:{uuid4().hex[:8]}"
        self.config = config or WorkerConfig()
        self._stop: asyncio.Event | None = None

    async def run_forever(self) -> None:
        stop = self._stop or asyncio.Event()
        while not stop.is_set():
            did_work = False
            try:
                for _ in range(max(1, self.config.batch_size)):
                    if stop.is_set():
                        break
                    async with self._session_factory() as db:
                        stats = await run_once(db, worker_id=self.worker_id, config=self.config)
                    if stats.claimed == 0:
                        break
                    did_work = True
            except Exception as exc:  # noqa: BLE001 - poll loop survives transient DB outages
                logger.warning("memory_extraction poll error error=%s", type(exc).__name__)
            if not did_work and not stop.is_set():
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=max(0.05, self.config.poll_seconds))

    async def run(self, stop: asyncio.Event) -> None:
        # Stop is checked between jobs; the currently awaited job is allowed to
        # finish.  A process kill past the lease leaves it recoverable by another
        # replica (or by this process after restart).
        self._stop = stop
        await self.run_forever()


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return max(minimum, int(raw)) if raw else default
    except ValueError:
        logger.warning("%s=%r 非法，使用默认值 %d", name, raw, default)
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return max(0.05, float(raw)) if raw else default
    except ValueError:
        logger.warning("%s=%r 非法，使用默认值 %.1f", name, raw, default)
        return default


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.services.memory_extraction_worker")
    parser.add_argument("--once", action="store_true", help="Poll one session/batch then exit")
    args = parser.parse_args(argv)
    setup_logging()
    if os.getenv("CLOSEN_MEMORY_EXTRACTION_WORKER", "0") != "1":
        logger.info("CLOSEN_MEMORY_EXTRACTION_WORKER!=1：抽取 worker 不启动（零认领）")
        return 0

    # Imported only after the explicit switch is on.
    from backend.database import SessionLocal

    config = WorkerConfig(
        poll_seconds=_env_float("CLOSEN_MEMORY_EXTRACTION_POLL_SECONDS", 2.0),
        lease_seconds=_env_int("CLOSEN_MEMORY_EXTRACTION_LEASE_SECONDS", 180),
        batch_size=_env_int("CLOSEN_MEMORY_EXTRACTION_BATCH_SIZE", 10),
        base_backoff_seconds=_env_int("CLOSEN_MEMORY_EXTRACTION_BACKOFF_SECONDS", 30),
        max_backoff_seconds=_env_int("CLOSEN_MEMORY_EXTRACTION_MAX_BACKOFF_SECONDS", 900),
    )
    worker = ExtractionWorker(session_factory=SessionLocal, config=config)
    if args.once:
        async def _once() -> None:
            async with SessionLocal() as db:
                stats = await run_once(db, worker_id=worker.worker_id, config=config)
            logger.info("memory_extraction once stats=%s", vars(stats))
        asyncio.run(_once())
        return 0

    async def _serve() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, ValueError, RuntimeError):
                loop.add_signal_handler(sig, stop.set)
        await worker.run(stop)

    logger.info("memory_extraction worker 启动 worker=%s lease=%ds", worker.worker_id, config.lease_seconds)
    asyncio.run(_serve())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
