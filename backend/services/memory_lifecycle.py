"""Versioned memory lifecycle, validity and conservative predicate mapping.

The JSON contract is shared verbatim with Go and checked by tests. This module
never deletes memories and never changes model/pattern/insight state directly.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "contracts" / "memory_lifecycle.json"


class LifecycleConflict(ValueError):
    pass


@lru_cache(maxsize=1)
def lifecycle_contract() -> dict[str, Any]:
    with CONTRACT_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def predicate_for_fact_type(fact_type: str | None) -> str:
    contract = lifecycle_contract()
    key = fact_type or contract["conservative_fallback"]
    if key not in contract["predicates"]:
        key = contract["conservative_fallback"]
    return contract["predicates"][key]["predicate"]


def fact_type_for_legacy(category: str | None) -> str:
    for key, spec in lifecycle_contract()["predicates"].items():
        if category in spec.get("legacy_categories", []):
            return key
    return lifecycle_contract()["conservative_fallback"]


def validate_validity(
    *,
    valid_from: datetime | None,
    valid_to: datetime | None,
    scope_type: str = "global",
) -> None:
    if valid_from is not None and valid_to is not None and valid_to <= valid_from:
        raise LifecycleConflict("valid_to must be later than valid_from")
    allowed = set(lifecycle_contract()["scope"]["allowed_values"])
    if scope_type not in allowed:
        raise LifecycleConflict("unsupported memory scope")
    for value in (valid_from, valid_to):
        if value is not None and value.tzinfo is None:
            raise LifecycleConflict("validity timestamps must be timezone-aware")


def memory_is_eligible(
    memory: Any,
    *,
    at: datetime | None = None,
    scope: str | None = None,
    for_injection: bool = True,
) -> bool:
    """Evaluate non-destructive eligibility. NULL validity means unknown, not expired."""
    at = at or datetime.now(timezone.utc)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    if getattr(memory, "deleted", False):
        return False
    if for_injection:
        if not getattr(memory, "inject_enabled", True):
            return False
        if getattr(memory, "archived_at", None) is not None:
            return False
    valid_from = getattr(memory, "valid_from", None)
    valid_to = getattr(memory, "valid_to", None)
    if valid_from is not None and at < valid_from:
        return False
    # Contract: valid_to is exclusive, so the boundary instant is already invalid.
    if valid_to is not None and at >= valid_to:
        return False
    if scope:
        memory_scope = getattr(memory, "scope_type", "global") or "global"
        if memory_scope != "global" and memory_scope != scope:
            return False
    return True


def decay_rank_adjustment(memory: Any, *, now: datetime | None = None) -> float:
    """Deterministic small ranking penalty for episodic/transient categories only.

    Returns a multiplier in [0.85, 1.0]. It is deliberately disabled for explicit
    long-term goals, values, commitments and stable facts. This is not deletion and
    does not mutate the row. A5 conviction/recency experiment remains opt-in.
    """
    fact_type = getattr(memory, "fact_type", None) or fact_type_for_legacy(
        getattr(memory, "category", None)
    )
    spec = lifecycle_contract()["predicates"].get(fact_type, {})
    if not spec.get("ordinary_decay", False):
        return 1.0
    labels = getattr(memory, "labels", None) or ""
    if "commitment" in labels or "safety" in labels:
        return 1.0
    now = now or datetime.now(timezone.utc)
    observed = getattr(memory, "occurred_at", None) or getattr(memory, "created_at", None)
    if observed is None:
        return 1.0
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - observed).total_seconds() / 86400.0)
    half_life = float(lifecycle_contract()["validity"].get("episodic_days", 30))
    # Asymptotic floor 0.85: ordinary decay may reorder, never make a memory vanish.
    return 0.85 + 0.15 * (0.5 ** (age_days / max(1.0, half_life)))
