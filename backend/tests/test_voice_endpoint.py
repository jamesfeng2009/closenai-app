"""语音 B / B04：POST /voice/transcribe 端点契约。

防的假绿：
- 同意/配额/频率限制放在 ASR 之后 → 失败请求照样烧钱；
- finally 漏 release → 额度泄漏到 TTL；
- 信 Content-Type 不看魔数 → 任意文件都能打 ASR；
- 后处理「聪明过头」→ 专有名词/数字被改写。
"""
import asyncio
import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.ai.asr import AsrResult
from backend.config import settings
from backend.core import redis as redis_client
from backend.core.auth import get_current_user
from backend.core.language import get_request_language
from backend.core.middleware import register_exception_handlers
from backend.database import get_db
from backend.routers import voice
from backend.services.consent_service import consent_service

M4A_MAGIC = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32


@pytest.fixture
def app(db):
    application = FastAPI()
    application.include_router(voice.router, prefix="/api/v1", tags=["voice"])
    register_exception_handlers(application)

    async def _override_db():
        yield db

    application.dependency_overrides[get_db] = _override_db
    application.dependency_overrides[get_current_user] = lambda: "u1"
    application.dependency_overrides[get_request_language] = lambda: "zh"
    return application


async def _post(app, duration_ms=3000, audio=None):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(
            "/api/v1/voice/transcribe",
            files={"audio": ("voice.m4a", audio or M4A_MAGIC, "audio/m4a")},
            data={"duration_ms": str(duration_ms)},
        )


@pytest.fixture
def asr_stub(monkeypatch):
    calls = {"n": 0, "raises": None, "text": "嗯嗯嗯，你好 ClosenAI，一百二十三"}

    async def fake_transcribe(data, mime):
        calls["n"] += 1
        if calls["raises"]:
            raise calls["raises"]
        return AsrResult(text=calls["text"], seconds=3)

    monkeypatch.setattr("backend.routers.voice.asr_client.transcribe", fake_transcribe)
    return calls


@pytest.fixture
def run_stub(monkeypatch):
    calls = []

    async def fake_record_run(**fields):
        calls.append(fields)
        return "run-1"

    monkeypatch.setattr("backend.routers.voice.record_run", fake_record_run)
    return calls


@pytest.fixture(autouse=True)
def clear_redis():
    async def _clear():
        await redis_client.delete(voice._rate_limit_key("u1"))
        await redis_client.delete("quota:voice:inflight:u1")

    asyncio.run(_clear())
    yield
    asyncio.run(_clear())


async def test_success_edits_fillers_but_keeps_terms(app, db, make_user, asr_stub, run_stub):
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    resp = await _post(app)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    # 连续语气词折叠，但单次「嗯」、专有名词、中文数字原样保留
    assert data["text"] == "嗯，你好 ClosenAI，一百二十三"
    assert data["seconds"] == 3
    assert asr_stub["n"] == 1
    assert json.loads(run_stub[0]["meta"]) == {"audio_seconds": 3}
    assert run_stub[0]["purpose"] == "services.voice.transcribe"
    assert run_stub[0]["track"] is False
    assert int(await redis_client.get("quota:voice:inflight:u1") or 0) == 0


async def test_consent_gate_precedes_asr(app, db, make_user, asr_stub):
    await make_user("u1")
    resp = await _post(app)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40305
    assert asr_stub["n"] == 0


async def test_magic_bytes_not_content_type(app, db, make_user, asr_stub):
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    resp = await _post(app, audio=b"not audio at all" * 4)
    assert resp.status_code == 400
    assert asr_stub["n"] == 0


@pytest.mark.parametrize("duration", [100, 100000])
async def test_duration_bounds(app, db, make_user, asr_stub, duration):
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    resp = await _post(app, duration_ms=duration)
    assert resp.status_code == 400
    assert asr_stub["n"] == 0


async def test_oversized_file_rejected(app, db, make_user, asr_stub, monkeypatch):
    monkeypatch.setattr(settings, "voice_max_audio_bytes", 16)
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    resp = await _post(app)
    assert resp.status_code == 400
    assert asr_stub["n"] == 0


async def test_rate_limit_six_per_minute(app, db, make_user, asr_stub, run_stub, monkeypatch):
    monkeypatch.setattr(settings, "voice_transcribe_per_minute", 6)
    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    codes = [(await _post(app)).status_code for _ in range(7)]
    assert codes == [200] * 6 + [429]
    assert asr_stub["n"] == 6


async def test_quota_exceeded_precedes_asr(app, db, make_user, asr_stub):
    from backend.models.generation_run import AiGenerationRun
    from backend.core.time_utils import utc_now
    from uuid import uuid4

    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    db.add(AiGenerationRun(
        id=str(uuid4()), user_id="u1", purpose="services.voice.transcribe",
        status="ok", meta='{"audio_seconds": 180}', created_at=utc_now(),
    ))
    await db.flush()
    resp = await _post(app)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301
    assert asr_stub["n"] == 0


async def test_asr_failure_releases_reservation(app, db, make_user, asr_stub):
    from backend.core.errors import AppException, ErrorCode

    await make_user("u1")
    await consent_service.set_consent(db, "u1", "voice_processing", True)
    asr_stub["raises"] = AppException(ErrorCode.SERVICE_UNAVAILABLE, "没听清")
    resp = await _post(app)
    assert resp.status_code == 503
    assert int(await redis_client.get("quota:voice:inflight:u1") or 0) == 0
