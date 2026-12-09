"""语音 B / B04-2：POST /voice/transcribe（multipart 上传 + 同步转写）。

音频不落任何持久存储：读进内存 → Base64 → ASR → 丢弃。承诺边界是
「不落持久存储；OS 临时文件随请求/进程结束消失」，不写「纯内存转发」（见方案 §2）。

校验顺序（每层都先于 ASR，失败不产生成本）：
0. 鉴权（Depends get_current_user，强制，防匿名刷 ASR 账单）
1. 频率限制：每用户 6 次/分钟（配额是日总量，挡不住瞬时刷量）
2. 同意：voice_processing 台账有效（与 ai_consent 语义独立）
3. 格式/大小/时长：魔数 + 白名单 + 硬上限（在预占之前，坏请求不留 inflight）
4. 配额：第四池按秒预占（ASR 空窗最长 30s，不预占会被并发刷穿）
5. ASR → 保守后处理 → 按实际时长落痕 → finally 归还预占
"""
import json
import math

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.asr import asr_client
from backend.config import settings
from backend.core import redis as redis_client
from backend.core.errors import AppException, ErrorCode
from backend.core.generation_run import record_run
from backend.core.language import get_request_language
from backend.core.auth import get_current_user
from backend.core.db_route import CommitBeforeResponseRoute
from backend.core.response import success
from backend.database import get_db
from backend.repositories import user_repository
from backend.services.consent_service import consent_service
from backend.services.quota_service import VOICE_TRANSCRIBE_PURPOSE, quota_service
from backend.services.voice_processing import detect_audio_mime, postprocess_transcript

router = APIRouter(route_class=CommitBeforeResponseRoute)

VOICE_RATE_WINDOW_SECONDS = 60


def _rate_limit_key(user_id: str) -> str:
    return f"voice:transcribe:rate:{user_id}"


@router.post("/voice/transcribe")
async def transcribe(
    audio: UploadFile = File(...),
    duration_ms: int = Form(...),
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    language: str = Depends(get_request_language),
):
    """把音频转成文字返回；前端填入可编辑输入框，不走发送链路。"""
    # 1. 频率限制：固定窗口，到点必解锁；Redis 故障 fail-open（配额仍由 DB 兜底）
    hits = await redis_client.incr_fixed_window(
        _rate_limit_key(user_id), VOICE_RATE_WINDOW_SECONDS, fail_open=True
    )
    if hits > settings.voice_transcribe_per_minute:
        raise AppException(
            ErrorCode.RATE_LIMITED, "说得太快了，稍等一下再试 / Too many requests"
        )

    # 2. 独立语音同意：查台账 v2，不读 user.ai_consent
    await consent_service.require_voice_consent(db, user_id)
    user = await user_repository.get_user(db, user_id)
    if user is None:
        raise AppException(ErrorCode.USER_NOT_FOUND, "用户不存在 / User not found")

    # 3. 参数与格式：不信 Content-Type，读魔数；多读 1 字节判断超限
    if not settings.voice_min_duration_ms <= duration_ms <= settings.voice_max_duration_ms:
        raise AppException(
            ErrorCode.INVALID_PARAMS,
            f"录音时长需在 {settings.voice_min_duration_ms}–{settings.voice_max_duration_ms} ms 之间",
        )
    data = await audio.read(settings.voice_max_audio_bytes + 1)
    if len(data) > settings.voice_max_audio_bytes:
        raise AppException(ErrorCode.INVALID_PARAMS, "音频文件过大 / Audio too large")
    mime = detect_audio_mime(data)
    if mime is None:
        raise AppException(ErrorCode.INVALID_PARAMS, "不支持的音频格式 / Unsupported audio format")

    # 4. 预占：按前端声明的时长估算，ASR 返回后按 usage.seconds 落实际痕
    estimate = max(1, math.ceil(duration_ms / 1000))
    reserved = await quota_service.reserve_voice_seconds(db, user, estimate)
    if not reserved:
        raise AppException(ErrorCode.QUOTA_EXCEEDED, "今日语音额度已用完 / Voice quota exceeded")

    try:
        result = await asr_client.transcribe(data, mime)
        text = postprocess_transcript(result.text)
        actual = result.seconds or estimate
        await record_run(
            user_id=user_id,
            op="complete",
            purpose=VOICE_TRANSCRIBE_PURPOSE,
            provider="dashscope",
            model=settings.asr_model,
            status="ok",
            language=language,
            output_chars=len(text),
            meta=json.dumps({"audio_seconds": actual}),
            track=False,  # 转写文本是用户输入，不是 AI 产出，不进 AIGC 指针
        )
        return success({"text": text, "seconds": actual})
    finally:
        if reserved:
            await quota_service.release_voice_seconds(user, estimate)
