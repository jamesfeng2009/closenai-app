"""语音 B / B04-1：voice_processing 同意闸门。

防的假绿：
- 复用 require_ai_consent（读布尔位）会让「只同意 AI、没同意语音」被误放行；
- 查台账时版本写死 v1 会让升版后的重新表态失效；
- 撤回同意后仍能转写。
"""
import pytest

from backend.core.errors import AppException, ErrorCode
from backend.services.consent_service import consent_service


async def _expect_voice_consent_denied(db, user_id="u1"):
    with pytest.raises(AppException) as caught:
        await consent_service.require_voice_consent(db, user_id)
    assert caught.value.code == int(ErrorCode.VOICE_CONSENT_REQUIRED)


async def test_missing_ledger_row_denies(db, make_user):
    await make_user("u1")
    await _expect_voice_consent_denied(db)


async def test_ai_consent_alone_does_not_grant_voice(db, make_user):
    """语义独立：users.ai_consent=True 不等于同意处理声纹。"""
    user = await make_user("u1", ai_consent=True)
    assert user.ai_consent is True
    await consent_service.set_consent(db, "u1", "ai_processing", True)
    await _expect_voice_consent_denied(db)


async def test_v1_row_does_not_grant_v2(db, make_user):
    """文案升 v2 后，旧版本表态不能继续生效（台账按版本唯一）。"""
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    # 人为把行降回 v1，模拟历史表态
    rows = await consent_service.list_consents(db, "u1")
    assert rows["version"] == "v2"
    from backend.repositories import consent_repository

    row = await consent_repository.get(db, "u1", "voice_processing", "v2")
    row.version = "v1"
    await db.flush()
    await _expect_voice_consent_denied(db)


async def test_v2_grant_passes(db, make_user):
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    await consent_service.require_voice_consent(db, "u1")


async def test_revoked_v2_denies(db, make_user):
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    await consent_service.set_consent(db, "u1", "voice_processing", False)
    await _expect_voice_consent_denied(db)


async def test_voice_consent_has_no_boolean_flag(db, make_user):
    """PURPOSE_LINKED_FLAGS 必须登记 None：写语音同意不能改 users.ai_consent。"""
    from backend.models.consent import PURPOSE_LINKED_FLAGS

    assert PURPOSE_LINKED_FLAGS["voice_processing"] is None
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    assert (await make_user("u1")).ai_consent is False
