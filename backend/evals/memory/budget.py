"""Deterministic planning and preflight for paid memory-model evaluation."""
from __future__ import annotations

import math
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from backend.evals.memory.real_adapters import (
    EMBEDDING_DIM,
    EXTRACTION_PROMPT_VERSION,
    GENERATION_PROMPT_VERSION,
    JUDGE_PROMPT_VERSION,
    PROMPT_VERSION,
    PreflightError,
    provider_api_key,
    provider_base_url,
    provider_chat_model,
    provider_embedding_model,
    provider_key_env,
)

# Conservative fixed allowances for planning only.  They are not a tokenizer
# count and must not be presented as a provider-enforced input limit.
EXTRACTION_INPUT_TOKENS = 4000
EXTRACTION_OUTPUT_TOKENS = 300
CONFLICT_INPUT_TOKENS = 2000
CONFLICT_OUTPUT_TOKENS = 120
MEMORY_EMBEDDING_INPUT_TOKENS = 2000
GENERATION_CONTEXT_INPUT_TOKENS = 1000
GENERATION_INPUT_TOKENS = 6000
GENERATION_OUTPUT_TOKENS = 500
JUDGE_INPUT_TOKENS = 6000
JUDGE_OUTPUT_TOKENS = 300
MAX_EXTRACTED_MEMORIES = 5


@dataclass
class ModelConfig:
    role: str
    provider: str
    api_key_env: str
    api_key: str = field(repr=False)
    model: str
    embedding_provider: str | None = None
    embedding_api_key_env: str | None = None
    embedding_api_key: str | None = field(default=None, repr=False)
    embedding_model: str | None = None
    base_url: str | None = None
    embedding_base_url: str | None = None
    timeout_seconds: float = 30.0
    dimensions: int = EMBEDDING_DIM
    prompt_version: str = PROMPT_VERSION

    @staticmethod
    def _safe_base_url(value: str | None) -> str | None:
        if not value:
            return None
        from urllib.parse import urlsplit, urlunsplit

        try:
            parts = urlsplit(value)
            host = parts.hostname or ""
            if parts.port:
                host = f"{host}:{parts.port}"
            return urlunsplit((parts.scheme, host, parts.path, "", ""))
        except ValueError:
            return "[invalid_base_url_redacted]"

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("api_key", None)
        data.pop("embedding_api_key", None)
        data["api_key_present"] = bool(self.api_key)
        data["embedding_api_key_present"] = bool(self.embedding_api_key)
        data["base_url"] = self._safe_base_url(self.base_url)
        data["embedding_base_url"] = self._safe_base_url(self.embedding_base_url)
        return data


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def resolve_model_config() -> ModelConfig:
    # Imported lazily so tests can monkeypatch settings after module import.
    from backend.config import settings

    provider = _env("MEMORY_EVAL_LLM_PROVIDER", settings.llm_provider) or "dashscope"
    embedding_provider = (
        _env("MEMORY_EVAL_EMBEDDING_PROVIDER")
        or settings.embedding_provider
        or provider
    )
    chat_model = _env("MEMORY_EVAL_LLM_MODEL") or provider_chat_model(provider)
    embedding_model = (
        _env("MEMORY_EVAL_EMBEDDING_MODEL")
        or provider_embedding_model(embedding_provider)
    )
    embedding_key = provider_api_key(embedding_provider)
    if embedding_provider == provider:
        embedding_key = provider_api_key(provider)
    return ModelConfig(
        role="main",
        provider=provider,
        api_key_env=provider_key_env(provider),
        api_key=provider_api_key(provider),
        model=chat_model,
        embedding_provider=embedding_provider,
        embedding_api_key_env=provider_key_env(embedding_provider),
        embedding_api_key=embedding_key,
        embedding_model=embedding_model,
        base_url=_env("MEMORY_EVAL_LLM_BASE_URL") or provider_base_url(provider),
        embedding_base_url=(
            _env("MEMORY_EVAL_EMBEDDING_BASE_URL")
            or provider_base_url(embedding_provider)
        ),
        timeout_seconds=settings.llm_timeout_seconds,
    )


def resolve_judge_config(*, enabled: bool) -> ModelConfig | None:
    if not enabled:
        return None
    provider = _env("MEMORY_EVAL_JUDGE_PROVIDER")
    return ModelConfig(
        role="judge",
        provider=provider,
        api_key_env="MEMORY_EVAL_JUDGE_API_KEY",
        api_key=_env("MEMORY_EVAL_JUDGE_API_KEY"),
        model=_env("MEMORY_EVAL_JUDGE_MODEL"),
        base_url=_env("MEMORY_EVAL_JUDGE_BASE_URL"),
        prompt_version=JUDGE_PROMPT_VERSION,
    )


