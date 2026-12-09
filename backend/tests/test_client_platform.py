"""X-Client-Platform 平台标识：白名单消毒 + 中间件写入日志上下文。

要求：同一套接口按端统计，接口本身不分叉；平台只能取 ios / android / web，
其余（含注入串）一律 unknown，绝不进 contextvar，也不进日志行。
"""
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.core.logging import get_platform
from backend.core.middleware import (
    CLIENT_PLATFORM_HEADER,
    TraceIdMiddleware,
    sanitize_platform,
)


@pytest.mark.parametrize("value", ["ios", "android", "web"])
def test_known_platforms_pass_verbatim(value):
    assert sanitize_platform(value) == value


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "IOS",
        "web ",
        "windows",
        "ios\r\nX-Fake: 1",
        "a" * 300,
    ],
)
def test_anything_else_becomes_unknown(value):
    assert sanitize_platform(value) == "unknown"


def _build_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)

    @app.get("/probe")
    async def probe():
        return {"platform": get_platform()}

    return app


async def _probe(value: str | None) -> str:
    transport = ASGITransport(app=_build_app())
    headers = {CLIENT_PLATFORM_HEADER: value} if value is not None else {}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/probe", headers=headers)
    assert res.status_code == 200
    return res.json()["platform"]


@pytest.mark.asyncio
async def test_web_header_reaches_request_context():
    assert await _probe("web") == "web"


@pytest.mark.asyncio
async def test_missing_or_injected_header_is_unknown():
    assert await _probe(None) == "unknown"
    poisoned = await _probe("ios\r\nX-Fake: 1")
    assert poisoned == "unknown"
    assert "X-Fake" not in poisoned
