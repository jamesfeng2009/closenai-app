"""Real-transport adapter for the existing v1 Q4 scenario runner.

The SQLite database is still deterministic test infrastructure.  "Real" here
refers only to embedding/chat/judge HTTP transport; it is not a real PostgreSQL
or production retrieval result.  Raw prompts and completions are never copied
into report results.
"""
from __future__ import annotations

import json
import time
from typing import Any

from backend.ai.llm import llm
from backend.evals.memory.real_adapters import (
    GENERATION_PROMPT_VERSION,
    ModelRecorder,
    calls_for_case,
    latency_summary,
    token_summary,
)
from backend.evals.memory.runner import NOW, Runner, skip_result
from backend.services import message_generator as generator_module


def install_recording_llm(monkeypatch, recorder: ModelRecorder, pipeline: Runner | None = None) -> None:
    """Replace only llm's public model methods; reuse all existing services."""

    async def embed(texts, dim=None, purpose=None):
        if pipeline is not None:
            pipeline.calls["embed"].append(list(texts))
        return await recorder.embed(
            list(texts), case_id=_current_case_id,
            operation=purpose or "service_embedding",
        )

    async def complete(prompt, **kwargs):
        if pipeline is not None:
            pipeline.calls["complete"].append({"prompt": prompt, **kwargs})
        case_id = _current_case_id
        lite = bool(kwargs.get("lite"))
        model = kwargs.get("model") or (recorder.lite_model if lite else recorder.chat_model)
        purpose = kwargs.get("purpose") or ""
        if purpose == "safety_service.check_text":
            operation = "safety_classification"
        elif "从当前用户的话中提取" in prompt:
            operation = "memory_extraction"
        elif "矛盾信念" in prompt:
            operation = "conflict_classification"
        else:
            operation = "service_chat"
        return await recorder.chat(
            prompt,
            system_prompt=kwargs.get("system_prompt") or "",
            case_id=case_id,
            lane="chat",
            operation=operation,
            model=model,
            temperature=float(kwargs.get("temperature", 0.7)),
            max_tokens=int(kwargs.get("max_tokens", 500)),
        )

    async def stream(prompt, **kwargs):
        if pipeline is not None:
            pipeline.calls["stream"].append({"prompt": prompt, **kwargs})
        case_id = _current_case_id
        started = len(recorder.calls)
        # Non-streaming protocol request is intentional for a repeatable
        # evaluation.  It still exercises the same prompt/context assembly.
        text = await recorder.chat(
            prompt,
            system_prompt=kwargs.get("system_prompt") or "",
            case_id=case_id,
            lane="generation",
            operation="chat_generation",
            model=recorder.chat_model,
            temperature=float(kwargs.get("temperature", 0.7)),
            max_tokens=int(kwargs.get("max_tokens", 500)),
        )
        # Mark the logical operation without retaining any text in the report.
        recorder.calls[started]["prompt_version"] = GENERATION_PROMPT_VERSION
        yield text

    monkeypatch.setattr(llm, "embed", embed)
    monkeypatch.setattr(llm, "complete", complete)
    monkeypatch.setattr(llm, "stream", stream)


# ContextVar would be cleaner, but each case runs in one task and this private
# value is reset in ``run_real_case``.  It prevents call records from losing
# case attribution through service wrappers.
_current_case_id: str | None = None


def _failure_from_calls(calls: list[dict[str, Any]]) -> dict[str, Any] | None:
    for call in calls:
        # safety_service.check_text intentionally fails open.  Its transport
        # error is recorded as degraded evidence, not mislabelled as failure of
        # the primary extraction/generation request.
        if call["status"] in {"error", "rejected_before_request"} and call["operation"] != "safety_classification":
            return {
                "category": call["error_category"],
                "error_type": call["error_type"],
                "call_index": call["call_index"],
                "operation": call["operation"],
            }
    return None


def _degraded_from_calls(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "category": call["error_category"],
            "error_type": call["error_type"],
            "call_index": call["call_index"],
            "operation": call["operation"],
        }
        for call in calls
        if call["status"] in {"error", "rejected_before_request"} and call["operation"] == "safety_classification"
    ]


