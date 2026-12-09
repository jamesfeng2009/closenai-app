"""
记忆服务 (P0-F02)。

长期记忆 + pgvector 语义检索 + 三态版本化（current/superseded/reverted）。

记忆注入链路：
    chat / mood 沉淀 → create_memory（去重加固 + LLM 转变检测 + 情绪过滤）→ 检索注入（回归识别）

三阶段处理（spec §2）：
    ① 转变检测（写入时）：同 category current 记忆 Top-3（0.75<sim<0.85）经 lite LLM
       判断矛盾，矛盾则版本化（sudden）
    ② 回归识别（读取时）：语义搜索含 superseded，sim>0.80 触发 revert，幂等
    ③ 情绪过滤：当日强负面情绪（MOOD_MAP 值≤1）不做状态变更，仅标记 emotion_context
"""
import json
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.errors import AppException, ErrorCode
from backend.config import settings
from backend.ai.llm import llm
from backend.core.time_utils import local_day_start_utc, utc_now
from backend.models.memory import Memory
from backend.models.schemas import MemoryResponse
from backend.services.memory_lifecycle import (
    fact_type_for_legacy,
    lifecycle_contract,
    predicate_for_fact_type,
)
from backend.repositories import (
    chat_repository,
    memory_repository,
    mood_repository,
    user_repository,
)

logger = logging.getLogger("closenai.memory")

# 重复表达：相似度 ≥ 该阈值视为同一信念的重复表达，不新建记忆，仅加固 conviction
DEDUP_SIMILARITY_THRESHOLD = 0.85
# 转变检测：候选区间下界（> 0.75 且 < 0.85，排除重复表达区间）
CONFLICT_SIMILARITY_THRESHOLD = 0.75
# 回归识别：superseded 记忆相似度 > 该阈值触发 revert
REVERT_SIMILARITY_THRESHOLD = 0.80
# 重复表达加固步长（封顶 1.0）
CONVICTION_REINFORCE_STEP = 0.05
# 情绪过滤：当日签到为强负面情绪（MOOD_MAP 值 ≤ 该阈值）时不做状态变更
HIGH_NEGATIVE_MOOD_VALUE = 1
# 情绪过滤标记
EMOTION_CONTEXT_PENDING = "pending_high_emotion"

VALID_CATEGORIES = {"values", "preference", "relationship", "goal", "factual"}
VALID_SOURCES = {"self", "others", "hypothetical"}

