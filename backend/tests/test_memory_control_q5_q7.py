"""Q5/Q6/Q7/Q10 · 来源、停用、纠正、过滤、归档的真实流水线/API 测试。"""
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI, Header
from httpx import ASGITransport, AsyncClient

from backend.core.auth import get_current_user
from backend.core.middleware import register_exception_handlers
from backend.database import get_db
from backend.repositories import chat_repository, memory_repository
from backend.routers import memories as memories_router
from backend.services.memory_service import memory_service

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def app(db):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(memories_router.router, prefix="/api/v1")

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    def _user(x_test_user: str | None = Header(default=None)):
        # 仅测试应用：允许单个请求切换身份，以验证真实 HTTP 归属拒绝。
        return x_test_user or "u1"

    app.dependency_overrides[get_current_user] = _user
    return app


async def _memory(db, user_id="u1", content="我喜欢杭州龙井茶", **kw):
    kw.setdefault("category", "preference")
    kw.setdefault("source", "self")
    kw.setdefault("conviction", 0.7)
    return await memory_repository.create(db, user_id, content=content, **kw)


async def test_extract_persists_verified_current_user_source(db, make_user, mock_llm):
    await make_user("u1")
    source = await chat_repository.create(db, "u1", "user", "它是龙井")
    other = await chat_repository.create(db, "u1", "assistant", "助手猜测你喜欢咖啡")
    mock_llm.state["complete_text"] = (
        '[{"content":"用户喜欢龙井","category":"preference","source":"self",'
        '"conviction":0.9,"temporal_type":"stable"}]'
    )
    count = await memory_service.extract_and_store(
        db, "u1", "它是龙井", "zh", source_message_id=source.id,
        history=[{"role": "assistant", "content": "助手猜测你喜欢咖啡"}],
    )
    assert count == 1
    rows = await memory_repository.list(db, "u1")
    assert rows[0].source_message_id == source.id
    assert rows[0].occurred_at == source.created_at
    prompt = mock_llm.calls["complete"][-1]["prompt"]
    assert "助手（仅上下文，不是用户事实）" in prompt

    # 伪造他人/助手来源不得挂到记忆上。
    count = await memory_service.extract_and_store(
        db, "u1", "另一条", "zh", source_message_id=other.id
    )
    assert count == 1
    rows = await memory_repository.list(db, "u1")
    assert all(m.source_message_id != other.id for m in rows)


async def test_source_detail_scoped_and_missing_when_source_deleted(db, make_user):
    await make_user("u1")
    source = await chat_repository.create(db, "u1", "user", "我的原话来源")
    memory = await _memory(db, source_message_id=source.id)
    detail = await memory_service.get_memory(db, memory.id, "u1")
    assert detail.source_excerpt == "我的原话来源"
    assert detail.occurred_at == source.created_at

    # 没有任何删除聊天消息的端点；来源行不可见/物理清理后不得用记忆正文冒充。
    source.user_id = "u2"
    await db.flush()
    detail = await memory_service.get_memory(db, memory.id, "u1")
    assert detail.source_excerpt is None
    source.user_id = "u1"
    await db.delete(source)
    await db.flush()
    detail = await memory_service.get_memory(db, memory.id, "u1")
    assert detail.source_excerpt is None
    assert detail.content != detail.source_excerpt


async def test_source_detail_http_cross_user_is_404(app, db, make_user):
    await make_user("u1")
    memory = await _memory(db)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            f"/api/v1/memories/{memory.id}", headers={"X-Test-User": "u2"}
        )
        assert resp.status_code in (404, 403)
        resp = await client.patch(
            f"/api/v1/memories/{memory.id}/archive",
            json={"archived": True}, headers={"X-Test-User": "u2"},
        )
        assert resp.status_code in (404, 403)


async def test_usage_endpoint_idempotent_and_cross_user_404(app, db, make_user):
    await make_user("u1")
    await make_user("u2")
    memory = await _memory(db)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for enabled in (False, False, True):
            resp = await client.patch(
                f"/api/v1/memories/{memory.id}/usage", json={"inject_enabled": enabled}
            )
            assert resp.status_code == 200
            assert resp.json()["data"]["inject_enabled"] is enabled
        resp = await client.patch(
            f"/api/v1/memories/{memory.id}/usage", json={"inject_enabled": False},
            headers={"X-Test-User": "u2"},
        )
        assert resp.status_code in (404, 403)
        assert await memory_service.set_inject_enabled(db, memory.id, "u1", False)
        with pytest.raises(Exception) as exc:
            await memory_service.set_inject_enabled(db, memory.id, "u2", True)
        assert getattr(exc.value, "code", None) == 40403


async def test_disabled_and_archived_excluded_from_injection_but_searchable(db, make_user, stub_semantic_search):
    await make_user("u1")
    enabled = await _memory(db, content="可注入")
    disabled = await _memory(db, content="已停用", inject_enabled=False)
    archived = await _memory(db, content="已归档", archived_at=NOW)
    rows = []
    for m in (enabled, disabled, archived):
        rows.append({
            "id": m.id, "user_id": m.user_id, "content": m.content,
            "category": m.category, "status": m.status, "source": m.source,
            "conviction_score": m.conviction_score, "created_at": m.created_at,
            "superseded_at": None, "superseded_by": None, "transition_reason": None,
            "emotion_context": None, "labels": None, "similarity": 0.9,
            "inject_enabled": m.inject_enabled, "archived_at": m.archived_at,
        })
    stub_semantic_search["rows"] = rows
    injected = await memory_service.get_memory_context(db, "u1", "查询")
    assert [m.id for m in injected] == [enabled.id]
    public = await memory_service.semantic_search(db, "u1", "查询", limit=10)
    assert {m.id for m in public} == {enabled.id, disabled.id, archived.id}


