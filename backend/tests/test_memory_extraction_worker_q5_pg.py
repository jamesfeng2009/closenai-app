"""Q5 durable-job concurrency and lease fencing on real PostgreSQL.

No LLM is called. The cases exercise FOR UPDATE SKIP LOCKED, independent
commits, expired-lease recovery and stale-owner completion fencing. Set
TEST_DATABASE_URL to a migrated isolated database.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.core.pg_scheme import psycopg_url
from backend.models.memory_audit import MemoryExtractionJob
from backend.services import memory_extraction_job_service as jobs
from _pg_env import pg_test_url

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set"),
]

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
async def session_factory():
    url = psycopg_url(pg_test_url(purpose="Q5 并发抽取任务真实 PG"))
    schema = f"q5jobs_{uuid.uuid4().hex[:12]}"
    engine = create_async_engine(url, connect_args={"options": f"-c search_path={schema},public"})
    async with engine.begin() as conn:
        await conn.execute(text("CREATE SCHEMA " + schema))
        await conn.execute(text(
            "CREATE TABLE memory_extraction_jobs "
            "(LIKE public.memory_extraction_jobs INCLUDING ALL)"
        ))
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()
        cleanup = create_async_engine(url)
        async with cleanup.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await cleanup.dispose()


async def _seed(factory, job_id: str, **overrides) -> None:
    values = dict(
        id=job_id, user_id="q5-user", source_message_id=str(uuid.uuid4()),
        history_message_ids="[]", language="zh", status="pending", attempt_count=0,
        max_attempts=3, available_at=NOW, extraction_version="q5-pg-test",
        created_at=NOW, updated_at=NOW,
    )
    values.update(overrides)
    async with factory() as db:
        db.add(MemoryExtractionJob(**values))
        await db.commit()


async def _get(factory, job_id: str) -> MemoryExtractionJob:
    async with factory() as db:
        row = await db.get(MemoryExtractionJob, job_id)
        assert row is not None
        return row


async def test_skip_locked_never_claims_same_job_twice(session_factory):
    job_id = str(uuid.uuid4())
    await _seed(session_factory, job_id)

    async def claim(owner: str):
        async with session_factory() as db:
            row = await jobs.claim_next(db, owner=owner, now=NOW, lease_seconds=60)
            await db.commit()
            return row.id if row else None

    first, second = await asyncio.gather(claim("worker-a"), claim("worker-b"))
    assert sorted(value is not None for value in (first, second)) == [False, True]
    row = await _get(session_factory, job_id)
    assert row.status == "running" and row.attempt_count == 1
    assert row.lease_owner in {"worker-a", "worker-b"}


async def test_expired_lease_recovered_and_stale_owner_cannot_complete(session_factory):
    job_id = str(uuid.uuid4())
    await _seed(
        session_factory, job_id, status="running", attempt_count=1,
        lease_owner="worker-old", leased_until=NOW - timedelta(seconds=1),
    )
    async with session_factory() as db:
        claimed = await jobs.claim_next(db, owner="worker-new", now=NOW, lease_seconds=60)
        assert claimed is not None and claimed.id == job_id
        await db.commit()

    async with session_factory() as db:
        stale = await jobs.mark_succeeded(db, job_id=job_id, owner="worker-old", now=NOW)
        await db.commit()
        assert stale is False
    async with session_factory() as db:
        current = await jobs.mark_succeeded(db, job_id=job_id, owner="worker-new", now=NOW)
        await db.commit()
        assert current is True
    row = await _get(session_factory, job_id)
    assert row.status == "succeeded" and row.attempt_count == 2 and row.lease_owner is None


async def test_failure_backoff_then_dead_letter_is_owner_fenced(session_factory):
    job_id = str(uuid.uuid4())
    await _seed(
        session_factory, job_id, status="running", attempt_count=1,
        lease_owner="worker-a", leased_until=NOW + timedelta(minutes=3),
    )
    async with session_factory() as db:
        job = await db.get(MemoryExtractionJob, job_id)
        retry_at = await jobs.mark_failed(
            db, job=job, owner="worker-a", error=RuntimeError("provider secret must not persist"),
            now=NOW, base_backoff_seconds=30,
        )
        await db.commit()
        assert retry_at == NOW + timedelta(seconds=30)
    row = await _get(session_factory, job_id)
    assert row.status == "pending" and row.last_error == "RuntimeError"

    async with session_factory() as db:
        job = await db.get(MemoryExtractionJob, job_id)
        job.status = "running"
        job.lease_owner = "worker-a"
        job.attempt_count = 3
        job.max_attempts = 3
        await db.flush()
        retry_at = await jobs.mark_failed(
            db, job=job, owner="worker-a", error=RuntimeError("again"), now=NOW,
        )
        await db.commit()
        assert retry_at is None
    row = await _get(session_factory, job_id)
    assert row.status == "failed" and row.finished_at is not None
