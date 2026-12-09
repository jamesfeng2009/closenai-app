#!/usr/bin/env python3
"""Budget-gated real model evaluation CLI (dry-run by default).

Examples (no network in dry-run)::

    python -m backend.evals.memory.real_cli --suite q4
    python -m backend.evals.memory.real_cli --suite q7
    python -m backend.evals.memory.real_cli --suite q4 --execute \
        --budget-max-calls 200 --output /tmp/memory-q4-real.json

``--execute`` only enables OpenAI-compatible HTTP transport.  It does not
enable a real pgvector database, judge or any paid call beyond the hard cap.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.evals.memory.budget import (  # noqa: E402
    build_q4_plan,
    build_q7_plan,
    estimate_cost,
    merge_plans,
    preflight,
    resolve_judge_config,
    resolve_model_config,
)
from backend.evals.memory.q7_compare import (  # noqa: E402
    build_q7_report,
    default_q7_cases,
    execute_q7,
)
from backend.evals.memory.real_adapters import (  # noqa: E402
    Budget,
    ModelRecorder,
    PreflightError,
    build_async_client,
    provider_chat_model,
)
from backend.evals.memory.runner import REPORT_DIR, load_cases, report_environment  # noqa: E402

EXIT_OK = 0
EXIT_CASE_FAILURES = 1
EXIT_PREFLIGHT = 2
EXIT_EXECUTION = 3

# Production CLI only constructs real OpenAI-compatible HTTP clients.  Tests
# replace this label together with an injected MockTransport; there is no CLI
# flag that lets a real run advertise itself as fake.
TRANSPORT_LABEL = "openai_compatible_real"


def _case_ids(values: list[str] | None) -> set[str] | None:
    if not values:
        return None
    result: set[str] = set()
    for value in values:
        result.update(part.strip() for part in value.split(",") if part.strip())
    return result


def _price(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    return float(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("q4", "q7", "all"), default="q4")
    parser.add_argument("--case-id", action="append", help="可重复或逗号分隔；只缩小真实 Q4 范围")
    parser.add_argument("--execute", action="store_true", help="显式允许真实 HTTP；默认 dry-run")
    parser.add_argument("--dry-run", action="store_true", help="仅输出预算/缺项；默认即此行为")
    parser.add_argument("--budget-max-calls", type=int, default=None)
    parser.add_argument("--enable-judge", action="store_true")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--input-price-per-1m", default=None, help="用户自行填写的输入 token 单价")
    parser.add_argument("--output-price-per-1m", default=None, help="用户自行填写的输出 token 单价")
    return parser


async def _execute(args, cases, selected_ids, plan, config, judge_config):
    q4_results: list[dict[str, Any]] = []
    q7_report: dict[str, Any] | None = None
    budget = Budget(max_calls=args.budget_max_calls)
    client = build_async_client(
        api_key=config.api_key, base_url=config.base_url,
        timeout_seconds=config.timeout_seconds,
    ) if config.api_key else None
    embedding_client = client
    if (
        config.embedding_api_key
        and config.embedding_provider == config.provider
        and config.embedding_base_url == config.base_url
    ):
        embedding_client = client
    elif config.embedding_api_key:
        embedding_client = build_async_client(
            api_key=config.embedding_api_key, base_url=config.embedding_base_url,
            timeout_seconds=config.timeout_seconds,
        )
    judge_client = None
    if judge_config is not None and judge_config.api_key:
        judge_client = build_async_client(
            api_key=judge_config.api_key, base_url=judge_config.base_url,
            timeout_seconds=judge_config.timeout_seconds,
        )

    from backend.config import settings
    recorder = ModelRecorder(
        client=client or embedding_client,
        budget=budget,
        embedding_model=config.embedding_model or "",
        chat_model=config.model,
        lite_model=provider_chat_model(config.provider, lite=True),
        embedding_dim=config.dimensions,
        judge_client=judge_client,
    )
    # The embedding lane may have a separate provider/client.  ModelRecorder's
    # chat client stays unchanged; embed uses this dedicated client below.
    recorder.embedding_client = embedding_client

    if args.suite in {"q4", "all"}:
        from backend.evals.memory.real_runner import build_real_q4_report, run_real_case

        # A tiny synchronous patch context is enough: each case creates its own
        # Runner, and pytest's MonkeyPatch gives us exact restoration.
        from pytest import MonkeyPatch

        q4_cases = cases if selected_ids is None else [
            case for case in cases if case["case_id"] in selected_ids
        ]
        for case in q4_cases:
            if case.get("required_capability") != "real_llm":
                q4_results.append({
                    "case_id": case["case_id"], "primary_group": case["primary_group"],
                    "smoke": case["smoke"], "status": "skipped",
                    "skip_reason": "not_selected_for_real_llm_suite",
                    "quality_layer": "not_executed_by_real_model_suite",
                })
                continue
            with MonkeyPatch.context() as monkeypatch:
                result = await run_real_case(
                    case, monkeypatch, recorder,
                    judge_client=judge_client,
                    judge_model=judge_config.model if judge_config else None,
                    judge_prompt_version=judge_config.prompt_version if judge_config else None,
                )
                q4_results.append(result)
        q4_report = build_real_q4_report(
            q4_results, recorder,
            transport_label=TRANSPORT_LABEL,
            config_public=config.public(),
            plan_public=plan.public(),
            judge_enabled=judge_config is not None,
        )
        q4_report["environment"] = report_environment()
        q4_report["environment"]["model"] = config.model
        q4_report["environment"]["embedding_model"] = config.embedding_model
        q4_report["environment"]["prompt_version"] = "memory-eval-v1"
    else:
        q4_report = None

    if args.suite in {"q7", "all"}:
        q7_cases = default_q7_cases(cases)
        q7_report = await execute_q7(q7_cases, recorder=recorder)
        q7_report["transport_label"] = TRANSPORT_LABEL
        q7_report["real_embedding"] = TRANSPORT_LABEL == "openai_compatible_real"
        q7_report["environment"] = {
            "model": config.model,
            "embedding_model": config.embedding_model,
            "embedding_dim": config.dimensions,
        }

    return q4_report, q7_report, recorder


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cases = load_cases()
    selected_ids = _case_ids(args.case_id)
    config = resolve_model_config()
    judge_config = resolve_judge_config(enabled=args.enable_judge)

    q4_plan = build_q4_plan(
        cases, case_ids=selected_ids, judge_enabled=judge_config is not None,
    ) if args.suite in {"q4", "all"} else None
    q7_cases = default_q7_cases(cases) if args.suite in {"q7", "all"} else []
    q7_plan = build_q7_plan(q7_cases) if q7_cases and args.suite in {"q7", "all"} else None
    plans = [plan for plan in (q4_plan, q7_plan) if plan is not None]
    plan = merge_plans(plans) if len(plans) > 1 else plans[0]
    if q7_plan is not None:
        q7_plan.q7_real_status = "not_run"
        q7_plan.q7_real_reason = "真实 pgvector 检索执行器未接入；仅提供固定候选集对比"

    execute = bool(args.execute and not args.dry_run)
    try:
        preflight(
            plan, config, judge=judge_config,
            budget_max_calls=args.budget_max_calls,
            require_budget=execute,
        )
    except PreflightError as exc:
        if execute:
            print(json.dumps({
                "status": "preflight_failed", "missing": exc.missing,
                "planned_calls_max": plan.total_calls_max,
                "network_requests_started": False,
            }, ensure_ascii=False, indent=2))
            return EXIT_PREFLIGHT
        # Dry-run is intentionally useful without keys or a budget.
    except ValueError as exc:
        print(json.dumps({"status": "invalid_configuration", "error_type": type(exc).__name__}))
        return EXIT_PREFLIGHT

    if not execute:
        output = {
            "status": "dry_run",
            "network_access": "not_attempted",
            "execute_required": "--execute --budget-max-calls N",
            "config": config.public(),
            "judge": judge_config.public() if judge_config else None,
            "plan": plan.public(),
            "estimated_cost": estimate_cost(
                {"input": plan.input_tokens_upper, "output": plan.output_tokens_upper},
                input_price_per_1m=_price(args.input_price_per_1m),
                output_price_per_1m=_price(args.output_price_per_1m),
            ),
            "missing_or_blocking": getattr(locals().get("exc", None), "missing", []),
            "real_model_report_status": "not_run",
            "real_q7_pgvector_status": "not_run",
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
        if args.output:
            _write_json(args.output, output)
        return EXIT_OK

    try:
        q4_report, q7_report, recorder = asyncio.run(
            _execute(args, cases, selected_ids, plan, config, judge_config)
        )
    except Exception as exc:  # noqa: BLE001 - no provider message/secret output
        print(json.dumps({
            "status": "execution_failed", "error_type": type(exc).__name__,
            "category": getattr(exc, "category", "execution_error"),
            "note": "错误正文未写入 CLI，避免泄露 prompt/Key",
        }, ensure_ascii=False, indent=2))
        return EXIT_EXECUTION

    output = args.output or (REPORT_DIR / f"real-{args.suite}-latest.json")
    if q4_report is not None and q7_report is not None:
        combined = {
            "dataset_version": "v1",
            "transport_label": q4_report["transport_label"],
            "real_embedding": True,
            "real_llm": True,
            "real_pgvector": False,
            "q4": q4_report,
            "q7": q7_report,
        }
        _write_json(output, combined)
    elif q4_report is not None:
        _write_json(output, q4_report)
    else:
        _write_json(output, q7_report)

    summary = {
        "status": "completed_with_failures" if (
            (q4_report and q4_report["totals"]["failed"])
            or (q7_report and q7_report["totals"]["failed"])
        ) else "completed",
        "report": str(output),
        "budget": recorder.budget.snapshot(),
        "q4_totals": q4_report["totals"] if q4_report else None,
        "q7_totals": q7_report["totals"] if q7_report else None,
        "real_pgvector": False,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return EXIT_CASE_FAILURES if summary["status"] == "completed_with_failures" else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
