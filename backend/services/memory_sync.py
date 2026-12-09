"""Memory incremental sync cursors and ownership-safe tombstone projection."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.memory import Memory
from backend.models.schemas import MemoryChangePage
from backend.services.memory_service import _to_response

CURSOR_VERSION = 1
MAX_PAGE_SIZE = 200


class InvalidSyncCursor(ValueError):
    pass


def encode_cursor(updated_at: datetime, memory_id: str) -> str:
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    raw = json.dumps(
        {"v": CURSOR_VERSION, "t": updated_at.isoformat(), "id": memory_id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        if data.get("v") != CURSOR_VERSION or not isinstance(data.get("id"), str):
            raise ValueError("version")
        moment = datetime.fromisoformat(data["t"].replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment, data["id"]
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise InvalidSyncCursor("invalid memory sync cursor") from exc


async def list_memory_changes(
    db: AsyncSession,
    user_id: str,
    *,
    cursor: str | None = None,
    limit: int = 100,
) -> MemoryChangePage:
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    if cursor == "latest":
        # Baseline anchor after a full list fetch: return no rows and the exact
        # (updated_at,id) position of the newest row. This avoids replaying all
        # historical tombstones merely to establish the initial sync cursor.
        newest = (await db.execute(
            select(Memory.updated_at, Memory.id)
            .where(Memory.user_id == user_id)
            .order_by(Memory.updated_at.desc(), Memory.id.desc())
            .limit(1)
        )).one_or_none()
        latest_cursor = encode_cursor(newest[0], newest[1]) if newest else None
        return MemoryChangePage(
            items=[], next_cursor=latest_cursor, has_more=False,
            full_refresh_required=False,
        )
    stmt = select(Memory).where(Memory.user_id == user_id)
    if cursor:
        after_at, after_id = decode_cursor(cursor)
        # tuple comparison is row-value safe on PostgreSQL. For SQLite tests the
        # equivalent OR predicate preserves (timestamp,id) lexicographic order.
        stmt = stmt.where(
            or_(
                Memory.updated_at > after_at,
                (Memory.updated_at == after_at) & (Memory.id > after_id),
            )
        )
    stmt = stmt.order_by(Memory.updated_at.asc(), Memory.id.asc()).limit(limit + 1)
    rows = list((await db.execute(stmt)).scalars().all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for row in rows:
        deleted = bool(row.deleted)
        items.append({
            "id": row.id,
            "revision": int(row.revision or 1),
            "updated_at": row.updated_at,
            "deleted": deleted,
            # Tombstones must not keep exporting content through the sync API.
            "memory": None if deleted else _to_response(row),
        })
    # An empty delta must retain the caller's position; returning null would
    # force the client to restart from the beginning on every quiet poll.
    next_cursor = cursor if cursor and cursor != "latest" else None
    if rows:
        last = rows[-1]
        next_cursor = encode_cursor(last.updated_at, last.id)
    return MemoryChangePage(
        items=items,
        next_cursor=next_cursor,
        has_more=has_more,
        full_refresh_required=False,
    )
