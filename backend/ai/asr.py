"""语音 B / B04-2：qwen3-asr-flash 同步转写客户端。

刻意不放进 backend/ai/llm.py：那是 chat/embedding 的统一入口，
`MODEL_CONSTRAINTS` 只描述文本模型能力，ASR 是另一模态。

选型约束（见 docs/voice-input-plan-b-2026-12-09.md §1）：
- 只走 Base64 Data URI + 同步返回——paraformer-v2 只收 URL，与「不落持久存储」互斥；
- `asr_options.enable_itn = false` 必须显式设置，ITN 会把「一百二十三」改成「123」；
- 模型名用稳定别名，不写死日期快照。

B04-0 冒烟（2026-12-09，真音频）：6.1s 中文音频 Base64 直传 HTTP 200，
返回「今天我想记录一下，我完成了一百二十三个任务，感觉很不错。」，数字未被 ITN 改写。
"""
import base64
from dataclasses import dataclass

import httpx

from backend.config import settings
from backend.core.errors import AppException, ErrorCode
from backend.core.logging import get_logger

logger = get_logger("closenai.asr")


@dataclass(frozen=True)
class AsrResult:
    text: str
    seconds: int


def build_data_uri(audio: bytes, mime: str) -> str:
    """RFC 2397 Data URI；mime 只能来自后端白名单，不信任客户端 Content-Type。"""
    return f"data:{mime};base64,{base64.b64encode(audio).decode('ascii')}"


def build_asr_payload(data_uri: str, model: str) -> dict:
    """OpenAI 兼容端点请求体（字段形态来自阿里云 qwen-asr-api-reference）。"""
    return {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "input_audio", "input_audio": {"data": data_uri}}
                ],
            }
        ],
        "stream": False,
        "asr_options": {"enable_itn": False},
    }


def parse_asr_result(payload: dict) -> AsrResult:
    """从同步响应取正文与实际音频秒数；不保留任何其它字段（尤其不回显音频）。"""
    choices = payload.get("choices") or []
    if not choices:
        raise ValueError("asr response has no choices")
    content = (choices[0].get("message") or {}).get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("asr response has empty content")
    seconds = (payload.get("usage") or {}).get("seconds") or 0
    try:
        seconds = max(0, int(seconds))
    except (TypeError, ValueError):
        seconds = 0
    return AsrResult(text=content.strip(), seconds=seconds)


class AsrClient:
    async def transcribe(self, audio: bytes, mime: str) -> AsrResult:
        """上传音频字节并返回转写结果；失败一律转成 503，由前端提示重试。

        日志只记错误类型与 HTTP 状态：**不记音频、不记转写文本**。
        """
        api_key = settings.asr_api_key or settings.dashscope_api_key
        if not api_key:
            logger.warning("asr skipped: no api key configured")
            raise AppException(
                ErrorCode.SERVICE_UNAVAILABLE,
                "语音转写暂不可用，请稍后重试 / Transcription unavailable",
            )
        payload = build_asr_payload(
            build_data_uri(audio, mime), settings.asr_model
        )
        url = f"{settings.asr_base_url.rstrip('/')}/chat/completions"
        try:
            async with httpx.AsyncClient(timeout=settings.asr_timeout_seconds) as client:
                resp = await client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                resp.raise_for_status()
                result = parse_asr_result(resp.json())
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            logger.warning("asr failed type=%s status=%s", type(exc).__name__, status)
            raise AppException(
                ErrorCode.SERVICE_UNAVAILABLE,
                "没听清，请再试一次 / Could not transcribe, please retry",
            ) from exc
        logger.info("asr ok seconds=%s", result.seconds)
        return result


asr_client = AsrClient()
