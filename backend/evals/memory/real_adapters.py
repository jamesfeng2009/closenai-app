"""Budgeted OpenAI-compatible adapters for memory evaluation.

This module never stores prompts, model outputs, API keys or provider error
messages in its call records.  The records contain hashes, counts, latency and
token usage only.  SDK retries are disabled: the evaluation budget counts every
attempted request and the caller decides whether to stop after a failure.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI

from backend.config import settings

EMBEDDING_DIM = 512
PROMPT_VERSION = "memory-eval-v1"
EXTRACTION_PROMPT_VERSION = "memory-extract-v1"
GENERATION_PROMPT_VERSION = "memory-generation-v1"
JUDGE_PROMPT_VERSION = "memory-claim-judge-v1"

PROVIDER_KEY_ENV = {
    "dashscope": "DASHSCOPE_API_KEY",
    "doubao": "DOUBAO_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
}


class EvalModelError(RuntimeError):
    """A sanitized, classified model-protocol failure."""

    def __init__(self, category: str, *, error_type: str = "EvalModelError"):
        super().__init__(category)
        self.category = category
        self.error_type = error_type


class PreflightError(RuntimeError):
    """Raised before any network request when execution is not approved/configured."""

    def __init__(self, category: str, missing: list[str]):
        super().__init__(category)
        self.category = category
        self.missing = missing


class BudgetExceeded(EvalModelError):
    def __init__(self):
        super().__init__("budget_exceeded", error_type="BudgetExceeded")


@dataclass
class Budget:
    max_calls: int
    used: int = 0
    rejected: bool = False
    rejected_lane: str | None = None

    def reserve(self, lane: str) -> None:
        if self.used + 1 > self.max_calls:
            self.rejected = True
            self.rejected_lane = lane
            raise BudgetExceeded()
        self.used += 1

    def snapshot(self) -> dict[str, Any]:
        return {
            "max_calls": self.max_calls,
            "attempted_calls": self.used,
            "rejected_before_request": self.rejected,
            "rejected_lane": self.rejected_lane,
        }


def provider_key_env(provider: str) -> str:
    return PROVIDER_KEY_ENV.get(provider, "OPENAI_API_KEY")


def provider_api_key(provider: str) -> str:
    field = {
        "dashscope": "dashscope_api_key",
        "doubao": "doubao_api_key",
        "gemini": "gemini_api_key",
        "openai": "openai_api_key",
    }.get(provider, "openai_api_key")
    return getattr(settings, field, "") or ""


def provider_base_url(provider: str) -> str | None:
    if provider == "dashscope":
        return settings.dashscope_base_url
    if provider == "doubao":
        return settings.doubao_base_url
    if provider == "gemini":
        return "https://generativelanguage.googleapis.com/v1beta/openai/"
    return settings.openai_base_url or None


def provider_chat_model(provider: str, *, lite: bool = False) -> str:
    if provider == "dashscope":
        return settings.dashscope_lite_model if lite else settings.dashscope_model
    if provider == "doubao":
        return (settings.doubao_lite_model or settings.doubao_model) if lite else settings.doubao_model
    if provider == "gemini":
        return settings.gemini_lite_model if lite else settings.gemini_model
    return settings.openai_lite_model if lite else settings.openai_model


def provider_embedding_model(provider: str) -> str:
    if provider == "dashscope":
        return settings.dashscope_embedding_model
    if provider == "doubao":
        return settings.doubao_embedding_model
    if provider == "gemini":
        return settings.gemini_embedding_model
    return settings.openai_embedding_model


def build_async_client(
    *, api_key: str, base_url: str | None, timeout_seconds: float,
    http_client: Any = None,
) -> AsyncOpenAI:
    # max_retries=0 is a budget invariant, not a performance preference.
    kwargs: dict[str, Any] = {}
    if http_client is not None:
        kwargs["http_client"] = http_client
    return AsyncOpenAI(
        api_key=api_key,
        base_url=base_url or None,
        timeout=timeout_seconds,
        max_retries=0,
        **kwargs,
    )


def _exception_chain_names(exc: BaseException) -> set[str]:
    names: set[str] = set()
    current: BaseException | None = exc
    for _ in range(5):
        if current is None:
            break
        names.add(type(current).__name__)
        current = current.__cause__ or current.__context__
    return names


def classify_exception(exc: Exception) -> str:
    name = type(exc).__name__
    names = _exception_chain_names(exc)
    status = getattr(exc, "status_code", None)
    response = getattr(exc, "response", None)
    if status is None and response is not None:
        status = getattr(response, "status_code", None)
    if names & {"JSONDecodeError", "DecodeError", "UnicodeDecodeError"}:
        return "malformed_response"
    if name in {
        "APITimeoutError", "TimeoutError", "ReadTimeout", "ConnectTimeout",
        "ReadTimeoutError", "ConnectTimeoutError",
    }:
        return "timeout"
    if "APITimeoutError" in names or names & {"TimeoutError", "ReadTimeout", "ConnectTimeout"}:
        return "timeout"
    if name == "RateLimitError" or status == 429:
        return "rate_limit"
    if status in {401, 403}:
        return "auth"
    if isinstance(status, int) and 400 <= status < 500:
        return "http_4xx"
    if isinstance(status, int) and status >= 500:
        return "http_5xx"
    if name in {"APIConnectionError", "ConnectError", "NetworkError"}:
        return "connection"
    return "transport_error"


def parse_openai_payload(response: Any) -> Any:
    """Parse an SDK object or a raw JSON-compatible fake response."""
    if hasattr(response, "choices") or hasattr(response, "data"):
        return response
    if isinstance(response, dict):
        return response
    if isinstance(response, (bytes, str)):
        return json.loads(response)
    raise ValueError("unsupported response payload")


def _value(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def parse_usage(response: Any) -> dict[str, int | None]:
    usage = _value(response, "usage")
    if usage is None:
        return {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}
    return {
        "prompt_tokens": _value(usage, "prompt_tokens"),
        "completion_tokens": _value(usage, "completion_tokens"),
        "total_tokens": _value(usage, "total_tokens"),
    }


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


class ModelRecorder:
    """One shared budget and sanitized call log for a whole evaluation run."""

    def __init__(
        self,
        *,
        client: Any,
        budget: Budget,
        embedding_model: str,
        chat_model: str,
        lite_model: str,
        transport_label: str = "openai_compatible_real",
        embedding_dim: int = EMBEDDING_DIM,
        judge_client: Any = None,
    ):
        self.client = client
        self.embedding_client = client
        self.judge_client = judge_client
        self.budget = budget
        self.embedding_model = embedding_model
        self.chat_model = chat_model
        self.lite_model = lite_model
        self.transport_label = transport_label
        self.embedding_dim = embedding_dim
        self.calls: list[dict[str, Any]] = []
        # Raw completions stay outside the serializable call log.  The report
        # keeps only claim decisions, counts and hashes.
        self.outputs: dict[int, str] = {}

    def _record(
        self,
        *,
        case_id: str,
        lane: str,
        operation: str,
        model: str,
        started: float,
        usage: dict[str, int | None] | None = None,
        status: str = "ok",
        error_category: str | None = None,
        error_type: str | None = None,
        prompt: str = "",
        input_texts: int | None = None,
        input_chars: int | None = None,
        output_chars: int | None = None,
        output_text: str | None = None,
    ) -> None:
        self.calls.append({
            "call_index": len(self.calls),
            "case_id": case_id,
            "lane": lane,
            "operation": operation,
            "model": model,
            "status": status,
            "error_category": error_category,
            "error_type": error_type,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "usage": usage,
            "prompt_sha256": _hash_text(prompt) if prompt else None,
            "input_texts": input_texts,
            "input_chars": input_chars,
            "output_chars": output_chars,
            "output_sha256": _hash_text(output_text) if output_text else None,
        })

    def _record_budget_rejection(self, *, case_id: str, lane: str, operation: str,
                                 model: str, prompt: str) -> None:
        self.calls.append({
            "call_index": len(self.calls),
            "case_id": case_id,
            "lane": lane,
            "operation": operation,
            "model": model,
            "status": "rejected_before_request",
            "error_category": "budget_exceeded",
            "error_type": "BudgetExceeded",
            "latency_ms": 0.0,
            "usage": None,
            "prompt_sha256": _hash_text(prompt) if prompt else None,
            "input_texts": None,
            "input_chars": None,
            "output_chars": None,
            "output_sha256": None,
        })

    async def embed(
        self,
        texts: list[str],
        *,
        case_id: str,
        operation: str = "memory_embedding",
    ) -> list[list[float]]:
        prompt = "\0".join(texts)
        try:
            self.budget.reserve("embedding")
        except BudgetExceeded:
            self._record_budget_rejection(
                case_id=case_id, lane="embedding", operation=operation,
                model=self.embedding_model, prompt=prompt,
            )
            raise
        started = time.perf_counter()
        prompt = "\0".join(texts)
        try:
            response = await self.embedding_client.embeddings.create(
                model=self.embedding_model,
                input=list(texts),
                dimensions=self.embedding_dim,
            )
        except Exception as exc:  # noqa: BLE001 - sanitized at the boundary
            category = classify_exception(exc)
            self._record(
                case_id=case_id, lane="embedding", operation=operation,
                model=self.embedding_model, started=started, status="error",
                error_category=category, error_type=type(exc).__name__,
                prompt=prompt, input_texts=len(texts),
                input_chars=sum(len(text) for text in texts),
            )
            raise EvalModelError(category, error_type=type(exc).__name__) from None

        usage = parse_usage(response)
        try:
            response = parse_openai_payload(response)
            data = _value(response, "data")
            if not isinstance(data, list):
                raise ValueError("embedding data must be a list")
            ordered = sorted(data, key=lambda item: _value(item, "index"))
            vectors = [list(_value(item, "embedding")) for item in ordered]
            if len(vectors) != len(texts):
                raise ValueError("embedding count mismatch")
            if any(len(vector) != self.embedding_dim for vector in vectors):
                raise ValueError("embedding dimension mismatch")
        except Exception as exc:  # noqa: BLE001 - malformed provider payload
            self._record(
                case_id=case_id, lane="embedding", operation=operation,
                model=self.embedding_model, started=started, usage=usage,
                status="error", error_category="malformed_response",
                error_type=type(exc).__name__, prompt=prompt,
                input_texts=len(texts), input_chars=sum(len(text) for text in texts),
            )
            raise EvalModelError("malformed_response", error_type=type(exc).__name__) from None

        self._record(
            case_id=case_id, lane="embedding", operation=operation,
            model=self.embedding_model, started=started, usage=usage,
            prompt=prompt, input_texts=len(texts),
            input_chars=sum(len(text) for text in texts),
        )
        return vectors

    async def chat(
        self,
        prompt: str,
        *,
        system_prompt: str,
        case_id: str,
        lane: str,
        operation: str,
        model: str,
        temperature: float,
        max_tokens: int,
        client: Any = None,
    ) -> str:
        prompt_hash_source = system_prompt + "\0" + prompt
        active_client = client or self.client
        try:
            self.budget.reserve(lane)
        except BudgetExceeded:
            self._record_budget_rejection(
                case_id=case_id, lane=lane, operation=operation,
                model=model, prompt=prompt_hash_source,
            )
            raise
        started = time.perf_counter()
        try:
            response = await active_client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except Exception as exc:  # noqa: BLE001 - never leak provider messages
            category = classify_exception(exc)
            self._record(
                case_id=case_id, lane=lane, operation=operation, model=model,
                started=started, status="error", error_category=category,
                error_type=type(exc).__name__, prompt=prompt_hash_source,
            )
            raise EvalModelError(category, error_type=type(exc).__name__) from None

        usage = parse_usage(response)
        error_category: str | None = None
        error_type = None
        text = ""
        try:
            response = parse_openai_payload(response)
            choices = _value(response, "choices")
            if not isinstance(choices, list) or not choices:
                raise ValueError("choices must be a non-empty list")
            message = _value(choices[0], "message")
            text = _value(message, "content") or ""
            if not isinstance(text, str):
                raise ValueError("content is not text")
        except Exception as exc:  # noqa: BLE001
            error_category = "malformed_response"
            error_type = type(exc).__name__
        else:
            if not text.strip():
                error_category = "empty_output"
                error_type = "EmptyOutput"

        self._record(
            case_id=case_id, lane=lane, operation=operation, model=model,
            started=started, usage=usage,
            status="error" if error_category else "ok",
            error_category=error_category, error_type=error_type,
            prompt=prompt_hash_source, output_chars=len(text), output_text=text,
        )
        call_index = len(self.calls) - 1
        if text:
            self.outputs[call_index] = text
        if error_category:
            raise EvalModelError(error_category, error_type=error_type or "EvalModelError")
        return text


def calls_for_case(calls: list[dict[str, Any]], case_id: str) -> list[dict[str, Any]]:
    return [call for call in calls if call["case_id"] == case_id]


def latency_summary(calls: list[dict[str, Any]], lane: str | None = None) -> dict[str, float | None]:
    values = sorted(
        call["latency_ms"] for call in calls
        if call["status"] == "ok" and (lane is None or call["lane"] == lane)
    )
    if not values:
        return {"p50_ms": None, "p95_ms": None}

    def percentile(fraction: float) -> float:
        index = min(len(values) - 1, int((len(values) - 1) * fraction))
        return values[index]

    return {"p50_ms": percentile(0.50), "p95_ms": percentile(0.95)}


def token_summary(calls: list[dict[str, Any]]) -> dict[str, Any]:
    successful = [call for call in calls if call["status"] == "ok"]
    with_usage = 0
    missing_usage = 0
    for call in successful:
        usage = call.get("usage") or {}
        required_completion = call.get("lane") != "embedding"
        missing_prompt = usage.get("prompt_tokens") is None
        missing_completion = required_completion and usage.get("completion_tokens") is None
        if missing_prompt or missing_completion:
            missing_usage += 1
        else:
            with_usage += 1

    result: dict[str, Any] = {
        "complete": bool(successful) and missing_usage == 0,
        "calls_with_usage": with_usage,
        "calls_missing_usage": missing_usage,
        "prompt_tokens": None,
        "completion_tokens": None,
        "total_tokens": None,
    }
    for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
        # Embedding responses legitimately omit completion_tokens.  Completion
        # usage is required only for chat/generation/judge lanes.
        required = [
            call for call in successful
            if field != "completion_tokens" or call.get("lane") != "embedding"
        ]
        values = [
            (call.get("usage") or {}).get(field)
            for call in required
            if isinstance((call.get("usage") or {}).get(field), int)
        ]
        # A partial sum is not a complete baseline.  Keep observed sums separate
        # and leave the authoritative total null when any required value is absent.
        result[f"observed_{field}"] = sum(values) if values else None
        if required and len(values) == len(required):
            result[field] = sum(values)
    return result
