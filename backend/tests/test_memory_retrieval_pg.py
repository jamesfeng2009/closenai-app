"""Q7/Q10 真实 PostgreSQL + pgvector 检索闸（合成向量，不调用付费 embedding）。

这些用例证明 SQL 过滤、用户隔离、RRF 与只读语义在真实 halfvec/hnsw 上成立；
**不能**据此计算 Recall@5 或宣称 text-embedding-v4 的中文语义质量。缺少
TEST_DATABASE_URL 时 skip；CLOSEN_REQUIRE_PG=1 时缺库直接 fail。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.core.pg_scheme import psycopg_url
from backend.services.memory_service import memory_service
from _pg_env import pg_test_url

pytestmark = pytest.mark.asyncio

DIM = 512
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def _vec(head: float = 1.0) -> list[float]:
    values = [0.0] * DIM
    values[0] = head
    return values


@pytest.fixture
async def pg():
    url = psycopg_url(pg_test_url(purpose="Q7/Q10 pgvector 检索，需 alembic head 后的隔离库"))
    schema = f"q7_{uuid.uuid4().hex[:12]}"
    engine = create_async_engine(
        url,
        connect_args={"options": f"-c search_path={schema},public"},
    )
    async with engine.begin() as conn:
        await conn.execute(text("CREATE SCHEMA " + schema))
        # memories 没有指向 users 的外键；检索只按 user_id 谓词隔离，无需造完整用户行。
        for table in ("memories", "memory_audit_events", "source_event_outbox", "source_lifecycle_state"):
            await conn.execute(text(
                f"CREATE TABLE {table} (LIKE public.{table} INCLUDING ALL)"
            ))
    try:
        # Each connection gets the isolated schema via server_settings, allowing
        # real commits and independent concurrent sessions; cleanup drops only
        # this random schema and never touches public rows.
        session = AsyncSession(bind=engine, expire_on_commit=False, autoflush=False)
        yield session
        await session.close()
    finally:
        await engine.dispose()
        cleanup = create_async_engine(url)
        async with cleanup.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await cleanup.dispose()


async def _add(conn, mid: str, *, user: str = "owner", content: str = "喜欢喝茶",
               status: str = "current", deleted: bool = False, inject: bool = True,
               archived: bool = False, category: str = "preference",
               occurred_at: datetime | None = None, embedding: bool = True) -> None:
    await conn.execute(text("""
        INSERT INTO memories (
            id, user_id, category, content, status, conviction_score, source,
            embedding, drift_score, deleted, inject_enabled, archived_at, occurred_at
        ) VALUES (
            :id, :uid, :category, :content, :status, 0.5, 'self',
            CAST(:embedding AS halfvec), 0, :deleted, :inject, :archived, :occurred_at
        )
    """), {
        "id": mid, "uid": user, "category": category, "content": content,
        "status": status, "deleted": deleted, "inject": inject,
        "archived": NOW if archived else None,
        "occurred_at": occurred_at,
        "embedding": str(_vec()) if embedding else None,
    })


async def _context(conn, **kwargs):
    return await memory_service.get_memory_context(
        conn, kwargs.pop("user_id", "owner"), "茶", query_embedding=_vec(), **kwargs
    )


async def test_pg_lifecycle_audit_outbox_and_idempotent_replay(pg):
    from backend.services.memory_service import memory_service

    await _add(pg, "life", content="生命周期")
    first = await memory_service.set_injection(pg, "owner", "life", False, operation_source="explicit_user")
    assert first.revision == 2 and first.inject_enabled is False
    second = await memory_service.set_injection(pg, "owner", "life", False, operation_source="explicit_user")
    assert second.revision == 2
    await pg.flush()

    audit = (await pg.execute(text(
        "SELECT operation, operation_source, from_revision, to_revision FROM memory_audit_events"
    ))).mappings().all()
    assert [dict(row) for row in audit] == [{
        "operation": "inject_disabled", "operation_source": "explicit_user",
        "from_revision": 1, "to_revision": 2,
    }]
    outbox = (await pg.execute(text(
        "SELECT message_id, operation, memory_revision FROM source_event_outbox"
    ))).mappings().all()
    assert [dict(row) for row in outbox] == [{
        "message_id": "memsrc-life-r2", "operation": "inject_disabled", "memory_revision": 2,
    }]
    other = await memory_service.set_injection(pg, "attacker", "life", True)
    assert other is None


async def test_pg_lifecycle_concurrent_updates_do_not_double_revision(pg):
    import asyncio

    from backend.services.memory_lifecycle_transition import LifecycleRevisionConflict

    await _add(pg, "race", content="并发停用")
    await pg.commit()

    # Two independent sessions race from revision 1. Conditional UPDATE permits
    # exactly one winner; the loser rolls back and must not write audit/outbox.
    engine = pg.bind
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def change(enabled: bool):
        async with factory() as session:
            memory = await memory_service.set_injection(
                session, "owner", "race", enabled, operation_source="explicit_user"
            )
            await session.commit()
            return memory

    results = await asyncio.gather(change(False), change(False), return_exceptions=True)
    conflicts = [item for item in results if isinstance(item, LifecycleRevisionConflict)]
    winners = [item for item in results if item is not None and not isinstance(item, Exception)]
    assert len(winners) == 1 and len(conflicts) == 1, results
    await pg.rollback()
    revision = (await pg.execute(text("SELECT revision, inject_enabled FROM memories WHERE id='race'"))).mappings().one()
    assert revision == {"revision": 2, "inject_enabled": False}
    assert (await pg.execute(text("SELECT count(*) FROM memory_audit_events"))).scalar_one() == 1
    assert (await pg.execute(text("SELECT count(*) FROM source_event_outbox"))).scalar_one() == 1


async def test_pgvector_injection_filters_and_cross_user_isolation(pg):
    await _add(pg, "visible", content="喜欢喝茶", occurred_at=NOW - timedelta(days=1))
    await _add(pg, "disabled", content="停用茶", inject=False)
    await _add(pg, "archived", content="归档茶", archived=True)
    await _add(pg, "deleted", content="删除茶", deleted=True)
    await _add(pg, "superseded", content="旧咖啡", status="superseded")
    await _add(pg, "foreign", user="other", content="别人的茶")

    rows = await _context(pg, limit=20)
    assert [m.id for m in rows] == ["visible"]

    rows = await _context(pg, limit=20, include_superseded=True)
    assert {m.id for m in rows} == {"visible", "superseded"}

    # 公共搜索不把停用/归档当成删除；但仍强制 user_id。
    rows = await _context(pg, limit=20, for_injection=False, include_superseded=True)
    assert {m.id for m in rows} == {"visible", "disabled", "archived", "superseded"}

    statuses_before = (await pg.execute(text(
        "SELECT id,status,superseded_by,reverted_from FROM memories ORDER BY id"
    ))).all()
    await _context(pg, limit=20, include_superseded=True)
    statuses_after = (await pg.execute(text(
        "SELECT id,status,superseded_by,reverted_from FROM memories ORDER BY id"
    ))).all()
    assert statuses_before == statuses_after


async def test_pgvector_explicit_filters_and_lexical_rrf(pg):
    old = NOW - timedelta(days=100)
    recent = NOW - timedelta(days=2)
    await _add(pg, "old-person", content="林川喜欢乌龙茶", occurred_at=old)
    await _add(pg, "recent-goal", content="林川承诺每周跑步", category="goal",
               occurred_at=recent)
    await _add(pg, "other-person", content="小明喜欢红茶", occurred_at=recent)

    since_rows = await _context(pg, limit=20, for_injection=False, since=NOW - timedelta(days=30))
    assert {m.id for m in since_rows} == {"recent-goal", "other-person"}

    category_rows = await _context(pg, limit=20, for_injection=False, categories=["goal"])
    assert [m.id for m in category_rows] == ["recent-goal"]

    person_rows = await _context(pg, limit=20, for_injection=False, person="林川")
    assert {m.id for m in person_rows} == {"old-person", "recent-goal"}

    # 无 embedding 的专名承诺仍可由词面通道召回，且 trace 保留两个通道名次。
    await _add(pg, "lexical-only", content="林川承诺周六去爬山", embedding=False)
    responses, trace = await memory_service.hybrid_search(
        pg, "owner", "林川 承诺 爬山", _vec(), limit=10,
        include_superseded=False, for_injection=False,
    )
    ids = {m.id for m in responses}
    assert {"lexical-only", "old-person", "recent-goal"} <= ids
    lexical = next(c for c in trace["channels"] if c["memory_id"] == "lexical-only")
    assert lexical["vector_rank"] is None
    assert lexical["lexical_rank"] is not None
    assert lexical["rrf_score"] > 0
