"""Q7 same-query, same-filtered-candidate ranking comparison.

Two evidence layers are kept deliberately separate:

* fixture/in-memory comparison: deterministic candidate ranks and metric math,
  optionally using real embeddings for cosine similarity;
* real pgvector retrieval: not executed here, so its recall and retrieval
  latency remain ``not_run``/null.

All three rankers receive the exact same candidate objects for a case.  No
strategy gets a different query, user, metadata filter or embedding response.
"""
from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable

from backend.evals.memory.real_adapters import (
    EvalModelError,
    ModelRecorder,
    calls_for_case,
    latency_summary,
    token_summary,
)
from backend.services.memory_service import _inject_rank_score, memory_service
from backend.evals.memory.runner import NOW, load_cases

STRATEGIES = ("vector", "hybrid_rrf", "weighted")
RRF_K = 60
MIN_COMPARED_QUERIES = 10
MIN_RELEVANT_ITEMS = 20


@dataclass
class Candidate:
    memory_id: str
    content: str = field(repr=False)
    similarity: float | None
    conviction: float
    created_at: Any
    vector_rank: int | None = None
    lexical_rank: int | None = None
    lexical_match: bool = False

    def public_channel(self) -> dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "vector_rank": self.vector_rank,
            "lexical_rank": self.lexical_rank,
            "lexical_match": self.lexical_match,
        }


def _query_for(case: dict[str, Any]) -> str:
    operation = case.get("operation") or {}
    return operation.get("query") or (case.get("current") or {}).get("content") or ""


def _created_at(item: dict[str, Any]):
    return NOW + timedelta(seconds=item.get("offset_seconds", 0) or 0)


def prepare_candidates(case: dict[str, Any]) -> tuple[str, list[Candidate], str | None]:
    """Apply the v1 operation's shared eligibility filters once."""
    operation = case.get("operation") or {}
    query = _query_for(case)
    if not query.strip():
        return query, [], "missing_query"
    user_id = (case.get("current") or {}).get("user_id") or "u1"
    categories = operation.get("categories")
    if operation.get("category"):
        categories = [operation["category"]]
    person = (operation.get("person") or "").strip().lower()
    since = (
        NOW + timedelta(seconds=operation["since_offset"])
        if operation.get("since_offset") is not None else None
    )
    until = (
        NOW + timedelta(seconds=operation["until_offset"])
        if operation.get("until_offset") is not None else None
    )

    candidates: list[Candidate] = []
    for index, item in enumerate(case.get("memories") or []):
        if item.get("user_id") != user_id or item.get("deleted", False):
            continue
        # Both message_generator.assemble_chat_context and the explicit Q7
        # hybrid path request superseded rows for historical-belief labels.
        if item.get("status", "current") not in {"current", "superseded"}:
            continue
        if not item.get("inject_enabled", True) or item.get("archived_offset") is not None:
            continue
        if categories and item.get("category") not in categories:
            continue
        content = item.get("content") or ""
        if person and person not in content.lower():
            continue
        created_at = _created_at(item)
        if since is not None and created_at < since:
            continue
        if until is not None and created_at >= until:
            continue
        has_embedding = item.get("has_embedding", True)
        similarity = float(item.get("similarity", 0.0)) if has_embedding else None
        candidates.append(Candidate(
            memory_id=item["id"], content=content, similarity=similarity,
            conviction=float(item.get("conviction", 0.5)), created_at=created_at,
        ))

    vector_order = sorted(
        (candidate for candidate in candidates if candidate.similarity is not None),
        key=lambda candidate: -candidate.similarity,  # type: ignore[operator]
    )
    for rank, candidate in enumerate(vector_order, start=1):
        candidate.vector_rank = rank

    terms = memory_service._lexical_terms(query)
    lexical = [
        candidate for candidate in candidates
        if any(term in candidate.content.lower() for term in terms)
    ]
    # The production lexical query orders by created_at DESC.  The fixture's
    # stable input order breaks equal timestamps so reports are repeatable.
    lexical.sort(key=lambda candidate: -candidate.created_at.timestamp())
    for rank, candidate in enumerate(lexical, start=1):
        candidate.lexical_match = True
        candidate.lexical_rank = rank
    return query, candidates, None