@dataclass
class CasePlan:
    case_id: str
    kind: str
    status: str
    reason: str | None = None
    chat_calls_max: int = 0
    embedding_calls_max: int = 0
    judge_calls_max: int = 0
    input_tokens_upper: int = 0
    output_tokens_upper: int = 0
    call_budget_basis: str = "fixed_fixture_allowance_not_provider_guarantee"

    @property
    def total_calls_max(self) -> int:
        return self.chat_calls_max + self.embedding_calls_max + self.judge_calls_max

    def public(self) -> dict[str, Any]:
        data = asdict(self)
        data["total_calls_max"] = self.total_calls_max
        return data


@dataclass
class EvalPlan:
    suite: str
    cases: list[CasePlan]
    judge_enabled: bool
    q7_real_status: str = "not_run"
    q7_real_reason: str | None = None

    @property
    def executable(self) -> list[CasePlan]:
        return [case for case in self.cases if case.status == "planned"]

    @property
    def deferred(self) -> list[CasePlan]:
        return [case for case in self.cases if case.status != "planned"]

    @property
    def chat_calls_max(self) -> int:
        return sum(case.chat_calls_max for case in self.executable)

    @property
    def embedding_calls_max(self) -> int:
        return sum(case.embedding_calls_max for case in self.executable)

    @property
    def judge_calls_max(self) -> int:
        return sum(case.judge_calls_max for case in self.executable)

    @property
    def total_calls_max(self) -> int:
        return self.chat_calls_max + self.embedding_calls_max + self.judge_calls_max

    @property
    def input_tokens_upper(self) -> int:
        return sum(case.input_tokens_upper for case in self.executable)

    @property
    def output_tokens_upper(self) -> int:
        return sum(case.output_tokens_upper for case in self.executable)

    def public(self) -> dict[str, Any]:
        return {
            "suite": self.suite,
            "dataset_version": "v1",
            "selected_cases": len(self.cases),
            "executable_cases": len(self.executable),
            "deferred_cases": len(self.deferred),
            "calls_max": {
                "chat": self.chat_calls_max,
                "embedding": self.embedding_calls_max,
                "judge": self.judge_calls_max,
                "total": self.total_calls_max,
            },
            "tokens_upper_estimate": {
                "input": self.input_tokens_upper,
                "output": self.output_tokens_upper,
                "basis": (
                    "Fixed per-call planning allowances, not a tokenizer count "
                    "or a provider-enforced upper bound."
                ),
            },
            "prompt_versions": {
                "base": PROMPT_VERSION,
                "extraction": EXTRACTION_PROMPT_VERSION,
                "generation": GENERATION_PROMPT_VERSION,
                "judge": JUDGE_PROMPT_VERSION if self.judge_enabled else None,
            },
            "q7_real": {
                "status": self.q7_real_status,
                "reason": self.q7_real_reason,
            },
            "cases": [case.public() for case in self.cases],
        }


def build_q4_plan(
    cases: list[dict[str, Any]],
    *,
    case_ids: set[str] | None = None,
    judge_enabled: bool = False,
) -> EvalPlan:
    selected = [case for case in cases if case_ids is None or case["case_id"] in case_ids]
    plans: list[CasePlan] = []
    for case in selected:
        kind = case["operation"]["kind"]
        plan = CasePlan(case_id=case["case_id"], kind=kind, status="planned")
        if case.get("required_capability") != "real_llm":
            plan.status = "deferred"
            plan.reason = "该场景由确定性/真实PG/V3执行器负责，不混入本轮真实模型质量运行"
        elif kind == "extract":
            # One extraction call; at most five extracted items.  Each item can
            # need one embedding and one conflict-classification call.
            plan.chat_calls_max = 1 + MAX_EXTRACTED_MEMORIES
            plan.embedding_calls_max = MAX_EXTRACTED_MEMORIES
            plan.input_tokens_upper = (
                EXTRACTION_INPUT_TOKENS
                + MAX_EXTRACTED_MEMORIES * CONFLICT_INPUT_TOKENS
                + MAX_EXTRACTED_MEMORIES * MEMORY_EMBEDDING_INPUT_TOKENS
            )
            plan.output_tokens_upper = (
                EXTRACTION_OUTPUT_TOKENS
                + MAX_EXTRACTED_MEMORIES * CONFLICT_OUTPUT_TOKENS
            )
        elif kind == "generation":
            # Existing chat assembly performs one query embedding; generation
            # is one streaming completion and each output sentence may trigger
            # one lite safety-classification completion.  Budget two chat
            # calls per case as a conservative fixture allowance, not a claim
            # that arbitrary long outputs can only have one sentence.
            plan.chat_calls_max = 2
            plan.embedding_calls_max = 1
            plan.input_tokens_upper = GENERATION_CONTEXT_INPUT_TOKENS + GENERATION_INPUT_TOKENS
            plan.output_tokens_upper = GENERATION_OUTPUT_TOKENS
        elif kind == "proactive_generation":
            plan.status = "deferred"
            plan.reason = "v1 fixture lacks the two proactive context layers; executing it would usually short-circuit before LLM generation"
        else:
            plan.status = "deferred"
            plan.reason = f"真实模型执行器尚未支持 operation.kind={kind}"

        if plan.status == "planned" and judge_enabled:
            plan.judge_calls_max = 1
            plan.input_tokens_upper += JUDGE_INPUT_TOKENS
            plan.output_tokens_upper += JUDGE_OUTPUT_TOKENS
        plans.append(plan)

    return EvalPlan(suite="q4_real", cases=plans, judge_enabled=judge_enabled)


