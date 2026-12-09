"""语音 B / B04：格式魔数与保守后处理的逐格用例。"""
import pytest

from backend.services.voice_processing import (
    M4A_MIME, MP3_MIME, WAV_MIME, detect_audio_mime, postprocess_transcript,
)


@pytest.mark.parametrize("data,mime", [
    (b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 8, M4A_MIME),
    (b"RIFF\x00\x00\x00\x00WAVEfmt ", WAV_MIME),
    (b"ID3\x03\x00\x00\x00", MP3_MIME),
    (b"\xff\xfb\x90\x64", MP3_MIME),
])
def test_magic_bytes(data, mime):
    assert detect_audio_mime(data) == mime


@pytest.mark.parametrize("data", [b"", b"hello world", b"\x00\x01\x02\x03"])
def test_unknown_format_rejected(data):
    assert detect_audio_mime(data) is None


@pytest.mark.parametrize("raw,expected", [
    ("嗯嗯嗯，我觉得也是", "嗯，我觉得也是"),
    ("嗯？", "嗯？"),                       # 单次语气词承担疑问功能，不删
    ("呃呃呃，让我想想", "呃，让我想想"),
    ("你好 ClosenAI 一百二十三", "你好 ClosenAI 一百二十三"),  # 不做字符级纠错
    ("  \n 今天不错 \n ", "今天不错"),
])
def test_postprocess_is_conservative(raw, expected):
    assert postprocess_transcript(raw) == expected
