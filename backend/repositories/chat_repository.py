"""
对话消息数据访问层（P0-F01）。

职责：只与 chat_messages 表交互，不含业务逻辑。
- 对话历史查询 / 主动消息写入
"""
from datetime import datetime
from typing import List, Optional
from uuid import uuid4

from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.time_utils import local_day_start_utc
from backend.models.chat import ChatMessage


class ChatRepository:
    """chat_messages 表数据访问。"""

    async def create(
        self,
        db: AsyncSession,
        user_id: str,
        role: str,
        content: str,
        message_type: str = "reply",
        ai_generated: bool = False,
        memory_ids: Optional[List[str]] = None,
        context_memory_ids: Optional[List[str]] = None,
        idempotency_key: Optional[str] = None,
        client_message_id: Optional[str] = None,
        created_at: Optional[datetime] = None,
    ) -> ChatMessage:
        """写入一条消息（低层写入，撞唯一约束会抛）。

        主动消息的幂等写入请用 `create_idempotent`；这里保持"抛"的语义，
        因为对话回复等路径本就该让错误浮出来。
        """
        message = ChatMessage(
            id=str(uuid4()),
            user_id=user_id,
            message_type=message_type,
            role=role,
            content=content,
            ai_generated=ai_generated,
            memory_ids=",".join(memory_ids) if memory_ids else None,
            # None＝历史行无法得知；[] 编码为空串＝本轮已知没有注入记忆。
            context_memory_ids=(
                ",".join(dict.fromkeys(context_memory_ids))
                if context_memory_ids is not None else None
            ),
            idempotency_key=idempotency_key,
            client_message_id=client_message_id,
            **({"created_at": created_at} if created_at is not None else {}),
        )
        db.add(message)
        await db.flush()
        return message

    async def create_idempotent(
        self,
        db: AsyncSession,
        user_id: str,
        role: str,
        content: str,
        message_type: str,
        idempotency_key: str,
        ai_generated: bool = False,
        memory_ids: Optional[List[str]] = None,
    ) -> tuple[ChatMessage, bool]:
        """带幂等键写入；返回 (行, 是否本次新建)。

        撞 uq_chat_messages_proactive_key（并发双写 / QStash 重试 / 多实例）时回滚到
        savepoint 并返回既有行、created=False——调用方据此判定「已发送」，
        不能抛 500（Baseline 不变量 9：重复触达是幂等成功，不是故障）。
        """
        try:
            async with db.begin_nested():
                message = await self.create(
                    db,
                    user_id,
                    role,
                    content,
                    message_type=message_type,
                    ai_generated=ai_generated,
                    memory_ids=memory_ids,
                    idempotency_key=idempotency_key,
                )
            return message, True
        except IntegrityError:
            existing = await self.get_by_idempotency_key(db, idempotency_key)
            if existing is None:
                raise
            return existing, False

    async def get_by_idempotency_key(
        self, db: AsyncSession, idempotency_key: str
    ) -> Optional[ChatMessage]:
        result = await db.execute(
            select(ChatMessage).where(ChatMessage.idempotency_key == idempotency_key)
        )
        return result.scalars().first()

    async def get_by_id(
        self, db: AsyncSession, message_id: str, user_id: Optional[str] = None
    ) -> Optional[ChatMessage]:
        """按主键读取；传 user_id 时强制归属，供来源回链与单条回读使用。"""
        stmt = select(ChatMessage).where(ChatMessage.id == message_id)
        if user_id is not None:
            stmt = stmt.where(ChatMessage.user_id == user_id)
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_client_message_id(
        self, db: AsyncSession, user_id: str, client_message_id: str
    ) -> Optional[ChatMessage]:
        result = await db.execute(
            select(ChatMessage).where(
                ChatMessage.user_id == user_id,
                ChatMessage.client_message_id == client_message_id,
            )
        )
        return result.scalars().first()

    async def create_from_client(
        self,
        db: AsyncSession,
        user_id: str,
        client_message_id: str,
        content: str,
        message_type: str = "reply",
        created_at: Optional[datetime] = None,
    ) -> tuple[ChatMessage, bool]:
        """按客户端 id 幂等写入用户消息；返回 (行, 是否本次新建)。

        撞 uq_chat_messages_client_id 即视为「已经在线落过库 / 已补投过」，
        回滚到 savepoint 并返回既有行——补投是幂等成功，不是故障。
        """
        try:
            async with db.begin_nested():
                message = await self.create(
                    db,
                    user_id,
                    "user",
                    content,
                    message_type=message_type,
                    client_message_id=client_message_id,
                    created_at=created_at,
                )
            return message, True
        except IntegrityError:
            existing = await self.get_by_client_message_id(db, user_id, client_message_id)
            if existing is None:
                raise
            return existing, False

    async def get_history(
        self,
        db: AsyncSession,
        user_id: str,
        limit: int = 20,
        since: Optional[datetime] = None,
    ) -> List[ChatMessage]:
        """查询对话历史；`since` 给定时只取该时刻之后的新消息。

        排序随用途分两种：
        - 首屏（无 since）按时间倒序，只要最近 N 条；
        - 增量同步（有 since）按**正序**：客户端把水位推到本批最大 created_at 再拉下一批，
          若这里仍倒序，新消息多于 limit 时更旧的那批会被水位永久跳过。
        """
        stmt = select(ChatMessage).where(ChatMessage.user_id == user_id)
        if since is not None:
            stmt = stmt.where(ChatMessage.created_at > since)
            stmt = stmt.order_by(ChatMessage.created_at.asc()).limit(limit)
        else:
            stmt = stmt.order_by(ChatMessage.created_at.desc()).limit(limit)
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def get_context_history(
        self,
        db: AsyncSession,
        user_id: str,
        *,
        limit: int = 8,
        exclude_message_id: Optional[str] = None,
        before: Optional[datetime] = None,
    ) -> List[ChatMessage]:
        """Q1：只给在线陪伴对话使用的最近历史，按 created_at,id 稳定正序返回。

        `reply` 同时覆盖普通 user/assistant 对话；proactive/follow_up/journey/
        discovery/bedtime/level_up/mood_checkin 等卡片或模板全部排除。mood_checkin
        是否纳入留给 Q4 用例，首版按任务单保守排除，避免签到模板污染指代。
        先取最近 `limit` 行再反转为正序；`before` 供 gRPC 排除当前未落库输入时
        限制在本轮开始之前，避免并发后续消息进入上一轮上下文。
        """
        stmt = select(ChatMessage).where(
            ChatMessage.user_id == user_id,
            ChatMessage.role.in_(["user", "assistant"]),
            ChatMessage.message_type == "reply",
        )
        if exclude_message_id:
            stmt = stmt.where(ChatMessage.id != exclude_message_id)
        if before is not None:
            stmt = stmt.where(ChatMessage.created_at < before)
        stmt = stmt.order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(limit)
        result = await db.execute(stmt)
        return list(reversed(list(result.scalars().all())))

    async def get_latest_reply_message(
        self, db: AsyncSession, user_id: str
    ) -> Optional[ChatMessage]:
        """读取最近一条在线对话消息，供 RPC 判断当前用户行是否已落库。"""
        result = await db.execute(
            select(ChatMessage)
            .where(
                ChatMessage.user_id == user_id,
                ChatMessage.role.in_(["user", "assistant"]),
                ChatMessage.message_type == "reply",
            )
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def count_today(
        self,
        db: AsyncSession,
        user_id: str,
        role: Optional[str] = None,
        message_type: Optional[str] = None,
        start: Optional[datetime] = None,
    ) -> int:
        """统计用户今日消息条数（用于配额判断）。

        `start` 应为用户本地今日 00:00 的 tz-aware UTC 时间
        （调用方用 time_utils.local_day_start_utc 计算）；缺省回退 UTC 当日起点。
        role/message_type 可选过滤。
        """
        start = start or local_day_start_utc(None)
        stmt = select(func.count(ChatMessage.id)).where(
            ChatMessage.user_id == user_id, ChatMessage.created_at >= start
        )
        if role:
            stmt = stmt.where(ChatMessage.role == role)
        if message_type:
            stmt = stmt.where(ChatMessage.message_type == message_type)
        result = await db.execute(stmt)
        return int(result.scalar_one() or 0)

    async def count_total(self, db: AsyncSession, user_id: str) -> int:
        """统计用户累计消息条数。"""
        result = await db.execute(
            select(func.count(ChatMessage.id)).where(ChatMessage.user_id == user_id)
        )
        return int(result.scalar_one() or 0)

    async def count_since(
        self, db: AsyncSession, user_id: str, start: datetime, role: Optional[str] = None
    ) -> int:
        """统计 start 之后的消息条数（role 可选过滤；用于画像刷新新数据检测）。"""
        stmt = select(func.count(ChatMessage.id)).where(
            ChatMessage.user_id == user_id, ChatMessage.created_at >= start
        )
        if role:
            stmt = stmt.where(ChatMessage.role == role)
        result = await db.execute(stmt)
        return int(result.scalar_one() or 0)

    async def count_between(
        self, db: AsyncSession, user_id: str, start: datetime, end: datetime
    ) -> int:
        """统计时间窗口 [start, end) 内的消息条数（单日摘要卡片对话数）。"""
        result = await db.execute(
            select(func.count(ChatMessage.id)).where(
                ChatMessage.user_id == user_id,
                ChatMessage.created_at >= start,
                ChatMessage.created_at < end,
            )
        )
        return int(result.scalar_one() or 0)

    async def get_last_user_message(
        self, db: AsyncSession, user_id: str
    ) -> Optional[ChatMessage]:
        """查询用户最近一条主动发送的消息（用于连续未回复天数计算）。"""
        result = await db.execute(
            select(ChatMessage)
            .where(ChatMessage.user_id == user_id, ChatMessage.role == "user")
            .order_by(ChatMessage.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_recent_activity(
        self, db: AsyncSession, user_id: str, start: datetime, limit: int = 200
    ) -> List[datetime]:
        """查询 start 之后用户消息的发送时间（role=user，用于活跃时段统计）。"""
        result = await db.execute(
            select(ChatMessage.created_at)
            .where(
                ChatMessage.user_id == user_id,
                ChatMessage.role == "user",
                ChatMessage.created_at >= start,
            )
            .order_by(ChatMessage.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_user_contents(
        self,
        db: AsyncSession,
        user_id: str,
        start: datetime,
        end: datetime,
        limit: int = 50,
    ) -> List[str]:
        """查询时间窗口 [start, end) 内用户消息内容（role=user，按时间倒序截断）。

        用于渐变漂移周检测的消息窗口向量化。
        """
        result = await db.execute(
            select(ChatMessage.content)
            .where(
                ChatMessage.user_id == user_id,
                ChatMessage.role == "user",
                ChatMessage.created_at >= start,
                ChatMessage.created_at < end,
            )
            .order_by(ChatMessage.created_at.desc())
            .limit(limit)
        )
        return [c for c in result.scalars().all() if c]


chat_repository = ChatRepository()