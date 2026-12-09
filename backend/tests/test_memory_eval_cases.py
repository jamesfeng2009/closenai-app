"""Q4 v1 memory dataset: enumerate all 60, execute every applicable scenario.

Run the 30 deterministic PR scenarios with:
    pytest backend/tests/test_memory_eval_cases.py -q -k 'smoke'

The parameter ids contain ``case-a01`` etc; ``-k smoke`` selects the explicit
``smoke`` marker appended below through pytest param marks.
"""
from __future__ import annotations

import pytest

from backend.evals.memory.runner import (
    GROUP_SMOKE,
    GROUP_TOTALS,
    execute_case,
    load_cases,
    write_report,
)

CASES = load_cases()


def test_v1_exact_distribution_and_required_expectation_fields():
    from collections import Counter

    assert len(CASES) == 60
    assert len({case["case_id"] for case in CASES}) == 60
    assert dict(Counter(c["primary_group"] for c in CASES)) == GROUP_TOTALS
    assert dict(Counter(c["primary_group"] for c in CASES if c["smoke"])) == GROUP_SMOKE
    assert sum(case["smoke"] for case in CASES) == 30
    assert all(case["data_classification"] == "synthetic" for case in CASES)


@pytest.fixture(scope="session")
def eval_report_results():
    results = []
    yield results
    write_report(results)


@pytest.mark.parametrize(
    "case",
    CASES,
    ids=[case["case_id"] + ("-smoke" if case["smoke"] else "") for case in CASES],
)
async def test_memory_eval_case(case, monkeypatch, eval_report_results):
    result = await execute_case(case, monkeypatch)
    eval_report_results.append(result)
    if result["status"] == "skipped":
        pytest.skip(result["skip_reason"])
    assert result["status"] == "passed", result["differences"]
