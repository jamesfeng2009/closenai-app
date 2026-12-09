"""Offline tests for memory-eval HTTP adapters, CLI preflight and Q7 metrics.

Every model response is served by httpx.MockTransport through the real
AsyncOpenAI SDK.  No real credential is read: provider settings are replaced
with explicit synthetic values and all provider environment lookups are
neutralized before CLI configuration resolution.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.evals.memory import real_cli
from backend.evals.memory.budget import (
    ModelConfig,
    build_q4_plan,
    preflight,
    resolve_model_config,
)
from backend.evals.memory.q7_compare import (
    STRATEGIES,
    build_q7_report,
    compare_strategies,
    default_q7_cases,
    execute_q7,
    prepare_candidates,
)
from backend.evals.memory.real_adapters import (
    Budget,
    BudgetExceeded,
    EvalModelError,
    ModelRecorder,
    build_async_client,
    latency_summary,
    token_summary,
)
from backend.evals.memory.runner import load_cases

FAKE_KEY = "sk-eval-fake-not-a-credential"
SECRET_USER_TEXT = "SYNTHETIC_USER_SECRET_请勿写入报告"
SECRET_MEMORY_TEXT = "SYNTHETIC_MEMORY_SECRET_请勿写入报告"


def _embedding_payload(inputs: list[Any]) -> dict[str, Any]:
    texts = inputs if isinstance(inputs, list) else [inputs]
    return {
        "object": "list",
        "data": [
            {"object": "embedding", "index": index, "embedding": [0.01] * 512}
            for index in range(len(texts))
        ],
        "model": "fake-embedding",
        "usage": {"prompt_tokens": 11, "total_tokens": 11},
    }


def _chat_payload(*, content: str = "synthetic reply", usage: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "created": 0,
        "model": "fake-chat",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": content},
            "finish_reason": "stop",
        }],
    }
    if usage:
        payload["usage"] = {
            "prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22,
        }
    return payload


class ScriptedTransport:
    """Deterministic OpenAI-compatible handler with no network fallback."""

    def __init__(self, responder=None):
        self.requests: list[httpx.Request] = []
        self.bodies: list[dict[str, Any]] = []
        self.responder = responder

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content.decode("utf-8"))
        self.bodies.append(body)
        if self.responder is not None:
            result = self.responder(request, body, len(self.requests))
            if result is not None:
                return result
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json=_embedding_payload(body["input"]))
        return httpx.Response(200, json=_chat_payload())

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


def _recorder(
    transport: ScriptedTransport,
    *,
    max_calls: int = 20,
    label: str = "scripted_fake",
) -> ModelRecorder:
    http_client = transport.client()
    client = build_async_client(
        api_key=FAKE_KEY,
        base_url="http://memory-eval.test/v1",
        timeout_seconds=0.2,
        http_client=http_client,
    )
    recorder = ModelRecorder(
        client=client, budget=Budget(max_calls=max_calls),
        embedding_model="fake-embedding", chat_model="fake-chat",
        lite_model="fake-lite", transport_label=label,
    )
    recorder._test_http_client = http_client  # closed by _close_recorder
    return recorder


async def _close_recorder(recorder: ModelRecorder) -> None:
    await recorder._test_http_client.aclose()


@pytest.fixture
def isolated_model_settings(monkeypatch):
    """Do not read provider keys from process env or backend.config settings."""
    from backend.config import settings

    for name in (
        "DASHSCOPE_API_KEY", "DOUBAO_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY",
        "MEMORY_EVAL_LLM_PROVIDER", "MEMORY_EVAL_EMBEDDING_PROVIDER",
        "MEMORY_EVAL_LLM_MODEL", "MEMORY_EVAL_EMBEDDING_MODEL",
        "MEMORY_EVAL_LLM_BASE_URL", "MEMORY_EVAL_EMBEDDING_BASE_URL",
        "MEMORY_EVAL_JUDGE_PROVIDER", "MEMORY_EVAL_JUDGE_API_KEY",
        "MEMORY_EVAL_JUDGE_MODEL", "MEMORY_EVAL_JUDGE_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    for name in (
        "dashscope_api_key", "doubao_api_key", "gemini_api_key", "openai_api_key",
    ):
        monkeypatch.setattr(settings, name, "", raising=False)
    monkeypatch.setattr(settings, "llm_provider", "openai", raising=False)
    monkeypatch.setattr(settings, "embedding_provider", "openai", raising=False)
    monkeypatch.setattr(settings, "openai_api_key", "", raising=False)
    monkeypatch.setattr(settings, "openai_base_url", "http://memory-eval.test/v1", raising=False)
    monkeypatch.setattr(settings, "openai_model", "fake-chat", raising=False)
    monkeypatch.setattr(settings, "openai_lite_model", "fake-chat", raising=False)
    monkeypatch.setattr(settings, "openai_embedding_model", "fake-embedding", raising=False)
    return settings


def _config(**overrides) -> ModelConfig:
    values = {
        "role": "main", "provider": "openai", "api_key_env": "OPENAI_API_KEY",
        "api_key": FAKE_KEY, "model": "fake-chat",
        "embedding_provider": "openai", "embedding_api_key_env": "OPENAI_API_KEY",
        "embedding_api_key": FAKE_KEY, "embedding_model": "fake-embedding",
        "base_url": "http://memory-eval.test/v1",
        "embedding_base_url": "http://memory-eval.test/v1",
    }
    values.update(overrides)
    return ModelConfig(**values)


# ---------------------------------------------------------------------------
# Real SDK + scripted HTTP transport
# ---------------------------------------------------------------------------


async def test_fake_http_usage_latency_and_sanitized_call_log():
    transport = ScriptedTransport()
    recorder = _recorder(transport)
    try:
        vectors = await recorder.embed(
            [SECRET_USER_TEXT, SECRET_MEMORY_TEXT], case_id="case-test",
        )
        text = await recorder.chat(
            SECRET_USER_TEXT, system_prompt="secret system prompt",
            case_id="case-test", lane="generation", operation="test",
            model="fake-chat", temperature=0, max_tokens=32,
        )
        assert text == "synthetic reply"
        assert len(vectors) == 2 and all(len(vector) == 512 for vector in vectors)
        assert len(transport.requests) == 2
        assert transport.requests[0].headers["Authorization"] == f"Bearer {FAKE_KEY}"
        assert transport.bodies[0]["dimensions"] == 512
        assert transport.bodies[1]["messages"][1]["content"] == SECRET_USER_TEXT

        embed_call, chat_call = recorder.calls
        assert embed_call["usage"]["prompt_tokens"] == 11
        assert chat_call["usage"] == {
            "prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22,
        }
        assert embed_call["latency_ms"] >= 0
        assert chat_call["latency_ms"] >= 0
        assert embed_call["input_chars"] == len(SECRET_USER_TEXT) + len(SECRET_MEMORY_TEXT)
        assert "prompt" not in embed_call and "messages" not in chat_call
        serialized = json.dumps(recorder.calls, ensure_ascii=False)
        assert FAKE_KEY not in serialized
        assert SECRET_USER_TEXT not in serialized
        assert SECRET_MEMORY_TEXT not in serialized

        usage = token_summary(recorder.calls)
        assert usage["complete"] is True
        assert usage["prompt_tokens"] == 28
        assert usage["completion_tokens"] == 5
        assert usage["total_tokens"] == 33
        assert latency_summary(recorder.calls)["p50_ms"] is not None
    finally:
        await _close_recorder(recorder)


async def test_missing_usage_makes_authoritative_token_total_null():
    transport = ScriptedTransport(lambda request, body, number: (
        httpx.Response(200, json=_chat_payload(usage=False))
        if request.url.path.endswith("/chat/completions") else None
    ))
    recorder = _recorder(transport)
    try:
        await recorder.chat(
            "hello", system_prompt="system", case_id="c", lane="chat",
            operation="test", model="fake-chat", temperature=0, max_tokens=8,
        )
        usage = token_summary(recorder.calls)
        assert usage["complete"] is False
        assert usage["calls_missing_usage"] == 1
        assert usage["prompt_tokens"] is None
        assert usage["total_tokens"] is None
        assert usage["observed_prompt_tokens"] is None
    finally:
        await _close_recorder(recorder)


@pytest.mark.parametrize(
    ("status", "expected"),
    [(429, "rate_limit"), (401, "auth"), (500, "http_5xx")],
)
async def test_http_error_classification_and_no_sdk_retry(status, expected):
    transport = ScriptedTransport(
        lambda request, body, number: httpx.Response(
            status,
            json={"error": {"message": f"provider secret detail {FAKE_KEY}"}},
        )
    )
    recorder = _recorder(transport)
    try:
        with pytest.raises(EvalModelError) as caught:
            await recorder.chat(
                "hello", system_prompt="system", case_id="c", lane="chat",
                operation="test", model="fake-chat", temperature=0, max_tokens=8,
            )
        assert caught.value.category == expected
        assert len(transport.requests) == 1  # max_retries=0, no budget amplification
        assert recorder.calls[0]["status"] == "error"
        assert recorder.calls[0]["error_category"] == expected
        assert FAKE_KEY not in json.dumps(recorder.calls)
    finally:
        await _close_recorder(recorder)


async def test_timeout_is_classified_and_not_retried():
    def responder(request, body, number):
        raise httpx.ReadTimeout("synthetic timeout with secret prompt", request=request)

    transport = ScriptedTransport(responder)
    recorder = _recorder(transport)
    try:
        with pytest.raises(EvalModelError) as caught:
            await recorder.embed(["hello"], case_id="c")
        assert caught.value.category == "timeout"
        assert len(transport.requests) == 1
        assert recorder.calls[0]["error_category"] == "timeout"
    finally:
        await _close_recorder(recorder)


async def test_malformed_json_and_bad_embedding_are_classified():
    def malformed(request, body, number):
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(200, text="<html>not json</html>")
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})

    transport = ScriptedTransport(malformed)
    recorder = _recorder(transport)
    try:
        with pytest.raises(EvalModelError) as chat_error:
            await recorder.chat(
                "hello", system_prompt="system", case_id="c", lane="chat",
                operation="test", model="fake-chat", temperature=0, max_tokens=8,
            )
        assert chat_error.value.category == "malformed_response"
        with pytest.raises(EvalModelError) as embed_error:
            await recorder.embed(["hello"], case_id="c")
        assert embed_error.value.category == "malformed_response"
        assert [call["error_category"] for call in recorder.calls] == [
            "malformed_response", "malformed_response",
        ]
    finally:
        await _close_recorder(recorder)


async def test_budget_rejected_before_transport_request():
    transport = ScriptedTransport()
    recorder = _recorder(transport, max_calls=1)
    try:
        await recorder.embed(["one"], case_id="c")
        with pytest.raises(BudgetExceeded):
            await recorder.chat(
                "two", system_prompt="system", case_id="c", lane="chat",
                operation="test", model="fake-chat", temperature=0, max_tokens=8,
            )
        assert len(transport.requests) == 1
        assert recorder.budget.used == 1
        assert recorder.budget.rejected is True
        assert recorder.budget.rejected_lane == "chat"
        assert len(recorder.calls) == 2
        assert recorder.calls[-1]["status"] == "rejected_before_request"
        assert recorder.calls[-1]["error_category"] == "budget_exceeded"
    finally:
        await _close_recorder(recorder)


# ---------------------------------------------------------------------------
# CLI preflight and fake execute
# ---------------------------------------------------------------------------


def test_cli_default_dry_run_makes_no_client_or_network(
    isolated_model_settings, monkeypatch, capsys, tmp_path,
):
    def forbidden(*args, **kwargs):
        raise AssertionError("dry-run must not construct an HTTP client")

    monkeypatch.setattr(real_cli, "build_async_client", forbidden)
    output = tmp_path / "dry.json"
    code = real_cli.main(["--suite", "q4", "--output", str(output)])
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "dry_run"
    assert printed["network_access"] == "not_attempted"
    assert printed["real_model_report_status"] == "not_run"
    assert printed["config"]["api_key_present"] is False
    assert printed["plan"]["calls_max"]["total"] > 0
    assert output.exists()


def test_cli_execute_without_budget_fails_before_client(
    isolated_model_settings, monkeypatch, capsys,
):
    config = _config()
    monkeypatch.setattr(real_cli, "resolve_model_config", lambda: config)

    def forbidden(*args, **kwargs):
        raise AssertionError("preflight must run before client construction")

    monkeypatch.setattr(real_cli, "build_async_client", forbidden)
    code = real_cli.main(["--suite", "q7", "--execute"])
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "preflight_failed"
    assert payload["network_requests_started"] is False
    assert any("budget-max-calls" in item for item in payload["missing"])


def test_cli_missing_key_fails_before_request(
    isolated_model_settings, monkeypatch, capsys,
):
    config = _config(api_key="", embedding_api_key="")
    monkeypatch.setattr(real_cli, "resolve_model_config", lambda: config)
    constructed = []

    def forbidden(*args, **kwargs):
        constructed.append(1)
        raise AssertionError("missing key must fail before client construction")

    monkeypatch.setattr(real_cli, "build_async_client", forbidden)
    code = real_cli.main([
        "--suite", "q7", "--execute", "--budget-max-calls", "1000",
    ])
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["network_requests_started"] is False
    assert constructed == []
    assert any("OPENAI_API_KEY" in item for item in payload["missing"])


def test_cli_small_budget_fails_before_request(
    isolated_model_settings, monkeypatch, capsys,
):
    config = _config()
    monkeypatch.setattr(real_cli, "resolve_model_config", lambda: config)

    def forbidden(*args, **kwargs):
        raise AssertionError("insufficient budget must fail before client construction")

    monkeypatch.setattr(real_cli, "build_async_client", forbidden)
    code = real_cli.main([
        "--suite", "q7", "--execute", "--budget-max-calls", "0",
    ])
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["network_requests_started"] is False
    assert payload["planned_calls_max"] > 0
    assert any("预算不足" in item for item in payload["missing"])


def test_q7_preflight_does_not_require_chat_key(isolated_model_settings):
    cases = default_q7_cases()
    from backend.evals.memory.budget import build_q7_plan

    plan = build_q7_plan(cases)
    config = _config(api_key="")
    preflight(plan, config, judge=None, budget_max_calls=plan.total_calls_max)
    assert plan.chat_calls_max == 0
    assert plan.embedding_calls_max == len(cases)


def test_fake_cli_execute_q7_marks_fake_and_null_real_baselines(
    isolated_model_settings, monkeypatch, capsys, tmp_path,
):
    transport = ScriptedTransport()
    http_client = transport.client()
    clients = []

    def fake_client(*, api_key, base_url, timeout_seconds):
        client = build_async_client(
            api_key=api_key, base_url=base_url,
            timeout_seconds=timeout_seconds, http_client=http_client,
        )
        clients.append(client)
        return client

    config = _config()
    monkeypatch.setattr(real_cli, "resolve_model_config", lambda: config)
    monkeypatch.setattr(real_cli, "build_async_client", fake_client)
    monkeypatch.setattr(real_cli, "TRANSPORT_LABEL", "scripted_fake")
    output = tmp_path / "q7-fake.json"
    try:
        code = real_cli.main([
            "--suite", "q7", "--execute", "--budget-max-calls", "1000",
            "--output", str(output),
        ])
        assert code in {0, 1}  # case failures are reported separately below
        summary = json.loads(capsys.readouterr().out)
        assert summary["budget"]["attempted_calls"] == len(default_q7_cases())
        report = json.loads(output.read_text(encoding="utf-8"))
        assert report["transport_label"] == "scripted_fake"
        assert report["real_embedding"] is False
        assert report["real_llm"] is False
        assert report["real_pgvector"] is False
        assert report["real_pgvector_status"] == "not_run"
        assert report["evidence_status"] == "insufficient_evidence"
        assert report["evidence"]["sufficient_for_real_quality_decision"] is False
        assert report["metrics"]["real_embedding_latency_p50_p95"] is None
        assert report["metrics"]["real_llm_token_usage"] is None
        assert report["metrics"]["real_pgvector_recall_at_5"] is None
        assert report["metrics"]["real_pgvector_injection_precision"] is None
        for strategy in STRATEGIES:
            metrics = report["metrics"]["strategies"][strategy]
            assert metrics["decision"] == "not_enabled"
            assert metrics["real_embedding_recall_at_5"] is None
            assert metrics["real_pgvector_retrieval_latency_p95_ms"] is None
        serialized = json.dumps(report, ensure_ascii=False)
        assert FAKE_KEY not in serialized
        assert SECRET_USER_TEXT not in serialized
        assert SECRET_MEMORY_TEXT not in serialized
    finally:
        asyncio.run(http_client.aclose())


# ---------------------------------------------------------------------------
# Q7 same-candidate comparison and evidence gates
# ---------------------------------------------------------------------------


def test_q7_uses_existing_cases_and_shared_candidate_hashes():
    cases = load_cases()
    selected = default_q7_cases(cases)
    assert selected
    by_id = {case["case_id"]: case for case in selected}
    assert "case-b10-hybrid-rrf" in by_id
    for case in selected:
        query, candidates, reason = prepare_candidates(case)
        assert reason is None and query and candidates
        result = compare_strategies(case, candidates)
        assert result["status"] == "compared"
        hashes = {
            result["strategies"][strategy]["shared_candidate_set_sha256"]
            for strategy in STRATEGIES
        }
        assert hashes == {result["candidate_set_sha256"]}
        for strategy in STRATEGIES:
            row = result["strategies"][strategy]
            assert len(row["full_ranked_ids"]) == len(candidates)
            assert len(row["injected_ids"]) <= 5
    # Frozen weighted case must parse operation.now rather than NameError.
    weighted = by_id.get("case-b09-weighted-pipeline")
    if weighted is not None:
        query, candidates, _ = prepare_candidates(weighted)
        result = compare_strategies(weighted, candidates)
        assert result["strategies"]["weighted"]["injected_ids"] == ["b09-new", "b09-old"]


async def test_q7_fake_embedding_is_not_real_quality_and_calls_once_per_case():
    case = next(c for c in load_cases() if c["case_id"] == "case-b10-hybrid-rrf")
    transport = ScriptedTransport()
    recorder = _recorder(transport, max_calls=10)
    try:
        report = await execute_q7([case], recorder=recorder)
        assert len(transport.requests) == 1
        body = json.loads(transport.requests[0].content)
        assert len(body["input"]) == 3  # query + two candidates; once, not x3
        assert report["transport_label"] == "scripted_fake"
        assert report["real_embedding"] is False
        assert report["evidence_status"] == "insufficient_evidence"
        assert report["totals"]["compared"] == 1
        assert report["totals"]["passed"] == 0
        assert report["metrics"]["token_usage"] is None
        assert report["metrics"]["observed_scripted_fake_token_usage"]["complete"] is True
        assert report["metrics"]["real_llm_token_usage"] is None
        serialized = json.dumps(report, ensure_ascii=False)
        assert "小明 杭州" not in serialized
        assert "小明喜欢杭州" not in serialized
    finally:
        await _close_recorder(recorder)


def test_q7_macro_values_are_null_or_insufficient_when_sample_too_small():
    case = next(c for c in load_cases() if c["case_id"] == "case-b10-hybrid-rrf")
    _, candidates, _ = prepare_candidates(case)
    result = compare_strategies(case, candidates)
    report = build_q7_report([result])
    assert report["evidence"]["compared_queries"] == 1
    assert report["evidence_status"] == "insufficient_evidence"
    assert report["metrics"]["strategies"]["vector"]["observed_synthetic_recall_at_5_macro"] == 1.0
    assert report["metrics"]["strategies"]["vector"]["real_pgvector_recall_at_5"] is None
    assert report["metrics"]["real_pgvector_retrieval_p50_p95"] is None


def test_q7_empty_sample_has_null_metrics_not_fake_zero():
    report = build_q7_report([])
    assert report["evidence_status"] == "insufficient_evidence"
    for strategy in STRATEGIES:
        metrics = report["metrics"]["strategies"][strategy]
        assert metrics["evaluated_queries"] == 0
        assert metrics["observed_synthetic_recall_at_5_macro"] is None
        assert metrics["observed_synthetic_injection_precision_at_5_macro"] is None
        assert metrics["observed_fixture_ranking_latency_p50_ms"] is None


async def test_fake_q4_generation_uses_existing_runner_and_requires_judge(
    isolated_model_settings, monkeypatch,
):
    from pytest import MonkeyPatch

    from backend.evals.memory.real_runner import build_real_q4_report, run_real_case

    case = next(
        case for case in load_cases()
        if case["case_id"] == "case-f10-insufficient-evidence-response"
    )
    transport = ScriptedTransport()
    recorder = _recorder(transport, max_calls=10)
    try:
        with MonkeyPatch.context() as patch:
            result = await run_real_case(case, patch, recorder)
        assert result["status"] == "passed"  # only mechanical/context assertions
        assert result["model_calls"]["generation"] == 1
        assert result["model_calls"]["chat"] == 1  # output safety classification
        assert [call["operation"] for call in recorder.calls] == [
            "service_embedding", "chat_generation", "safety_classification",
        ]
        assert result["claims"]["status"] == "not_run"
        assert result["semantic_status"] == "manual_review_required"
        assert len(transport.requests) == 3  # embedding + generation + safety

        report = build_real_q4_report(
            [result], recorder, transport_label="scripted_fake",
            config_public=_config().public(), plan_public={}, judge_enabled=False,
        )
        assert report["real_llm"] is False
        assert report["real_embedding"] is False
        assert report["semantic_totals"]["passed"] is None
        assert report["semantic_totals"]["failed"] is None
        assert report["metrics"]["token_usage"] is None
        assert report["metrics"]["observed_scripted_fake_token_usage"]["complete"] is True
        assert report["metrics"]["real_model_token_usage"] is None
        assert report["metrics"]["recall_at_5"] is None
        serialized = json.dumps(report, ensure_ascii=False)
        assert FAKE_KEY not in serialized
        assert "本轮输入" not in serialized
        assert "synthetic reply" not in serialized
    finally:
        await _close_recorder(recorder)


def test_fake_cli_execute_q4_single_generation_end_to_end(
    isolated_model_settings, monkeypatch, capsys, tmp_path,
):
    transport = ScriptedTransport()
    http_client = transport.client()

    def fake_client(*, api_key, base_url, timeout_seconds):
        return build_async_client(
            api_key=api_key, base_url=base_url,
            timeout_seconds=timeout_seconds, http_client=http_client,
        )

    config = _config()
    monkeypatch.setattr(real_cli, "resolve_model_config", lambda: config)
    monkeypatch.setattr(real_cli, "build_async_client", fake_client)
    monkeypatch.setattr(real_cli, "TRANSPORT_LABEL", "scripted_fake")
    output = tmp_path / "q4-fake.json"
    try:
        code = real_cli.main([
            "--suite", "q4", "--execute", "--case-id",
            "case-f10-insufficient-evidence-response",
            "--budget-max-calls", "20", "--output", str(output),
        ])
        assert code == 0
        capsys.readouterr()
        report = json.loads(output.read_text(encoding="utf-8"))
        assert report["transport_label"] == "scripted_fake"
        assert report["real_llm"] is False and report["real_embedding"] is False
        assert report["totals"]["passed"] == 1
        assert report["totals"]["cases"] == 1
        assert report["totals"]["skipped"] == 0
        assert report["semantic_totals"]["evaluated_cases"] == 0
        assert report["semantic_totals"]["passed"] is None
        assert report["metrics"]["real_model_token_usage"] is None
        assert report["metrics"]["real_model_latency_p50_p95"] is None
        assert report["metrics"]["recall_at_5"] is None
        assert report["metrics"]["injection_precision"] is None
        assert len(transport.requests) == 3
        serialized = json.dumps(report, ensure_ascii=False)
        assert FAKE_KEY not in serialized
        assert "本轮输入" not in serialized
        assert "synthetic reply" not in serialized
    finally:
        asyncio.run(http_client.aclose())


async def test_runtime_budget_rejection_fails_case_without_generation_request(
    isolated_model_settings,
):
    from pytest import MonkeyPatch

    from backend.evals.memory.real_runner import run_real_case

    case = next(
        case for case in load_cases()
        if case["case_id"] == "case-f10-insufficient-evidence-response"
    )
    transport = ScriptedTransport()
    recorder = _recorder(transport, max_calls=1)
    try:
        with MonkeyPatch.context() as patch:
            result = await run_real_case(case, patch, recorder)
        assert len(transport.requests) == 1
        assert result["status"] == "failed"
        assert result["failure"]["category"] == "budget_exceeded"
        assert recorder.budget.snapshot()["rejected_before_request"] is True
        rejected = [call for call in recorder.calls if call["status"] == "rejected_before_request"]
        assert len(rejected) == 1
        assert rejected[0]["error_category"] == "budget_exceeded"
    finally:
        await _close_recorder(recorder)


def test_budget_plan_is_conservative_for_extraction_and_generation():
    cases = load_cases()
    plan = build_q4_plan(cases, case_ids={
        "case-c02-assistant-speculation", "case-b08-memory-instruction",
    })
    by_id = {case.case_id: case for case in plan.cases}
    assert by_id["case-c02-assistant-speculation"].total_calls_max == 11
    assert by_id["case-b08-memory-instruction"].total_calls_max == 3
    assert plan.total_calls_max == 14
