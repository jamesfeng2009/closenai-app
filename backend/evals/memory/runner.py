"""Executable Q4 v1 runner: deterministic sqlite pipeline, not real quality eval.

The runner deliberately owns its DB/LLM/search setup.  It does not mutate global
conftest and never reports vector recall or LLM claim quality as measured unless
the separately gated real evaluation layers are enabled.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import backend.models  # noqa: F401
from backend.ai.llm import llm
from backend.config import settings
from backend.core.errors import AppException
from backend.database import Base
from backend.models.memory import Memory
from backend.repositories import chat_repository, memory_repository, user_repository
from backend.services import message_generator as generator_module
from backend.services.memory_service import memory_service

DATASET_VERSION = "v1"
CASE_DIR = Path(__file__).parent / "cases" / DATASET_VERSION
REPORT_DIR = Path(__file__).parent / "reports"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
FILES = ("context.json", "retrieval.json", "write.json", "control.json", "i18n.json", "generation.json")
GROUP_TOTALS = {"A": 10, "B": 10, "C": 12, "D": 10, "E": 8, "F": 10}
GROUP_SMOKE = {"A": 6, "B": 5, "C": 6, "D": 6, "E": 4, "F": 3}
REQUIRED_EXPECTED = {
    "expected_history_message_ids", "expected_context_memory_ids", "must_not_inject_ids",
    "expected_memory_states", "expected_source_message_id", "required_claims",
    "forbidden_claims", "expected_api_fields",
}


def validate_dataset(cases: list[dict[str, Any]]) -> None:
    ids = [case["case_id"] for case in cases]
    assert len(ids) == 60 and len(set(ids)) == 60
    counts = Counter(c["primary_group"] for c in cases)
    smoke_counts = Counter(c["primary_group"] for c in cases if c["smoke"])
    assert dict(counts) == GROUP_TOTALS
    assert dict(smoke_counts) == GROUP_SMOKE
    for case in cases:
        assert case["version"] == DATASET_VERSION
        assert case["data_classification"] == "synthetic"
        assert REQUIRED_EXPECTED <= set(case["expected"])
        assert len(case["primary_group"]) == 1


def load_cases(*, smoke: bool | None = None) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for filename in FILES:
        payload = json.loads((CASE_DIR / filename).read_text(encoding="utf-8"))
        assert payload["dataset_version"] == DATASET_VERSION
        cases.extend(payload["cases"])
    validate_dataset(cases)
    if smoke is not None:
        cases = [case for case in cases if case["smoke"] is smoke]
    return cases


def missing_capability(case: dict[str, Any]) -> str | None:
    required = case.get("required_capability")
    if required == "pgvector":
        if not os.getenv("MEMORY_EVAL_REAL_PGVECTOR_URL"):
            return "MEMORY_EVAL_REAL_PGVECTOR_URL 未设置；sqlite stub 不能计算 Recall@5"
        return "真实 pgvector 评测执行器尚未接入本 v1 runner"
    if required == "real_llm":
        if os.getenv("MEMORY_EVAL_REAL_LLM") != "1":
            return "MEMORY_EVAL_REAL_LLM!=1；fake LLM 不断言真实生成/抽取质量"
        return "真实 LLM 预算与版本化评测尚未批准/接入本 v1 runner"
    if required == "v3_insight":
        return "V3 insight 门判定/证据闭环不在本 runner，需 Go/V3 专用评测"
    if required == "isolated_account_cascade":
        return "注销物理级联仅允许在隔离测试库执行，v1 默认不运行破坏性场景"
    return required


class Runner:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.engine = None
        self.db: AsyncSession | None = None
        self.calls = {"embed": [], "complete": [], "stream": [], "search": 0, "version": []}
        self.rows: list[dict[str, Any]] = []
        self.case: dict[str, Any] = {}
        self.messages: dict[str, Any] = {}
        self.memories: dict[str, Any] = {}
        self.users: set[str] = set()
        self._original_record_version = memory_service.record_version

    async def __aenter__(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(bind=self.engine, class_=AsyncSession,
                                    expire_on_commit=False, autoflush=False)
        self.db = factory()
        self._install_fakes()
        return self

    async def __aexit__(self, *exc):
        if self.db is not None:
            await self.db.close()
        if self.engine is not None:
            await self.engine.dispose()

    def _install_fakes(self):
        async def fake_embed(texts, dim=None):
            self.calls["embed"].append(list(texts))
            return [[0.01] * 512 for _ in texts]

        async def fake_complete(prompt, **kwargs):
            self.calls["complete"].append({"prompt": prompt, **kwargs})
            response = self.case.get("operation", {}).get("response")
            conflict = self.case.get("operation", {}).get("conflict_response")
            if conflict is not None and "conflicts_with" in prompt:
                return json.dumps(conflict, ensure_ascii=False)
            if response is not None:
                return json.dumps(response, ensure_ascii=False)
            return "MOCK_LLM_REPLY"

        async def fake_stream(prompt, **kwargs):
            self.calls["stream"].append({"prompt": prompt, **kwargs})
            yield "MOCK_LLM_REPLY"

        self.monkeypatch.setattr(llm, "embed", fake_embed)
        self.monkeypatch.setattr(llm, "complete", fake_complete)
        self.monkeypatch.setattr(llm, "stream", fake_stream)

        async def fake_search(db, user_id, query_embedding, limit=10,
                              include_superseded=False, category=None,
                              for_injection=False, categories=None, since=None,
                              until=None, person=None, **filters):
            self.calls["search"] += 1
            rows = []
            for source in self.rows:
                row = dict(source)
                live = self.memories.get(row["id"])
                if live is not None:
                    row.update({
                        "status": live.status, "deleted": live.deleted,
                        "inject_enabled": live.inject_enabled, "archived_at": live.archived_at,
                        "superseded_by": live.superseded_by,
                        "conviction_score": live.conviction_score,
                        "source_message_id": live.source_message_id,
                    })
                if row["user_id"] != user_id or row.get("deleted", False):
                    continue
                if not include_superseded and row["status"] != "current":
                    continue
                if category and row["category"] != category:
                    continue
                if categories and row["category"] not in categories:
                    continue
                if for_injection and (not row.get("inject_enabled", True)
                                      or row.get("archived_at") is not None):
                    continue
                if since is not None and row.get("occurred_at", row["created_at"]) < since:
                    continue
                if until is not None and row.get("occurred_at", row["created_at"]) >= until:
                    continue
                if person and person not in row["content"]:
                    continue
                rows.append(row)
            rows.sort(key=lambda row: -row.get("similarity", 0.0))
            return rows[:limit]

        self.monkeypatch.setattr(memory_repository, "semantic_search", fake_search)
        original_get = memory_repository.get

        async def get_with_eval_ids(db, memory_id, user_id):
            memory = await original_get(db, memory_id, user_id)
            if memory is not None:
                alias = next((mid for mid, row in self.memories.items() if row.id == memory.id), None)
                if alias is not None:
                    memory.id = alias
            return memory

        self.monkeypatch.setattr(memory_repository, "get", get_with_eval_ids)

        original_version = self._original_record_version

        async def tracked_version(*args, **kwargs):
            self.calls["version"].append((args, kwargs))
            return await original_version(*args, **kwargs)

        self.monkeypatch.setattr(memory_service, "record_version", tracked_version)

    async def seed(self, case):
        self.case = case
        for user in case.get("users", []):
            uid = user["id"]
            if uid not in self.users:
                await user_repository.get_or_create_user(self.db, uid)
                self.users.add(uid)
            for key, value in user.items():
                if key != "id":
                    setattr(await user_repository.get_user(self.db, uid), key, value)
        current = case.get("current") or {}
        if current.get("user_id") and current["user_id"] not in self.users:
            uid = current["user_id"]
            await user_repository.get_or_create_user(self.db, uid)
            self.users.add(uid)
        for item in case.get("messages", []):
            message = await chat_repository.create(
                self.db, item["user_id"], item["role"], item["content"],
                message_type=item.get("message_type", "reply"),
                memory_ids=item.get("memory_ids"),
                context_memory_ids=item.get("context_memory_ids"),
                created_at=NOW + timedelta(seconds=item.get("offset_seconds", 0)),
            )
            # Use the stable case ID as primary key: it is a synthetic String(36)
            # value and lets source/history rows survive router serialization.
            message.id = item["id"]
            self.messages[item["id"]] = message
        for item in case.get("memories", []):
            memory = await memory_repository.create(
                self.db, item["user_id"], content=item["content"],
                category=item["category"], source=item["source"],
                conviction=item["conviction"],
                status=item.get("status", "current"),
                source_message_id=(self.messages.get(item.get("source_message_id")) or SimpleNamespace(id=item.get("source_message_id"))).id
                if item.get("source_message_id") else None,
                occurred_at=NOW + timedelta(seconds=item["offset_seconds"]) if item.get("occurred_at") else None,
            )
            memory.id = item["id"]
            memory.deleted = item.get("deleted", False)
            memory.inject_enabled = item.get("inject_enabled", True)
            memory.archived_at = NOW + timedelta(seconds=item["archived_offset"]) if item.get("archived_offset") is not None else None
            memory.superseded_by = item.get("superseded_by")
            memory.transition_reason = item.get("transition_reason")
            memory.reverted_from = item.get("reverted_from")
            memory.created_at = NOW + timedelta(seconds=item["offset_seconds"])
            if item.get("has_embedding", True):
                memory.embedding = [0.01] * 512
            self.memories[item["id"]] = memory
            self.rows.append(self.row(memory, item.get("similarity", 0.9)))
        await self.db.flush()

    @staticmethod
    def row(memory, similarity):
        return {
            "id": memory.id, "user_id": memory.user_id, "content": memory.content,
            "category": memory.category, "status": memory.status, "source": memory.source,
            "conviction_score": memory.conviction_score, "created_at": memory.created_at,
            "superseded_at": memory.superseded_at, "superseded_by": memory.superseded_by,
            "transition_reason": memory.transition_reason, "emotion_context": memory.emotion_context,
            "labels": memory.labels, "similarity": similarity,
            "inject_enabled": memory.inject_enabled, "archived_at": memory.archived_at,
            "deleted": memory.deleted, "reverted_from": memory.reverted_from,
            "source_message_id": memory.source_message_id, "occurred_at": memory.occurred_at,
        }

    async def add_current(self, case):
        current = case.get("current") or {}
        if not current.get("persisted"):
            return None
        mid = current["message_id"]
        if mid in self.messages:
            return self.messages[mid]
        message = await chat_repository.create(
            self.db, current["user_id"], current.get("role", "user"), current["content"],
            message_type=current.get("message_type", "reply"),
            created_at=NOW + timedelta(seconds=current.get("offset_seconds", 100)),
        )
        message.id = mid
        self.messages[mid] = message
        await self.db.flush()
        return message

    def resolved(self, value):
        if value == "$current":
            return (self.case.get("current") or {}).get("message_id")
        if isinstance(value, str) and value.startswith("$"):
            return self.new_memory_ids[-1] if getattr(self, "new_memory_ids", None) else value
        return value

    async def run(self, case):
        started = time.perf_counter()
        await self.seed(case)
        await self.add_current(case)
        op = case["operation"]
        kind = op["kind"]
        actual: dict[str, Any] = {}
        self.new_memory_ids = []

        if kind in {"context", "retrieval", "generation", "rpc_parity", "language", "source", "history_api", "isolation"}:
            await self.run_read(op, actual)
        elif kind in {"extract", "extract_failure"}:
            await self.run_extract(op, actual)
        elif kind == "create_memory":
            await self.run_create(op, actual)
        elif kind in {"version", "version_api"}:
            await self.run_version(op, actual)
        elif kind == "usage":
            await self.run_usage(op, actual)
        elif kind == "source_missing":
            await self.run_source_missing(op, actual)
        else:
            raise AssertionError(f"executor missing kind: {kind}")

        await self.db.flush()
        await self.snapshot(actual)
        differences = self.compare(case, actual)
        return {
            "case_id": case["case_id"], "primary_group": case["primary_group"],
            "smoke": case["smoke"], "status": "passed" if not differences else "failed",
            "differences": differences, "actual": sanitize_for_report(actual),
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "calls": {"embedding": len(self.calls["embed"]), "search": self.calls["search"],
                      "llm_complete": len(self.calls["complete"]), "llm_stream": len(self.calls["stream"]),
                      "version_writes": len(self.calls["version"])},
            "quality_layer": "deterministic_pipeline_fake_llm",
        }

    async def run_read(self, op, actual):
        uid = self.case.get("current", {}).get("user_id", "u1")
        query = op.get("query") or self.case.get("current", {}).get("content", "查询")
        if op.get("history_failure"):
            async def broken(*args, **kwargs):
                raise RuntimeError("synthetic history read failure")
            self.monkeypatch.setattr(chat_repository, "get_context_history", broken)
        if op.get("rank_mode"):
            self.monkeypatch.setattr(settings, "memory_inject_rank", op["rank_mode"])
        if op.get("now"):
            moment = datetime.fromisoformat(op["now"])
            self.monkeypatch.setattr(generator_module, "utc_now", lambda: moment)
            import backend.services.memory_service as memory_service_module
            self.monkeypatch.setattr(memory_service_module, "utc_now", lambda: moment)
        current_id = self.case.get("current", {}).get("message_id")
        if op.get("delete_memory_id"):
            deleted = await memory_repository.delete(self.db, op["delete_memory_id"], uid)
            assert deleted, "seeded memory must be deletable"
        if op.get("disable_memory_id"):
            await memory_service.set_inject_enabled(
                self.db, op["disable_memory_id"], uid, False)
        if op.get("strategy") == "hybrid_rrf":
            embedding = (await llm.embed([query]))[0]
            memories = await memory_service.get_memory_context(
                self.db, uid, query, limit=op.get("limit", 5), include_superseded=True,
                for_injection=True, strategy="hybrid_rrf", query_embedding=embedding,
            )
            context = generator_module.ChatTurnContext(history=[], memories=memories)
            actual["history_ids"] = []
        else:
            context = await generator_module.message_generator.assemble_chat_context(
                self.db, uid, query, current_message_id=current_id,
                history_limit=op.get("history_limit", 8),
            )
        actual["history"] = context.history
        actual["history_ids"] = self.history_ids(context.history)
        actual["context_ids"] = context.injected_memory_ids
        actual["prompt_memory_ids"] = [m.id for m in context.memories]
        actual["memory_prompt"] = generator_module.message_generator.render_memory_prompt(
            context.memories, self.case["language"])
        chunks = []
        async for chunk in generator_module.message_generator.emit_chat_tokens(
            self.db, uid, query, language=self.case["language"], context=context
        ):
            chunks.append(chunk)
        stream_call = self.calls["stream"][-1]
        prompt = stream_call.get("system_prompt", "")
        actual["stream_history"] = stream_call.get("history")
        actual["current_occurrences"] = stream_call.get("prompt", "").count(
            self.case.get("current", {}).get("content", ""))
        actual["prompt_has_each_memory"] = all(
            memory.content in prompt for memory in context.memories)
        actual["past_label"] = "[历史信念·已转变]" in prompt or "[Past belief · changed]" in prompt
        actual["current_label"] = "[当前信念]" in prompt or "[Current belief]" in prompt
        if op.get("public_search"):
            public = await memory_service.semantic_search(self.db, uid, query, limit=10)
            actual["public_ids"] = [m.id for m in public]
        if op.get("kind") == "isolation":
            foreign = next(m for mid, m in self.memories.items() if m.user_id != uid)
            actual["foreign_get"] = await memory_service.get_memory(self.db, foreign.id, uid)
            try:
                await memory_service.set_inject_enabled(self.db, foreign.id, uid, False)
                actual["foreign_usage_error"] = None
            except AppException as exc:
                actual["foreign_usage_error"] = int(exc.code)
            actual["cross_user_leaks"] = (
                int(actual["foreign_get"] is not None)
                + int(actual["foreign_usage_error"] != 40403)
                + sum(1 for mid in actual["context_ids"] if self.memories[mid].user_id != uid)
            )
        if op.get("kind") == "history_api":
            await self.run_history_api(actual)
            actual["cross_user_leaks"] = sum(
                1 for refs in actual["history_context"].values() if refs
                for mid in refs if mid in self.memories and self.memories[mid].user_id != uid
            ) + sum(
                1 for refs in actual["history_refs"].values()
                for mid in refs if mid in self.memories and self.memories[mid].user_id != uid
            )
        if op.get("kind") == "source":
            detail = await memory_service.get_memory(self.db, op["memory_id"], uid)
            actual["source_detail"] = detail.model_dump(mode="json") if detail else None
            if detail is not None:
                actual["source_message_id"] = detail.source_message_id
        if op.get("kind") == "language":
            from backend.core.language import get_request_language, resolve_request_language
            request = SimpleNamespace(headers={"X-Language": op.get("header", "")})
            actual["header_language"] = resolve_request_language(request)
            fallback_request = SimpleNamespace(headers={})
            actual["fallback_language"] = await get_request_language(
                fallback_request, user_id=uid, db=self.db)
        if op.get("kind") == "rpc_parity":
            # Same assembly function and same exclusion ID as rpc_chat_stream; no
            # network/RPC claim is made in this deterministic scenario.
            rpc_context = await generator_module.message_generator.assemble_chat_context(
                self.db, uid, query, current_message_id=current_id)
            actual["rpc_history_ids"] = self.history_ids(rpc_context.history)

    def history_ids(self, history):
        result = []
        for item in history:
            match = next((mid for mid, message in self.messages.items()
                          if message.role == item["role"] and message.content == item["content"]), None)
            result.append(match)
        return result

    async def run_history_api(self, actual):
        from backend.routers.chat import chat_history
        response = await chat_history(limit=50, since=None, db=self.db, user_id="u1")
        rows = response["data"]
        by_content = {}
        for row in rows:
            row_role = "assistant" if row["role"] == "ai" else row["role"]
            mid = next((key for key, message in self.messages.items()
                        if message.content == row["content"] and message.role == row_role), row["id"])
            by_content[mid] = row
        actual["history_api"] = by_content
        actual["history_context"] = {
            mid: None if row["context_memories"] is None else [m["memory_id"] for m in row["context_memories"]]
            for mid, row in by_content.items()
        }
        actual["history_refs"] = {
            mid: [m["memory_id"] for m in row["memory_refs"]] for mid, row in by_content.items()
        }

    async def run_extract(self, op, actual):
        current = self.case["current"]
        uid = current["user_id"]
        source_id = current["message_id"] if current.get("persisted") else None
        if op.get("extract_as"):
            uid = op["extract_as"]
        if op["kind"] == "extract_failure":
            async def fail(*args, **kwargs):
                raise RuntimeError("synthetic extraction failure")
            self.monkeypatch.setattr(llm, "complete", fail)
        before = len(await memory_repository.list(self.db, uid, limit=100))
        count = await memory_service.extract_and_store(
            self.db, uid, current["content"], self.case["language"],
            source_message_id=source_id,
            history=[{"role": m.role, "content": m.content} for m in self.messages.values()],
        )
        actual["extraction_count"] = count
        after = await memory_repository.list(self.db, uid, limit=100)
        actual["new_memories"] = [m for m in after if m.id not in self.memories]
        self.new_memory_ids = [m.id for m in actual["new_memories"]]
        actual["memory_count"] = len(after) - before + len(self.memories)
        if actual["new_memories"]:
            memory = actual["new_memories"][0]
            actual["source_message_id"] = memory.source_message_id
            actual["new_memory_id"] = memory.id

    async def run_create(self, op, actual):
        if op.get("mood"):
            await self._add_mood(op["mood"])
        before = set(self.memories)
        response = await memory_service.create_memory(
            self.db, "u1", content=op["content"], category=op["category"],
            source="self", conviction=0.5, language=self.case["language"])
        if response.id not in self.memories:
            memory = await memory_repository.get(self.db, response.id, "u1")
            self.memories[response.id] = memory
            self.new_memory_ids = [response.id]
        actual["new_memory_id"] = response.id
        all_rows = (await self.db.execute(Base.metadata.tables["memories"].select())).mappings().all()
        actual["memory_count"] = len(all_rows)
        actual["created_ids"] = [row["id"] for row in all_rows if row["id"] not in before]

    async def _add_mood(self, emoji):
        from backend.repositories import mood_repository
        await mood_repository.create(self.db, "u1", emoji, "难过", "synthetic",
                                     checkin_date=NOW.date())
        # created_at is server-default; force it into the frozen current day for sqlite.
        from sqlalchemy import update
        from backend.models.mood import MoodCheckin
        await self.db.execute(update(MoodCheckin).values(created_at=NOW))

    async def run_version(self, op, actual):
        if op["kind"] == "version_api":
            try:
                from backend.models.schemas import MemoryVersionRequest
                from backend.routers.memories import version_memory
            except ModuleNotFoundError as exc:
                if exc.name != "aio_pika":
                    raise
                # Keep this API test runnable in the lightweight eval venv: the
                # version endpoint itself does not use MQ; only the router module
                # imports the delete-source publisher.  Isolate that external
                # side effect without stubbing any memory/domain function.
                import sys
                import types
                publisher = types.ModuleType("backend.ai.mq.publisher")

                class TopologyMissing(RuntimeError):
                    pass

                publisher.TopologyMissing = TopologyMissing
                publisher.open_event_publisher = None
                self.monkeypatch.setitem(sys.modules, "backend.ai.mq.publisher", publisher)
                from backend.models.schemas import MemoryVersionRequest
                from backend.routers.memories import version_memory
            request = MemoryVersionRequest(
                memory_id=op["memory_id"], transition_type=op["transition_type"],
                reason="synthetic correction", new_content=op.get("new_content"))
            # Direct endpoint invocation bypasses FastAPI dependency injection.
            # A minimal request state is enough for trace IDs and post-commit
            # hook registration; no HTTP server or MQ publisher is involved.
            http_request = SimpleNamespace(state=SimpleNamespace(
                trace_id=f"eval-{op['memory_id']}", request_id=f"eval-{op['memory_id']}",
            ))
            envelope = await version_memory(
                request, http_request=http_request,
                db=self.db, user_id="u1", service=memory_service)
            response = envelope["data"]
            actual["new_memory_id"] = response["id"]
            actual["version_response"] = response
        else:
            memory = await memory_service.record_version(
                self.db, "u1", op["memory_id"], op["transition_type"], "synthetic correction",
                new_content=op.get("new_content"),
                operation_source=op.get("operation_source", "explicit_user"))
            actual["new_memory_id"] = memory.id
            actual["version_response"] = memory.model_dump(mode="json")
        self.new_memory_ids = [actual["new_memory_id"]]

    async def run_usage(self, op, actual):
        for _ in range(2 if op.get("twice") else 1):
            response = await memory_service.set_inject_enabled(
                self.db, op["memory_id"], "u1", op["inject_enabled"])
        actual["usage_response"] = response.model_dump(mode="json")
        context = await memory_service.get_memory_context(self.db, "u1", "查询", limit=5)
        actual["context_ids"] = [m.id for m in context]
        if op.get("public_search"):
            public = await memory_service.semantic_search(self.db, "u1", "查询", limit=10)
            actual["public_ids"] = [m.id for m in public]

    async def run_source_missing(self, op, actual):
        memory = self.memories[op["memory_id"]]
        source = self.messages.get(memory.source_message_id)
        if source is not None:
            await self.db.delete(source)
            await self.db.flush()
        detail = await memory_service.get_memory(self.db, memory.id, "u1")
        actual["source_detail"] = detail.model_dump(mode="json") if detail else None

    async def snapshot(self, actual):
        # Include rows created by extraction/versioning even when their UUID was
        # not known during seeding.  Stable seeded IDs remain untouched.
        rows = (await self.db.execute(select(Memory))).scalars().all()
        known_ids = {memory.id for memory in self.memories.values()}
        for memory in rows:
            if memory.id not in known_ids:
                self.memories[memory.id] = memory
        states = {}
        for mid, memory in list(self.memories.items()):
            await self.db.refresh(memory)
            states[mid] = {
                "status": memory.status, "superseded_by": memory.superseded_by,
                "reverted_from": memory.reverted_from,
                "conviction_score": memory.conviction_score,
                "inject_enabled": memory.inject_enabled, "deleted": memory.deleted,
                "emotion_context": memory.emotion_context,
                "source": memory.source, "source_message_id": memory.source_message_id,
            }
        actual["memory_states"] = states

    def compare(self, case, actual):
        expected = case["expected"]
        diffs = []

        def check(name, wanted, got):
            if wanted is not None and wanted != got:
                diffs.append({"field": name, "expected": wanted, "actual": got})

        check("expected_history_message_ids", expected["expected_history_message_ids"], actual.get("history_ids"))
        if expected["expected_context_memory_ids"] is not None:
            check("expected_context_memory_ids", expected["expected_context_memory_ids"], actual.get("context_ids"))
        for mid in expected["must_not_inject_ids"]:
            if mid in actual.get("context_ids", []):
                diffs.append({"field": "must_not_inject_ids", "memory_id": mid, "actual": "injected"})
        for mid, wanted in expected["expected_memory_states"].items():
            real_id = self.new_memory_ids[-1] if mid == "$new" and self.new_memory_ids else mid
            state = actual.get("memory_states", {}).get(real_id)
            if state is None:
                diffs.append({"field": "expected_memory_states", "memory_id": mid, "actual": "missing"})
                continue
            for key, value in wanted.items():
                if key == "superseded_by" and value == "$new":
                    value = self.new_memory_ids[-1]
                if key == "source_message_id" and value == "$current":
                    value = case["current"]["message_id"]
                if isinstance(value, float):
                    ok = abs(state[key] - value) < 1e-6
                else:
                    ok = state.get(key) == value
                if not ok:
                    diffs.append({"field": f"expected_memory_states.{key}", "memory_id": mid,
                                  "expected": value, "actual": state.get(key)})
        if expected["expected_source_message_id"] is not None:
            wanted = case["current"]["message_id"] if expected["expected_source_message_id"] == "$current" else expected["expected_source_message_id"]
            check("expected_source_message_id", wanted, actual.get("source_message_id"))
        for field, key in (
            ("expected_current_occurrences", "current_occurrences"),
            ("expected_embedding_calls", None),
            ("expected_search_calls", None),
            ("expected_version_writes", None),
            ("expected_extraction_count", "extraction_count"),
            ("expected_memory_count", "memory_count"),
            ("expected_cross_user_leaks", "cross_user_leaks"),
        ):
            wanted = expected.get(field)
            if wanted is None:
                continue
            if field == "expected_embedding_calls":
                got = len(self.calls["embed"])
            elif field == "expected_search_calls":
                got = self.calls["search"]
            elif field == "expected_version_writes":
                got = len(self.calls["version"])
            else:
                got = actual.get(key, 0 if field == "expected_cross_user_leaks" else None)
            check(field, wanted, got)
        if expected.get("expected_public_memory_ids") is not None:
            check("expected_public_memory_ids", expected["expected_public_memory_ids"], actual.get("public_ids"))
        if expected.get("expected_history_context") is not None:
            check("expected_history_context", expected["expected_history_context"], actual.get("history_context"))
        if expected.get("expected_history_memory_refs") is not None:
            check("expected_history_memory_refs", expected["expected_history_memory_refs"], actual.get("history_refs"))
        api = expected.get("expected_api_fields") or {}
        for key, wanted in api.items():
            if key == "past_belief_label":
                got = actual.get("past_label")
            elif key == "past_not_current":
                got = actual.get("past_label")
            elif key == "current_label":
                got = actual.get("current_label")
            elif key == "foreign_get":
                got = None if actual.get("foreign_get") is None else "not_none"
            else:
                got = actual.get(key)
                if key == "source_excerpt":
                    got = (actual.get("source_detail") or {}).get("source_excerpt")
                elif key == "occurred_at":
                    got = (actual.get("source_detail") or {}).get("occurred_at")
                elif key == "source_message_id":
                    got = (actual.get("source_detail") or {}).get("source_message_id")
                elif key == "source_excerpt_preserved":
                    got = (actual.get("source_detail") or {}).get("source_excerpt") == "Original synthetic sentence in English."
                elif key == "header_language":
                    got = actual.get("header_language")
                elif key == "fallback_language":
                    got = actual.get("fallback_language")
                elif key == "http_rpc_same_history":
                    got = actual.get("history_ids") == actual.get("rpc_history_ids")
                elif key in {"memory_id_present", "id_present"}:
                    got = bool(actual.get("version_response", {}).get("memory_id" if key == "memory_id_present" else "id"))
                elif key == "distinct_reference_semantics":
                    got = actual.get("history_context") != actual.get("history_refs")
            check(f"expected_api_fields.{key}", wanted, got)
        return diffs


def sanitize_for_report(value: Any, key: str = "") -> Any:
    """Keep IDs/counts/state, never message, memory, prompt or source text."""
    sensitive = {"content", "prompt", "system_prompt", "memory_prompt", "source_excerpt",
                 "history", "stream_history", "history_api", "version_response", "source_detail"}
    if key in sensitive:
        if key in {"history", "stream_history"} and isinstance(value, list):
            return [{"role": item.get("role"), "content_present": bool(item.get("content"))} for item in value]
        if key == "history_api" and isinstance(value, dict):
            return {mid: {"context_memory_ids": row.get("context_memories"),
                          "memory_refs": row.get("memory_refs")} for mid, row in value.items()}
        return "[redacted]"
    if isinstance(value, dict):
        return {str(k): sanitize_for_report(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize_for_report(item, key) for item in value]
    return value


def report_environment() -> dict[str, Any]:
    try:
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        sha = "unknown"
    return {
        "dataset_version": DATASET_VERSION,
        "git_sha": sha,
        "code_version": os.getenv("MEMORY_EVAL_CODE_VERSION", "worktree-uncommitted"),
        "model": os.getenv("MEMORY_EVAL_LLM_MODEL", "fake-llm"),
        "embedding_model": os.getenv("MEMORY_EVAL_EMBEDDING_MODEL", "fake-embedding-512"),
        "prompt_version": os.getenv("MEMORY_EVAL_PROMPT_VERSION", "q4-v1-current-worktree"),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "python_version": platform.python_version(),
    }


def write_report(results: list[dict[str, Any]], *, path: Path | None = None) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    latencies = sorted(r["latency_ms"] for r in results if "latency_ms" in r)

    def percentile(fraction):
        if not latencies:
            return None
        return round(latencies[min(len(latencies) - 1, int((len(latencies) - 1) * fraction))], 3)

    report = report_environment()
    report.update({
        "quality_boundary": "流水线结果：sqlite + 固定候选集 + fake LLM；不是 pgvector Recall@5，也不是真实生成质量报告。",
        "totals": {
            "cases": len(results),
            "passed": sum(r["status"] == "passed" for r in results),
            "failed": sum(r["status"] == "failed" for r in results),
            "skipped": sum(r["status"] == "skipped" for r in results),
        },
        "metrics": {
            "history_order_failures": sum(
                any(d["field"] == "expected_history_message_ids" for d in r.get("differences", []))
                for r in results),
            "cross_user_leaks": sum(
                int(r.get("actual", {}).get("cross_user_leaks", 0))
                for r in results if r["status"] != "skipped"),
            "illegal_version_writes": sum(
                any(d["field"] == "expected_version_writes" for d in r.get("differences", []))
                for r in results),
            "recall_at_5": None,
            "injection_precision": None,
            "deterministic_pipeline_latency_p50_ms": percentile(0.50),
            "deterministic_pipeline_latency_p95_ms": percentile(0.95),
            "real_model_latency_p50_p95": None,
            "token_usage": None,
            "unsupported_or_deferred_quality_metrics": [
                "Recall@5", "真实注入精确率", "指代正确率", "required/forbidden claims",
                "错误来源归因数（真实抽取）", "无依据断言数", "真实 p50/p95 与 token 用量",
            ],
        },
        "results": results,
    })
    target = path or REPORT_DIR / f"{DATASET_VERSION}-pipeline-latest.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return target


def build_report(results: list[dict[str, Any]], *, real_embedding: bool = False,
                 real_llm: bool = False) -> dict[str, Any]:
    """Compatibility/report-only API used by run_report.py."""
    report = report_environment()
    report.update({
        "quality_boundary": (
            "流水线结果：真实 embedding/LLM 未运行，不得宣称 Recall 或生成质量达标。"
            if not (real_embedding and real_llm) else "由真实评测层补充指标；本函数不计算质量分数。"
        ),
        "real_embedding": real_embedding,
        "real_llm": real_llm,
        "totals": {
            "cases": len(results),
            "passed": sum(r["status"] == "passed" for r in results),
            "failed": sum(r["status"] == "failed" for r in results),
            "skipped": sum(r["status"] == "skipped" for r in results),
        },
        "metrics": {
            "recall_at_5": None,
            "injection_precision": None,
            "real_retrieval_latency_p50_p95": None,
            "real_generation_latency_p50_p95": None,
            "token_usage": None,
            "note": "JUnit 汇总只证明场景通过/跳过；真实 embedding/LLM 指标未测量，不填 0。",
        },
        "results": results,
    })
    return report


def skip_result(case, reason):
    return {"case_id": case["case_id"], "primary_group": case["primary_group"],
            "smoke": case["smoke"], "status": "skipped", "skip_reason": reason,
            "quality_layer": "not_executed"}


async def execute_case(case, monkeypatch):
    reason = missing_capability(case)
    if reason:
        return skip_result(case, reason)
    async with Runner(monkeypatch) as runner:
        return await runner.run(case)
