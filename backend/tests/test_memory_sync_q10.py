from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.models.memory import Memory
from backend.services.memory_sync import InvalidSyncCursor, decode_cursor, encode_cursor, list_memory_changes


def _row(memory_id: str, user_id: str, moment: datetime, **kwargs) -> Memory:
    values = dict(
        id=memory_id, user_id=user_id, content=f"content-{memory_id}",
        category="factual", status="current", source="self", conviction_score=0.5,
        inject_enabled=True, deleted=False, revision=1, scope_type="global",
        created_at=moment, updated_at=moment,
    )
    values.update(kwargs)
    return Memory(**values)


@pytest.mark.asyncio
async def test_cursor_pagination_breaks_same_timestamp_ties_without_skipping(db):
    moment = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    db.add_all([_row("a", "u1", moment), _row("b", "u1", moment), _row("c", "u1", moment + timedelta(seconds=1))])
    await db.commit()

    first = await list_memory_changes(db, "u1", limit=1)
    assert [item.id for item in first.items] == ["a"]
    assert first.has_more is True
    second = await list_memory_changes(db, "u1", cursor=first.next_cursor, limit=1)
    assert [item.id for item in second.items] == ["b"]
    third = await list_memory_changes(db, "u1", cursor=second.next_cursor, limit=1)
    assert [item.id for item in third.items] == ["c"]
    assert third.has_more is False


@pytest.mark.asyncio
async def test_tombstone_has_no_content_and_other_users_rows_are_invisible(db):
    moment = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    db.add(_row("deleted", "u1", moment, deleted=True, content="must not leak"))
    db.add(_row("other", "u2", moment))
    await db.commit()

    page = await list_memory_changes(db, "u1")
    assert len(page.items) == 1
    assert page.items[0].deleted is True
    assert page.items[0].memory is None


@pytest.mark.asyncio
async def test_latest_cursor_anchors_after_full_list_without_replaying_history(db):
    moment = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    db.add_all([_row("a", "u1", moment), _row("b", "u1", moment)])
    await db.commit()

    anchor = await list_memory_changes(db, "u1", cursor="latest")
    assert anchor.items == [] and anchor.has_more is False
    assert anchor.next_cursor is not None
    no_changes = await list_memory_changes(db, "u1", cursor=anchor.next_cursor)
    assert no_changes.items == [] and no_changes.next_cursor == anchor.next_cursor

    db.add(_row("c", "u1", moment + timedelta(seconds=1)))
    await db.commit()
    delta = await list_memory_changes(db, "u1", cursor=anchor.next_cursor)
    assert [item.id for item in delta.items] == ["c"]


def test_cursor_is_versioned_and_tampering_is_rejected():
    moment = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    cursor = encode_cursor(moment, "a")
    assert decode_cursor(cursor) == (moment, "a")
    with pytest.raises(InvalidSyncCursor):
        decode_cursor("not-a-cursor")
    with pytest.raises(InvalidSyncCursor):
        decode_cursor(encode_cursor(moment, "a")[:-3] + "xxx")
