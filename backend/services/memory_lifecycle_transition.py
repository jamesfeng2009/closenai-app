"""Transactional memory state transitions, audit and durable event intent.

The caller owns the database transaction. HTTP's CommitBeforeResponseRoute commits
before the post-commit publisher runs; worker and cron callers must commit themselves.
No event is sent before commit and no audit contains memory content.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.logging import get_trace_id
from backend.models.memory import Memory
from backend.models.memory_audit import MemoryAuditEvent
from backend.models.source_event import SourceEventOutbox

VALID_OPERATION_SOURCES = {"explicit_user", "system_conflict", "migration", "system_worker"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _comparable(value: Any) -> Any:
    """Normalize driver-dependent naive datetimes for no-op detection only."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    return value


def _request_trace(trace_id: str, request_id: str) -> tuple[str, str]:
    # request.state.request_id is set by middleware; callers may pass it explicitly.
    return (trace_id or get_trace_id() or "")[:128], (request_id or "")[:128]


async def transition_memory(
    db: AsyncSession,
    memory_id: str,
    user_id: str,
    *,
    operation: str,
    values: dict[str, Any],
    operation_source: str = "explicit_user",
    trace_id: str = "",
    request_id: str = "",
    reason: str | None = None,
    related_memory_id: str | None = None,
) -> Memory | None:
    if operation_source not in VALID_OPERATION_SOURCES:
        raise ValueError("invalid memory lifecycle operation source")

    current = await db.get(Memory, memory_id)
    # db.get is identity-only; never return another user's ORM instance.
    if current is None or current.user_id != user_id or current.deleted:
        return None

    before_revision = int(current.revision or 1)
    changed = any(
        _comparable(getattr(current, key)) != _comparable(value)
        for key, value in values.items()
    )
    if not changed:
        return current

    next_revision = before_revision + 1
    trace_id, request_id = _request_trace(trace_id, request_id)
    result = await db.execute(
        update(Memory)
        .where(
            Memory.id == memory_id,
            Memory.user_id == user_id,
            Memory.revision == before_revision,
            Memory.deleted.is_(False),
        )
        .values(**values, revision=next_revision, updated_at=_now())
    )
    if result.rowcount != 1:
        # Concurrent transition: force callers to observe the newest row rather than
        # silently writing an audit with a stale from/to pair.
        await db.rollback()
        raise LifecycleRevisionConflict("memory changed concurrently; retry with latest state")

    audit = MemoryAuditEvent(
        id=str(uuid.uuid4()),
        user_id=user_id,
        memory_id=memory_id,
        operation=operation,
        operation_source=operation_source,
        reason=(reason[:512] if reason else None),
        from_revision=before_revision,
        to_revision=next_revision,
        related_memory_id=related_memory_id,
        trace_id=trace_id,
        request_id=request_id,
    )
    db.add(audit)

    # One row per actual revision. Unlike source.deleted's legacy deterministic id,
    # repeated disable/enable transitions must not collapse into one outbox primary key.
    message_id = f"memsrc-{memory_id}-r{next_revision}"
    existing = await db.get(SourceEventOutbox, message_id)
    if existing is None:
        db.add(SourceEventOutbox(
            message_id=message_id,
            user_id=user_id,
            source_table="memories",
            source_id=memory_id,
            trace_id=trace_id,
            operation=operation,
            memory_revision=next_revision,
        ))
    await db.flush()
    # Core UPDATE bypasses the identity map; expire so callers serialize the actual
    # persisted values (not the pre-update archived_at/inject_enabled snapshot).
    db.expire(current)
    return await db.get(Memory, memory_id)


class LifecycleRevisionConflict(RuntimeError):
    pass


async def record_existing_transition(
    db: AsyncSession,
    memory: Memory,
    *,
    operation: str,
    operation_source: str = "system_conflict",
    reason: str | None = None,
    trace_id: str = "",
    request_id: str = "",
    related_memory_id: str | None = None,
    from_revision: int | None = None,
    to_revision: int | None = None,
    enqueue_event: bool = True,
) -> MemoryAuditEvent:
    """Audit a transition performed by the legacy repository/version service.

    The caller has already made the actual ORM status change. We allocate the next
    revision here and enqueue the same revision-scoped event intent. This function
    must not change status again.
    """
    before = int(memory.revision or 1) if from_revision is None else int(from_revision)
    after = before + 1 if to_revision is None else int(to_revision)
    if to_revision is None:
        memory.revision = after
        await db.flush()
    trace_id, request_id = _request_trace(trace_id, request_id)
    audit = MemoryAuditEvent(
        id=str(uuid.uuid4()), user_id=memory.user_id, memory_id=memory.id,
        operation=operation, operation_source=operation_source,
        reason=(reason[:512] if reason else None), from_revision=before,
        to_revision=after, related_memory_id=related_memory_id,
        trace_id=trace_id, request_id=request_id,
    )
    db.add(audit)
    if enqueue_event and (operation != "created" or after > 1):
        message_id = f"memsrc-{memory.id}-r{after}"
        existing = await db.get(SourceEventOutbox, message_id)
        if existing is None:
            db.add(SourceEventOutbox(
                message_id=message_id, user_id=memory.user_id,
                source_table="memories", source_id=memory.id, trace_id=trace_id,
                operation=operation, memory_revision=after,
            ))
    await db.flush()
    return audit


async def change_injection(
    db: AsyncSession,
    memory_id: str,
    user_id: str,
    enabled: bool,
    **kwargs: Any,
) -> Memory | None:
    current = await db.get(Memory, memory_id)
    if current is None or current.user_id != user_id or current.deleted:
        return None
    operation = "inject_enabled" if enabled else "inject_disabled"
    if bool(current.inject_enabled) == enabled:
        return current
    return await transition_memory(
        db, memory_id, user_id,
        operation=operation, values={"inject_enabled": enabled}, **kwargs,
    )


async def change_archived(
    db: AsyncSession,
    memory_id: str,
    user_id: str,
    archived: bool,
    **kwargs: Any,
) -> Memory | None:
    current = await db.get(Memory, memory_id)
    if current is None or current.user_id != user_id or current.deleted:
        return None
    wants_change = (current.archived_at is not None) != archived
    if not wants_change:
        return current
    operation = "archived" if archived else "unarchived"
    return await transition_memory(
        db, memory_id, user_id,
        operation=operation,
        values={"archived_at": _now() if archived else None},
        **kwargs,
    )
