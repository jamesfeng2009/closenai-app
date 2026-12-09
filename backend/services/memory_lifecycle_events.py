"""Publish revision-scoped memory lifecycle events without changing source.deleted.

Wire body intentionally contains IDs/enums/revision only. The broker header remains
the ownership authority; Go verifies userId equality and applies revision ordering.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.mq.contract import (
    CONTENT_TYPE_JSON,
    HEADER_SCHEMA_VERSION,
    HEADER_TRACE_ID,
    HEADER_USER_ID,
)
from backend.ai.mq.topology import EXCHANGE_EVENTS
from backend.models.source_event import SourceEventOutbox
from backend.services.source_events import (
    REASON_CONTRACT,
    REASON_PUBLISHED,
    REASON_PUBLISH_FAILED,
    REASON_SWITCH_OFF,
    REASON_SWITCH_INVALID,
    SOURCE_EVENT_MAX_ATTEMPTS,
    STATUS_FAILED,
    STATUS_PUBLISHED,
    _retry_delay,
    get_producer,
)

log = logging.getLogger(__name__)

LIFECYCLE_ROUTING_KEY = "source.lifecycle_changed"
LIFECYCLE_MESSAGE_TYPE = "source_lifecycle_changed"
LIFECYCLE_SCHEMA_VERSION = "1"


def encode_lifecycle_event(row: SourceEventOutbox) -> tuple[bytes, dict[str, str], str]:
    if row.source_table != "memories" or not row.memory_revision:
        raise ValueError("not a revision-scoped memory lifecycle event")
    operation = row.operation
    if operation not in {
        "created", "corrected", "inject_enabled", "inject_disabled",
        "archived", "unarchived", "deleted", "restored", "validity_changed",
    }:
        raise ValueError("unsupported lifecycle operation")
    body = {
        "schemaVersion": LIFECYCLE_SCHEMA_VERSION,
        "userId": row.user_id,
        "sourceTable": row.source_table,
        "sourceId": row.source_id,
        "operation": operation,
        "revision": int(row.memory_revision),
    }
    headers = {
        HEADER_SCHEMA_VERSION: LIFECYCLE_SCHEMA_VERSION,
        HEADER_USER_ID: row.user_id,
        HEADER_TRACE_ID: row.trace_id or "",
        "x-message-type": LIFECYCLE_MESSAGE_TYPE,
    }
    return (
        json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
        headers,
        f"memsrc-{row.source_id}-r{row.memory_revision}",
    )


async def publish_lifecycle_row(row: SourceEventOutbox) -> dict[str, Any]:
    from backend.ai.mq.config import load_producer_switch

    try:
        switch = load_producer_switch()
    except Exception as exc:  # noqa: BLE001 - report, never break response
        return {"published": False, "reason": REASON_SWITCH_INVALID, "error": str(exc)[:200]}
    if not switch.enabled:
        return {"published": False, "reason": REASON_SWITCH_OFF}
    try:
        body, headers, message_id = encode_lifecycle_event(row)
        producer = get_producer(switch)
        from aio_pika import DeliveryMode, Message

        await producer.publish_raw(
            Message(
                body=body,
                headers=headers,
                content_type=CONTENT_TYPE_JSON,
                delivery_mode=DeliveryMode.PERSISTENT,
                message_id=message_id,
                type=LIFECYCLE_MESSAGE_TYPE,
                correlation_id=row.trace_id or "",
                timestamp=datetime.now(timezone.utc),
            ),
            LIFECYCLE_ROUTING_KEY,
        )
    except ValueError:
        return {"published": False, "reason": REASON_CONTRACT}
    except Exception as exc:  # noqa: BLE001 - post-commit path must not alter response
        log.warning("event=memory_lifecycle_publish_failed operation=%s error=%s", row.operation, type(exc).__name__)
        return {"published": False, "reason": REASON_PUBLISH_FAILED}
    return {"published": True, "reason": REASON_PUBLISHED, "message_id": message_id}


async def deliver_lifecycle_event(
    db: AsyncSession, row: SourceEventOutbox, *, now: datetime | None = None
) -> dict[str, Any]:
    report = await publish_lifecycle_row(row)
    now = now or datetime.now(timezone.utc)
    if report["published"]:
        row.status = STATUS_PUBLISHED
        row.published_at = now
        row.last_error = None
    else:
        row.attempt_count = (row.attempt_count or 0) + 1
        row.last_error = str(report.get("reason") or REASON_PUBLISH_FAILED)[:512]
        if row.attempt_count >= SOURCE_EVENT_MAX_ATTEMPTS:
            row.status = STATUS_FAILED
        else:
            row.available_at = now + _retry_delay(row.attempt_count)
    row.updated_at = now
    await db.commit()
    return report


async def retry_pending_lifecycle_events(
    db: AsyncSession, *, limit: int = 20, now: datetime | None = None
) -> dict[str, int]:
    now = now or datetime.now(timezone.utc)
    result = await db.execute(
        select(SourceEventOutbox.message_id)
        .where(
            SourceEventOutbox.operation != "deleted",
            SourceEventOutbox.memory_revision.is_not(None),
            SourceEventOutbox.status == "pending",
            SourceEventOutbox.available_at <= now,
        )
        .order_by(SourceEventOutbox.available_at.asc())
        .limit(limit)
    )
    message_ids = list(result.scalars().all())
    published = 0
    for message_id in message_ids:
        row = await db.get(SourceEventOutbox, message_id)
        if row is None or row.status != "pending":
            continue
        report = await deliver_lifecycle_event(db, row, now=now)
        published += int(bool(report["published"]))
    return {"due": len(message_ids), "published": published, "failed": len(message_ids) - published}
