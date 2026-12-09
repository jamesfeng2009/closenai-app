"""
记忆数据访问层（P0-F02）。

职责：只与 memories 表交互，不含业务逻辑。
- 列表 / 详情 / 创建 / 语义搜索（pgvector）
- 三态版本化（current / superseded / reverted）写入
"""
from datetime import datetime, timezone
from typing import List, Optional
from uuid import uuid4

from sqlalchemy import or_, select, update, text, func
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.memory import Memory


class MemoryRepository:
    """memories 表数据访问。"""

    async def create(
        self,
        db: AsyncSession,
        user_id: str,
        content: str,
        category: str,
        source: str,
        conviction: float,
        embedding: Optional[List[float]] = None,
        *,
        status: str = "current",
        emotion_context: Optional[str] = None,
        generation_run_id: Optional[str] = None,
        source_message_id: Optional[str] = None,
        occurred_at: Optional[datetime] = None,
        inject_enabled: bool = True,
        archived_at: Optional[datetime] = None,
    ) -> Memory:
        """新建一条记忆。"""
        memory = Memory(
            id=str(uuid4()),
            user_id=user_id,
            category=category,
            content=content,
            status=status,
            conviction_score=conviction,
            source=source,
            embedding=embedding,
            emotion_context=emotion_context,
            generation_run_id=generation_run_id,
            source_message_id=source_message_id,
            occurred_at=occurred_at,
            inject_enabled=inject_enabled,
            archived_at=archived_at,
        )
        db.add(memory)
        await db.flush()
        return memory

    async def update_labels(self, db: AsyncSession, memory_id: str, user_id: str, labels: str) -> None:
        """更新结构化标签 JSON（§5.18 承诺回访：标签与调度状态随记忆行，无新表）。"""
        await db.execute(
            update(Memory)
            .where(Memory.id == memory_id, Memory.user_id == user_id)
            .values(labels=labels)
        )
        await db.flush()

    async def get(self, db: AsyncSession, memory_id: str, user_id: str) -> Optional[Memory]:
        """按主键查询记忆（强制归属校验，防 IDOR 越权读取；不含已软删除）。"""
        result = await db.execute(
            select(Memory).where(
                Memory.id == memory_id,
                Memory.user_id == user_id,
                Memory.deleted == False,  # noqa: E712
            )
        )
        return result.scalar_one_or_none()

    async def get_superseded_by(
        self, db: AsyncSession, memory_id: str, user_id: str
    ) -> Optional[Memory]:
        """查询被指定记忆取代的旧记忆（revert 回归时恢复用；不含已软删除）。"""
        result = await db.execute(
            select(Memory)
            .where(
                Memory.superseded_by == memory_id,
                Memory.user_id == user_id,
                Memory.status == "superseded",
                Memory.deleted == False,  # noqa: E712
            )
            .order_by(Memory.superseded_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def restore(self, db: AsyncSession, memory_id: str, reverted_from: str) -> None:
        """把被取代的旧记忆恢复为 current（清版本化字段，记录 reverted_from 溯源）。"""
        await db.execute(
            update(Memory)
            .where(Memory.id == memory_id)
            .values(
                status="current",
                superseded_by=None,
                superseded_at=None,
                reverted_from=reverted_from,
            )
        )
        await db.flush()

    async def list(
        self,
        db: AsyncSession,
        user_id: str,
        limit: int = 20,
        category: Optional[str] = None,
        status: str = "current",
        include_archived: bool = False,
    ) -> List[Memory]:
        """查询记忆列表，默认只返回 current 且未归档（不含已软删除）。"""
        stmt = select(Memory).where(
            Memory.user_id == user_id,
            Memory.status == status,
            Memory.deleted == False,  # noqa: E712
        )
        if not include_archived:
            stmt = stmt.where(Memory.archived_at.is_(None))
        if category:
            stmt = stmt.where(Memory.category == category)
        # `id` 次级键不是装饰：created_at 的 server_default 是 now()，PG 里它是**事务级**
        # 时间戳 ⇒ 同一事务写入的多行必然同瞬，少了这条次级键返回顺序由查询计划决定，
        # 而 LIMIT 截断落在谁身上也随之决定。N8 批 6 把这条端点切给 Go 读，
        # 两侧的 ORDER BY 必须同方向（Go 镜像见 internal/store/legacy_batch6.go）。
        stmt = stmt.order_by(Memory.created_at.desc(), Memory.id.desc()).limit(limit)
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def list_by_ids(
        self, db: AsyncSession, user_id: str, memory_ids: List[str]
    ) -> List[Memory]:
        """按 ID 批量取记忆（强制归属校验：只返回该用户名下的行，用于对话引用的批量解析）。"""
        if not memory_ids:
            return []
        result = await db.execute(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.id.in_(memory_ids),
                Memory.deleted == False,  # noqa: E712
            )
        )
        return list(result.scalars().all())

    async def list_between(
        self,
        db: AsyncSession,
        user_id: str,
        start: datetime,
        end: datetime,
        limit: int = 10,
    ) -> List[Memory]:
        """查询创建时间落在 [start, end) 窗口内的记忆（按时间倒序，不含已软删除；用于回忆卡片）。"""
        result = await db.execute(
            select(Memory)
            .where(
                Memory.user_id == user_id,
                Memory.created_at >= start,
                Memory.created_at < end,
                Memory.deleted == False,  # noqa: E712
            )
            .order_by(Memory.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_own_words(
        self,
        db: AsyncSession,
        user_id: str,
        start: datetime,
        end: datetime,
        limit: int = 20,
    ) -> List[Memory]:
        """窗口内**用户自己写下**的记忆（KG-28 三层次分析的证据池）。

        三个过滤条件各挡一类伪证据，缺一个「这是你的原话」这句话就站不住：
        - `status='current'` + 未软删：被取代的旧信念不是用户现在的说法；
        - `source='self'`：他人转述（others）与假设句（hypothetical）不是用户本人的话；
        - `generation_run_id IS NULL`：AI 抽取生成的记忆（O4 的回链）——
          拿 AI 写的句子去「证明」一个关于用户的模式，是自我引用。
        `id` 次级键与 `list`/`list_between` 同口径：PG 的 `now()` 是事务级时间戳，
        同事务写入的多行 created_at 逐位相同，少了它 LIMIT 落在谁身上由查询计划决定。
        """
        result = await db.execute(
            select(Memory)
            .where(
                Memory.user_id == user_id,
                Memory.created_at >= start,
                Memory.created_at < end,
                Memory.deleted == False,  # noqa: E712
                Memory.status == "current",
                Memory.source == "self",
                Memory.generation_run_id.is_(None),
            )
            .order_by(Memory.created_at.desc(), Memory.id.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def count_between(
        self, db: AsyncSession, user_id: str, start: datetime, end: datetime
    ) -> int:
        """统计创建时间落在 [start, end) 窗口内的记忆条数（不含已软删除）。

        与 list_between 分开的理由同 growth_repository：卡片上的数字要精确，
        列表查询带 limit，超过就静默少算。
        """
        result = await db.execute(
            select(func.count(Memory.id)).where(
                Memory.user_id == user_id,
                Memory.created_at >= start,
                Memory.created_at < end,
                Memory.deleted == False,  # noqa: E712
            )
        )
        return int(result.scalar_one() or 0)

    async def count_since(self, db: AsyncSession, user_id: str, start: datetime) -> int:
        """统计 start 之后创建的记忆条数（不含软删除；用于画像刷新新数据检测）。"""
        result = await db.execute(
            select(func.count(Memory.id)).where(
                Memory.user_id == user_id,
                Memory.created_at >= start,
                Memory.deleted == False,  # noqa: E712
            )
        )
        return int(result.scalar_one() or 0)

    async def semantic_search(
        self,
        db: AsyncSession,
        user_id: str,
        query_embedding: List[float],
        limit: int = 10,
        include_superseded: bool = False,
        category: Optional[str] = None,
        for_injection: bool = False,
        categories: Optional[List[str]] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        person: Optional[str] = None,
        at: Optional[datetime] = None,
        scope: Optional[str] = None,
        include_inactive: bool = False,
    ) -> List[Memory]:
        """
        pgvector 余弦相似度搜索（不含已软删除）。

        默认仅搜索 current 状态；include_superseded=True 时纳入 superseded
        （用于回归识别；reverted 按 spec §1.2 不再参与搜索，保证回归触发幂等）。
        category 可选：限定同类别检索（转变检测仅同 category 内进行）。
        """
        status_filter = "status IN ('current')"
        if include_superseded:
            status_filter = "status IN ('current', 'superseded')"
        filters = ["deleted = FALSE", "embedding IS NOT NULL"]
        params: dict = {"uid": user_id, "q": query_embedding, "limit": limit}
        if category:
            filters.append("category = :cat")
            params["cat"] = category
        if categories:
            filters.append("category = ANY(:categories)")
            params["categories"] = categories
        if for_injection:
            filters.extend(["inject_enabled = TRUE", "archived_at IS NULL"])
        if for_injection and not include_inactive:
            params["valid_at"] = at or datetime.now(timezone.utc)
            filters.extend([
                "(valid_from IS NULL OR valid_from <= :valid_at)",
                "(valid_to IS NULL OR valid_to > :valid_at)",
            ])
        if for_injection:
            # No explicit conversation scope means a general chat: do not leak
            # work/health/goal-scoped facts into an unrelated context. Global
            # facts remain eligible in every explicit scope.
            filters.append("(scope_type = 'global'" + (" OR scope_type = :scope)" if scope else ")"))
            if scope:
                params["scope"] = scope[:32]
        if since is not None:
            filters.append("COALESCE(occurred_at, created_at) >= :since")
            params["since"] = since
        if until is not None:
            filters.append("COALESCE(occurred_at, created_at) < :until")
            params["until"] = until
        if person:
            # 显式人名过滤是词面条件；Q7 评测决定它是否作为独立召回通道。
            filters.append("content ILIKE :person")
            params["person"] = f"%{person.strip()[:100]}%"
        category_filter = " AND ".join(filters)
        # 显式将查询向量 CAST 为 halfvec(512)，避免 "operator does not exist: halfvec <=> double precision[]" 错误
        sql = text(
            f"""
            SELECT *, 1 - (embedding <=> CAST(:q AS halfvec)) AS similarity
            FROM memories
            WHERE user_id = :uid AND {status_filter} AND {category_filter}
            ORDER BY embedding <=> CAST(:q AS halfvec)
            LIMIT :limit
            """
        )
        result = await db.execute(sql, params)
        return list(result.mappings().all())

    async def lexical_candidates(
        self,
        db: AsyncSession,
        user_id: str,
        terms: List[str],
        *,
        limit: int = 20,
        include_superseded: bool = False,
        for_injection: bool = True,
        categories: Optional[List[str]] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        person: Optional[str] = None,
        at: Optional[datetime] = None,
        scope: Optional[str] = None,
        include_inactive: bool = False,
    ) -> List[Memory]:
        """Q7 关键词/专名精确召回通道（SQLite 测试与 PG 均可执行）。

        与向量通道共用类别/时间/人名过滤，避免 RRF 把被显式条件排除的候选又召回。
        只做用户隔离、状态/删除/开关过滤和词面匹配，不修改任何记忆。RRF 融合在
        service 层完成；每个词都是参数绑定，绝不拼接用户输入为 SQL。
        """
        clean = [t.strip()[:100] for t in terms if t and t.strip()]
        if not clean:
            return []
        statuses = ("current", "superseded") if include_superseded else ("current",)
        stmt = select(Memory).where(
            Memory.user_id == user_id,
            Memory.deleted.is_(False),
            Memory.status.in_(statuses),
            or_(*[Memory.content.ilike(f"%{term}%") for term in clean[:16]]),
        )
        if for_injection:
            stmt = stmt.where(
                Memory.inject_enabled.is_(True), Memory.archived_at.is_(None)
            )
        if for_injection and not include_inactive:
            valid_at = at or datetime.now(timezone.utc)
            stmt = stmt.where(
                or_(Memory.valid_from.is_(None), Memory.valid_from <= valid_at),
                or_(Memory.valid_to.is_(None), Memory.valid_to > valid_at),
            )
        if for_injection:
            if scope:
                stmt = stmt.where(or_(
                    Memory.scope_type == "global", Memory.scope_type == scope[:32]
                ))
            else:
                stmt = stmt.where(Memory.scope_type == "global")
        if categories:
            clean_categories = [c.strip() for c in categories if c and c.strip()]
            if clean_categories:
                stmt = stmt.where(Memory.category.in_(clean_categories[:20]))
        if since is not None:
            stmt = stmt.where(func.coalesce(Memory.occurred_at, Memory.created_at) >= since)
        if until is not None:
            stmt = stmt.where(func.coalesce(Memory.occurred_at, Memory.created_at) < until)
        if person and person.strip():
            stmt = stmt.where(Memory.content.ilike(f"%{person.strip()[:100]}%"))
        stmt = stmt.order_by(Memory.created_at.desc()).limit(limit)
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def version_out(
        self,
        db: AsyncSession,
        memory_id: str,
        user_id: str,
        *,
        status: str,
        superseded_by: Optional[str] = None,
        superseded_at: Optional[datetime] = None,
        transition_reason: Optional[str] = None,
    ) -> None:
        """把旧记忆标记为 superseded / reverted（强制归属校验）。"""
        values: dict = {"status": status}
        if superseded_by is not None:
            values["superseded_by"] = superseded_by
        if superseded_at is not None:
            values["superseded_at"] = superseded_at
        if transition_reason is not None:
            values["transition_reason"] = transition_reason
        await db.execute(
            update(Memory)
            .where(Memory.id == memory_id, Memory.user_id == user_id)
            .values(**values)
        )
        await db.flush()

    async def run_drift_score(
        self,
        db: AsyncSession,
        memory_id: str,
        drift_score: float,
    ) -> None:
        """更新渐变漂移分数。"""
        await db.execute(
            update(Memory).where(Memory.id == memory_id).values(drift_score=drift_score)
        )
        await db.flush()

    async def count_by_category(
        self, db: AsyncSession, user_id: str, status: str = "current"
    ) -> dict:
        """按类别统计 current 记忆数量（用于成长指标；不含已软删除）。"""
        result = await db.execute(
            select(Memory.category, func.count(Memory.id))
            .where(
                Memory.user_id == user_id,
                Memory.status == status,
                Memory.deleted == False,  # noqa: E712
            )
            .group_by(Memory.category)
        )
        return {category: count for category, count in result.all()}

    async def update_conviction(
        self, db: AsyncSession, memory_id: str, user_id: str, conviction: float
    ) -> None:
        """更新信念强度（重复表达加固，强制归属校验）。"""
        await db.execute(
            update(Memory)
            .where(Memory.id == memory_id, Memory.user_id == user_id)
            .values(conviction_score=conviction)
        )
        await db.flush()

    async def update_usage(
        self, db: AsyncSession, memory_id: str, user_id: str, *, inject_enabled: bool
    ) -> Optional[Memory]:
        """更新注入开关并返回当前行；重复设置同一值保持幂等。"""
        memory = await self.get(db, memory_id, user_id)
        if memory is None:
            return None
        memory.inject_enabled = inject_enabled
        await db.flush()
        return memory

    async def set_archived(
        self, db: AsyncSession, memory_id: str, user_id: str, *, archived_at: Optional[datetime]
    ) -> Optional[Memory]:
        """归档/恢复；归档不是删除，行与证据关系均保留。"""
        memory = await self.get(db, memory_id, user_id)
        if memory is None:
            return None
        memory.archived_at = archived_at
        await db.flush()
        return memory

    async def update_emotion_context(
        self, db: AsyncSession, memory_id: str, user_id: str, emotion_context: Optional[str]
    ) -> None:
        """更新情绪上下文标记（情绪过滤：pending_high_emotion；None = 解除标记，强制归属校验）。"""
        await db.execute(
            update(Memory)
            .where(Memory.id == memory_id, Memory.user_id == user_id)
            .values(emotion_context=emotion_context)
        )
        await db.flush()

    async def list_drift_candidates(
        self, db: AsyncSession, user_id: str, limit: int = 50
    ) -> List[Memory]:
        """渐变漂移检测候选：current 且 conviction≥0.4 且已向量化（不含已软删除）。"""
        result = await db.execute(
            select(Memory)
            .where(
                Memory.user_id == user_id,
                Memory.status == "current",
                Memory.conviction_score >= 0.4,
                Memory.deleted == False,  # noqa: E712
                Memory.embedding.isnot(None),
            )
            .order_by(Memory.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def delete(self, db: AsyncSession, memory_id: str, user_id: str) -> bool:
        """软删除一条记忆（deleted=true，强制归属校验，防越权删除）。

        删除的是 current 记忆时，把被它 supersede 的最新一条旧记忆恢复为 current
        （spec §6：记忆不物理删除，只改变状态）。返回是否删除成功。
        """
        memory = await self.get(db, memory_id, user_id)
        if not memory:
            return False
        was_current = memory.status == "current"
        await db.execute(
            update(Memory)
            .where(Memory.id == memory_id, Memory.user_id == user_id)
            .values(deleted=True)
        )
        await db.flush()
        if was_current:
            old = await self.get_superseded_by(db, memory_id, user_id)
            if old:
                await self.restore(db, old.id, reverted_from=memory_id)
        return True


memory_repository = MemoryRepository()