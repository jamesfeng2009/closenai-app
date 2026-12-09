#!/usr/bin/env python3
"""运行 Q4 场景并写只含 case_id/状态/差异的报告。

默认只收集 pytest 结果；完整真实服务需显式 Q4_REAL_EMBEDDING/Q4_REAL_LLM，
且必须提供相应测试库与 API key。不会自动产生模型费用。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.evals.memory.runner import build_report, load_cases, validate_dataset


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, help="报告 JSON 路径（建议 /tmp，避免提交运行原文）")
    parser.add_argument("--smoke-only", action="store_true")
    args = parser.parse_args()

    cases = load_cases()
    validate_dataset(cases)
    selected = [c for c in cases if not args.smoke_only or c["smoke"]]
    node_ids = [
        "backend/tests/test_memory_eval_cases.py::test_memory_eval_case["
        + c["case_id"] + ("-smoke" if c["smoke"] else "") + "]"
        for c in selected
    ]
    with tempfile.TemporaryDirectory(prefix="q4-junit-") as tmp:
        junit = Path(tmp) / "junit.xml"
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", f"--junitxml={junit}", *node_ids],
            text=True, capture_output=True, check=False,
        )
        statuses = {}
        if junit.exists():
            root = ET.parse(junit).getroot()
            for tc in root.iter("testcase"):
                name = tc.attrib.get("name", "")
                case_id = name.split("[", 1)[-1].rstrip("]") if "[" in name else name
                case_id = case_id.removesuffix("-smoke")
                skipped = tc.find("skipped")
                failed = tc.find("failure") is not None or tc.find("error") is not None
                statuses[case_id] = (
                    "failed" if failed else "skipped" if skipped is not None else "passed",
                    skipped.attrib.get("message") if skipped is not None else None,
                )
    # 报告只保存 case_id/status/skip 原因，不复制断言中的原文。
    results = []
    for case in selected:
        status, reason = statuses.get(case["case_id"], ("unknown", None))
        results.append({
            "case_id": case["case_id"],
            "status": status,
            "skip_reason": reason,
            "differences": [],
        })
    report = build_report(
        results,
        real_embedding=False,
        real_llm=False,
    )
    missing_status = [c["case_id"] for c in selected if c["case_id"] not in statuses]
    if len(results) != len(selected) or missing_status:
        raise SystemExit(f"Q4 报告拒绝把未收集/未知状态写成结果：{missing_status}")
    if any(r["status"] == "unknown" for r in results):
        raise SystemExit("Q4 报告存在 unknown 状态")
    report["pytest_exit_code"] = proc.returncode
    report["selected_count"] = len(selected)
    report["pytest_summary_tail"] = proc.stdout.strip().splitlines()[-1:] or []
    report["report_scope"] = "JUnit XML per-case status; assertion details remain in CI logs"
    report["selected_groups"] = {
        group: sum(c["primary_group"] == group for c in selected)
        for group in sorted({c["primary_group"] for c in selected})
    }
    report["real_pgvector_mechanical_tests"] = {
        "available": False,
        "note": "本报告不把独立的 test_memory_retrieval_pg.py 计入质量指标；需另行设置 TEST_DATABASE_URL 运行。",
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(proc.stdout[-3000:])
    print(f"report={output}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