async def test_explicit_correction_creates_new_id_and_high_confidence(db, make_user):
    await make_user("u1")
    old = await _memory(db, content="我喜欢咖啡", conviction=0.5)
    new = await memory_service.record_version(
        db, "u1", old.id, "sudden", "用户纠正", new_content="我现在只喝茶",
        operation_source="explicit_user",
    )
    assert new.id != old.id
    assert new.conviction >= 0.95
    old_after = await memory_repository.get(db, old.id, "u1")
    assert old_after.status == "superseded"
    assert old_after.superseded_by == new.id


async def test_http_validity_revision_idempotency_and_correction_audit(app, db, make_user):
    from sqlalchemy import select

    from backend.models.memory_audit import MemoryAuditEvent
    from backend.models.source_event import SourceEventOutbox

    await make_user("u1")
    old = await _memory(db, content="我喜欢咖啡")
    await db.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        payload = {
            "valid_from": "2026-12-01T00:00:00Z",
            "valid_to": "2026-12-31T00:00:00Z",
            "scope_type": "work", "scope_id": "project-1",
        }
        first = await client.patch(f"/api/v1/memories/{old.id}/validity", json=payload)
        second = await client.patch(f"/api/v1/memories/{old.id}/validity", json=payload)
        assert first.status_code == second.status_code == 200
        assert first.json()["data"]["revision"] == 2
        assert second.json()["data"]["revision"] == 2
        assert second.json()["data"]["scope_type"] == "work"

        corrected = await client.post("/api/v1/memories/version", json={
            "memory_id": old.id, "transition_type": "sudden",
            "new_content": "我现在只喝茶", "reason": "用户纠正",
        })
        assert corrected.status_code == 200, corrected.text
        new_id = corrected.json()["data"]["id"]

    await db.commit()
    audit_rows = (await db.execute(
        select(
            MemoryAuditEvent.memory_id, MemoryAuditEvent.operation,
            MemoryAuditEvent.from_revision, MemoryAuditEvent.to_revision,
        )
    )).all()
    operations = [tuple(row) for row in audit_rows]
    assert (old.id, "validity_changed", 1, 2) in operations
    assert (old.id, "corrected", 2, 3) in operations
    assert (new_id, "created", 0, 1) in operations
    assert sum(row[1] == "validity_changed" for row in operations) == 1

    event_rows = (await db.execute(
        select(SourceEventOutbox.message_id, SourceEventOutbox.operation).where(
            SourceEventOutbox.memory_revision.is_not(None)
        )
    )).all()
    by_id = {row.message_id: row for row in event_rows}
    assert by_id[f"memsrc-{old.id}-r2"].operation == "validity_changed"
    assert by_id[f"memsrc-{old.id}-r3"].operation == "corrected"
    assert f"memsrc-{new_id}-r1" not in by_id, "initial created rows do not emit invalidation"


async def test_archive_restore_and_default_list_behavior(app, db, make_user):
    await make_user("u1")
    memory = await _memory(db)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.patch(f"/api/v1/memories/{memory.id}/archive", json={"archived": True})
        assert resp.status_code == 200
        archived_at = resp.json()["data"]["archived_at"]
        assert archived_at
        listing = await client.get("/api/v1/memories")
        assert listing.json()["data"] == []
        listing = await client.get("/api/v1/memories?include_archived=true")
        assert [m["id"] for m in listing.json()["data"]] == [memory.id]
        resp = await client.patch(f"/api/v1/memories/{memory.id}/archive", json={"archived": False})
        assert resp.status_code == 200
        assert resp.json()["data"]["archived_at"] is None


async def test_lexical_candidate_and_rrf_trace(db, make_user, stub_semantic_search):
    await make_user("u1")
    exact = await _memory(db, content="承诺和小明周三去杭州")
    other = await _memory(db, content="喜欢咖啡")
    # 无向量的精确记忆也能由词面通道召回。
    exact.embedding = None
    await db.flush()
    stub_semantic_search["rows"] = [{
        "id": other.id, "user_id": "u1", "content": other.content,
        "category": "preference", "status": "current", "source": "self",
        "conviction_score": 0.7, "created_at": other.created_at,
        "superseded_at": None, "superseded_by": None, "transition_reason": None,
        "emotion_context": None, "labels": None, "similarity": 0.8,
        "inject_enabled": True, "archived_at": None,
    }]
    responses, trace = await memory_service.hybrid_search(
        db, "u1", "小明 杭州", [0.1] * 512, limit=5
    )
    assert {m.id for m in responses} == {exact.id, other.id}
    exact_trace = next(c for c in trace["channels"] if c["memory_id"] == exact.id)
    assert exact_trace["vector_rank"] is None
    assert exact_trace["lexical_rank"] == 1


async def test_hybrid_rrf_cannot_resurrect_metadata_excluded_candidate(
    db, make_user, stub_semantic_search
):
    await make_user("u1")
    goal = await _memory(db, content="承诺和小明周三去杭州", category="goal")
    preference = await _memory(db, content="小明喜欢茶", category="preference")
    responses, _ = await memory_service.hybrid_search(
        db, "u1", "小明", [0.1] * 512, limit=5, categories=["goal"],
    )
    assert [m.id for m in responses] == [goal.id]
    assert preference.id not in {m.id for m in responses}
