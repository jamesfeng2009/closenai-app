#!/usr/bin/env python3
r"""T03 · 反思开场覆盖率基线观测（两周数据落地后执行）。

设计要点：**决策规则写死在代码里**，不让读数据的人临场说服自己。
脚本先跑 --self-test 验证聚合与分档逻辑，再查真实数据；
样本为 0 或过少时明确返回 NO_DATA / LOW_SAMPLE，绝不把 0/0 当成 0% 判成「<40%」。

数据源：
  posthog  POST /api/projects/{id}/query/（HogQL），需 POSTHOG_PERSONAL_API_KEY + POSTHOG_PROJECT_ID
  sqlite   本机 analytics_events 库（开发自测 / 单机验证，不代表全量基线）

用法：
  python3 scripts/reflect_opener_baseline.py --self-test
  POSTHOG_PERSONAL_API_KEY=... POSTHOG_PROJECT_ID=... \
    python3 scripts/reflect_opener_baseline.py --source posthog --days 14
  python3 scripts/reflect_opener_baseline.py --source sqlite \
    --db ~/Library/Application\ Support/.../analytics.db --days 14
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

# 样本量下限：不是业务阈值，是防误判守卫。两周只有个位数事件时，
# 「覆盖率 20%」和「只有 5 个用户恰好都没打开」无法区分。
DEFAULT_MIN_SAMPLE = 50

HOGQL = """
SELECT
  count() AS total,
  countIf(properties.result != 'skipped') AS with_proactive,
  countIf(properties.result = 'answered') AS answered,
  countIf(properties.result = 'pending') AS pending,
  countIf(properties.source = 'draft') AS draft,
  countIf(properties.source = 'library') AS library,
  countIf(properties.source = 'placeholder') AS placeholder
FROM events
WHERE event = 'reflect_opened'
  AND timestamp >= now() - INTERVAL {days} DAY
"""

SQLITE_SQL = """
SELECT
  COUNT(*) AS total,
  SUM(CASE WHEN json_extract(props_json, '$.result') != 'skipped' THEN 1 ELSE 0 END) AS with_proactive,
  SUM(CASE WHEN json_extract(props_json, '$.result') = 'answered' THEN 1 ELSE 0 END) AS answered,
  SUM(CASE WHEN json_extract(props_json, '$.result') = 'pending' THEN 1 ELSE 0 END) AS pending,
  SUM(CASE WHEN json_extract(props_json, '$.source') = 'draft' THEN 1 ELSE 0 END) AS draft,
  SUM(CASE WHEN json_extract(props_json, '$.source') = 'library' THEN 1 ELSE 0 END) AS library,
  SUM(CASE WHEN json_extract(props_json, '$.source') = 'placeholder' THEN 1 ELSE 0 END) AS placeholder
FROM analytics_events
WHERE event = 'reflect_opened' AND occurred_at >= ?
"""

FIELDS = ('total', 'with_proactive', 'answered', 'pending', 'draft', 'library', 'placeholder')


def classify(coverage: float) -> tuple[str, str]:
    """T03 写死的决策规则。看到数据后不许改这里。"""
    if coverage >= 0.70:
        return (
            'HIGH',
            '覆盖率 ≥70%：开场态治理值得做 → T11/T12 全量做，按五态补齐呈现与降级。',
        )
    if coverage >= 0.40:
        return (
            'MEDIUM',
            '覆盖率 40%–70%：两者都要 → T11 做轻选项；T12 降级链补齐无 proactive 的日子。',
        )
    return (
        'LOW',
        '覆盖率 <40%：主次颠倒 → 真正的 P0 是提高 proactive 覆盖率'
        '（放宽四层公式门槛或补降级内容），T11 降级为可选。',
    )


def evaluate(raw: dict[str, int], min_sample: int) -> dict[str, Any]:
    """机械聚合 + 分档；分母为 0 / 样本过少时不给业务结论。"""
    total = int(raw.get('total') or 0)
    if total == 0:
        return {'status': 'NO_DATA', 'raw': raw, 'decision': None,
                'note': '两周内没有 reflect_opened 事件：先查埋点是否真的上线/出网，不要解读为 0% 覆盖率。'}
    if total < min_sample:
        return {'status': 'LOW_SAMPLE', 'raw': raw, 'decision': None,
                'note': f'样本 {total} < {min_sample}：继续观测，或显式传 --min-sample 降低守卫后重跑。'}

    with_proactive = int(raw.get('with_proactive') or 0)
    answered = int(raw.get('answered') or 0)
    pending = int(raw.get('pending') or 0)
    # 防御：异常数据不能悄悄算出 >100% 或负数
    if not (0 <= answered <= with_proactive <= total and 0 <= pending <= with_proactive):
        return {'status': 'INVALID', 'raw': raw, 'decision': None,
                'note': '聚合结果不自洽（answered/pending 超出 with_proactive），先查埋点属性口径。'}

    coverage = with_proactive / total
    tier, decision = classify(coverage)
    return {
        'status': 'OK',
        'raw': raw,
        'coverage': round(coverage, 4),
        'answer_rate': round(answered / with_proactive, 4) if with_proactive else None,
        'ignore_rate': round(pending / with_proactive, 4) if with_proactive else None,
        'tier': tier,
        'decision': decision,
        'note': 'answer_rate/ignore_rate 为 null 表示两周内没有 proactive，分母为 0，不可解读为 0%。',
    }


def fetch_posthog(days: int) -> dict[str, int]:
    key = os.environ.get('POSTHOG_PERSONAL_API_KEY')
    project = os.environ.get('POSTHOG_PROJECT_ID')
    host = os.environ.get('POSTHOG_HOST', 'https://us.i.posthog.com').rstrip('/')
    if not key or not project:
        raise SystemExit('缺 POSTHOG_PERSONAL_API_KEY / POSTHOG_PROJECT_ID；查询需要 Personal API Key（不是 capture 用的 project key）。')
    body = json.dumps({'query': {'kind': 'HogQLQuery', 'query': HOGQL.format(days=days)}}).encode()
    req = urllib.request.Request(
        f'{host}/api/projects/{project}/query/', data=body,
        headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            payload = json.loads(res.read().decode())
    except urllib.error.HTTPError as exc:
        raise SystemExit(f'PostHog 查询失败 HTTP {exc.code}: {exc.read().decode()[:300]}') from exc
    results = payload.get('results') or []
    if not results:
        return dict.fromkeys(FIELDS, 0)
    return dict(zip(FIELDS, (int(v or 0) for v in results[0])))


def fetch_sqlite(db_path: str, days: int) -> dict[str, int]:
    if not os.path.exists(db_path):
        raise SystemExit(f'本机库不存在: {db_path}')
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(SQLITE_SQL, (since,)).fetchone()
    if not row or row[0] == 0:
        return dict.fromkeys(FIELDS, 0)
    return dict(zip(FIELDS, (int(v or 0) for v in row)))


def self_test() -> int:
    """验证聚合/分档/分母守卫本身没坏——防『脚本错了还照着它做决策』。"""
    cases = [
        ('HIGH', {'total': 100, 'with_proactive': 75, 'answered': 45, 'pending': 30}),
        ('MEDIUM', {'total': 100, 'with_proactive': 55, 'answered': 30, 'pending': 25}),
        ('LOW', {'total': 100, 'with_proactive': 30, 'answered': 15, 'pending': 15}),
    ]
    for tier, raw in cases:
        out = evaluate(raw, DEFAULT_MIN_SAMPLE)
        assert out['status'] == 'OK' and out['tier'] == tier, (tier, out)
    no_data = evaluate(dict.fromkeys(FIELDS, 0), DEFAULT_MIN_SAMPLE)
    assert no_data['status'] == 'NO_DATA' and no_data['decision'] is None, no_data
    low = evaluate({'total': 3, 'with_proactive': 0, 'answered': 0, 'pending': 0}, DEFAULT_MIN_SAMPLE)
    assert low['status'] == 'LOW_SAMPLE' and low['decision'] is None, low
    zero_denominator = evaluate(
        {'total': 100, 'with_proactive': 0, 'answered': 0, 'pending': 0}, DEFAULT_MIN_SAMPLE
    )
    assert zero_denominator['status'] == 'OK', zero_denominator
    assert zero_denominator['answer_rate'] is None, zero_denominator
    assert zero_denominator['ignore_rate'] is None, zero_denominator
    inconsistent = evaluate(
        {'total': 100, 'with_proactive': 10, 'answered': 11, 'pending': 0}, DEFAULT_MIN_SAMPLE
    )
    assert inconsistent['status'] == 'INVALID', inconsistent
    print('self-test PASS: 3 档规则 + NO_DATA/LOW_SAMPLE/零分母/不自洽守卫全部有效')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test', action='store_true', help='只验证脚本逻辑，不查数据')
    parser.add_argument('--source', choices=('posthog', 'sqlite'), default='posthog')
    parser.add_argument('--db', help='--source sqlite 时的本机 SQLite 路径')
    parser.add_argument('--days', type=int, default=14, help='观测窗口天数，默认 14')
    parser.add_argument('--min-sample', type=int, default=DEFAULT_MIN_SAMPLE)
    args = parser.parse_args()

    if args.self_test:
        return self_test()

    raw = fetch_posthog(args.days) if args.source == 'posthog' else fetch_sqlite(args.db, args.days)
    result = evaluate(raw, args.min_sample)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['status'] == 'OK' else 2


if __name__ == '__main__':
    sys.exit(main())
