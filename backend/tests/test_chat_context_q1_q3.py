"""Q1–Q3 · 服务端对话窗口、单次记忆注入与只读检索的回归集。

这些用例只使用 sqlite + fake LLM，验证确定性流水线；不把它们称作 pgvector
召回率或真实生成质量评测。真实检索/生成基线由 backend/evals/memory 单独标记。
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.ai.llm import llm
from backend.models.memory import Memory
from backend.repositories import chat_repository, memory_repository
import backend.services.chat_service as chat_service_module
from backend.services.chat_service import chat_service
from backend.services.message_generator import (
    HISTORY_MAX_CHARS,
    HISTORY_MAX_MESSAGES,
    message_generator,
    trim_history,
)
from backend.services.memory_service import memory_service

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


async def _message(db, user_id, role, content, *, message_type="reply", at=None, **kwargs):
    return await chat_repository.create(
        db,
        user_id,
        role,
        content,
        message_type=message_type,
        created_at=at or NOW,
        **kwargs,
    )


def _memory_row(memory: Memory, similarity=0.91):
    return {
        "id": memory.id,
        "user_id": memory.user_id,
        "content": memory.content,
        "category": memory.category,
        "status": memory.status,
        "source": memory.source,
        "conviction_score": memory.conviction_score,
        "created_at": memory.created_at,
        "superseded_at": memory.superseded_at,
        "superseded_by": memory.superseded_by,
        "transition_reason": memory.transition_reason,
        "emotion_context": memory.emotion_context,
        "labels": memory.labels,
        "similarity": similarity,
    }


async def _memory(db, user_id="u1", content="用户喜欢绿茶", **kwargs):
    memory = await memory_repository.create(
        db,
        user_id,
        content=content,
        category="preference",
        source="self",
        conviction=0.8,
        **kwargs,
    )
    return memory


def test_trim_history_drops_oldest_whole_messages_and_keeps_latest():
    messages = [
        SimpleNamespace(id=f"m{i}", content="x" * 20) for i in range(4)
    ]
    out = trim_history(messages, max_messages=4, max_chars=45)
    assert [m.id for m in out] == ["m2", "m3"]
    assert trim_history(messages, max_messages=2, max_chars=1000) == messages[-2:]


async def test_context_window_excludes_current_and_non_dialogue_and_is_stable(db):
    for i in range(10):
        await _message(db, "u1", "user" if i % 2 == 0 else "assistant", f"d{i}", at=NOW + timedelta(seconds=i))
    card = await _message(db, "u1", "assistant", "journey card", message_type="proactive", at=NOW + timedelta(seconds=20))
    mood = await _message(db, "u1", "user", "今天很累", message_type="mood_checkin", at=NOW + timedelta(seconds=21))
    other = await _message(db, "u2", "user", "别人的秘密", at=NOW + timedelta(seconds=22))
    current = await _message(db, "u1", "user", " current ", at=NOW + timedelta(seconds=23))

    rows = await chat_repository.get_context_history(
        db, "u1", limit=8, exclude_message_id=current.id
    )
    assert len(rows) == 8
    assert all(m.message_type == "reply" for m in rows)
    assert current.id not in {m.id for m in rows}
    assert card.id not in {m.id for m in rows}
    assert mood.id not in {m.id for m in rows}
    assert other.id not in {m.id for m in rows}
    assert [(m.created_at, m.id) for m in rows] == sorted((m.created_at, m.id) for m in rows)
    assert [m.content for m in rows] == [f"d{i}" for i in range(2, 10)]


async def test_context_window_same_timestamp_uses_id_as_stable_tiebreaker(db):
    for content in ("a", "b", "c"):
        await _message(db, "u1", "user", content, at=NOW)
    rows = await chat_repository.get_context_history(db, "u1", limit=2)
    assert len(rows) == 2
    assert [m.id for m in rows] == sorted(m.id for m in rows)[-2:]


async def test_prepare_chat_turn_returns_current_message_id(db, make_user, monkeypatch):
    await make_user("u1")

    class _Session:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(chat_service_module, "SessionLocal", lambda: _Session())
    message_id = await chat_service.prepare_chat_turn("u1", "你好", "reply")
    assert message_id
    row = await chat_repository.get_by_client_message_id(db, "u1", "missing")
    assert row is None
    current = await db.get(__import__("backend.models.chat", fromlist=["ChatMessage"]).ChatMessage, message_id)
    assert current.content == "你好"


async def test_generate_chat_stream_passes_ordered_history_and_single_current_input(
    db, make_user, mock_llm
):
    await make_user()
    await _message(db, "u1", "user", "我上周去了杭州", at=NOW)
    await _message(db, "u1", "assistant", "杭州之行怎么样？", at=NOW + timedelta(seconds=1))
    current = await _message(db, "u1", "user", "那家茶馆不错", at=NOW + timedelta(seconds=2))

    chunks = [
        chunk
        async for chunk in message_generator.generate_chat_stream(
            db,
            "u1",
            current.content,
            current_message_id=current.id,
        )
    ]
    assert "".join(chunks)
    call = mock_llm.calls["stream"][-1]
    assert call["history"] == [
        {"role": "user", "content": "我上周去了杭州"},
        {"role": "assistant", "content": "杭州之行怎么样？"},
    ]
    assert call["prompt"] == "那家茶馆不错"
    assert call["prompt"].count("那家茶馆不错") == 1


async def test_history_failure_degrades_without_blocking_current_reply(
    db, make_user, monkeypatch, mock_llm
):
    await make_user()

    async def broken_history(*args, **kwargs):
        raise RuntimeError("history unavailable")

    monkeypatch.setattr(chat_repository, "get_context_history", broken_history)
    out = [
        chunk
        async for chunk in message_generator.generate_chat_stream(db, "u1", "在吗")
    ]
    assert "".join(out)
    assert mock_llm.calls["stream"][-1]["history"] == []


async def test_one_embedding_and_one_candidate_search_per_turn(
    db, make_user, stub_semantic_search, mock_llm
):
    await make_user()
    memory = await _memory(db)
    await db.flush()
    stub_semantic_search["rows"] = [_memory_row(memory)]

    context = await message_generator.assemble_chat_context(db, "u1", "我喝什么？")
    assert len(context.memories) == 1
    async for _ in message_generator.emit_chat_tokens(
        db, "u1", "我喝什么？", language="zh", context=context
    ):
        pass
    assert len(mock_llm.calls["embed"]) == 1
    assert context.injected_memory_ids == [memory.id]


async def test_get_memory_context_is_read_only_for_superseded_hit(
    db, make_user, stub_semantic_search, monkeypatch
):
    await make_user()
    old = await _memory(db, content="我以前喜欢咖啡")
    new = await _memory(db, content="我现在喜欢茶")
    old.status = "superseded"
    old.superseded_by = new.id
    await db.flush()
    before = (old.status, old.superseded_by, old.reverted_from, new.status)

    async def forbidden_version(*args, **kwargs):
        raise AssertionError("read path must not write a version")

    monkeypatch.setattr(memory_service, "record_version", forbidden_version)
    stub_semantic_search["rows"] = [_memory_row(old, 0.95), _memory_row(new, 0.9)]
    out = await memory_service.get_memory_context(
        db, "u1", "我以前喜欢咖啡", include_superseded=True
    )
    assert [m.id for m in out] == [old.id, new.id]
    await db.refresh(old)
    await db.refresh(new)
    assert (old.status, old.superseded_by, old.reverted_from, new.status) == before
    assert all(m.regressed is False for m in out)


async def test_context_ids_and_reference_ids_are_distinct_and_scoped(db):
    owner = "u1"
    other = "u2"
    injected = await _memory(db, owner, "真正进入 prompt 的记忆")
    quoted = await _memory(db, owner, "正文逐字引用的原话")
    foreign = await _memory(db, other, "别人的记忆")
    deleted = await _memory(db, owner, "已删除的注入记忆")
    deleted.deleted = True
    old_message = await _message(
        db,
        owner,
        "assistant",
        "回复",
        memory_ids=[quoted.id, foreign.id],
        context_memory_ids=[injected.id, deleted.id, foreign.id],
    )
    wanted = {injected.id, quoted.id, foreign.id, deleted.id}
    rows = await memory_repository.list_by_ids(db, owner, list(wanted))
    by_id = {m.id: m for m in rows}
    assert set(by_id) == {injected.id, quoted.id}
    assert old_message.context_memory_ids.split(",") == [injected.id, deleted.id, foreign.id]


def test_history_constants_are_frozen_to_first_version():
    assert HISTORY_MAX_MESSAGES == 8
    assert HISTORY_MAX_CHARS == 6000


async def test_rpc_excludes_only_matching_current_row(db, make_user, monkeypatch, mock_llm):
    await make_user("u1")
    previous = await _message(db, "u1", "user", "上一轮的话题")
    await _message(db, "u1", "assistant", "上一轮回复", at=NOW + timedelta(seconds=1))
    current = await _message(db, "u1", "user", "本轮新内容", at=NOW + timedelta(seconds=2))

    class _Session:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(chat_service_module, "SessionLocal", lambda: _Session())
    events = [event async for event in chat_service.rpc_chat_stream("u1", "本轮新内容", "reply", "zh")]
    assert events
    history = mock_llm.calls["stream"][-1]["history"]
    assert [m["content"] for m in history] == ["上一轮的话题", "上一轮回复"]
    assert current.content not in [m["content"] for m in history]

    # 找不到本轮同文行时，最近的历史不能被误排除。
    mock_llm.calls["stream"].clear()
    agen = chat_service.rpc_chat_stream("u1", "尚未落库的输入", "reply", "zh")
    async for _ in agen:
        pass
    history = mock_llm.calls["stream"][-1]["history"]
    assert any(m["content"] == "本轮新内容" for m in history)


async def test_rpc_does_not_exclude_older_identical_message_after_assistant_reply(
    db, make_user, monkeypatch, mock_llm
):
    """重复发送同一句话时，旧 user 行已是历史，不能因内容相同被误删。"""
    await make_user("u1")
    repeated = await _message(db, "u1", "user", "在吗")
    await _message(db, "u1", "assistant", "我在", at=NOW + timedelta(seconds=1))

    class _Session:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(chat_service_module, "SessionLocal", lambda: _Session())
    async for _ in chat_service.rpc_chat_stream("u1", "在吗", "reply", "zh"):
        pass
    history = mock_llm.calls["stream"][-1]["history"]
    assert [m["content"] for m in history] == ["在吗", "我在"]
    assert repeated.id  # 明确保留的是旧行；当前输入由 LLM 单独追加。


async def test_http_sse_done_and_history_share_persisted_context(
    db, make_user, monkeypatch, stub_semantic_search, mock_llm
):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.core.auth import get_current_user
    from backend.core.middleware import register_exception_handlers
    from backend.database import get_db
    from backend.routers import chat as chat_router

    await make_user("u1", ai_consent=True)
    memory = await _memory(db, content="本轮真正注入的记忆")
    await db.flush()
    stub_semantic_search["rows"] = [_memory_row(memory)]

    class _Session:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(chat_service_module, "SessionLocal", lambda: _Session())
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(chat_router.router, prefix="/api/v1")

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: "u1"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/v1/chat/stream", json={"content": "继续说"})
        assert resp.status_code == 200, resp.text
        events = [
            __import__("json").loads(line[6:])
            for line in resp.text.splitlines() if line.startswith("data: ")
        ]
        done = next(e for e in events if e["type"] == "done")
        assert done["assistant_message_id"]
        # 生成前检索一次；done 后的抽取是另一条写入路径，不计入本轮注入检索。
        assert len(mock_llm.calls["embed"]) == 1
        assert any(e["type"] == "memory_context" for e in events)

        history = await client.get("/api/v1/chat/history?limit=20")
        assert history.status_code == 200
        items = history.json()["data"]
        assistant = next(i for i in items if i["id"] == done["assistant_message_id"])
        assert [m["memory_id"] for m in assistant["context_memories"]] == [memory.id]
        assert assistant["memory_refs"] == []
        # 旧用户行没有留痕信息，冻结为 null，而不是伪造空数组。
        user_row = next(i for i in items if i["role"] == "user")
        assert user_row["context_memories"] is None

        # 已删除的注入来源不再通过历史回传正文。
        memory.deleted = True
        await db.flush()
        history = await client.get("/api/v1/chat/history?limit=20")
        assistant = next(
            i for i in history.json()["data"] if i["id"] == done["assistant_message_id"]
        )
        assert assistant["context_memories"] == []
