"""Real-PG account purge coverage for Q6/Q9/Q10 user-scoped tables.

Run against the migrated isolated database with TEST_DATABASE_URL set. The whole
test rolls back, so it exercises PostgreSQL FK/DELETE behavior without leaving a
test account behind.
"""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from backend.core.pg_scheme import psycopg_url
from _pg_env import pg_test_url

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL not set"
)


@pytest.mark.asyncio
async def test_purge_deletes_memory_audit_jobs_outbox_and_lifecycle_state(monkeypatch):
    from backend.services import user_service as user_service_module

    url = psycopg_url(pg_test_url(purpose="Q10 注销真实 PG 级联"))
    engine = create_async_engine(url)
    user_id = f"q10-purge-{uuid.uuid4().hex[:18]}"
    memory_id = str(uuid.uuid4())
    message_id = str(uuid.uuid4())

    async def erased(_user_id):
        return {"erased": True}

    monkeypatch.setattr(user_service_module, "erase_person_data", erased)
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            session = AsyncSession(bind=conn, expire_on_commit=False)
            from backend.models.user import User

            session.add(User(id=user_id, status="deleted"))
            await session.flush()
            from backend.models.memory import Memory

            session.add(Memory(
                id=memory_id, user_id=user_id, content="purge me",
                category="fact", status="current", source="self",
            ))
            await session.flush()
            await conn.execute(text("""
                INSERT INTO memory_audit_events
                    (id,user_id,memory_id,operation,operation_source,to_revision)
                VALUES (:id,:uid,:mid,'created','explicit_user',1)
            """), {"id": str(uuid.uuid4()), "uid": user_id, "mid": memory_id})
            await conn.execute(text("""
                INSERT INTO memory_extraction_jobs
                    (id,user_id,source_message_id,extraction_version)
                VALUES (:id,:uid,:mid,'q5-v1')
            """), {"id": str(uuid.uuid4()), "uid": user_id, "mid": message_id})
            await conn.execute(text("""
                INSERT INTO source_event_outbox (message_id,user_id,source_table,source_id)
                VALUES (:msgid,:uid,'memories',:mid)
            """), {"msgid": f"memsrc-{memory_id}-r2", "uid": user_id, "mid": memory_id})
            await conn.execute(text("""
                INSERT INTO source_lifecycle_state
                    (user_id,source_table,source_id,revision,operation)
                VALUES (:uid,'memories',:mid,2,'inject_disabled')
            """), {"uid": user_id, "mid": memory_id})

            counts = await user_service_module.user_service.purge_user(session, user_id)
            assert counts["memory_audit_events"] == 1
            assert counts["memory_extraction_jobs"] == 1
            assert counts["source_event_outbox"] == 1
            assert counts["source_lifecycle_state"] == 1
            assert counts["memories"] == 1

            for table in (
                "memory_audit_events", "memory_extraction_jobs",
                "source_event_outbox", "source_lifecycle_state",
            ):
                left = (await conn.execute(text(
                    f"SELECT count(*) FROM {table} WHERE user_id=:uid"
                ), {"uid": user_id})).scalar_one()
                assert left == 0, table
            assert (await conn.execute(text(
                "SELECT count(*) FROM users WHERE id=:uid"
            ), {"uid": user_id})).scalar_one() == 0
            await session.close()
            await tx.rollback()
    finally:
        await engine.dispose()
