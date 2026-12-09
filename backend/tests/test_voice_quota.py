"""语音 B / B04：第四池（按时长计）与预占/release。

防的假绿：
- count_since 只数行数 → 两次 90s 转写被当成 2 秒，免费档永不耗尽；
- 不预占 → 并发请求读到同一个 used，180 秒被刷成 N 倍；
- 只按全局 UTC 切日 → 与另外三池口径不一致。
"""
from uuid import uuid4

import pytest

from backend.core import redis as redis_client
from backend.core.time_utils import local_day_start_utc, utc_now
from backend.models.generation_run import AiGenerationRun
from backend.services.quota_service import VOICE_TRANSCRIBE_PURPOSE, quota_service


async def _add_run(db, user_id, seconds, status="ok", purpose=VOICE_TRANSCRIBE_PURPOSE, meta=None):
    db.add(AiGenerationRun(
        id=str(uuid4()),
        user_id=user_id,
        purpose=purpose,
        op="complete",
        provider="dashscope",
        model="qwen3-asr-flash",
        status=status,
        meta=meta if meta is not None else f'{{"audio_seconds": {seconds}}}',
        created_at=utc_now(),
    ))
    await db.flush()


async def test_sum_meta_int_since_only_counts_counted_statuses(db):
    user_id = "u-sum"
    await _add_run(db, user_id, 42)
    await _add_run(db, user_id, 30, status="fallback")
    await _add_run(db, user_id, 999, status="error")
    await _add_run(db, user_id, 888, purpose="services.mood_analysis.deep")
    await _add_run(db, user_id, 0, meta="not-json")
    total = await quota_service.voice_seconds_today(
        db, type("U", (), {"id": user_id, "timezone": "UTC", "tier": "free"})()
    )
    assert total == 72


async def test_sum_meta_rejects_empty_purposes_and_key(db):
    from backend.repositories import generation_run_repository

    with pytest.raises(ValueError):
        await generation_run_repository.sum_meta_int_since(
            db, "u", local_day_start_utc("UTC"), (), "audio_seconds"
        )
    with pytest.raises(ValueError):
        await generation_run_repository.sum_meta_int_since(
            db, "u", local_day_start_utc("UTC"), (VOICE_TRANSCRIBE_PURPOSE,), ""
        )


async def test_reserve_is_atomic_and_release_restores(db, make_user):
    user = await make_user("u-reserve")
    key = quota_service._voice_inflight_key(user.id)
    await redis_client.delete(key)
    try:
        assert await quota_service.reserve_voice_seconds(db, user, 100) is True
        # 同一时刻第二个请求读到 inflight=100，used+inflight=200 > 180 → 拒绝
        assert await quota_service.reserve_voice_seconds(db, user, 100) is False
        assert await quota_service.reserve_voice_seconds(db, user, 80) is True
        await quota_service.release_voice_seconds(user, 100)
        await quota_service.release_voice_seconds(user, 80)
        assert int(await redis_client.get(key) or 0) == 0
    finally:
        await redis_client.delete(key)


async def test_recorded_seconds_count_toward_quota(db, make_user):
    user = await make_user("u-recorded")
    await _add_run(db, user.id, 175)
    assert await quota_service.is_voice_quota_exceeded(db, user) is False
    assert await quota_service.voice_seconds_today(db, user) == 175
    await _add_run(db, user.id, 10)
    assert await quota_service.is_voice_quota_exceeded(db, user) is True


@pytest.mark.parametrize("tier,limit", [("free", 180), ("pro", 900), ("pro_plus", 1800)])
async def test_tier_limits(db, make_user, tier, limit):
    user = await make_user(f"u-tier-{tier}", tier=tier)
    assert quota_service._voice_limit(user.tier) == limit
