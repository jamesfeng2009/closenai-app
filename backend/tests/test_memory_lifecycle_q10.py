from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from backend.models.memory import Memory
from backend.models.memory_audit import MemoryAuditEvent
from backend.services.memory_service import memory_service
from backend.services.memory_lifecycle import (
    LifecycleConflict,
    validate_validity,
)


def _memory(user_id: str = "user-1", **kwargs) -> Memory:
    now = datetime.now(timezone.utc)
    values = dict(
        id=kwargs.pop("id", "mem-1"),
        user_id=user_id,
        content="I prefer tea",
        category="preference",
        status="current",
        source="self",
        conviction_score=0.8,
        inject_enabled=True,
        deleted=False,
        revision=1,
        scope_type="global",
        created_at=now,
        updated_at=now,
    )
    values.update(kwargs)
    return Memory(**values)


@pytest.mark.asyncio
async def test_usage_is_idempotent_and_audits_only_real_transition(db):
    memory = _memory()
    db.add(memory)
    await db.commit()

    first = await memory_service.set_injection(
        db, "user-1", "mem-1", False,
        operation_source="explicit_user", trace_id="trace-1", request_id="req-1",
    )
    await db.commit()
    assert first is not None
    assert first.revision == 2

    second = await memory_service.set_injection(
        db, "user-1", "mem-1", False,
        operation_source="explicit_user", trace_id="trace-2", request_id="req-2",
    )
    await db.commit()
    assert second is not None
    assert second.revision == 2

    rows = list((await db.execute(select(MemoryAuditEvent))).scalars().all())
    assert len(rows) == 1
    assert rows[0].operation == "inject_disabled"
    assert rows[0].operation_source == "explicit_user"
    assert rows[0].from_revision == 1 and rows[0].to_revision == 2
    assert rows[0].trace_id == "trace-1"
    assert "tea" not in json.dumps({c.name: str(getattr(rows[0], c.name)) for c in rows[0].__table__.columns})


@pytest.mark.asyncio
async def test_archive_and_unarchive_create_distinct_revisions(db):
    memory = _memory()
    db.add(memory)
    await db.commit()

    archived = await memory_service.set_archived(
        db, "mem-1", "user-1", True, operation_source="explicit_user"
    )
    await db.commit()
    assert archived.archived_at is not None and archived.revision == 2

    restored = await memory_service.set_archived(
        db, "mem-1", "user-1", False, operation_source="explicit_user"
    )
    await db.commit()
    assert restored.archived_at is None and restored.revision == 3

    operations = list((await db.execute(
        select(MemoryAuditEvent.operation).order_by(MemoryAuditEvent.created_at)
    )).scalars().all())
    assert operations == ["archived", "unarchived"]


@pytest.mark.asyncio
async def test_cross_user_lifecycle_change_is_not_found(db):
    db.add(_memory(user_id="owner"))
    await db.commit()
    result = await memory_service.set_injection(
        db, "attacker", "mem-1", False, operation_source="explicit_user"
    )
    assert result is None
    assert (await db.execute(select(MemoryAuditEvent))).scalars().all() == []


def test_validity_rejects_reversed_interval_and_accepts_open_ended():
    now = datetime.now(timezone.utc)
    with pytest.raises(LifecycleConflict):
        validate_validity(valid_from=now + timedelta(days=1), valid_to=now)
    validate_validity(valid_from=None, valid_to=None)
    validate_validity(valid_from=now, valid_to=None)


def test_validity_boundaries_and_scope_do_not_guess_expiry():
    from backend.services.memory_lifecycle import memory_is_eligible

    start = datetime(2026, 12, 7, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    active = _memory(valid_from=start, valid_to=end, scope_type="work")
    assert not memory_is_eligible(active, at=start - timedelta(microseconds=1), scope="work")
    assert memory_is_eligible(active, at=start, scope="work")
    assert not memory_is_eligible(active, at=end, scope="work")  # valid_to exclusive
    assert not memory_is_eligible(active, at=start, scope="health")
    unknown = _memory(valid_from=None, valid_to=None)
    assert memory_is_eligible(unknown, at=datetime(2999, 1, 1, tzinfo=timezone.utc))


async def test_injection_validity_scope_and_public_history_search(db, make_user, monkeypatch):
    from backend.services.memory_service import memory_service

    await make_user("u1")
    now = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)

    async def add(memory_id, **fields):
        values = dict(
            id=memory_id, user_id="u1", content=memory_id, category="fact",
            status="current", source="self", conviction_score=0.8, deleted=False,
            inject_enabled=True, revision=1, scope_type="global",
            created_at=now, updated_at=now,
        )
        values.update(fields)
        db.add(Memory(**values))

    await add("global-active")
    await add("work-only", scope_type="work", scope_id="p1")
    await add("future", valid_from=datetime(2026, 12, 9, tzinfo=timezone.utc))
    await add("expired", valid_to=now)
    await add("starts-now", valid_from=now)
    await db.commit()

    from backend.repositories.memory_repository import memory_repository

    # lexical_candidates is executable on both SQLite and PG and shares the same
    # eligibility predicates as the vector channel.
    general = await memory_repository.lexical_candidates(
        db, "u1", ["global", "work", "future", "expired", "starts"],
        limit=100, for_injection=True, at=now,
    )
    assert {row.id for row in general} == {"global-active", "starts-now"}

    work = await memory_repository.lexical_candidates(
        db, "u1", ["global", "work", "future", "expired", "starts"],
        limit=100, for_injection=True, at=now, scope="work",
    )
    assert {row.id for row in work} == {"global-active", "starts-now", "work-only"}

    public = await memory_repository.lexical_candidates(
        db, "u1", ["global", "work", "future", "expired", "starts"],
        limit=100, for_injection=False,
    )
    assert {"work-only", "future", "expired"} <= {row.id for row in public}