# 注入位次（A5）：distance = spec memory-layer.md §2.2 的逐字口径（只按向量距离排）；
# weighted 只在**已取回的那批行**里置换先后，谁进 top-5 仍由 SQL 的距离序决定。
INJECT_RANK_DISTANCE = "distance"
INJECT_RANK_WEIGHTED = "weighted"


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    """naive 时间按 UTC 解释（sqlite 的 server_default 给的是 naive 值，PG 给 tz-aware）。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _inject_rank_score(resp: MemoryResponse, moment: datetime) -> float:
    """注入位次分 = 相似度 + conviction 项 + 按 created_at 的指数衰减项。

    三项都落在 0..1 同域，默认权重（`config.py` 的占位值）下 conviction 与新近度合计
    最多挪 0.2——够改变这批行的先后，不够改变谁进这批行。
    """
    similarity = resp.similarity or 0.0
    created = _aware(resp.created_at)
    age_days = max(0.0, (moment - created).total_seconds() / 86400.0) if created else 0.0
    half_life = max(1, settings.memory_inject_decay_half_life_days)
    recency = math.exp(-math.log(2.0) * age_days / half_life)
    from backend.services.memory_lifecycle import decay_rank_adjustment

    # Q10: ordinary episodic decay is a bounded experimental ranking factor only;
    # stable goals/values/commitments return 1.0 and are never filtered by age.
    adjustment = decay_rank_adjustment(resp, now=moment)
    return adjustment * (
        similarity
        + settings.memory_inject_conviction_weight * (resp.conviction or 0.0)
        + settings.memory_inject_recency_weight * recency
    )


def order_for_injection(
    responses: List[MemoryResponse], *, now: Optional[datetime] = None
) -> List[MemoryResponse]:
    """按 `settings.memory_inject_rank` 决定注入位次；默认 `distance` 原序返回。

    调用点在回归识别循环**之后**：revert 的副作用序列仍按距离序，开不开加权都不多不漏一次
    revert（有专门用例比对两种模式的调用序列）。稳定排序保证 `distance` 模式与
    权重清零时的顺序与今天逐字一致。
    """
    raw = settings.memory_inject_rank
    mode = (raw or INJECT_RANK_DISTANCE).strip().lower()
    if mode == INJECT_RANK_DISTANCE:
        return responses
    if mode != INJECT_RANK_WEIGHTED:
        logger.warning("memory_inject_rank=%r 不是 distance/weighted，按 distance 口径处理", raw)
        return responses
    moment = now or utc_now()
    return sorted(responses, key=lambda r: -_inject_rank_score(r, moment))


def _parse_labels(raw: Optional[str]) -> Optional[List[str]]:
    """memories.labels JSON → 标签数组（无标签/坏数据返回 None，不空数组）。"""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("labels"), list):
        return [str(item) for item in data["labels"]] or None
    return None


def _to_response(memory: Memory, source_excerpt: Optional[str] = None) -> MemoryResponse:
    """ORM → 响应模型；来源原文只有在归属/删除校验通过后由调用方填入。"""
    return MemoryResponse(
        id=memory.id,
        user_id=memory.user_id,
        content=memory.content,
        category=memory.category,
        status=memory.status,
        source=memory.source,
        conviction=memory.conviction_score,
        created_at=memory.created_at,
        superseded_at=memory.superseded_at,
        transition_reason=memory.transition_reason,
        labels=_parse_labels(memory.labels),
        inject_enabled=bool(getattr(memory, "inject_enabled", True)),
        source_message_id=getattr(memory, "source_message_id", None),
        source_excerpt=source_excerpt,
        occurred_at=getattr(memory, "occurred_at", None),
        archived_at=getattr(memory, "archived_at", None),
        revision=int(getattr(memory, "revision", 1) or 1),
        predicate=getattr(memory, "predicate", None),
        fact_type=getattr(memory, "fact_type", None),
        valid_from=getattr(memory, "valid_from", None),
        valid_to=getattr(memory, "valid_to", None),
        scope_type=getattr(memory, "scope_type", "global") or "global",
        scope_id=getattr(memory, "scope_id", None),
    )


def _to_response_from_row(row) -> MemoryResponse:
    """pgvector 检索行（含 similarity）→ 响应模型。"""
    return MemoryResponse(
        id=row["id"],
        user_id=row["user_id"],
        content=row["content"],
        category=row["category"],
        status=row["status"],
        source=row["source"],
        conviction=row["conviction_score"],
        created_at=row["created_at"],
        superseded_at=row["superseded_at"],
        transition_reason=row["transition_reason"],
        labels=_parse_labels(row.get("labels")),
        similarity=row.get("similarity"),
        inject_enabled=bool(row.get("inject_enabled", True)),
        source_message_id=row.get("source_message_id"),
        occurred_at=row.get("occurred_at"),
        archived_at=row.get("archived_at"),
        revision=int(row.get("revision") or 1),
        predicate=row.get("predicate"),
        fact_type=row.get("fact_type"),
        valid_from=row.get("valid_from"),
        valid_to=row.get("valid_to"),
        scope_type=row.get("scope_type") or "global",
        scope_id=row.get("scope_id"),
    )


def _parse_json_object(text: str) -> Optional[dict]:
    """从 LLM 输出中解析单个 JSON 对象（容错 markdown 围栏/前后噪声）。"""
    if not text:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, ValueError):
        return None


def _parse_json_array(text: str) -> List[dict]:
    """从 LLM 输出中解析 JSON 数组（容错 markdown 围栏/前后噪声）。"""
    if not text:
        return []
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(text[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _excerpt_is_verbatim(excerpt: object, source_text: str) -> str | None:
    """Return a bounded excerpt only when it is literally supported by the source.

    Whitespace is normalized for matching because chat display and model output may
    collapse line breaks; no semantic similarity or model-generated paraphrase is
    accepted as evidence.
    """
    if not isinstance(excerpt, str):
        return None
    candidate = " ".join(excerpt.split())
    if not candidate or len(candidate) > 400:
        return None
    normalized_source = " ".join((source_text or "").split())
    return candidate if candidate in normalized_source else None


def _validity_for_fact_type(fact_type: str, observed_at: datetime) -> Optional[datetime]:
    """Conservative expiry only for explicit transient/episodic classifications.

    NULL validity means unknown, not expired.  Goals, values, commitments, stable
    facts/preferences and relationship events never get an invented expiry.  The
    model cannot supply a user's explicit deadline/validity interval.
    """
    validity = lifecycle_contract()["validity"]
    if fact_type == "temporary_state":
        days = int(validity["short_term_days"])
    elif fact_type == "emotional_event":
        days = int(validity["episodic_days"])
    else:
        return None
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=timezone.utc)
    return observed_at.astimezone(timezone.utc) + timedelta(days=days)


async def _existing_source_memory(
    db: AsyncSession, user_id: str, source_message_id: str, content: str
) -> Memory | None:
    """Find an already persisted extraction for the same source and claim content.

    This is a retry guard, not a replacement for semantic dedup.  The source ID +
    exact normalized claim prevents an at-least-once worker from reinforcing the
    same claim twice after a crash; distinct claims from one message remain valid.
    """
    result = await db.execute(
        select(Memory).where(
            Memory.user_id == user_id,
            Memory.source_message_id == source_message_id,
            Memory.content == content,
        ).limit(1)
    )
    return result.scalar_one_or_none()


class MemoryService:
    """记忆服务。"""

    async def list_memories(
        self,
        db: AsyncSession,
        user_id: str,
        limit: int = 20,
        category: Optional[str] = None,
        include_archived: bool = False,
    ) -> List[MemoryResponse]:
        """查询记忆列表；列表不返回长来源原文，详情才返回。"""
        memories = await memory_repository.list(
            db, user_id, limit=limit, category=category, include_archived=include_archived
        )
        return [_to_response(m) for m in memories]

    async def get_memory(
        self, db: AsyncSession, memory_id: str, user_id: str, *, include_source: bool = True
    ) -> Optional[MemoryResponse]:
        """获取单条记忆（强制归属校验）；来源原文再次校验用户归属。"""
        memory = await memory_repository.get(db, memory_id, user_id)
        if not memory:
            return None
        excerpt = None
        if include_source and memory.source_message_id:
            source = await chat_repository.get_by_id(db, memory.source_message_id, user_id)
            if source is not None and source.role == "user":
                excerpt = " ".join(source.content.split())[:400]
                # 旧/测试数据可能只有 source_message_id；以权威消息时间补齐响应，
                # 但不回写记忆，避免读路径产生副作用。
                if memory.occurred_at is None:
                    response = _to_response(memory, excerpt)
                    response.occurred_at = source.created_at
                    return response
        return _to_response(memory, excerpt)

    @staticmethod
    async def _apply_extraction_fields(
        db: AsyncSession,
        memory: Memory,
        *,
        fact_type: Optional[str],
        valid_from: Optional[datetime],
        valid_to: Optional[datetime],
        scope_type: str,
    ) -> None:
        """Fill Q5 columns without changing repository signatures used elsewhere."""
        changed = False
        if fact_type:
            memory.fact_type = fact_type
            memory.predicate = predicate_for_fact_type(fact_type)
            changed = True
        if valid_from is not None:
            memory.valid_from = valid_from
            changed = True
        if valid_to is not None:
            memory.valid_to = valid_to
            changed = True
        if scope_type and scope_type != "global":
            memory.scope_type = scope_type
            changed = True
        if changed:
            await db.flush()

    @staticmethod
    async def _audit_created(
        db: AsyncSession, memory: Memory, *, operation_source: str,
        trace_id: str = "", request_id: str = "", reason: str | None = None,
        related_memory_id: str | None = None,
    ) -> None:
        from backend.services.memory_lifecycle_transition import record_existing_transition

        await record_existing_transition(
            db, memory, operation="created", operation_source=operation_source,
            trace_id=trace_id, request_id=request_id, reason=reason,
            related_memory_id=related_memory_id,
            from_revision=0, to_revision=1, enqueue_event=False,
        )

    async def create_memory(
        self,
        db: AsyncSession,
        user_id: str,
        content: str,
        category: str = "factual",
        source: str = "self",
        conviction: float = 0.5,
        emotion_context: Optional[str] = None,
        language: str = "en",
        generation_run_id: Optional[str] = None,
        source_message_id: Optional[str] = None,
        occurred_at: Optional[datetime] = None,
        fact_type: Optional[str] = None,
        valid_from: Optional[datetime] = None,
        valid_to: Optional[datetime] = None,
        scope_type: str = "global",
        operation_source: str = "system_worker",
        trace_id: str = "",
        request_id: str = "",
    ) -> MemoryResponse:
        """创建记忆（含向量化 + 重复表达加固 + LLM 转变检测 + 情绪过滤）。

        - 相似度 ≥ 0.85：同一信念的重复表达，不新建记忆，仅提升旧记忆 conviction
        - 0.75 < 相似度 < 0.85：同 category current Top-3 走 lite LLM 矛盾检测，
          矛盾则版本化（sudden）；当日强负面情绪时仅标记 emotion_context 不变更状态
        - 检测全程 try/except 降级：失败按普通新记忆写入
        """
        embedding = await self._embed_or_none(content)

        if embedding:
            handled = await self._handle_similar_memories(
                db, user_id, content, category, source, conviction, emotion_context, embedding, language,
                generation_run_id=generation_run_id,
                source_message_id=source_message_id,
                occurred_at=occurred_at,
                fact_type=fact_type,
                valid_from=valid_from,
                valid_to=valid_to,
                scope_type=scope_type,
            )
            if handled is not None:
                return handled

        memory = await memory_repository.create(
            db,
            user_id,
            content=content,
            category=category,
            source=source,
            conviction=conviction,
            embedding=embedding,
            emotion_context=emotion_context,
            generation_run_id=generation_run_id,
            source_message_id=source_message_id,
            occurred_at=occurred_at,
        )
        await self._apply_extraction_fields(
            db, memory, fact_type=fact_type, valid_from=valid_from,
            valid_to=valid_to, scope_type=scope_type,
        )
        await self._audit_created(
            db, memory, operation_source=operation_source,
            trace_id=trace_id, request_id=request_id,
        )
        return _to_response(memory)

    async def _handle_similar_memories(
        self,
        db: AsyncSession,
        user_id: str,
        content: str,
        category: str,
        source: str,
        conviction: float,
        emotion_context: Optional[str],
        embedding: List[float],
        language: str,
        *,
        generation_run_id: Optional[str] = None,
        source_message_id: Optional[str] = None,
        occurred_at: Optional[datetime] = None,
        fact_type: Optional[str] = None,
        valid_from: Optional[datetime] = None,
        valid_to: Optional[datetime] = None,
        scope_type: str = "global",
    ) -> Optional[MemoryResponse]:
        """写入路径的去重加固与转变检测。返回 None 表示按普通新记忆写入。"""
        try:
            candidates = await memory_repository.semantic_search(
                db, user_id, embedding, limit=5, include_superseded=False, category=category
            )
            if not candidates:
                return None

            # ① 重复表达：相似度 ≥ 0.85 → 不新建，仅加固旧记忆 conviction
            top = candidates[0]
            if (top.get("similarity") or 0) >= DEDUP_SIMILARITY_THRESHOLD:
                new_conviction = min(1.0, (top["conviction_score"] or 0.5) + CONVICTION_REINFORCE_STEP)
                await memory_repository.update_conviction(db, top["id"], user_id, new_conviction)
                # 重复表达不新建行，但首个可用用户原话必须补到既有记忆上；
                # 已有来源不覆盖，历史多证据关系待 R6 evidence 承载。
                if source_message_id and not top.get("source_message_id"):
                    existing = await memory_repository.get(db, top["id"], user_id)
                    if existing is not None:
                        existing.source_message_id = source_message_id
                        existing.occurred_at = occurred_at
                        await db.flush()
                        top["source_message_id"] = source_message_id
                        top["occurred_at"] = occurred_at
                # pending 消解：冷静日重申同一信念 → 此前高情绪下的"矛盾"属情绪噪声，解除悬置标记
                # （另一消解路径：冷静日矛盾再现 → 走 ② 正常 version_out，标记随 supersede 失效）
                if top.get("emotion_context") == EMOTION_CONTEXT_PENDING and not await self._is_high_negative_today(db, user_id):
                    await memory_repository.update_emotion_context(db, top["id"], user_id, None)
                row = dict(top)
                row["conviction_score"] = new_conviction
                return _to_response_from_row(row)

            # ② 转变检测：0.75 < sim < 0.85 的同 category current Top-3（仅自身信念参与）
            if source != "self":
                return None
            conflict_candidates = [
                r for r in candidates
                if CONFLICT_SIMILARITY_THRESHOLD < (r.get("similarity") or 0) < DEDUP_SIMILARITY_THRESHOLD
            ][:3]
            if not conflict_candidates:
                return None
            conflict = await self._detect_conflict(content, conflict_candidates, language)
            if not conflict:
                return None
            target_id = conflict.get("conflicts_with")
            target = next((r for r in conflict_candidates if r["id"] == target_id), None)
            if not target:
                return None
            reason_raw = conflict.get("reason")
            reason = str(reason_raw).strip() if reason_raw else ""
            reason = reason or "belief_change"

            # ③ 情绪过滤：当日强负面情绪 → 不变更状态，仅标记候选旧记忆
            if await self._is_high_negative_today(db, user_id):
                await memory_repository.update_emotion_context(
                    db, target["id"], user_id, EMOTION_CONTEXT_PENDING
                )
                return None

            # 确认转变：新记忆 current，旧记忆 superseded（sudden，记录转变原因）
            memory = await memory_repository.create(
                db,
                user_id,
                content=content,
                category=category,
                source=source,
                conviction=conviction,
                embedding=embedding,
                emotion_context=emotion_context,
                generation_run_id=generation_run_id,
                source_message_id=source_message_id,
                occurred_at=occurred_at,
            )
            await self._apply_extraction_fields(
                db, memory, fact_type=fact_type, valid_from=valid_from,
                valid_to=valid_to, scope_type=scope_type,
            )
            await self._audit_created(
                db, memory, operation_source="system_conflict",
                reason=reason, related_memory_id=target["id"],
            )
            await memory_repository.version_out(
                db,
                target["id"],
                user_id,
                status="superseded",
                superseded_by=memory.id,
                superseded_at=utc_now(),
                transition_reason=reason,
            )
            return _to_response(memory)
        except Exception as exc:  # noqa: BLE001  检测失败降级为普通新记忆写入
            logger.warning("记忆转变检测失败，按普通写入降级: %s", exc)
            return None

    async def _detect_conflict(
        self, new_content: str, candidates: List[dict], language: str = "en"
    ) -> Optional[dict]:
        """lite LLM 矛盾分类：{conflicts_with: id|null, reason}；失败返回 None。"""
        cand_desc = "\n".join(f"- id={c['id']}: {c['content']}" for c in candidates)
        prompt = (
            "判断「新表达」是否与下面某条用户已有信念相矛盾（真正的观点/事实转变，"
            "而非补充细节、情绪吐槽或引用他人观点）。\n"
            f"新表达：{new_content}\n"
            f"已有信念：\n{cand_desc}\n"
            '只输出 JSON：{"conflicts_with": "矛盾信念的 id 或 null", "reason": "矛盾原因，无矛盾为 null"}'
        )
        try:
            text = await llm.complete(prompt, language=language, lite=True, max_tokens=120, temperature=0.1)
        except Exception as exc:  # noqa: BLE001  LLM 失败不阻断写入
            logger.warning("矛盾检测 LLM 失败: %s", exc)
            return None
        data = _parse_json_object(text)
        if not data or not data.get("conflicts_with"):
            return None
        return data

    async def _is_high_negative_today(self, db: AsyncSession, user_id: str) -> bool:
        """当日情绪签到是否为强负面情绪（MOOD_MAP 值 ≤ 1，按用户本地日）。"""
        from backend.services.mood_service import MOOD_MAP  # 延迟导入避免循环依赖

        try:
            user = await user_repository.get_user(db, user_id)
            day_start = local_day_start_utc(user.timezone if user else None)
            checkin = await mood_repository.get_today(db, user_id, day_start)
            if not checkin:
                return False
            return MOOD_MAP.get(checkin.mood_emoji, (None, 3))[1] <= HIGH_NEGATIVE_MOOD_VALUE
        except Exception as exc:  # noqa: BLE001  查询失败不做情绪过滤
            logger.warning("情绪过滤查询失败: %s", exc)
            return False

    async def extract_and_store(
        self,
        db: AsyncSession,
        user_id: str,
        message: str,
        language: str = "en",
        source_message_id: Optional[str] = None,
        history: Optional[List[dict]] = None,
        now: Optional[datetime] = None,
        require_evidence_excerpt: bool = False,
        strict_errors: bool = False,
    ) -> int:
        """从**当前用户原话**抽取长期记忆，失败不影响聊天。

        history 只用于消解「它/那家」等指代，绝不能把助手推测、反问或模板内容
        变成 source=self 的用户事实。当前消息 ID 经归属校验后才写入来源字段。
        ``strict_errors=True`` is used by the durable worker: model/parser/storage
        errors propagate so the job can retry.  The legacy direct-chat/eval default
        remains fail-open and returns 0.
        """
        try:
            source_row = None
            if source_message_id:
                source_row = await chat_repository.get_by_id(db, source_message_id, user_id)
                if source_row is None or source_row.role != "user":
                    logger.warning("记忆抽取来源无效，拒绝写入 source_message_id: %s", source_message_id)
                    source_message_id = None
                else:
                    # 幂等重试时以服务端原话为准，防止调用方把别的文本挂到该 ID。
                    message = source_row.content
            if source_message_id is None:
                # 兼容旧调用：只在能定位到唯一同文用户行时补来源，否则保持 NULL。
                latest = await chat_repository.get_last_user_message(db, user_id)
                if latest and latest.content == message:
                    source_row = latest
                    source_message_id = latest.id

            observed_at = (
                getattr(source_row, "created_at", None)
                or now
                or utc_now()
            )
            observed_at = observed_at or utc_now()
            context_lines = []
            for item in (history or [])[-8:]:
                role = item.get("role")
                if role not in {"user", "assistant"}:
                    continue
                speaker = "用户" if role == "user" else "助手（仅上下文，不是用户事实）"
                context_lines.append(f"{speaker}: {item.get('content', '')[:1000]}")
            context_text = "\n".join(context_lines)
            prompt = (
                "从当前用户的话中提取值得长期记住的关键信息。最近对话只用于消解指代；"
                "助手说过的内容、反问、推测、模板话术不得写成用户明确表达的事实。\n"
                '每条输出：{"content": "简洁陈述", "category": "values|preference|relationship|goal|factual", '
                '"source": "self|others|hypothetical", "conviction": 0.0到1.0, '
                '"fact_type": "stable_fact|stable_preference|temporary_state|emotional_event|'
                'goal|relationship_event|commitment|value", '
                '"subject_key": "user", "object_value": "简洁客体", '
                '"evidence_excerpt": "当前用户原话中逐字支持该条的短片段"}\n'
                "- source: self=用户自身明确信念/经历；others=引用他人观点；hypothetical=假设/反问\n"
                "- fact_type 只能按当前原话明确语义选择；未知选 temporary_state 保守降级；"
                "承诺用 commitment，目标用 goal，价值观用 value\n"
                "- evidence_excerpt 必须逐字来自当前用户的话，不得改写或引用助手内容；"
                "缺少明确证据的一条不要输出\n"
                "- 今天很累等临时 state 不得写成长期价值观；情绪吐槽、玩笑、假设不得固化\n"
                "- 不得猜测用户未明确说出的截止日期、valid_to 或适用范围\n"
                "- 没有值得记住的内容时输出空数组 []\n"
                "只输出 JSON 数组，最多 5 条。\n"
                f"最近对话：\n{context_text}\n当前用户的话：{message}"
            )
            text = await llm.complete(prompt, language=language, lite=True, max_tokens=300, temperature=0.2)
            # 一次提取最多落 5 条记忆，共用这次调用的 run；须在后续向量化/矛盾检测改写指针前取走（O4）
            extract_run_id = llm.current_run_id()
            items = _parse_json_array(text)
            if not items and (text or "").strip() not in {"[]", "```json\n[]\n```", "```json[]```"}:
                # Empty is a valid model result; malformed/truncated output must be
                # retryable by the durable worker rather than silently "succeeded".
                if strict_errors and (text or "").strip():
                    raise ValueError("extraction response is not a JSON object array")
            stored = 0
            for item in items[:5]:
                content = (item.get("content") or "").strip() if isinstance(item.get("content"), str) else ""
                if not content:
                    continue
                if require_evidence_excerpt or item.get("evidence_excerpt") is not None:
                    if _excerpt_is_verbatim(item.get("evidence_excerpt"), message) is None:
                        logger.info("丢弃缺少当前原话逐字证据的抽取候选")
                        continue
                raw_fact_type = item.get("fact_type")
                if raw_fact_type is not None and raw_fact_type not in lifecycle_contract()["predicates"]:
                    # An explicit unknown value must not be promoted by its category.
                    fact_type = lifecycle_contract()["conservative_fallback"]
                elif raw_fact_type in lifecycle_contract()["predicates"]:
                    fact_type = raw_fact_type
                else:
                    # Older prompts/models only emit temporal_type/category.  Map
                    # those through the same contract instead of inventing a second
                    # predicate vocabulary.
                    temporal = item.get("temporal_type")
                    temporal_map = {
                        "state": "temporary_state",
                        "emotion": "emotional_event",
                        "goal": "goal",
                        "commitment": "commitment",
                        "relationship_event": "relationship_event",
                        "value": "value",
                        "stable": None,
                    }
                    fact_type = temporal_map.get(temporal) if isinstance(temporal, str) else None
                    if fact_type is None:
                        fact_type = fact_type_for_legacy(item.get("category"))
                category = item.get("category") if item.get("category") in VALID_CATEGORIES else "factual"
                source = item.get("source") if item.get("source") in VALID_SOURCES else "self"
                try:
                    conviction = min(1.0, max(0.0, float(item.get("conviction", 0.5))))
                except (TypeError, ValueError):
                    conviction = 0.5
                valid_to = _validity_for_fact_type(fact_type, observed_at)
                valid_from = observed_at if valid_to is not None else None
                if source_message_id:
                    # At-least-once retry guard: same source + same normalized claim
                    # is already durable.  Do not reinforce it a second time.
                    existing = await _existing_source_memory(
                        db, user_id, source_message_id, content
                    )
                    if existing is not None:
                        continue
                await self.create_memory(
                    db, user_id, content=content, category=category,
                    source=source, conviction=conviction, language=language,
                    generation_run_id=extract_run_id,
                    source_message_id=source_message_id,
                    occurred_at=observed_at,
                    fact_type=fact_type,
                    valid_from=valid_from,
                    valid_to=valid_to,
                    scope_type="global",
                )
                stored += 1
            return stored
        except Exception as exc:  # noqa: BLE001  legacy direct callers fail open
            logger.warning("对话记忆提取失败 user=%s error=%s", user_id, type(exc).__name__)
            if strict_errors:
                raise
            return 0

    async def semantic_search(
        self,
        db: AsyncSession,
        user_id: str,
        query: str,
        limit: int = 10,
        include_superseded: bool = False,
        categories: Optional[List[str]] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        person: Optional[str] = None,
    ) -> List[MemoryResponse]:
        """语义搜索记忆；公共搜索包含停用/归档，不改变其状态。"""
        embedding = await self._embed_or_none(query)
        if not embedding:
            return []
        rows = await memory_repository.semantic_search(
            db, user_id, embedding, limit=limit, include_superseded=include_superseded,
            for_injection=False,
            categories=categories,
            since=since,
            until=until,
            person=person,
        )
        return [_to_response_from_row(r) for r in rows]

    async def hybrid_search(
        self,
        db: AsyncSession,
        user_id: str,
        query: str,
        query_embedding: List[float],
        *,
        limit: int = 5,
        include_superseded: bool = True,
        for_injection: bool = True,
        rrf_k: int = 60,
        categories: Optional[List[str]] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        person: Optional[str] = None,
        at: Optional[datetime] = None,
        scope: Optional[str] = None,
        include_inactive: bool = False,
    ) -> tuple[List[MemoryResponse], dict]:
        """Q7 实验通道：向量 + 词面召回，RRF 融合，保留各通道名次供评测。

        不做读时状态变更、不增加 LLM rerank。返回 (结果, 排名解释)；调用方只有在
        同一 Q4 集对比优于纯向量时才应通过显式实验配置启用。
        """
        vector_rows = await memory_repository.semantic_search(
            db, user_id, query_embedding, limit=max(limit * 4, 20),
            include_superseded=include_superseded, for_injection=for_injection,
            categories=categories, since=since, until=until, person=person,
            at=at, scope=scope, include_inactive=include_inactive,
        )
        terms = self._lexical_terms(query)
        lexical_rows = await memory_repository.lexical_candidates(
            db, user_id, terms, limit=max(limit * 4, 20),
            include_superseded=include_superseded, for_injection=for_injection,
            categories=categories, since=since, until=until, person=person,
            at=at, scope=scope, include_inactive=include_inactive,
        )
        scores: dict[str, float] = {}
        channels: dict[str, dict] = {}
        for rank, row in enumerate(vector_rows, start=1):
            mid = row["id"]
            scores[mid] = scores.get(mid, 0.0) + 1.0 / (rrf_k + rank)
            channels.setdefault(mid, {"memory_id": mid, "vector_rank": None, "lexical_rank": None})
            channels[mid]["vector_rank"] = rank
        for rank, memory in enumerate(lexical_rows, start=1):
            mid = memory.id
            scores[mid] = scores.get(mid, 0.0) + 1.0 / (rrf_k + rank)
            if mid not in channels:
                # 词面命中但无 embedding 的记忆也可被召回；不伪造相似度。
                channels[mid] = {
                    "memory_id": mid, "vector_rank": None, "lexical_rank": rank,
                    "_memory": _to_response(memory),
                }
            else:
                channels[mid]["lexical_rank"] = rank
        by_id = {row["id"]: _to_response_from_row(row) for row in vector_rows}
        ranked = sorted(scores, key=lambda mid: (-scores[mid], mid))[:limit]
        responses = [by_id.get(mid) or channels[mid]["_memory"] for mid in ranked]
        trace = {
            "strategy": "vector+lexical_rrf",
            "rrf_k": rrf_k,
            "terms": terms,
            "channels": [
                {k: v for k, v in channels[mid].items() if not k.startswith("_")}
                | {"rrf_score": scores[mid]}
                for mid in ranked
            ],
        }
        return responses, trace

    @staticmethod
    def _lexical_terms(query: str) -> List[str]:
        """抽取可解释的词面候选：CJK 二元组 + 拉丁/数字词，不引入分词依赖。"""
        import re

        normalized = (query or "").strip().lower()
        if not normalized:
            return []
        terms = set(re.findall(r"[a-z0-9][a-z0-9_'-]{1,}", normalized))
        for run in re.findall(r"[\u3400-\u9fff]+", normalized):
            if len(run) <= 4:
                terms.add(run)
            for i in range(max(0, len(run) - 1)):
                terms.add(run[i:i + 2])
        return sorted(terms, key=len, reverse=True)[:16]

    async def get_memory_context(
        self,
        db: AsyncSession,
        user_id: str,
        query: str,
        limit: int = 5,
        include_superseded: bool = False,
        for_injection: bool = True,
        categories: Optional[List[str]] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        person: Optional[str] = None,
        strategy: str = "vector",
        query_embedding: Optional[List[float]] = None,
        at: Optional[datetime] = None,
        scope: Optional[str] = None,
        include_inactive: bool = False,
    ) -> List[MemoryResponse]:
        """获取可注入记忆；读取路径严格只读（Q3）。

        superseded 行可以按明确的「历史信念」标签参与上下文，但相似度再高也不会
        自动 revert。只有显式 record_version(..., "revert") 能改变版本状态。
        for_injection=True 时排除 inject_enabled=false 与 archived_at 非空的行；
        公共搜索应传 False，让用户仍能找到停用/归档记录。
        """
        embedding = query_embedding or await self._embed_or_none(query)
        if not embedding:
            return []
        if strategy == "hybrid_rrf":
            responses, _trace = await self.hybrid_search(
                db, user_id, query, embedding, limit=limit,
                include_superseded=include_superseded, for_injection=for_injection,
                categories=categories, since=since, until=until, person=person,
                at=at, scope=scope, include_inactive=include_inactive,
            )
            return order_for_injection(responses)
        if strategy != "vector":
            raise ValueError(f"unknown memory retrieval strategy: {strategy}")
        rows = await memory_repository.semantic_search(
            db,
            user_id,
            embedding,
            limit=limit,
            include_superseded=include_superseded,
            for_injection=for_injection,
            categories=categories,
            since=since,
            until=until,
            person=person,
            at=at,
            scope=scope,
            include_inactive=include_inactive,
        )
        # 重复行/重复候选只占一个注入位次；保留检索顺序中的首次出现。
        seen_ids: set[str] = set()
        unique_rows = []
        for row in rows:
            if row["id"] in seen_ids:
                continue
            seen_ids.add(row["id"])
            unique_rows.append(row)
        responses = [_to_response_from_row(row) for row in unique_rows]
        return order_for_injection(responses)

    async def record_version(
        self,
        db: AsyncSession,
        user_id: str,
        memory_id: str,
        transition_type: str,
        reason: Optional[str],
        emotion_context: Optional[dict] = None,
        new_content: Optional[str] = None,
        *,
        operation_source: str = "system_conflict",
        source_message_id: Optional[str] = None,
        trace_id: str = "",
        request_id: str = "",
    ) -> MemoryResponse:
        """
        记录信念演变。

        - gradual: 渐变漂移（原记忆 superseded，置信度提升）
        - sudden: 突然转变（原记忆 superseded）
        - revert: 回归（当前记忆标记 reverted，恢复被它取代的旧记忆为 current）

        new_content：演变后的新信念内容（gradual/sudden）；缺省时沿用原内容。
        operation_source：区分显式用户纠正与系统自动冲突；自动相似命中不得冒充用户。
        """
        if operation_source not in {"explicit_user", "system_conflict", "migration"}:
            raise ValueError("invalid memory version operation source")
        memory = await memory_repository.get(db, memory_id, user_id)
        if not memory:
            raise AppException(ErrorCode.MEMORY_NOT_FOUND, "记忆不存在")

        if transition_type == "revert":
            # 回归：找到被该记忆取代的旧记忆（superseded_by == memory_id），恢复为 current
            from backend.services.memory_lifecycle_transition import record_existing_transition

            old = await memory_repository.get_superseded_by(db, memory_id, user_id)
            await memory_repository.version_out(
                db, memory_id, user_id, status="reverted", transition_reason=reason or "revert"
            )
            await record_existing_transition(
                db, memory, operation="corrected", operation_source=operation_source,
                reason=reason or "revert", trace_id=trace_id, request_id=request_id,
                related_memory_id=old.id if old else None,
            )
            if old:
                before_old_revision = int(old.revision or 1)
                await memory_repository.restore(db, old.id, reverted_from=memory_id)
                await record_existing_transition(
                    db, old, operation="restored", operation_source=operation_source,
                    reason=reason or "revert", trace_id=trace_id, request_id=request_id,
                    from_revision=before_old_revision,
                )
                return await self.get_memory(db, old.id, user_id)
            return await self.get_memory(db, memory_id, user_id)

        # gradual / sudden：旧记忆 superseded，写入新记忆（有新内容则记录演变后的信念）
        new_conviction = min(1.0, memory.conviction_score + 0.1) if transition_type == "gradual" else memory.conviction_score
        content = (new_content or "").strip() or memory.content
        # 内容变化时重新向量化，保证语义检索命中新信念
        embedding = memory.embedding if content == memory.content else await self._embed_or_none(content)
        new_memory = await memory_repository.create(
            db,
            user_id,
            content=content,
            category=memory.category,
            source=memory.source,
            conviction=new_conviction,
            embedding=embedding,
            emotion_context=memory.emotion_context,
            source_message_id=source_message_id,
            occurred_at=utc_now() if source_message_id else memory.occurred_at,
        )
        if operation_source == "explicit_user":
            # 用户明确纠正的新内容不因普通相似度阈值而被旧信念拉回；
            # 仍保留旧版本与证据，只把新行的初始置信度设为高可信。
            new_memory.conviction_score = max(new_memory.conviction_score, 0.95)
            await db.flush()
        await memory_repository.version_out(
            db,
            memory_id,
            user_id,
            status="superseded",
            superseded_by=new_memory.id,
            superseded_at=utc_now(),
            transition_reason=reason or transition_type,
        )
        from backend.services.memory_lifecycle_transition import record_existing_transition

        await record_existing_transition(
            db, memory, operation="corrected", operation_source=operation_source,
            reason=reason or transition_type, trace_id=trace_id, request_id=request_id,
            related_memory_id=new_memory.id,
        )
        await record_existing_transition(
            db, new_memory, operation="created", operation_source=operation_source,
            reason=reason or transition_type, trace_id=trace_id, request_id=request_id,
            related_memory_id=memory_id, from_revision=0, to_revision=1,
        )
        return await self.get_memory(db, new_memory.id, user_id)

    async def set_injection(
        self,
        db: AsyncSession,
        user_id: str,
        memory_id: str,
        enabled: bool,
        *,
        operation_source: str = "explicit_user",
        trace_id: str = "",
        request_id: str = "",
        reason: str | None = None,
    ):
        """Internal lifecycle transition used by HTTP and parity tests.

        Returns the ORM row (or None for another user's/missing id). A no-op does
        not bump revision and does not fabricate an audit/event.
        """
        from backend.services.memory_lifecycle_transition import change_injection

        return await change_injection(
            db, memory_id, user_id, enabled,
            operation_source=operation_source, trace_id=trace_id,
            request_id=request_id, reason=reason,
        )

    async def set_inject_enabled(
        self,
        db: AsyncSession,
        memory_id: str,
        user_id: str,
        enabled: bool,
        *,
        operation_source: str = "explicit_user",
        trace_id: str = "",
        request_id: str = "",
    ) -> MemoryResponse:
        memory = await self.set_injection(
            db, user_id, memory_id, enabled,
            operation_source=operation_source, trace_id=trace_id, request_id=request_id,
        )
        if memory is None:
            raise AppException(ErrorCode.MEMORY_NOT_FOUND, "记忆不存在 / Memory not found")
        return _to_response(memory)

    async def set_archived(
        self,
        db: AsyncSession,
        memory_id: str,
        user_id: str,
        archived: bool,
        *,
        operation_source: str = "explicit_user",
        trace_id: str = "",
        request_id: str = "",
    ) -> MemoryResponse:
        from backend.services.memory_lifecycle_transition import change_archived

        memory = await change_archived(
            db, memory_id, user_id, archived,
            operation_source=operation_source, trace_id=trace_id, request_id=request_id,
        )
        if memory is None:
            raise AppException(ErrorCode.MEMORY_NOT_FOUND, "记忆不存在 / Memory not found")
        return _to_response(memory)

    async def set_validity(
        self,
        db: AsyncSession,
        memory_id: str,
        user_id: str,
        *,
        valid_from: datetime | None,
        valid_to: datetime | None,
        scope_type: str,
        scope_id: str | None,
        trace_id: str = "",
        request_id: str = "",
    ) -> MemoryResponse:
        from backend.services.memory_lifecycle_transition import transition_memory

        memory = await transition_memory(
            db, memory_id, user_id,
            operation="validity_changed",
            values={
                "valid_from": valid_from,
                "valid_to": valid_to,
                "scope_type": scope_type,
                "scope_id": scope_id,
            },
            trace_id=trace_id,
            request_id=request_id,
        )
        if memory is None:
            raise AppException(ErrorCode.MEMORY_NOT_FOUND, "记忆不存在 / Memory not found")
        return _to_response(memory)

    async def _embed_or_none(self, text: str) -> Optional[List[float]]:
        """向量化文本，失败返回 None 不阻塞主流程。"""
        try:
            vectors = await llm.embed([text])
            return vectors[0] if vectors else None
        except Exception as exc:  # noqa: BLE001
            logger.warning("embedding 失败: %s", exc)
            return None


memory_service = MemoryService()