def build_q7_plan(cases: list[dict[str, Any]]) -> EvalPlan:
    plans = [
        CasePlan(
            case_id=case["case_id"], kind="q7_compare", status="planned",
            embedding_calls_max=1,
            input_tokens_upper=MEMORY_EMBEDDING_INPUT_TOKENS,
        )
        for case in cases
    ]
    return EvalPlan(suite="q7_real", cases=plans, judge_enabled=False)


def merge_plans(plans: list[EvalPlan]) -> EvalPlan:
    merged = EvalPlan(
        suite="all",
        cases=[case for plan in plans for case in plan.cases],
        judge_enabled=any(plan.judge_enabled for plan in plans),
    )
    q7 = next((plan for plan in plans if plan.suite == "q7_real"), None)
    if q7 is not None:
        merged.q7_real_status = q7.q7_real_status
        merged.q7_real_reason = q7.q7_real_reason
    return merged


def preflight(
    plan: EvalPlan,
    config: ModelConfig,
    *,
    judge: ModelConfig | None,
    budget_max_calls: int | None,
    require_budget: bool = True,
) -> None:
    missing: list[str] = []
    if budget_max_calls is not None and budget_max_calls < 0:
        missing.append("budget-max-calls 必须是非负整数")
    if require_budget and budget_max_calls is None:
        missing.append("--execute 必须显式提供 --budget-max-calls N")
    if (
        budget_max_calls is not None and budget_max_calls >= 0
        and plan.total_calls_max > budget_max_calls
    ):
        missing.append(
            "预算不足（按固定规划上界，非任意输出长度的严格保证）："
            f"planned_calls_allowance={plan.total_calls_max} > budget_max_calls={budget_max_calls}；"
            "请提高明确批准的预算或用 --case-id 缩小范围；运行时仍有硬计数上限"
        )
    if plan.chat_calls_max and not config.api_key:
        missing.append(f"{config.api_key_env}（chat provider={config.provider}）")
    if plan.chat_calls_max and not config.model:
        missing.append(f"MEMORY_EVAL_LLM_MODEL 或 {config.provider.upper()}_MODEL")
    if plan.embedding_calls_max:
        if not config.embedding_api_key:
            missing.append(
                f"{config.embedding_api_key_env}（embedding provider={config.embedding_provider}）"
            )
        if not config.embedding_model:
            missing.append(
                f"MEMORY_EVAL_EMBEDDING_MODEL 或 {config.embedding_provider.upper()}_EMBEDDING_MODEL"
            )
    if plan.judge_calls_max:
        if judge is None:
            missing.append("--enable-judge 的配置")
        else:
            if not judge.provider:
                missing.append("MEMORY_EVAL_JUDGE_PROVIDER")
            if not judge.api_key:
                missing.append("MEMORY_EVAL_JUDGE_API_KEY（judge 必须独立显式配置）")
            if not judge.model:
                missing.append("MEMORY_EVAL_JUDGE_MODEL")
            if judge.provider == "openai" and not judge.base_url:
                missing.append("MEMORY_EVAL_JUDGE_BASE_URL")
    if config.provider == "openai" and plan.chat_calls_max and not config.base_url:
        missing.append("MEMORY_EVAL_LLM_BASE_URL 或 OPENAI_BASE_URL")
    if config.embedding_provider == "openai" and plan.embedding_calls_max and not config.embedding_base_url:
        missing.append("MEMORY_EVAL_EMBEDDING_BASE_URL 或 OPENAI_BASE_URL")
    if missing:
        raise PreflightError("preflight_failed", missing)


def estimate_cost(
    tokens_upper: dict[str, int],
    *,
    input_price_per_1m: float | None,
    output_price_per_1m: float | None,
) -> dict[str, Any]:
    if input_price_per_1m is None or output_price_per_1m is None:
        return {
            "currency": "CNY",
            "input_price_per_1m": input_price_per_1m,
            "output_price_per_1m": output_price_per_1m,
            "estimated_upper": None,
            "reason": "未提供输入/输出单价，不估算金额",
        }
    amount = (
        tokens_upper["input"] * input_price_per_1m
        + tokens_upper["output"] * output_price_per_1m
    ) / 1_000_000
    return {
        "currency": "CNY",
        "input_price_per_1m": input_price_per_1m,
        "output_price_per_1m": output_price_per_1m,
        "estimated_upper": round(amount, 6),
        "basis": "按固定 token 规划上界与用户填写的 chat 单价；embedding 也使用输入单价，非报价",
    }


def integer_tokens(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def safe_ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)