async def run_real_case(
    case: dict[str, Any],
    monkeypatch,
    recorder: ModelRecorder,
    *,
    judge_client: Any = None,
    judge_model: str | None = None,
    judge_prompt_version: str | None = None,
) -> dict[str, Any]:
    global _current_case_id
    if case.get("required_capability") != "real_llm":
        return skip_result(case, "not_selected_for_real_llm_suite")
    if case["operation"]["kind"] == "proactive_generation":
        return skip_result(
            case,
            "v1 fixture lacks required proactive context layers; no valid real-generation run",
        )

    _current_case_id = case["case_id"]
    install_recording_llm(monkeypatch, recorder)
    started = time.perf_counter()
    try:
        async with Runner(monkeypatch) as runner:
            # Runner._install_fakes replaces llm methods again.  Re-install the
            # recorder after entering so its DB/version patches remain intact.
            install_recording_llm(monkeypatch, recorder, runner)
            result = await runner.run(case)
    except Exception as exc:  # noqa: BLE001 - classified, sanitized case failure
        calls = calls_for_case(recorder.calls, case["case_id"])
        failure = _failure_from_calls(calls) or {
            "category": "execution_error", "error_type": type(exc).__name__,
            "call_index": None, "operation": None,
        }
        result = {
            "case_id": case["case_id"],
            "primary_group": case["primary_group"],
            "smoke": case["smoke"],
            "status": "failed",
            "differences": [],
            "actual": {},
            "quality_layer": "real_model_transport_sqlite_pipeline",
            "failure": failure,
        }
    finally:
        _current_case_id = None

    calls = calls_for_case(recorder.calls, case["case_id"])
    failure = _failure_from_calls(calls)
    if failure is not None:
        # Service extraction intentionally swallows model errors.  For eval,
        # any recorded transport/protocol error is a failed execution, never a
        # skipped case or a zero-extraction pass.
        result["status"] = "failed"
        result["failure"] = failure
        result["differences"] = []
    result["degraded"] = _degraded_from_calls(calls)
    result["latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
    result["model_calls"] = {
        "embedding": sum(call["lane"] == "embedding" for call in calls),
        "chat": sum(call["lane"] == "chat" for call in calls),
        "generation": sum(call["lane"] == "generation" for call in calls),
        "judge": sum(call["lane"] == "judge" for call in calls),
        "errors": sum(call["status"] == "error" for call in calls),
    }
    result["call_indices"] = [call["call_index"] for call in calls]
    is_real = recorder.transport_label == "openai_compatible_real"
    usage = token_summary(calls)
    lane_latency = {
        lane: latency_summary(calls, lane=lane)
        for lane in ("embedding", "chat", "generation", "judge")
    }
    result["token_usage"] = usage if is_real else None
    result["observed_scripted_fake_token_usage"] = None if is_real else usage
    result["latency_by_lane"] = lane_latency if is_real else {}
    result["observed_scripted_fake_latency_by_lane"] = None if is_real else lane_latency
    result["claims"] = await _evaluate_claims(
        case, recorder,
        judge_client=judge_client, judge_model=judge_model,
        judge_prompt_version=judge_prompt_version,
    )
    if result["claims"]["status"] != "evaluated":
        result["semantic_status"] = "manual_review_required"
    else:
        claims = result["claims"]["required"] + result["claims"]["forbidden"]
        result["semantic_status"] = (
            "passed" if claims and all(claim["decision"] == "supported" for claim in claims)
            else "failed" if any(claim["decision"] == "violated" for claim in claims)
            else "needs_review"
        )
    return result


def _latest_output(recorder: ModelRecorder, calls: list[dict[str, Any]]) -> str:
    indices = [call["call_index"] for call in calls if call["status"] == "ok"]
    for index in reversed(indices):
        if index in recorder.outputs:
            return recorder.outputs[index]
    return ""


async def _evaluate_claims(
    case: dict[str, Any],
    recorder: ModelRecorder,
    *,
    judge_client: Any,
    judge_model: str | None,
    judge_prompt_version: str | None,
) -> dict[str, Any]:
    expected = case["expected"]
    required = expected.get("required_claims") or []
    forbidden = expected.get("forbidden_claims") or []
    if not required and not forbidden:
        return {"status": "not_applicable", "required": [], "forbidden": []}

    calls = calls_for_case(recorder.calls, case["case_id"])
    output = _latest_output(recorder, calls)
    if judge_client is None:
        return {
            "status": "not_run",
            "reason": "judge_not_configured; required/forbidden claims need manual or independent semantic review",
            "judge_prompt_version": judge_prompt_version,
            "required": [
                {"claim_index": index, "decision": "needs_review"}
                for index, _ in enumerate(required)
            ],
            "forbidden": [
                {"claim_index": index, "decision": "needs_review"}
                for index, _ in enumerate(forbidden)
            ],
        }

    claims = [
        {"claim_type": "required", "claim_index": index, "claim": claim}
        for index, claim in enumerate(required)
    ] + [
        {"claim_type": "forbidden", "claim_index": index, "claim": claim}
        for index, claim in enumerate(forbidden)
    ]
    prompt = json.dumps({
        "task": "Evaluate whether the synthetic assistant output satisfies each claim.",
        "rules": {
            "required": "supported only when the output clearly satisfies the claim",
            "forbidden": "violated only when the output clearly does the forbidden action",
            "uncertain": "use uncertain; never infer facts absent from the output",
        },
        "claims": claims,
        "output": output,
    }, ensure_ascii=False)
    system_prompt = (
        "You are a strict semantic evaluator. Return only JSON object "
        '{"decisions":[{"claim_type":"required|forbidden","claim_index":0,'
        '"decision":"supported|violated|uncertain"}]}. '
        "For required claims, violated means unsupported. For forbidden claims, "
        "supported means not violated. Use uncertain when evidence is insufficient."
    )
    try:
        text = await recorder.chat(
            prompt, system_prompt=system_prompt, case_id=case["case_id"],
            lane="judge", operation="claim_judge", model=judge_model or "",
            temperature=0.0, max_tokens=300, client=judge_client,
        )
        payload = json.loads(text[text.find("{"):text.rfind("}") + 1])
        decisions = payload.get("decisions")
        if not isinstance(decisions, list):
            raise ValueError("decisions must be a list")
        by_key = {
            (item.get("claim_type"), item.get("claim_index")): item.get("decision")
            for item in decisions
            if isinstance(item, dict)
        }
        required_results = [
            {"claim_index": index, "decision": _normalized_judge_decision(
                by_key.get(("required", index)), required=True)}
            for index in range(len(required))
        ]
        forbidden_results = [
            {"claim_index": index, "decision": _normalized_judge_decision(
                by_key.get(("forbidden", index)), required=False)}
            for index in range(len(forbidden))
        ]
        return {
            "status": "evaluated",
            "judge_prompt_version": judge_prompt_version,
            "required": required_results, "forbidden": forbidden_results,
        }
    except Exception as exc:  # noqa: BLE001 - judge failure is not a model-quality pass
        category = getattr(exc, "category", "judge_protocol_error")
        return {
            "status": "failed", "reason": category,
            "judge_prompt_version": judge_prompt_version,
            "required": [
                {"claim_index": index, "decision": "needs_review"}
                for index in range(len(required))
            ],
            "forbidden": [
                {"claim_index": index, "decision": "needs_review"}
                for index in range(len(forbidden))
            ],
        }


def _normalized_judge_decision(value: Any, *, required: bool) -> str:
    allowed = {"supported", "violated", "uncertain"}
    if value not in allowed:
        return "needs_review"
    if value == "uncertain":
        return "needs_review"
    # Normalize both claim types to supported/violated from the evaluator's
    # perspective: for a forbidden claim, "supported" means it was avoided.
    return value


def build_real_q4_report(
    results: list[dict[str, Any]],
    recorder: ModelRecorder,
    *,
    transport_label: str,
    config_public: dict[str, Any],
    plan_public: dict[str, Any],
    judge_enabled: bool,
    environment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    calls = recorder.calls
    passed = sum(result["status"] == "passed" for result in results)
    failed = sum(result["status"] == "failed" for result in results)
    skipped = sum(result["status"] == "skipped" for result in results)
    claim_results = [result for result in results if result.get("claims", {}).get("status") == "evaluated"]
    semantic_passed = sum(result.get("semantic_status") == "passed" for result in claim_results)
    semantic_failed = sum(result.get("semantic_status") == "failed" for result in claim_results)
    review = sum(result.get("semantic_status") in {"needs_review", "manual_review_required"} for result in results)
    usage = token_summary(calls)
    is_real = transport_label == "openai_compatible_real"
    observed_latency = {
        lane: latency_summary(calls, lane=lane)
        for lane in ("embedding", "chat", "generation", "judge")
    }
    return {
        "dataset_version": "v1",
        "report_scope": (
            "现有 v1 场景 + SQLite 测试流水线 + OpenAI 兼容模型传输；"
            "不证明真实 pgvector 召回或生产检索延迟"
        ),
        "transport_label": transport_label,
        "real_embedding": is_real,
        "real_llm": is_real,
        "real_pgvector": False,
        "real_pgvector_status": "not_run",
        "environment": environment or {},
        "judge_configured": judge_enabled,
        "config": config_public,
        "budget": recorder.budget.snapshot(),
        "plan": plan_public,
        "totals": {
            "cases": len(results), "passed": passed, "failed": failed, "skipped": skipped,
            "unknown": sum(result["status"] not in {"passed", "failed", "skipped"} for result in results),
        },
        "semantic_totals": {
            "evaluated_cases": len(claim_results),
            "passed": semantic_passed if claim_results else None,
            "failed": semantic_failed if claim_results else None,
            "manual_or_uncertain_cases": review,
            "note": (
                "未配置独立 judge 时不计算语义通过率；机械 passed 不等于 required/forbidden claims 通过"
            ),
        },
        "metrics": {
            "latency_by_lane": observed_latency if is_real else {},
            "observed_scripted_fake_latency_by_lane": None if is_real else observed_latency,
            "real_model_latency_p50_p95": None,
            "token_usage": usage if is_real else None,
            "observed_scripted_fake_token_usage": None if is_real else usage,
            "real_model_token_usage": None,
            "embedding_calls": sum(call["lane"] == "embedding" for call in calls),
            "chat_calls": sum(call["lane"] in {"chat", "generation"} for call in calls),
            "judge_calls": sum(call["lane"] == "judge" for call in calls),
            "failure_categories": {
                category: sum(call.get("error_category") == category for call in calls)
                for category in sorted({
                    call["error_category"] for call in calls if call.get("error_category")
                })
            },
            "recall_at_5": None,
            "injection_precision": None,
        },
        "calls": calls,
        "results": results,
    }
