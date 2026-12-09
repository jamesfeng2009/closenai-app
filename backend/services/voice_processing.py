"""语音 B / B04：上传前的格式判定与转写后的保守后处理。

纯函数，便于逐格测试；不碰请求、不碰 DB。
"""
from typing import Optional

# 只认三种容器。魔数判定而非 Content-Type——客户端可以随便写 header。
M4A_MIME = "audio/m4a"
MP3_MIME = "audio/mpeg"
WAV_MIME = "audio/wav"

# 只折叠「连续重复的同一个语气词」，不删单次出现的：
# 「嗯，我觉得也是」里的嗯承担话语功能，「嗯嗯嗯」才是填充。
_FILLERS = ("嗯", "呃", "额", "啊", "哦")


def detect_audio_mime(data: bytes) -> Optional[str]:
    """按魔数识别 m4a/mp3/wav；无法识别返回 None。"""
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return M4A_MIME
    if len(data) >= 4 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return WAV_MIME
    if len(data) >= 3 and (
        data[:3] == b"ID3"
        or (data[0] == 0xFF and (data[1] & 0xE0) == 0xE0)
    ):
        return MP3_MIME
    return None


def postprocess_transcript(text: str) -> str:
    """保守后处理：只折叠连续重复语气词，不做任何字符级纠错。

    中英混排术语（ClosenAI）与专有名词**原样保留**，纠错权交给可编辑输入框。
    ITN 已在 ASR 请求里显式关闭；这里不动数字形态。
    """
    out = text.strip()
    for filler in _FILLERS:
        # 3 个以上（含 2 个）连续重复压成一个；单次出现不动。
        repeated = filler + filler
        while repeated in out:
            out = out.replace(repeated, filler)
    return out
