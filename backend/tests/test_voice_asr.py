"""语音 B / B04-2：ASR 请求体、响应解析与失败语义。

防的假绿：
- enable_itn 被删/改成 true → 「一百二十三」会被改写成 123（冒烟实测过）；
- body 形态写错（input_audio 层级、Data URI 前缀）→ 真端点会 400；
- 失败时把响应正文写进日志 → 转写内容泄漏。
"""
import base64

import httpx
import pytest

from backend.ai import asr
from backend.config import settings
from backend.core.errors import AppException, ErrorCode


def test_data_uri_shape():
    data = b"\x00\x01voice"
    assert asr.build_data_uri(data, "audio/m4a") == (
        "data:audio/m4a;base64," + base64.b64encode(data).decode()
    )


def test_payload_uses_input_audio_and_disables_itn():
    payload = asr.build_asr_payload("data:audio/m4a;base64,AAAA", "qwen3-asr-flash")
    assert payload["model"] == "qwen3-asr-flash"
    assert payload["stream"] is False
    assert payload["asr_options"] == {"enable_itn": False}
    content = payload["messages"][0]["content"][0]
    assert content["type"] == "input_audio"
    assert content["input_audio"]["data"] == "data:audio/m4a;base64,AAAA"


def test_parse_result_extracts_text_and_seconds():
    result = asr.parse_asr_result({
        "choices": [{"message": {"content": "  今天完成了一百二十三个任务  "}}],
        "usage": {"seconds": 6},
    })
    assert result.text == "今天完成了一百二十三个任务"
    assert result.seconds == 6


@pytest.mark.parametrize("payload", [
    {},
    {"choices": []},
    {"choices": [{"message": {"content": ""}}]},
    {"choices": [{"message": {"content": None}}]},
])
def test_parse_result_rejects_empty(payload):
    with pytest.raises(ValueError):
        asr.parse_asr_result(payload)


class _FakeResponse:
    def __init__(self, payload, status=200, fail=False):
        self._payload = payload
        self.status_code = status
        self._fail = fail

    def raise_for_status(self):
        if self._fail:
            raise httpx.HTTPStatusError(
                "boom", request=httpx.Request("POST", "http://x"),
                response=httpx.Response(self.status_code),
            )

    def json(self):
        return self._payload


class _FakeClient:
    captured = []

    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def post(self, url, **kwargs):
        _FakeClient.captured.append({"url": url, **kwargs})
        return self._response


async def test_transcribe_sends_auth_and_body(monkeypatch, caplog):
    monkeypatch.setattr(settings, "asr_api_key", "unit-test-key")
    monkeypatch.setattr(settings, "asr_base_url", "https://example.test/v1")
    monkeypatch.setattr(settings, "asr_model", "qwen3-asr-flash")
    _FakeClient.captured.clear()
    monkeypatch.setattr(
        "backend.ai.asr.httpx.AsyncClient",
        lambda **_: _FakeClient(_FakeResponse({
            "choices": [{"message": {"content": "识别出的私密内容"}}],
            "usage": {"seconds": 3},
        })),
    )
    with caplog.at_level("WARNING", logger="closenai.asr"):
        result = await asr.asr_client.transcribe(b"audio-bytes", "audio/m4a")
    assert result.text == "识别出的私密内容"
    assert result.seconds == 3
    call = _FakeClient.captured[0]
    assert call["url"] == "https://example.test/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer unit-test-key"
    assert call["json"]["asr_options"]["enable_itn"] is False
    assert call["json"]["messages"][0]["content"][0]["input_audio"]["data"].startswith(
        "data:audio/m4a;base64,"
    )
    assert "识别出的私密内容" not in caplog.text
    assert "unit-test-key" not in caplog.text


async def test_transcribe_failure_is_503_without_content(monkeypatch):
    monkeypatch.setattr(settings, "asr_api_key", "unit-test-key")
    monkeypatch.setattr(
        "backend.ai.asr.httpx.AsyncClient",
        lambda **_: _FakeClient(_FakeResponse({}, status=500, fail=True)),
    )
    with pytest.raises(AppException) as caught:
        await asr.asr_client.transcribe(b"audio", "audio/m4a")
    assert caught.value.code == int(ErrorCode.SERVICE_UNAVAILABLE)
    assert "boom" not in caught.value.message


async def test_missing_key_is_503(monkeypatch):
    monkeypatch.setattr(settings, "asr_api_key", "")
    monkeypatch.setattr(settings, "dashscope_api_key", "")
    with pytest.raises(AppException) as caught:
        await asr.asr_client.transcribe(b"audio", "audio/m4a")
    assert caught.value.code == int(ErrorCode.SERVICE_UNAVAILABLE)