def _vector_order(candidates: Iterable[Candidate]) -> list[Candidate]:
    # The fixed comparison pool is the union of eligible vector/lexical rows.
    # Lexical-only rows have no vector rank and are placed after vector hits.
    return sorted(
        candidates,
        key=lambda c: (
            c.vector_rank is None,
            c.vector_rank if c.vector_rank is not None else (c.lexical_rank or 10**9),
        ),
    )


def _rrf_order(candidates: Iterable[Candidate]) -> list[Candidate]:
    pool = list(candidates)
    scores = {
        candidate.memory_id: (
            (1.0 / (RRF_K + candidate.vector_rank) if candidate.vector_rank else 0.0)
            + (1.0 / (RRF_K + candidate.lexical_rank) if candidate.lexical_rank else 0.0)
        )
        for candidate in pool
    }
    by_id = {candidate.memory_id: candidate for candidate in pool}
    ordered_ids = sorted(scores, key=lambda mid: (-scores[mid], mid))
    for candidate in pool:
        candidate.rrf_score = scores[candidate.memory_id]  # type: ignore[attr-defined]
    return [by_id[mid] for mid in ordered_ids]


def _weighted_order(candidates: Iterable[Candidate], now) -> list[Candidate]:
    vector_order = _vector_order(candidates)

    class _ResponseView:
        pass

    scores: dict[str, float] = {}
    for candidate in vector_order:
        view = _ResponseView()
        view.similarity = candidate.similarity
        view.created_at = candidate.created_at
        view.conviction = candidate.conviction
        scores[candidate.memory_id] = _inject_rank_score(view, now)  # type: ignore[arg-type]
    return sorted(vector_order, key=lambda candidate: -scores[candidate.memory_id])


def compare_strategies(
    case: dict[str, Any],
    candidates: list[Candidate],
    *,
    limit: int = 5,
    now=NOW,
    latencies_ms: dict[str, float] | None = None,
) -> dict[str, Any]:
    expected = case["expected"]
    relevant = set(expected.get("expected_context_memory_ids") or [])
    must_not = set(expected.get("must_not_inject_ids") or [])
    query = _query_for(case)
    pool_hash = hashlib.sha256(
        "\n".join(sorted(candidate.memory_id for candidate in candidates)).encode()
    ).hexdigest()
    result: dict[str, Any] = {
        "case_id": case["case_id"],
        "query_sha256": hashlib.sha256(query.encode()).hexdigest(),
        "candidate_count": len(candidates),
        "candidate_set_sha256": pool_hash,
        "relevant_count": len(relevant),
        "status": "compared",
        "skip_reason": None,
        "strategies": {},
    }
    if expected.get("expected_context_memory_ids") is None:
        result["status"] = "skipped"
        result["skip_reason"] = "missing_frozen_relevant_ids"
        return result

    orders = {
        "vector": _vector_order(candidates),
        "hybrid_rrf": _rrf_order(candidates),
        "weighted": _weighted_order(candidates, now),
    }
    for strategy in STRATEGIES:
        ordered = orders[strategy]
        injected = ordered[:limit]
        injected_ids = [candidate.memory_id for candidate in injected]
        hits = len(relevant & set(injected_ids))
        recalled = hits / len(relevant) if relevant else None
        # Injection precision is precision@k against the same frozen relevant
        # set.  With relevant labels but no returned rows it is 0, not null.
        precision = hits / len(injected_ids) if injected_ids else (0.0 if relevant else None)
        violations = sorted(must_not & set(injected_ids))
        result["strategies"][strategy] = {
            "injected_ids": injected_ids,
            "full_ranked_ids": [candidate.memory_id for candidate in ordered],
            "channels": [candidate.public_channel() for candidate in ordered],
            "rrf_scores": {
                candidate.memory_id: getattr(candidate, "rrf_score", None)
                for candidate in ordered
            } if strategy == "hybrid_rrf" else None,
            "recall_at_5": round(recalled, 6) if recalled is not None else None,
            "injection_precision_at_5": round(precision, 6) if precision is not None else None,
            "must_not_inject_violations": violations,
            "ranking_latency_ms": (
                latencies_ms.get(strategy) if latencies_ms is not None else None
            ),
            "shared_candidate_set_sha256": pool_hash,
        }
    return result


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        raise EvalModelError("malformed_response", error_type="EmbeddingDimensionMismatch")
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        raise EvalModelError("zero_norm_embedding", error_type="ZeroNormEmbedding")
    return dot / (left_norm * right_norm)


