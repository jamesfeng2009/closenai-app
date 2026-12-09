"""主动消息模板库措辞闸（架构方案 §六-1 / `safety.filter_template`）。

proactive / day1 / milestone / reengage 四类开场模板由我方撰写、**运行时不过闸**
（LLM 产出走 `message_generator.check_or(scope="assertion")`，模板靠人工保证），
所以由本测试逐条钉死合规：命中 `banned_hit` / `attribution_hit` 即测试失败。

**必须用 format 后的实际文本测，不能直接测原始模板。**
占位符会被正则误命中——`{mbti}` 命中 label 词表的 `'MBTI'`、`{tail}` 命中 third
词表的 `'TA'`（`re.IGNORECASE` 使其匹配小写 "ta"）。直接测模板得到的是假阳性：
测试看起来"已经覆盖"，实际什么都没验。`test_gate_must_run_on_formatted_text`
把这条约束反向锁住。

占位值本身也过一遍闸：占位值选错时报错指向占位值，而不是指向模板文案。
"""
import json
import re
from pathlib import Path

import pytest

from backend.ai.safety import safety_service
from backend.core.copy import SUPPORTED_LOCALES

DATA_DIR = Path("backend/data/copy")

# ASCII 中性词，避开各语言 third/label/causal 词表；仅用于填充占位符，
# 不代表真实翻译质量（本测试只验模板措辞，不验译文）。
PLACEHOLDERS = {
    "mbti": "INTJ",
    "first": "the meeting last week",
    "mood_desc": "calm",
}

# 参与措辞闸的开场模板（group, key）
TEMPLATES = (
    ("day1", "intro_mbti"),
    ("day1", "intro_plain"),
    ("proactive", "memory_opener"),
    ("proactive", "mood_opener"),
    ("proactive", "plain"),
)


def _msg(locale: str) -> dict:
    return json.loads((DATA_DIR / f"{locale}.json").read_text(encoding="utf-8")).get("msg", {})


def _samples(locale: str) -> list[tuple[str, str]]:
    """返回 (标识, format 后文本) 列表。`tail` 用该语言真实值——运行时就是这么拼的。"""
    msg = _msg(locale)
    values = {**PLACEHOLDERS, "tail": msg["day1"]["tail"]}
    out: list[tuple[str, str]] = []
    for group, key in TEMPLATES:
        out.append((f"{group}.{key}", msg[group][key].format(**values)))
    out.append(("reengage", msg["reengage"]))
    for key, value in msg.get("milestone", {}).items():
        if isinstance(value, str) and not str(key).startswith("_"):
            out.append((f"milestone.{key}", value))
    return out


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_placeholders_are_clean(locale: str):
    """占位值自身不得命中措辞闸——否则下面的模板断言会把占位值的问题算到文案头上。"""
    for name, value in PLACEHOLDERS.items():
        assert safety_service.filter_template(value, locale) == value, (
            f"占位值 {name!r} 在 {locale} 下命中措辞闸，请换一个中性词"
        )


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_proactive_templates_pass_wording_gate(locale: str):
    """15 语言开场模板逐条过确定性闸（banned_hit + attribution_hit，不调 LLM）。"""
    samples = _samples(locale)
    assert len(samples) >= 9, f"{locale} 开场模板数量异常：{len(samples)}"
    for name, text in samples:
        assert safety_service.filter_template(text, locale) == text, (
            f"{locale} {name} 命中措辞闸：{text[:80]}"
        )


def test_templates_have_no_unfilled_placeholders():
    """format 后不得残留 `{...}`——残留说明占位符集合变了，测试该同步更新。"""
    for locale in SUPPORTED_LOCALES:
        for name, text in _samples(locale):
            assert not re.search(r"\{\w+\}", text), f"{locale} {name} 仍有未填充占位符"


def test_gate_must_run_on_formatted_text():
    """反向断言：直接测原始模板会假阳性，锁住"必须 format"这条约束。

    脆弱性说明：本断言依赖 `{mbti}` 命中 'MBTI'、`{tail}` 命中 'TA'（IGNORECASE）。
    若日后占位符改名导致本断言失败，说明约束的成因变了——请连同
    `test_templates_have_no_unfilled_placeholders` 一起复核，而不是直接删掉本断言。
    """
    raw = _msg("zh")["day1"]["intro_mbti"]
    assert safety_service.filter_template(raw, "zh") == "", (
        "原始模板不再假阳性：占位符或词表变了，请复核措辞闸测试的 format 约束是否仍成立"
    )
