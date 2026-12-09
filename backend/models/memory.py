"""
记忆表模型（长期记忆，含 pgvector）。

对应 P0-F02 长期记忆：信念演变追踪、渐变漂移、回归识别。
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import HALFVEC

from backend.database import Base


class Memory(Base):
    __tablename__ = "memories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    category: Mapped[str] = mapped_column(
        String(20), default="factual"
    )  # values | relationship | goal | preference | factual
    content: Mapped[str] = mapped_column(Text)
    # 记忆状态: current | superseded | reverted
    status: Mapped[str] = mapped_column(String(20), default="current")
    # 置信度 0.0 - 1.0
    conviction_score: Mapped[float] = mapped_column(Float, default=0.5)
    # 来源: self | others | hypothetical（旧数据 self_reflection/ai_inference/quoted_other 保持可读）
    source: Mapped[str] = mapped_column(String(20), default="self")
    # 生成留痕回链（O4）：AI 抽取的记忆指向 ai_generation_runs 那次调用；
    # 用户手写的记忆与模板直出的内容为空——空值即「这行不是 AI 写的」。
    generation_run_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True, index=True
    )
    # 向量嵌入（512 维 halfvec，DashScope text-embedding-v4；halfvec 存储/索引空间减半，Supabase 免费版性价比最优）
    embedding: Mapped[list[float] | None] = mapped_column(HALFVEC(512), nullable=True)
    # 渐变漂移分数
    drift_score: Mapped[float] = mapped_column(Float, default=0.0)
    # 情绪上下文
    emotion_context: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # 版本化字段
    superseded_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    superseded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reverted_from: Mapped[str | None] = mapped_column(String(36), nullable=True)
    transition_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 软删除标记（用户删除不物理删行，注销级联物理删除不受影响）
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    # Q6：只控制是否允许进入对话/主动模型上下文；false 不等于删除，仍可搜索/回看。
    inject_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Q5：自动抽取所依据的用户原话；手工/旧数据为 NULL，绝不用记忆正文冒充。
    source_message_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # 原话发生时间的冗余只读副本（通常等于 source chat_message.created_at）；
    # 权威消息仍在 chat_messages，删除传播时由读取层隐藏正文。
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Q10：归档只退出日常注入/列表默认视图，不删除；用户可恢复并搜索。
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Optimistic lifecycle version and incremental-sync cursor. Unknown validity
    # (NULL) is not interpreted as an expiry of historical rows.
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    predicate: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fact_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False, default="global", server_default="global")
    scope_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 结构化标签（§5.18 承诺回访：JSON 对象字符串，无新表原则）
    #   {"labels": ["commitment"], "commitment": {"kind": "habit"|"event",
    #    "follow_up_count": 0, "muted": false}}
    # 只记录不当场确认；回访调度状态（次数/负向退出）随该记忆一行，避免新表漂移。
    labels: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )