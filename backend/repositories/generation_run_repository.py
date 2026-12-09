"""
AI 生成留痕（ai_generation_runs）的**只读**查询面。

写面在 backend/core/generation_run.py（record_run / mark_fallback），本模块只查不写。
为什么读面单独成仓储：留痕表是「一次调用一行」的观测面，业务侧要按调用点统计用量时
（KG-28 的三层次分析配额），拿它当事实源可以避免为单个功能再开一张计数表——
代价是这套计数只在 LLM 真的被调用过时才前进，所以 status 必须一起过滤：
`error` 那次用户没得到任何产出，扣额度是错的。
"""
import json
from datetime import datetime
from typing import Iterable, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.generation_run import AiGenerationRun


class GenerationRunRepository:
    """ai_generation_runs 只读查询。"""

    async def count_since(
        self,
        db: AsyncSession,
        user_id: str,
        start: datetime,
        purposes: Sequence[str],
        statuses: Iterable[str] = ("ok", "fallback"),
    ) -> int:
        """统计某用户自 `start` 起、落在 `purposes` 里且结局在 `statuses` 里的调用条数。

        `purposes` 为空＝不筛调用点（本模块刻意不支持这种调用，见下）：留痕表按
        (purpose, created_at) 建索引，一个空集合会退化成「该用户今天所有 LLM 调用」，
        把签到解读也算进分析额度里。宁可在调用点报错，不要静默换口径。
        """
        purpose_list = list(purposes)
        if not purpose_list:
            raise ValueError("count_since 不接受空 purposes：会退化成全量调用计数")
        stmt = (
            select(func.count())
            .select_from(AiGenerationRun)
            .where(
                AiGenerationRun.user_id == user_id,
                AiGenerationRun.created_at >= start,
                AiGenerationRun.purpose.in_(purpose_list),
                AiGenerationRun.status.in_(list(statuses)),
            )
        )
        result = await db.execute(stmt)
        return int(result.scalar() or 0)

    async def sum_meta_int_since(
        self,
        db: AsyncSession,
        user_id: str,
        start: datetime,
        purposes: Sequence[str],
        meta_key: str,
        statuses: Iterable[str] = ("ok", "fallback"),
    ) -> int:
        """按 `meta` JSON 里某个整数字段求和（语音 B 的 audio_seconds）。

        count_since 只能 func.count()，而 `ai_generation_runs` 没有音频时长列。
        这里刻意先按同一组条件筛出 meta 文本、再在 Python 侧 parse+sum：
        `meta` 是 Text 而非 JSON 列，`json_extract` 只认 SQLite、`->>` 只认 PG，
        写任何一边都会在另一边炸。数据量小（单用户单日转写），回表读 meta 可接受；
        日均上万次再考虑加列（路线 B），那时 note 会同步迁移。
        """
        purpose_list = list(purposes)
        if not purpose_list:
            raise ValueError("sum_meta_int_since 不接受空 purposes：会退化成全量调用计数")
        if not meta_key:
            raise ValueError("sum_meta_int_since 需要非空 meta_key")
        stmt = (
            select(AiGenerationRun.meta)
            .where(
                AiGenerationRun.user_id == user_id,
                AiGenerationRun.created_at >= start,
                AiGenerationRun.purpose.in_(purpose_list),
                AiGenerationRun.status.in_(list(statuses)),
            )
        )
        result = await db.execute(stmt)
        total = 0
        for (raw,) in result.all():
            if not raw:
                continue
            try:
                value = json.loads(raw).get(meta_key)
            except (ValueError, TypeError, AttributeError):
                continue  # meta 坏掉不该让配额判定整体 500
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            total += max(0, int(value))
        return total


generation_run_repository = GenerationRunRepository()
