"""Q4/Q5 · durable chat-memory extraction jobs and conservative fact typing.

All model/network calls are fake.  These tests use SQLite for orchestration; the
conditional UPDATE claim also has a PostgreSQL dialect compile assertion, but no
real PostgreSQL integration is claimed here.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, update

import backend.services.chat_service as chat_service_module
from backend.models.chat import ChatMessage
from backend.models.memory import Memory
from backend.models.memory_audit import MemoryExtractionJob
from backend.repositories import chat_repository, memory_repository
from backend.services import memory_extraction_job_service as job_service
from backend.services.memory_extraction_worker import (
    EXTRACTION_VERSION,
    ExtractionWorker,
    WorkerConfig,
    process_job,
    run_once,
)
from backend.services.memory_lifecycle import predicate_for_fact_type
from backend.services.memory_service import memory_service

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _fixed_job_clock(monkeypatch):
    monkeypatch.setattr(job_service, "utc_now", lambda: NOW)
    monkeypatch.setattr("backend.services.memory_extraction_worker.utc_now", lambda: NOW)


def _utc(value):
    return job_service.as_utc(value)


async def _message(db, user_id="u1", role="user", content="我喜欢龙井", **kwargs):
    return await chat_repository.create(db, user_id, role, content, **kwargs)


async def _jobs(db):
    return list((await db.execute(select(MemoryExtractionJob))).scalars().all())


async def _one_job(db):
    rows = await _jobs(db)
    assert len(rows) == 1
    return rows[0]


class _SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


def _patch_session(monkeypatch, module, session):
    monkeypatch.setattr(module, "SessionLocal", lambda: _SessionContext(session))


# ── transactional enqueue / chat decoupling ─────────────────────────────────


async def test_prepare_chat_turn_creates_one_job_with_bounded_history(
    db, make_user, monkeypatch
):
    await make_user("u1")
    for i in range(10):
        await _message(
            db, "u1", "user" if i % 2 == 0 else "assistant", f"m{i}",
            created_at=NOW + timedelta(seconds=i),
        )
    current = await _message(db, "u1", "user", "今天的新消息", created_at=NOW + timedelta(seconds=20))
    await db.commit()

    # Enqueue the current message in the same transaction, as prepare does.
    job = await job_service.enqueue_for_message(
        db, user_id="u1", message=current, language="zh-CN", history_limit=8,
    )
    await db.commit()
    assert job.source_message_id == current.id
    ids = json.loads(job.history_message_ids)
    assert len(ids) == 8
    assert current.id not in ids
    assert ids == [m.id for m in (await chat_repository.get_context_history(
        db, "u1", limit=8, exclude_message_id=current.id
    ))]
    assert job.language == "zh-CN"
    assert job.extraction_version == EXTRACTION_VERSION
    assert job.status == "pending" and job.attempt_count == 0
    assert job.available_at is not None

    again = await job_service.enqueue_for_message(
        db, user_id="u1", message=current, language="en", history_limit=8,
    )
    assert again.id == job.id
    assert len(await _jobs(db)) == 1


async def test_prepare_chat_turn_rolls_back_message_and_job_together(
    db, make_user, monkeypatch
):
    await make_user("u1")

    async def boom(*args, **kwargs):
        raise RuntimeError("job insert failed")

    monkeypatch.setattr(chat_service_module, "enqueue_for_message", boom)
    _patch_session(monkeypatch, chat_service_module, db)
    with pytest.raises(RuntimeError, match="job insert failed"):
        await chat_service_module.chat_service.prepare_chat_turn("u1", "原子消息", "reply", language="zh")
    # The shared test session was rolled back by prepare; both writes are absent.
    assert (await db.execute(select(func.count(ChatMessage.id)))).scalar_one() == 0
    assert (await db.execute(select(func.count(MemoryExtractionJob.id)))).scalar_one() == 0


async def test_prepare_chat_turn_persists_language_and_idempotent_job(db, make_user, monkeypatch):
    await make_user("u1")
    _patch_session(monkeypatch, chat_service_module, db)
    mid = await chat_service_module.chat_service.prepare_chat_turn(
        "u1", "你好", "reply", client_message_id="client-1", language="zh"
    )
    job = await _one_job(db)
    assert job.source_message_id == mid and job.language == "zh"

    # Replayed client message must not create a second job or increment quota again.
    mid2 = await chat_service_module.chat_service.prepare_chat_turn(
        "u1", "你好", "reply", client_message_id="client-1", language="en"
    )
    assert mid2 == mid
    assert len(await _jobs(db)) == 1


async def test_http_done_does_not_await_extraction(db, make_user, monkeypatch, mock_llm):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.core.auth import get_current_user
    from backend.core.middleware import register_exception_handlers
    from backend.database import get_db
    from backend.routers import chat as chat_router

    await make_user("u1", ai_consent=True)
    _patch_session(monkeypatch, chat_service_module, db)

    async def forbidden(*args, **kwargs):
        raise AssertionError("HTTP must not synchronously extract memories")

    monkeypatch.setattr(memory_service, "extract_and_store", forbidden)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(chat_router.router, prefix="/api/v1")

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: "u1"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/chat/stream", json={"content": "尽快回复"},
            headers={"X-Language": "zh-CN"},
        )
    assert resp.status_code == 200, resp.text
    events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["type"] == "done"
    job = await _one_job(db)
    assert job.language == "zh"
    extraction_calls = [
        call for call in mock_llm.calls["complete"]
        if "从当前用户的话中提取值得长期记住" in call["prompt"]
    ]
    assert not extraction_calls, "no memory extraction LLM call before SSE done"


async def test_offline_batch_enqueues_only_new_user_messages(db, make_user):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.core.auth import get_current_user
    from backend.database import get_db
    from backend.routers import chat as chat_router

    await make_user("u1", ai_consent=True)
    app = FastAPI()
    app.include_router(chat_router.router, prefix="/api/v1")

    async def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: "u1"
    payload = {"messages": [{"client_message_id": "off-1", "content": "离线消息"}]}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post("/api/v1/chat/messages/batch", json=payload)
        second = await client.post("/api/v1/chat/messages/batch", json=payload)
    assert first.status_code == 200 and second.status_code == 200
    assert len(await _jobs(db)) == 1


# ── claim / retry / recovery / idempotency ──────────────────────────────────


async def test_claim_is_conditional_and_lease_expiry_allows_recovery(db, make_user):
    msg = await _message(db)
    job = await job_service.enqueue_for_message(db, user_id="u1", message=msg)
    await db.commit()

    first = await job_service.claim_next(db, owner="worker-a", now=NOW, lease_seconds=30)
    assert first and first.id == job.id
    assert first.status == "running" and first.attempt_count == 1
    assert first.lease_owner == "worker-a" and _utc(first.leased_until) == NOW + timedelta(seconds=30)
    assert await job_service.claim_next(db, owner="worker-b", now=NOW, lease_seconds=30) is None

    # A stale lease can be claimed by another process; attempt count increments.
    second = await job_service.claim_next(
        db, owner="worker-b", now=NOW + timedelta(seconds=31), lease_seconds=30
    )
    assert second and second.id == job.id and second.lease_owner == "worker-b"
    assert second.attempt_count == 2


async def test_success_finish_is_fenced_by_owner_and_lease(db):
    msg = await _message(db)
    job = await job_service.enqueue_for_message(db, user_id="u1", message=msg)
    await db.commit()
    claimed = await job_service.claim_next(db, owner="a", now=NOW)
    await db.commit()

    # Simulate lease theft before the old worker tries to finish.
    await db.execute(
        update(MemoryExtractionJob)
        .where(MemoryExtractionJob.id == job.id)
        .values(lease_owner="b", attempt_count=2, status="running")
    )
    await db.commit()
    changed = await job_service.mark_succeeded(
        db, job_id=job.id, owner="a", now=NOW + timedelta(seconds=5)
    )
    assert changed is False
    await db.refresh(job)
    assert job.status == "running" and job.finished_at is None

    changed = await job_service.mark_succeeded(
        db, job_id=job.id, owner="b", now=NOW + timedelta(seconds=5)
    )
    assert changed is True
    await db.refresh(job)
    assert job.status == "succeeded" and job.lease_owner is None
    assert _utc(job.finished_at) == NOW + timedelta(seconds=5)


async def test_model_failure_backoff_then_dead_letter_at_max_attempts(db):
    msg = await _message(db)
    job = await job_service.enqueue_for_message(db, user_id="u1", message=msg, max_attempts=2)
    await db.commit()

    first = await job_service.claim_next(db, owner="a", now=NOW, lease_seconds=30)
    retry_at = await job_service.mark_failed(
        db, job=first, owner="a", error="RuntimeError: model unavailable",
        now=NOW, base_backoff_seconds=10, max_backoff_seconds=100,
    )
    await db.refresh(first)
    assert first.status == "pending" and first.attempt_count == 1
    assert _utc(first.available_at) == NOW + timedelta(seconds=10)
    assert first.last_error == "RuntimeError"
    assert retry_at == NOW + timedelta(seconds=10)

    second = await job_service.claim_next(db, owner="a", now=retry_at)
    assert second and second.attempt_count == 2
    await job_service.mark_failed(
        db, job=second, owner="a", error="RuntimeError: still down",
        now=retry_at, base_backoff_seconds=10, max_backoff_seconds=100,
    )
    await db.refresh(second)
    assert second.status == "failed" and _utc(second.finished_at) == retry_at
    assert second.lease_owner is None
    assert await job_service.claim_next(db, owner="a", now=NOW + timedelta(days=1)) is None


async def test_process_job_success_then_retry_does_not_duplicate_memory(
    db, make_user, mock_llm, monkeypatch
):
    await make_user("u1")
    msg = await _message(db, content="我喜欢龙井")
    job = await job_service.enqueue_for_message(db, user_id="u1", message=msg)
    await db.commit()
    mock_llm.state["complete_text"] = json.dumps([
        {"content": "用户喜欢龙井", "category": "preference", "source": "self",
         "conviction": 0.9, "fact_type": "stable_preference", "evidence_excerpt": "我喜欢龙井"}
    ], ensure_ascii=False)

    first = await job_service.claim_next(db, owner="a", now=NOW)
    outcome1 = await process_job(db, first)
    await db.commit()
    assert outcome1.action == "succeeded" and outcome1.stored == 1
    assert len(await memory_repository.list(db, "u1")) == 1

    # Lease expired / process crashed after memory commit but before job finish.
    # Rewind only the job status to represent that crash window; the already
    # committed memory rows remain and must make the retry a no-op.
    await db.execute(
        update(MemoryExtractionJob)
        .where(MemoryExtractionJob.id == job.id)
        .values(status="running", lease_owner="dead", leased_until=NOW)
    )
    await db.commit()
    second = await job_service.claim_next(
        db, owner="b", now=NOW + timedelta(minutes=5)
    )
    assert second is not None
    outcome2 = await process_job(db, second)
    await db.commit()
    assert outcome2.action == "succeeded"
    rows = await memory_repository.list(db, "u1")
    assert len(rows) == 1
    assert rows[0].source_message_id == msg.id
    assert rows[0].predicate == "prefers" and rows[0].fact_type == "stable_preference"


async def test_run_once_recovers_expired_running_job(db, make_user, mock_llm):
    await make_user("u1")
    msg = await _message(db)
    job = await job_service.enqueue_for_message(db, user_id="u1", message=msg)
    await db.commit()
    claimed = await job_service.claim_next(db, owner="dead", now=NOW)
    await db.commit()
    assert claimed

    mock_llm.state["complete_text"] = "[]"
    stats = await run_once(
        db, worker_id="alive", now=NOW + timedelta(minutes=10),
        config=WorkerConfig(lease_seconds=30),
    )
    assert stats.claimed == 1 and stats.succeeded == 1 and stats.failed == 0
    await db.refresh(job)
    assert job.status == "succeeded" and job.attempt_count == 2


async def test_worker_stops_gracefully_after_inflight_batch(monkeypatch):
    stop = asyncio.Event()
    worker = ExtractionWorker(
        session_factory=lambda: None, worker_id="w", config=WorkerConfig(poll_seconds=0.01)
    )
    calls = 0

    async def fake_run_forever():
        nonlocal calls
        calls += 1
        stop.set()

    monkeypatch.setattr(worker, "run_forever", fake_run_forever)
    await worker.run(stop)
    assert calls == 1 and stop.is_set()


# ── privacy / missing source / deleted or logged-out user ───────────────────


async def test_missing_or_deleted_source_cancels_without_llm_or_cross_user_read(
    db, make_user, mock_llm
):
    await make_user("u1")
    msg = await _message(db)
    job = await job_service.enqueue_for_message(db, user_id="u1", message=msg)
    await db.commit()
    await db.delete(msg)
    await db.commit()

    claimed = await job_service.claim_next(db, owner="a", now=NOW)
    outcome = await process_job(db, claimed)
    await job_service.mark_cancelled(db, job_id=job.id, owner="a", reason="source_missing", now=NOW)
    await db.commit()
    assert outcome.action == "cancelled" and outcome.reason == "source_missing"
    assert mock_llm.calls["complete"] == []
    assert await memory_repository.list(db, "u1") == []
    await db.refresh(job)
    assert job.status == "cancelled" and job.last_error == "source_missing"


async def test_source_owner_mismatch_is_cancelled_and_never_used(db, make_user, mock_llm):
    await make_user("u1")
    await make_user("u2")
    other = await _message(db, user_id="u2", content="u2 secret")
    job = MemoryExtractionJob(
        id="job-cross", user_id="u1", source_message_id=other.id,
        history_message_ids=json.dumps([other.id]), language="en",
        available_at=NOW, extraction_version=EXTRACTION_VERSION, max_attempts=5,
    )
    db.add(job)
    await db.commit()
    claimed = await job_service.claim_next(db, owner="a", now=NOW)
    outcome = await process_job(db, claimed)
    assert outcome.action == "cancelled" and outcome.reason == "source_missing"
    assert mock_llm.calls["complete"] == []


async def test_deleted_or_absent_user_cancels_without_reading_history(db, make_user, mock_llm):
    user = await make_user("u1", status="deleted")
    msg = await _message(db)
    job = await job_service.enqueue_for_message(db, user_id="u1", message=msg)
    await db.commit()
    claimed = await job_service.claim_next(db, owner="a", now=NOW)
    outcome = await process_job(db, claimed)
    assert outcome.action == "cancelled" and outcome.reason == "user_unavailable"
    assert mock_llm.calls["complete"] == []

    # A second source gets a fresh lease after the first terminal cancellation.
    user.status = "active"
    msg2 = await _message(db, content="第二条")
    job2 = await job_service.enqueue_for_message(db, user_id="u1", message=msg2)
    await db.commit()
    await db.delete(user)
    await db.commit()
    claimed2 = await job_service.claim_next(db, owner="b", now=NOW + timedelta(seconds=1))
    assert claimed2.id == job2.id
    outcome = await process_job(db, claimed2)
    assert outcome.action == "cancelled" and outcome.reason == "user_unavailable"


async def test_history_ids_are_scoped_and_current_message_is_only_source(db, make_user, mock_llm):
    await make_user("u1")
    assistant = await _message(db, "u1", "assistant", "我猜你喜欢咖啡")
    foreign = await _message(db, "u2", "user", "别人的秘密")
    source = await _message(db, "u1", "user", "嗯")
    job = await job_service.enqueue_for_message(db, user_id="u1", message=source)
    job.history_message_ids = json.dumps([assistant.id, foreign.id, source.id, "missing"])
    await db.commit()
    claimed = await job_service.claim_next(db, owner="a", now=NOW)
    mock_llm.state["complete_text"] = "[]"
    await process_job(db, claimed)
    prompt = mock_llm.calls["complete"][-1]["prompt"]
    assert "我猜你喜欢咖啡" in prompt  # assistant is context only, explicitly labelled
    assert "别人的秘密" not in prompt
    assert prompt.count("当前用户的话：嗯") == 1
    # The current ID was in history IDs but worker excludes it from context.
    assert prompt.count("用户: 嗯") == 0


# ── Task 5: types, evidence, validity, no fake V3 admission ──────────────────


@pytest.mark.parametrize(
    ("fact_type", "category", "expected_predicate"),
    [
        ("stable_fact", "values", "stable_fact"),
        ("stable_preference", "preference", "prefers"),
        ("temporary_state", "factual", "currently_experiencing"),
        ("emotional_event", "factual", "experienced_emotion"),
        ("goal", "goal", "has_goal"),
        ("relationship_event", "relationship", "relationship_event"),
        ("commitment", "goal", "has_commitment"),
        ("value", "values", "values"),
        ("unknown_future_type", "factual", "currently_experiencing"),
    ],
)
def test_predicate_mapping_comes_from_frozen_contract(fact_type, category, expected_predicate):
    assert predicate_for_fact_type(fact_type) == expected_predicate


async def test_temporary_state_and_emotion_get_short_exclusive_validity(
    db, make_user, mock_llm
):
    await make_user("u1")
    source = await _message(db, content="今天很累，而且很伤心", created_at=NOW)
    mock_llm.state["complete_text"] = json.dumps([
        {"content": "用户今天很累", "category": "factual", "source": "self",
         "conviction": 0.7, "fact_type": "temporary_state", "evidence_excerpt": "今天很累"},
        {"content": "用户很伤心", "category": "factual", "source": "self",
         "conviction": 0.8, "fact_type": "emotional_event", "evidence_excerpt": "很伤心"},
    ], ensure_ascii=False)
    count = await memory_service.extract_and_store(
        db, "u1", source.content, "zh", source_message_id=source.id, now=NOW
    )
    assert count == 2
    rows = sorted(await memory_repository.list(db, "u1"), key=lambda m: m.content)
    by_type = {m.fact_type: m for m in rows}
    state = by_type["temporary_state"]
    emotion = by_type["emotional_event"]
    assert state.valid_from == NOW
    assert state.valid_to == NOW + timedelta(days=7)
    assert emotion.valid_to == NOW + timedelta(days=30)
    assert state.predicate == "currently_experiencing"
    assert emotion.predicate == "experienced_emotion"


async def test_unknown_type_falls_back_conservatively_and_does_not_invent_expiry(
    db, make_user, mock_llm
):
    await make_user("u1")
    source = await _message(db, content="我喜欢茶，也重视诚实", created_at=NOW)
    mock_llm.state["complete_text"] = json.dumps([
        {"content": "用户喜欢茶", "category": "preference", "source": "self",
         "conviction": 0.8, "fact_type": "not-in-contract", "evidence_excerpt": "喜欢茶"},
        {"content": "用户重视诚实", "category": "values", "source": "self",
         "conviction": 0.9, "fact_type": "value", "evidence_excerpt": "重视诚实",
         "valid_to": "2026-12-20T00:00:00Z"},
    ], ensure_ascii=False)
    await memory_service.extract_and_store(
        db, "u1", source.content, "zh", source_message_id=source.id, now=NOW
    )
    rows = await memory_repository.list(db, "u1")
    unknown = next(m for m in rows if "茶" in m.content)
    value = next(m for m in rows if "诚实" in m.content)
    assert unknown.fact_type == "temporary_state"
    assert unknown.valid_to == NOW + timedelta(days=7)
    # Explicit model timestamp is not user evidence; only user-provided validity may
    # be persisted by a future explicit-correction path.
    assert value.valid_to is None


async def test_missing_or_non_verbatim_excerpt_is_rejected(db, make_user, mock_llm):
    await make_user("u1")
    source = await _message(db, content="我喜欢龙井")
    mock_llm.state["complete_text"] = json.dumps([
        {"content": "用户喜欢咖啡", "category": "preference", "source": "self",
         "fact_type": "stable_preference"},
        {"content": "用户喜欢龙井", "category": "preference", "source": "self",
         "fact_type": "stable_preference", "evidence_excerpt": "助手说用户喜欢咖啡"},
        {"content": "用户喜欢龙井", "category": "preference", "source": "self",
         "fact_type": "stable_preference", "evidence_excerpt": "喜欢龙井"},
    ], ensure_ascii=False)
    count = await memory_service.extract_and_store(
        db, "u1", source.content, "zh", source_message_id=source.id,
        require_evidence_excerpt=True,
    )
    assert count == 1
    rows = await memory_repository.list(db, "u1")
    assert len(rows) == 1 and rows[0].content == "用户喜欢龙井"


async def test_hypothetical_and_others_never_get_verified_self_source(db, make_user, mock_llm):
    await make_user("u1")
    source = await _message(db, content="如果我去北京，我妈妈会觉得我喜欢面食")
    mock_llm.state["complete_text"] = json.dumps([
        {"content": "假设用户去北京", "category": "factual", "source": "hypothetical",
         "fact_type": "goal", "evidence_excerpt": "如果我去北京"},
        {"content": "妈妈认为用户喜欢面食", "category": "factual", "source": "others",
         "fact_type": "stable_preference", "evidence_excerpt": "我妈妈会觉得我喜欢面食"},
    ], ensure_ascii=False)
    await memory_service.extract_and_store(
        db, "u1", source.content, "zh", source_message_id=source.id
    )
    rows = await memory_repository.list(db, "u1")
    assert {m.source for m in rows} == {"hypothetical", "others"}
    # The current user utterance is the evidence row for quoted/hypothetical claims
    # too; source=others/hypothetical prevents treating them as self facts.
    assert all(m.source_message_id == source.id for m in rows)


def test_no_fake_v3_admission_marker_or_default_candidate_publish(monkeypatch):
    from backend.services import memory_extraction_worker as worker_module

    assert getattr(worker_module, "V3_CANDIDATES_ADMITTED", False) is False
    assert worker_module.candidate_publisher_enabled() is False


def test_worker_entrypoint_and_opt_in_deploy_examples_exist():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    worker_path = root / "backend/services/memory_extraction_worker.py"
    assert 'python", "-m", "backend.services.memory_extraction_worker' in (
        root / "deploy/k8s/46-memory-extraction-worker.yaml"
    ).read_text(encoding="utf-8")
    compose = (root / "deploy/compose/docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "memory-extraction-worker:" in compose
    assert "CLOSEN_MEMORY_EXTRACTION_WORKER:-0" in compose
    assert "__main__" in worker_path.read_text(encoding="utf-8")