async def execute_q7(
    cases: list[dict[str, Any]],
    *,
    recorder: ModelRecorder | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for case in cases:
        query, candidates, skip_reason = prepare_candidates(case)
        if skip_reason:
            results.append({
                "case_id": case["case_id"], "status": "skipped",
                "skip_reason": skip_reason, "strategies": {},
            })
            continue
        try:
            if recorder is not None:
                texts = [query, *(candidate.content for candidate in candidates)]
                vectors = await recorder.embed(
                    texts, case_id=case["case_id"], operation="q7_shared_query_and_candidates",
                )
                query_vector, candidate_vectors = vectors[0], vectors[1:]
                for candidate, vector in zip(candidates, candidate_vectors):
                    candidate.similarity = _cosine(query_vector, vector)
                    candidate.vector_rank = None
                vector_order = sorted(
                    candidates, key=lambda candidate: -candidate.similarity  # type: ignore[operator]
                )
                for rank, candidate in enumerate(vector_order, start=1):
                    candidate.vector_rank = rank

            # Compute each strategy independently from the same candidate
            # objects and the same case-specific frozen clock.
            operation_now = NOW
            raw_now = (case.get("operation") or {}).get("now")
            if raw_now:
                operation_now = datetime.fromisoformat(raw_now)
            latencies: dict[str, float] = {}
            for strategy in STRATEGIES:
                before = time.perf_counter()
                if strategy == "vector":
                    _vector_order(candidates)
                elif strategy == "hybrid_rrf":
                    _rrf_order(candidates)
                else:
                    _weighted_order(candidates, operation_now)
                latencies[strategy] = round((time.perf_counter() - before) * 1000, 3)
            compared = compare_strategies(
                case, candidates, limit=limit, now=operation_now, latencies_ms=latencies,
            )
            compared["embedding_call_indices"] = [
                call["call_index"] for call in calls_for_case(recorder.calls, case["case_id"])
                if call["lane"] == "embedding"
            ] if recorder is not None else []
            if raw_now:
                compared["evaluation_now"] = raw_now
            results.append(compared)
        except EvalModelError as exc:
            results.append({
                "case_id": case["case_id"], "status": "failed",
                "skip_reason": None, "failure_category": exc.category,
                "failure_type": exc.error_type, "strategies": {},
            })

    real_embedding = bool(
        recorder is not None and recorder.transport_label == "openai_compatible_real"
    )
    return build_q7_report(
        results, recorder=recorder, real_embedding=real_embedding,
        transport_label=recorder.transport_label if recorder is not None else "fixture_no_model",
    )


def build_q7_report(
    results: list[dict[str, Any]],
    *,
    recorder: ModelRecorder | None = None,
    real_embedding: bool = False,
    transport_label: str = "fixture_no_model",
) -> dict[str, Any]:
    compared = [result for result in results if result["status"] == "compared"]
    skipped = [result for result in results if result["status"] == "skipped"]
    failed = [result for result in results if result["status"] == "failed"]
    relevant_items = sum(result.get("relevant_count", 0) for result in compared)
    enough_queries = len(compared) >= MIN_COMPARED_QUERIES
    enough_relevant = relevant_items >= MIN_RELEVANT_ITEMS
    sufficient_evidence = enough_queries and enough_relevant and not failed
    if sufficient_evidence:
        evidence_status = "synthetic_candidate_set_only"
    elif failed:
        evidence_status = "insufficient_evidence_with_failures"
    else:
        evidence_status = "insufficient_evidence"
    strategy_metrics: dict[str, Any] = {}
    for strategy in STRATEGIES:
        rows = [
            result["strategies"][strategy] for result in compared
            if strategy in result.get("strategies", {})
        ]
        recall = [row["recall_at_5"] for row in rows if row["recall_at_5"] is not None]
        precision = [
            row["injection_precision_at_5"] for row in rows
            if row["injection_precision_at_5"] is not None
        ]
        latencies = [
            row["ranking_latency_ms"] for row in rows
            if row.get("ranking_latency_ms") is not None
        ]
        ordered_latencies = sorted(latencies)

        def percentile(fraction: float) -> float | None:
            if not ordered_latencies:
                return None
            index = min(len(ordered_latencies) - 1, int((len(ordered_latencies) - 1) * fraction))
            return ordered_latencies[index]

        strategy_metrics[strategy] = {
            "evaluated_queries": len(rows),
            "observed_synthetic_recall_at_5_macro": (
                round(sum(recall) / len(recall), 6) if recall else None
            ),
            "observed_synthetic_injection_precision_at_5_macro": (
                round(sum(precision) / len(precision), 6) if precision else None
            ),
            "observed_must_not_inject_violations": sum(
                len(row["must_not_inject_violations"]) for row in rows
            ),
            "observed_fixture_ranking_latency_p50_ms": percentile(0.50),
            "observed_fixture_ranking_latency_p95_ms": percentile(0.95),
            "real_embedding_recall_at_5": None,
            "real_embedding_injection_precision": None,
            "real_pgvector_recall_at_5": None,
            "real_pgvector_injection_precision": None,
            "real_pgvector_retrieval_latency_p50_ms": None,
            "real_pgvector_retrieval_latency_p95_ms": None,
            "decision": "not_enabled",
        }

    calls = recorder.calls if recorder is not None else []
    embedding_calls = [call for call in calls if call["lane"] == "embedding"]
    return {
        "report_scope": (
            "冻结 v1 固定候选集的同集排序/指标计算；不是 pgvector SQL 召回或生产检索延迟基线"
        ),
        "candidate_source": "existing_v1_case_memories_after_shared_filters",
        "vector_backend": (
            "real_embedding_in_memory_cosine"
            if real_embedding else "fixture_similarity"
        ),
        "transport_label": transport_label,
        "evidence_status": evidence_status,
        "evidence": {
            "compared_queries": len(compared),
            "relevant_items": relevant_items,
            "minimum_compared_queries": MIN_COMPARED_QUERIES,
            "minimum_relevant_items": MIN_RELEVANT_ITEMS,
            "sufficient_for_synthetic_macro": sufficient_evidence,
            "sufficient_for_real_quality_decision": False,
            "reason": (
                "v1 冻结样本量/真实检索层不足；仅报告逐例与合成候选观察值，"
                "不据此启用 hybrid_rrf 或 weighted"
                if not sufficient_evidence else
                "仅达到合成候选集宏平均门槛，仍不足以做真实 embedding/pgvector 质量决策"
            ),
        },
        "rrf_k": RRF_K,
        "real_embedding": real_embedding,
        "real_llm": False,
        "real_pgvector": False,
        "real_pgvector_status": "not_run",
        "totals": {
            "cases": len(results), "compared": len(compared),
            "passed": len(compared) if sufficient_evidence else 0,
            "mechanical_compared": len(compared),
            "failed": len(failed), "skipped": len(skipped),
        },
        "metrics": {
            "strategies": strategy_metrics,
            "shared_embedding_calls": len(embedding_calls),
            "embedding_call_repeated_per_strategy": False,
            "observed_embedding_latency": latency_summary(calls, lane="embedding"),
            "real_embedding_latency_p50_p95": None,
            "token_usage": (
                token_summary(calls)
                if recorder is not None and real_embedding else None
            ),
            "observed_scripted_fake_token_usage": (
                token_summary(calls)
                if recorder is not None and not real_embedding else None
            ),
            "real_llm_token_usage": None,
            "real_pgvector_recall_at_5": None,
            "real_pgvector_injection_precision": None,
            "real_pgvector_retrieval_p50_p95": None,
        },
        "results": results,
    }


_EXCLUDED_READ_OPERATION_KEYS = {
    "delete_memory_id", "disable_memory_id", "public_search", "twice",
    "inject_enabled", "extract_as", "history_failure", "mood",
}


def q7_selection_reason(case: dict[str, Any]) -> str | None:
    """Return why a case cannot be a read-only same-candidate Q7 comparison."""
    operation = case.get("operation") or {}
    if operation.get("kind") not in {"retrieval", "context"}:
        return "unsupported_or_non_read_operation"
    if case["expected"].get("expected_context_memory_ids") is None:
        return "missing_frozen_relevant_ids"
    if not case.get("memories"):
        return "no_seeded_candidate_memories"
    if any(key in operation for key in _EXCLUDED_READ_OPERATION_KEYS):
        return "requires_mutation_or_auxiliary_assertion"
    if operation.get("kind") == "isolation":
        return "requires_cross_user_mutation"
    return None


def default_q7_cases(cases: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Select existing frozen read scenarios without interpreting a new suite."""
    all_cases = cases if cases is not None else load_cases()
    return [case for case in all_cases if q7_selection_reason(case) is None]
