"""
Pydantic 数据模型定义。

定义 API 请求/响应的数据结构。
所有模型使用 Pydantic v2 语法。
"""
import re
from datetime import datetime, time
from typing import Optional, List, Literal, Dict, Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator, model_validator

from backend.config import settings
from backend.models.user import CONVERSATION_STYLES


# ═══ Chat (P0-F01) ═══

class ChatStreamRequest(BaseModel):
    """SSE 流式对话请求。"""
    content: str = Field(..., max_length=4000, description="用户输入内容")
    message_type: Literal["reply", "mood_checkin"] = Field("reply", description="消息类型")
    # 客户端本地消息 id（P2 #28）：离线补投与在线发送共用；缺省时服务端自己生成 uuid
    client_message_id: Optional[str] = Field(None, max_length=64, description="客户端本地消息 id")


class ChatMessageBatchItem(BaseModel):
    """一条待补投的用户消息（离线期间写在本地 SQLite 的那条）。"""
    client_message_id: str = Field(..., min_length=1, max_length=64)
    content: str = Field(..., min_length=1, max_length=4000)
    message_type: Literal["reply", "mood_checkin"] = "reply"
    # 用户写下这句话的时刻（离线时发生）；缺省按服务端当前时间
    created_at: Optional[datetime] = None


class ChatMessageBatchRequest(BaseModel):
    """离线消息补投（P2 #28）：按客户端 id 幂等，重复提交不会叠出第二条。"""
    messages: list[ChatMessageBatchItem] = Field(..., min_length=1, max_length=50)


class ChatHistoryResponse(BaseModel):
    """对话历史响应。"""
    id: str
    role: Literal["user", "ai"]
    content: str
    created_at: datetime


# ═══ Memory (P0-F02) ═══

class MemoryCreate(BaseModel):
    """记忆创建请求。"""
    content: str = Field(..., max_length=4000, description="记忆内容")
    category: Literal["values", "preference", "relationship", "goal", "factual"] = Field(
        "factual", description="记忆类别"
    )
    source: Literal["self", "others", "hypothetical"] = Field(
        "self", description="记忆来源"
    )
    conviction: float = Field(0.5, ge=0.0, le=1.0, description="信念强度")
    metadata: Optional[dict] = Field(None, description="记忆元数据")


class MemoryResponse(BaseModel):
    """记忆查询响应。"""
    id: str
    user_id: str
    content: str
    category: str
    status: str  # current | superseded | reverted
    source: str
    conviction: float
    created_at: datetime
    superseded_at: Optional[datetime] = None
    transition_reason: Optional[str] = None
    similarity: Optional[float] = None  # 语义搜索命中时的相似度
    # deprecated（Q3）：读取不再自动 revert，该键恒 false，仅为旧客户端/黄金契约保留。
    regressed: bool = False
    labels: Optional[List[str]] = None  # 结构化标签（§5.18：["commitment"]），无标签为 None
    inject_enabled: bool = True
    source_message_id: Optional[str] = None
    source_excerpt: Optional[str] = None
    occurred_at: Optional[datetime] = None
    archived_at: Optional[datetime] = None
    revision: int = 1
    predicate: Optional[str] = None
    fact_type: Optional[str] = None
    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None
    scope_type: str = "global"
    scope_id: Optional[str] = None


class MemoryChange(BaseModel):
    """Incremental sync row. Deleted rows carry only the tombstone fields."""

    id: str
    revision: int
    updated_at: datetime
    deleted: bool = False
    memory: Optional[MemoryResponse] = None


class MemoryChangePage(BaseModel):
    items: List[MemoryChange]
    next_cursor: Optional[str] = None
    has_more: bool = False
    full_refresh_required: bool = False


class MemoryValidityUpdate(BaseModel):
    """Set/clear validity and applicability without deleting the memory."""

    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None
    scope_type: str = "global"
    scope_id: Optional[str] = None


class MemoryUsageRequest(BaseModel):
    """停用/恢复记忆的对话注入资格；不删除用户数据。"""

    inject_enabled: bool


class MemoryArchiveRequest(BaseModel):
    """归档/恢复记忆；归档只影响默认列表与日常注入，不删除。"""

    archived: bool


class MemorySearchRequest(BaseModel):
    """语义搜索请求。"""
    query: str = Field(..., description="搜索查询")
    limit: int = Field(10, ge=1, le=100, description="返回结果数")
    include_superseded: bool = Field(False, description="是否包含已替代记忆")
    categories: Optional[List[str]] = Field(None, description="类别精确过滤（任一命中）")
    since: Optional[datetime] = Field(None, description="发生时间下界（含）")
    until: Optional[datetime] = Field(None, description="发生时间上界（不含）")
    person: Optional[str] = Field(None, max_length=100, description="人名词面过滤")
    include_archived: bool = Field(True, description="公共搜索默认包含归档；注入路径始终排除")


class MemoryVersionRequest(BaseModel):
    """记忆版本化请求。"""
    memory_id: str = Field(..., description="原记忆 ID")
    transition_type: Literal["gradual", "sudden", "revert"] = Field(..., description="转变类型")
    reason: Optional[str] = Field(None, description="转变原因")
    emotion_context: Optional[dict] = Field(None, description="情绪上下文")
    new_content: Optional[str] = Field(None, description="演变后的新信念内容（gradual/sudden）；缺省沿用原内容")


# ═══ Mood Check-in (P0-F03) ═══

class MoodCheckinRequest(BaseModel):
    """情绪签到请求。"""
    emoji: str = Field(..., description="表情符号: 😊😌😰😢😡😴")
    note: Optional[str] = Field(None, max_length=1000, description="可选文字备注")


class BedtimeStepRequest(BaseModel):
    """睡前复盘逐步提交请求（PRD §5.16 S1）。"""
    step: int = Field(..., ge=1, le=3, description="步骤: 1=今天的一句话 2=值得记下的 3=留给明天")
    text: Optional[str] = Field(None, max_length=1000, description="用户输入（step1 一句话，可空=跳过）")


class MoodCheckinResponse(BaseModel):
    """情绪签到响应。"""
    id: str
    mood_emoji: str
    mood_label: str
    ai_interpretation: str
    streak_updated: int
    created_at: datetime
    # 深度解读（连续 3 天同情绪 / 连续 2 天负面时由 LLM 生成；未触发或生成失败为 None）
    deep_interpretation: Optional[str] = None
    # 关系等级晋升负载（PRD P0-F05：升级当次签到返回，含新解锁能力；未升级为 None）
    level_up: Optional[dict] = None


class MoodHistoryResponse(BaseModel):
    """签到历史响应。"""
    checkins: List[MoodCheckinResponse]


class MoodTrendResponse(BaseModel):
    """情绪趋势响应。"""
    labels: List[str]  # 日期标签
    values: List[int]  # 情绪值（1-5）
    summary: str       # 趋势总结


# ═══ Mood Analysis (KG-28 三层次情绪分析) ═══

# 三档深度。`depth` 只控制**上下文窗口、输出结构与 token 上限**，不控制人格——
# 方案 §6.2.2 明写「同一个 AI、同一套数据，不做三个人格」，
# 所以这里是一个枚举而不是三个端点/三个 system prompt 人设。
MoodAnalysisDepth = Literal["light", "explore", "deep"]
MoodSafetyStatus = Literal["ok", "degraded", "crisis"]


class MoodAnalysisRequest(BaseModel):
    """三层次分析请求。

    刻意**没有** `checkin_id`：这个入口分析的是「你今天的签到」，接受任意 id 就得
    做归属校验 + 换一套证据窗口，而前端永远只传今天。留一个用不上的字段等于
    给契约加一条没人验证的入参（方案 §6.2.1 的这条字段按此作废，见结案文档勘误）。
    """
    depth: MoodAnalysisDepth = Field("light", description="轻松/探索/深潜")
    focus: Optional[str] = Field(
        None, max_length=200, description="可选：想让分析聚焦的那句话（≤200 字符）"
    )
    request_id: Optional[str] = Field(
        None, max_length=64, description="客户端幂等键（10 分钟窗口内同键返回同一结果）"
    )


class MoodAnalysisEvidence(BaseModel):
    """一条证据：逐字命中用户原文的引用。

    `source_type` 两格：`memory`（记忆行）与 `reflection`（成长记录里 record_type=reflection
    那类，即用户保存下来的反思）。没有 `mood_checkin` 这一格是**数据形状决定的**：
    `mood_checkins` 表没有备注列（用户签到的那句话其实沉淀成了一条 preference 记忆），
    所以签到行本身能提供的只有 emoji，而 emoji 不是可以逐字引用的原话。
    """
    source_type: Literal["memory", "reflection"]
    source_id: str
    excerpt: str = Field(..., description="命中所在的整段用户原文（≤500 字符）")
    occurred_at: datetime


class MoodAnalysisPattern(BaseModel):
    """一个「可能的模式」。措辞是候选，不是结论。"""
    description: str
    confidence: float = Field(..., ge=0, le=1)


class MoodAnalysisNextStep(BaseModel):
    text: str
    action: Literal["reflect", "checkin", "goal", "none"]


class MoodAnalysisQuota(BaseModel):
    """本池当日用量（含刚刚这一次）。"""
    used: int
    limit: int


class MoodAnalysisResponse(BaseModel):
    """三层次分析响应。

    `safety_status="degraded"` 时 `pattern` 恒为 None、`summary` 来自确定性模板——
    引用没过逐字校验就不给解释，这是这个功能唯一对外承诺的那一条（§6.2.3 第 5 步）。
    """
    analysis_id: str
    depth: MoodAnalysisDepth
    created_at: datetime
    summary: str
    pattern: Optional[MoodAnalysisPattern] = None
    alternatives: List[str] = Field(default_factory=list)
    evidence: List[MoodAnalysisEvidence] = Field(default_factory=list)
    next_step: Optional[MoodAnalysisNextStep] = None
    safety_status: MoodSafetyStatus
    # 本次产出对应的 ai_generation_runs 留痕行；被闸门丢弃/调用异常时为 None
    generation_run_id: Optional[str] = None
    # 危机出口**不带**这一格（used=0/limit=0 那种占位会被前端渲染成「今天还能分析 0 次」，
    # 而正在说想伤害自己的人不该先读到一个计数器）。
    quota: Optional[MoodAnalysisQuota] = None


# ═══ Growth Dashboard (P0-F07) ═══

class GrowthMetrics(BaseModel):
    """成长指标。"""
    emotion: str           # emoji
    emotion_change: float  # 变化百分比
    social: str
    social_change: str
    confidence: str
    confidence_change: str
    stress: str
    stress_change: float
    curiosity: str
    curiosity_change: str
    goals: str
    goals_change: str


class MilestoneItem(BaseModel):
    """里程碑徽章（PRD P0-F05：连续 7/30/100/365 天）。"""
    milestone_type: str        # streak_7 | streak_30 | streak_100 | streak_365
    days: int                  # 达成所需连续天数
    name: Optional[str] = None  # 徽章名称（按请求语言本地化，如 一周坚持 / 7-Day Streak）
    achieved: bool
    achieved_at: Optional[datetime] = None


class GrowthFeatures(BaseModel):
    """服务端开关快照（KG-28 方案 §6.2.5）——前端按它决定入口渲不渲染。

    刻意**只有**这一个键：方案里并列写的 `insight_pipeline_enabled` 在 backend/config.py
    里没有对应的 settings 字段、也没有任何消费者，加进去等于发一条恒为 false、
    前端却要永远背着它的分支。开关真落地时再加。

    为什么不单开 `GET /app-config`（方案 §4 的那条）：这是一次 feature-flag 读取，
    却要在契约登记表上多占一行、多一条端点、多一轮 N8 切流判定。dashboard 本来每次进
    首页都要拉，搭这趟车不加一次网络往返。
    """
    mood_analysis_depths: bool = False


class GrowthDashboardResponse(BaseModel):
    """成长仪表盘响应。"""
    date: str
    greeting: str
    streak_count: int
    relationship_level: str
    level_label: str           # 初识 L1 | 知己 L2 | ...
    level_progress: float      # 0.0-1.0
    chat_count: int
    today_mood: Optional[str]
    growth_metrics: GrowthMetrics
    mood_timeline: List[str]   # 14 天热力图颜色
    weekly_insight: Optional[str]
    yesterday_record: Optional[str]
    mbti_type: Optional[str] = None   # 性格画像入口展示
    milestones: List[MilestoneItem] = []   # 里程碑徽章（含未达成占位）
    streak_freeze_count: int = 0           # 剩余 Streak 冻结券
    is_pro: bool = False                   # 洞察分级呈现（§5.20）：免费态模糊 + 解锁角标
    # 旧缓存兜底：客户端把整个 dashboard 存在 app_settings@dashboard_cache，
    # 升级后第一次读到的旧对象没有这一格 ⇒ 缺省必须是「功能关」。
    features: GrowthFeatures = Field(default_factory=GrowthFeatures)


class WeeklyInsightResponse(BaseModel):
    """本周洞察响应。"""
    level: str                 # L2 Pattern
    content: Optional[str]     # 无已生成周报时为 None（GET 只读，不触发生成）
    period: str                # 本周日期范围
    related_memory_ids: Optional[List[str]] = None  # 周报引用的记忆 ID（前端回链证据）


# ═══ Reflection Card (P0-F04) ═══

class ReflectionGenerateRequest(BaseModel):
    """Reflection 草稿生成请求。"""
    context: Optional[str] = Field(None, description="可选补充上下文")


class ReflectionCreate(BaseModel):
    """保存 Reflection 请求。"""
    content: str = Field(..., max_length=4000, description="Reflection 内容")
    related_memory_ids: Optional[List[str]] = Field(None, description="关联的记忆 ID 列表（来自草稿）")
    # KG-26 溯源：从提示库选的提示要能指回具体哪一条、哪个库版本。
    # 三个字段同时存在才叫「由提示产生」，所以 prompt_id 与 prompt_version 必须成对给出。
    prompt_id: Optional[str] = Field(None, description="提示库条目 id（rp-001…）")
    prompt_version: Optional[str] = Field(None, description="提示库版本；与当前库版本不一致返回 40001")
    source: Literal["manual", "prompt", "draft", "mood_analysis"] = Field(
        "manual", description="这条反思是怎么产生的"
    )

    @field_validator("content")
    @classmethod
    def _content_not_blank(cls, value: str) -> str:
        """空白正文不入反思表（KG-26 的空内容闸）。

        只有空格的 `content` 过得了 `max_length`，却会真的写出一条成长记录——
        它会进 `/growth/timeline` 的计数、进周报的「你写了 N 条」，
        而用户回看时看到的是空。RequestValidationError 统一包成 40001。
        """
        if not value.strip():
            raise ValueError("反思内容不能为空（只有空格也算空）")
        return value


class ReflectionResponse(BaseModel):
    """Reflection 响应。

    形状与 Go 的 `reflectionPayload` 逐字对齐（N8 批 5 的字节对账闸
    `test_reflections_falsy_split_exact_type_and_limit_match_go` 钉这一格）。
    KG-26 的提示溯源**只进写侧**（`ReflectionCreate` 三字段 → `growth_records.metadata_json`），
    不在这里加格：`reflections` 是「键先行、path 不上刀」的待切流域，Python 单方面加字段
    等于给下一刀留一个「Go 没有这两格」的静默降级。要在时间线上读出提示，
    得 Go 侧同批改 `metadata_json` 解析＋重录字节夹具，那是另一票。
    """
    id: str
    content: str
    related_memory_ids: Optional[List[str]] = None
    created_at: datetime


class ReflectionDraftResponse(BaseModel):
    """Reflection 草稿响应。"""
    draft: str
    related_memory_ids: Optional[List[str]] = None


# ═══ Personality (P0-F05) ═══

class PersonalityProfileResponse(BaseModel):
    """性格画像响应。"""
    id: str
    mbti_type: Optional[str]       # INTP 等
    mbti_label: Optional[str]      # 逻辑学家
    observations: List[str]
    unique_traits: Optional[str]
    version: int
    refresh_quota_remaining: int
    cold_start_progress: Optional[float]  # 0.0-1.0, 冷启动进度
    cold_start_stage: Optional[int]       # 阶段下标 0-4（破冰|观察|探索|揭示|运用），前端按下标高亮，避免多语言文案比较
    enneagram_type: Optional[str] = None  # 九型人格编号（1-9，用户主动输入）
    created_at: datetime


class PersonalityRefreshResponse(BaseModel):
    """性格画像刷新响应。"""
    success: bool
    profile: Optional[PersonalityProfileResponse]
    message: str


# ── 对话式评估（PRD P0-F06：8 题问答）──

class AssessmentQuestion(BaseModel):
    """评估题目（按用户语言下发）。"""
    index: int                 # 0 起
    total: int                 # 总题数
    dimension: str             # EI | SN | TF | JP
    text: str
    options: Dict[str, str]    # {"a": ..., "b": ..., "neutral": ...}


class AssessmentStateResponse(BaseModel):
    """评估状态响应。"""
    status: str                # not_started | in_progress | completed
    current_index: int         # 下一题下标（= 已答题数）
    total: int
    question: Optional[AssessmentQuestion] = None


class AssessmentAnswerRequest(BaseModel):
    """评估答题请求：快捷选项（option）或自由输入（answer）二选一。"""
    option: Optional[Literal["a", "b", "neutral"]] = None
    answer: Optional[str] = None

    @model_validator(mode="after")
    def _require_option_or_answer(self):
        if not self.option and not (self.answer and self.answer.strip()):
            raise ValueError("option 与 answer 至少提供一个")
        return self


class AssessmentAnswerResponse(BaseModel):
    """评估答题响应。"""
    completed: bool
    next_question: Optional[AssessmentQuestion] = None
    profile: Optional[PersonalityProfileResponse] = None  # 完成时返回生成的画像
    message: str = ""


class ComboReportResponse(BaseModel):
    """Pro 组合报告响应（16 型人格 × 九型交叉解读）。"""
    content: str
    cached: bool               # 本月已生成过则命中缓存
    generated_at: datetime
    personality_type: Optional[str] = None
    enneagram_type: Optional[str] = None


# ── 九型人格渐进式评估（PRD P1-F03：36 题，可跨会话断点续答）──

class EnneagramQuestion(BaseModel):
    """九型评估题目（按用户语言下发；不暴露题目归属类型，防刷分）。"""
    index: int                 # 0 起
    total: int                 # 总题数（36）
    text: str
    options: Dict[str, str]    # {"a": 符合我, "b": 不符合我, "neutral": 不确定}


class EnneagramResultResponse(BaseModel):
    """九型评估结果（完成时 / 查询状态且已有类型时返回）。"""
    enneagram_type: str        # 1-9
    type_label: str            # 按用户语言的类型名（如 探索者 / Investigator）
    combo_name: Optional[str] = None   # MBTI×九型组合名（有 16 型画像且命中关联表时）
    combo_mbti: Optional[str] = None   # 组合对应的 16 型类型


class EnneagramStateResponse(BaseModel):
    """九型评估状态响应。"""
    status: str                # not_started | in_progress | completed
    current_index: int         # 下一题下标（= 已答题数）
    total: int
    question: Optional[EnneagramQuestion] = None
    result: Optional[EnneagramResultResponse] = None


class EnneagramAnswerResponse(BaseModel):
    """九型评估答题响应。"""
    completed: bool
    next_question: Optional[EnneagramQuestion] = None
    result: Optional[EnneagramResultResponse] = None  # 完成时返回
    message: str = ""


# ═══ User (P0-F04) ═══

class UserProfileResponse(BaseModel):
    """用户信息响应。"""
    id: str
    name: Optional[str]
    username: Optional[str] = None  # 登录用户名（账号安全页展示）
    mbti_type: Optional[str]
    language: Optional[str] = None
    streak_count: int
    relationship_level: str
    chat_count: int
    tier: str  # free | pro | pro_plus
    daily_quota_used: int
    daily_quota_total: int
    ai_consent: bool = False  # AI 数据共享同意状态（合规 5.1.2(i)）
    # 匿名行为分析同意（GDPR/5.1.2(i) 的独立一项）：与 ai_consent 各管一件事，
    # 只回 ai_consent 会让「数据共享」这一行把两件事说成一件事，用户也无从撤回分析。
    analytics_consent: bool = False
    streak_freeze_count: int = 0  # 剩余 Streak 冻结券（PRD P0-F05）
    push_time: Optional[str] = None  # 主动消息时间 HH:MM（None 时后端按 09:00 调度）
    conversation_style: str = "warm"  # AI 对话风格（P1-F04）：warm | rational | philosophical
    # 推送频率（U3-a）：cron_service.py:445-447 早已按这三档分流，但响应里一直没有回显
    # ⇒ 前端 PATCH 写得进、读不出，设置界面无法显示当前档，重进页面就显示默认值。
    # 追加在末尾是为了不打动上面已有字段的序列化顺序（切流面两侧逐字比的是字节序）。
    push_frequency: Literal["daily", "important", "off"] = "daily"
    # 推送总开关（批 2 D-G6）：cron_service.py:445/534/583/677/849/897 与 journey_service.py:339
    # 七处早就在读这一列，但响应里从来没回显过 ⇒ 与上面 push_frequency 同一形状的病：
    # PATCH 写得进、读不出，界面无法显示开关的真实位置，用户只能盲设。
    # 同样追加在末尾，不打动上面已有字段的序列化顺序。
    push_enabled: bool = False
    # 免打扰时段（T5-02）：两列为 NULL 即关闭。追加在末尾同样是为了不打动已有字段的
    # 序列化顺序（切流面逐字比字节序）；GET 不回显就等于「PATCH 写得进、读不出」，
    # 与上面 push_frequency / push_enabled 两处同一个病，这里一次补齐。
    quiet_start: Optional[str] = None
    quiet_end: Optional[str] = None
    # 主用性格框架（mbti | enneagram）：前端「选择框架」原先只改本地 state，刷新即回默认；
    # 列落库后这里回显，重进页面才不会把用户的选择丢掉。追加在末尾，不打动上面字段顺序。
    primary_framework: Optional[Literal["mbti", "enneagram"]] = None


class AIConsentUpdate(BaseModel):
    """AI 数据共享同意更新（5.1.2(i)：用户可随时同意/撤回）。"""
    consent: bool


class ConsentUpdate(BaseModel):
    """单项同意表态（T5-01，Baseline §14.2）。

    `purpose` 用裸 str 而不是 Literal：合法集合只有一处定义（models/consent.py 的
    ConsentPurpose），写第二份枚举到本文件就是造第二个真源，由 service 层按枚举校验。
    """
    purpose: str = Field(..., description="用途键：core_service | ai_processing | proactive_push | analytics | data_export | model_training")
    granted: bool = Field(..., description="true=授予（刷新 granted_at、清 revoked_at）；false=撤回")
    version: Optional[str] = Field(None, description="表态所依据的文案版本，缺省为当前版本")


class ExportRequest(BaseModel):
    """通用数据导出申请（T1-01，Baseline §2.2-6「带走」）。

    `scope` 用裸 str＋可选：合法集合在服务层按 `EXPORT_SCOPES` 校验（与 ConsentUpdate
    同一口径，避免第二份枚举）。省略即 `all`，所以老客户端不发体也能申请——本批不新增
    必填字段，契约面是纯加法。
    """
    scope: Optional[str] = Field(None, description="导出范围，当前只有 all")


class UserSettingsUpdate(BaseModel):
    """用户设置更新请求。"""
    name: Optional[str] = None
    chat_style: Optional[str] = None
    push_time: Optional[str] = None   # HH:MM 格式
    timezone: Optional[str] = None    # IANA 时区名（如 Asia/Shanghai），禁止 "UTC+8" 偏移格式
    language: Optional[str] = None    # 15 种语言码之一
    push_frequency: Optional[Literal["daily", "important", "off"]] = None  # 推送频率
    push_enabled: Optional[bool] = None  # 推送总开关
    mbti_type: Optional[str] = None  # 引导流程中用户已知的 MBTI 类型（P1-F05）
    conversation_style: Optional[str] = None  # AI 对话风格（P1-F04）：warm | rational | philosophical
    enneagram_type: Optional[str] = None  # 九型人格编号 1-9（P0-F06：用户主动输入）
    # ── 免打扰时段（T5-02）──
    # 起止都是用户本地 HH:MM；两列任一为 NULL 即关闭（in_quiet_hours 的口径）。
    # 关闭必须能表达：本文件的 Optional 语义是「未提供」而不是「置空」，所以关这一档
    # 走 quiet_hours_enabled=false（service 把两列一起写 NULL），不靠传 null 蒙混。
    quiet_start: Optional[str] = None
    quiet_end: Optional[str] = None
    quiet_hours_enabled: Optional[bool] = None
    # 主用性格框架（mbti | enneagram）；非法值由 Literal 直接挡在 422，不进库
    primary_framework: Optional[Literal["mbti", "enneagram"]] = None

    @field_validator("enneagram_type")
    @classmethod
    def _validate_enneagram(cls, v: Optional[str]) -> Optional[str]:
        """校验九型人格编号为 1-9。"""
        if v is None:
            return v
        if v not in {str(n) for n in range(1, 10)}:
            raise ValueError(f"enneagram_type 必须为 1-9: {v}")
        return v

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, v: Optional[str]) -> Optional[str]:
        """校验 IANA 时区名（对应错误码 INVALID_TIMEZONE 40004）。"""
        if v is None:
            return v
        try:
            ZoneInfo(v)
        except Exception:
            raise ValueError(f"无效的 IANA 时区名: {v}")
        return v

    @field_validator("language")
    @classmethod
    def _validate_language(cls, v: Optional[str]) -> Optional[str]:
        """校验语言码在 15 种支持语言集合内（对应错误码 INVALID_LANGUAGE 40003）。"""
        if v is None:
            return v
        if v not in settings.supported_languages:
            raise ValueError(f"不支持的语言码: {v}")
        return v

    @field_validator("conversation_style")
    @classmethod
    def _validate_conversation_style(cls, v: Optional[str]) -> Optional[str]:
        """校验对话风格枚举（P1-F04；非法值 400，与 language 校验同路径）。"""
        if v is None:
            return v
        if v not in CONVERSATION_STYLES:
            raise ValueError(f"不支持的对话风格: {v}")
        return v

    @field_validator("push_time")
    @classmethod
    def _validate_push_time(cls, v: Optional[str]) -> Optional[str]:
        """校验 HH:MM 格式且时分合法。"""
        if v is None:
            return v
        if not re.fullmatch(r"\d{2}:\d{2}", v):
            raise ValueError(f"push_time 必须为 HH:MM 格式: {v}")
        hour, minute = int(v[:2]), int(v[3:])
        if hour > 23 or minute > 59:
            raise ValueError(f"push_time 时分越界: {v}")
        return v

    @field_validator("quiet_start", "quiet_end")
    @classmethod
    def _validate_quiet_moment(cls, v: Optional[str]) -> Optional[str]:
        """免打扰起止时刻：HH:MM 且时分合法（口径同 push_time）。"""
        if v is None:
            return v
        if not re.fullmatch(r"\d{2}:\d{2}", v):
            raise ValueError(f"免打扰时刻必须为 HH:MM 格式: {v}")
        hour, minute = int(v[:2]), int(v[3:])
        if hour > 23 or minute > 59:
            raise ValueError(f"免打扰时刻时分越界: {v}")
        return v

    @model_validator(mode="after")
    def _validate_quiet_window(self) -> "UserSettingsUpdate":
        """窗口自身的两条硬规则（T5-02）：start≠end；开启时起止必须齐。

        start==end 会让窗口退化成「全天」或「全不」——取决于实现，这种歧义值不能进库。
        跨零点（22:00–08:00）是合法输入，不在这里拒绝。
        """
        if self.quiet_start is not None and self.quiet_end is not None:
            if self.quiet_start == self.quiet_end:
                raise ValueError("免打扰起止时刻不能相同（窗口会退化成全天或全不）")
        if self.quiet_hours_enabled and (self.quiet_start is None or self.quiet_end is None):
            raise ValueError("开启免打扰必须同时提供 quiet_start 与 quiet_end")
        return self


class PushTokenRequest(BaseModel):
    """推送 Token 注册请求。"""
    token: str = Field(..., description="设备推送 Token")
    platform: Literal["ios", "android"] = Field(..., description="平台")


# ═══ Discovery (P0-F10) ═══

class DailyDiscoveryResponse(BaseModel):
    """每日发现响应。"""
    has_discovery: bool
    content: Optional[str]           # 发现内容
    comparison_type: Optional[str]   # 对比类型
    priority: Optional[str] = None   # 价值分级：high | medium | low（P0-F10 融入主动消息）
    generated_at: datetime


# ═══ IAP ═══

class ReceiptVerifyRequest(BaseModel):
    """收据校验请求。"""
    receipt_data: str = Field(..., description="Base64 编码的收据")
    product_id: str = Field(..., description="产品 ID")
    is_sandbox: bool = Field(False, description="是否 Sandbox 环境")


class LifeArchiveEntitlement(BaseModel):
    """一笔 Life Archive 一次性买断权益（M6，与订阅 tier 无关）。"""
    product_id: str
    scope: Literal["1y", "all", "legacy"]
    transaction_id: str
    purchase_date: Optional[datetime] = None
    environment: Optional[str] = None


class ReceiptVerifyResponse(BaseModel):
    """收据校验响应。"""
    valid: bool
    # 收据内交易类型：subscription（自动续期订阅）| entitlement（一次性买断）。
    # 买断响应必须显式区分，否则前端会把"买了 Life Archive"渲染成"订阅已生效"。
    kind: Literal["subscription", "entitlement"] = "subscription"
    tier: Optional[str] = None       # free | pro | pro_plus（买断时保持用户当前订阅档位）
    expires_at: Optional[datetime] = None
    is_trial: bool = False           # 是否免费试用中（P1-F02 §4）
    product_id: Optional[str] = None
    scope: Optional[Literal["1y", "all", "legacy"]] = None  # 买断最高档
    entitlements: List[LifeArchiveEntitlement] = []
    message: str


class SubscriptionStatusResponse(BaseModel):
    """订阅状态响应。"""
    tier: str
    is_active: bool
    expires_at: Optional[datetime]
    product_id: Optional[str]
    auto_renew: bool
    is_trial: bool = False           # 是否免费试用中（到期前 24h 推送提醒）


class EntitlementsResponse(BaseModel):
    """Life Archive 买断权益查询响应（P0-2 / M6）。"""
    entitlements: List[LifeArchiveEntitlement] = []
    owned_scopes: List[Literal["1y", "all", "legacy"]] = []
    best_scope: Optional[Literal["1y", "all", "legacy"]] = None


class LifeArchiveExportRequest(BaseModel):
    """Life Archive 导出请求。

    scope 只放宽导出窗口，不放宽授权：持有 legacy 可导出 all/1y（向下兼容），
    只持有 1y 不能导出 all。
    """
    scope: Literal["1y", "all", "legacy"] = Field("all", description="导出档位")
    language: str = Field("en", max_length=10, description="语言")
    regenerate: bool = Field(False, description="忽略缓存重新生成（同档位同周期幂等）")


# ═══ Onboarding 性格初读卡 (P1-B01 / 架构方案 §二 M1) ═══

class FirstReadAnswer(BaseModel):
    """单道快问的答案（q = 题目 id，option = 选项 id）。

    选项 id 与前端 OnboardingScreen 的 QUICK_QUESTIONS 对齐（模板库在后端
    `backend/data/first_read/{zh,en}.json`）；后端只认模板内已有的 id/文案，
    未知项在 first_read_service 里跳过并回退 filler。
    """
    q: str = Field(..., max_length=30, description="题目 id：conflict / uncertainty / night")
    option: str = Field(..., max_length=40, description="选项 id")


class FirstReadRequest(BaseModel):
    """初读卡生成请求（幂等 upsert，重复提交以最后一次为准）。"""
    answers: List[FirstReadAnswer] = Field(default_factory=list, max_length=10)
    persona_type: Optional[str] = Field(
        None, description="引导期自选性格类型（16 型；D 级标签，仅描述用户自己）"
    )
    language: str = Field("en", max_length=10, description="生成语言（落库后按此复现）")

    @field_validator("persona_type")
    @classmethod
    def _normalize_persona(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        upper = v.strip().upper()
        if not re.fullmatch(r"[A-Z]{4}", upper):
            raise ValueError(f"非法的性格类型: {v}")
        return upper


class FirstReadResponse(BaseModel):
    """初读卡响应（card_payload 供前端渲染与分享复用）。"""
    assertions: List[str]
    summary: str = ""
    closer: str = ""
    card_payload: Dict = Field(default_factory=dict)


class MemoryCardRequest(BaseModel):
    """记忆卡分享（M4）：只接记忆 id，正文取该条原话；归属由 repository 强制。"""
    memory_id: str = Field(..., max_length=36)


class QuoteCardRequest(BaseModel):
    """金句卡分享（KG-30）：只接「来源是哪一条」，正文一律服务端取。

    前端**不许**把要分享的句子传上来：那样这个端点就成了一张任意文本 → 品牌 PDF
    （带水印、二维码、短链）的生成器，而它对外承诺的是「这是你自己写的话」。
    id 取不到／不是本人／是 AI 抽取的，都在服务端拒（见 `share_service` 的判据）。
    """
    source_type: Literal["memory", "reflection"] = Field(
        ..., description="原话来自记忆还是反思；AI 产出类型不在允许集合内"
    )
    source_id: str = Field(..., max_length=36, description="来源记录 id")


class JourneyAckRequest(BaseModel):
    """剧本事件已读回执（红点消费；非本人事件按 40402 处理）。"""
    event_id: str = Field(..., max_length=36)


# ═══ Auth ═══

_EMAIL_RE = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
_USERNAME_RE = r"^[A-Za-z0-9_.-]+$"


def _validate_supported_language(v: str) -> str:
    """校验语言码在支持集合内（对应错误码 INVALID_LANGUAGE 40003）。

    与 UserSettingsUpdate._validate_language 共用 settings.supported_languages，
    供注册/发码/验证码登录/Apple 登录/忘记密码等认证入口请求的 language 字段复用。
    """
    if v not in settings.supported_languages:
        raise ValueError(f"不支持的语言码: {v}")
    return v


class RegisterRequest(BaseModel):
    """邮箱 + 用户名 + 密码注册。

    ref：分享链接带来的推荐码（M4 安装归因）；格式非法在 auth_service
    侧静默丢弃，不在这里 422——归因丢了不该挡住注册。
    """
    email: str = Field(..., pattern=_EMAIL_RE, max_length=255)
    username: str = Field(..., min_length=3, max_length=50, pattern=_USERNAME_RE)
    password: str = Field(..., min_length=8, max_length=128)
    language: str = "en"
    ref: Optional[str] = Field(None, max_length=16, description="分享推荐码（M4）")

    @field_validator("language")
    @classmethod
    def _validate_language(cls, v: str) -> str:
        return _validate_supported_language(v)


class LoginRequest(BaseModel):
    """用户名/邮箱 + 密码登录。"""
    identifier: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=1)


class SendCodeRequest(BaseModel):
    """发送邮箱验证码。purpose: register|login|reset。"""
    email: str = Field(..., pattern=_EMAIL_RE, max_length=255)
    purpose: Literal["register", "login", "reset"]
    language: str = "en"

    @field_validator("language")
    @classmethod
    def _validate_language(cls, v: str) -> str:
        return _validate_supported_language(v)


class LoginCodeRequest(BaseModel):
    """邮箱验证码登录（未注册自动建账号）。

    ref：仅首次自动建账号时作为安装归因落库，已注册用户忽略。
    """
    email: str = Field(..., pattern=_EMAIL_RE, max_length=255)
    code: str = Field(..., min_length=4, max_length=8)
    language: str = "en"
    ref: Optional[str] = Field(None, max_length=16, description="分享推荐码（M4）")

    @field_validator("language")
    @classmethod
    def _validate_language(cls, v: str) -> str:
        return _validate_supported_language(v)


class AppleLoginRequest(BaseModel):
    """Apple 登录（Sign in with Apple）。

    ref：仅首次登录建账号时作为安装归因落库，已注册用户忽略。
    """
    identity_token: str = Field(..., min_length=1)
    auth_code: Optional[str] = None
    language: str = "en"
    ref: Optional[str] = Field(None, max_length=16, description="分享推荐码（M4）")

    @field_validator("language")
    @classmethod
    def _validate_language(cls, v: str) -> str:
        return _validate_supported_language(v)


class RefreshRequest(BaseModel):
    """刷新 token。"""
    refresh_token: str = Field(..., min_length=1)


class ForgotPasswordRequest(BaseModel):
    """忘记密码（发重置验证码；防枚举，统一返回成功）。"""
    email: str = Field(..., pattern=_EMAIL_RE, max_length=255)
    language: str = "en"

    @field_validator("language")
    @classmethod
    def _validate_language(cls, v: str) -> str:
        return _validate_supported_language(v)


class ResetPasswordRequest(BaseModel):
    """重置密码（验证码 + 新密码）。"""
    email: str = Field(..., pattern=_EMAIL_RE, max_length=255)
    code: str = Field(..., min_length=4, max_length=8)
    new_password: str = Field(..., min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    """修改密码（旧 + 新；改密后吊销全部 refresh，强制重新登录）。"""
    old_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8, max_length=128)


class UpdateUsernameRequest(BaseModel):
    """修改用户名。"""
    username: str = Field(..., min_length=3, max_length=50, pattern=_USERNAME_RE)


class AuthUserResponse(BaseModel):
    """认证返回的用户摘要。"""
    id: str
    email: Optional[str] = None
    username: Optional[str] = None
    name: Optional[str] = None
    tier: str = "free"
    email_verified: bool = False


class AuthResponse(BaseModel):
    """登录/注册/刷新成功响应。"""
    access_token: str
    refresh_token: str
    user: AuthUserResponse


# ═══ Analytics (PostHog 中继) ═══

class AnalyticsEvent(BaseModel):
    """前端上报的单条分析事件。

    - event: 事件名（如 screen_view / checkin / chat_sent）
    - properties: 行为属性（后端按白名单匿名化，剔除内容字段）
    - occurred_at: 真实发生时间（UTC，离线延迟事件用此时间保证口径准确）
    - event_id: 客户端生成的稳定幂等键（T7-02）。不传＝旧客户端，响应保持
      `{relayed, dropped}` 的旧形状；任一条带了它，整批走逐事件确认形状。
      类型刻意是 Any：非法值由服务层按「永久拒绝」逐条回报，而不是让 Pydantic
      把整批打成 422——两种库（Python/Go）对 422 体逐字对齐的代价远大于收益。
    """
    event: str
    properties: Optional[Dict] = None
    occurred_at: datetime
    event_id: Any = None


class AnalyticsBatchRequest(BaseModel):
    """前端本地 analytics_events 队列批量上报请求。"""
    events: List[AnalyticsEvent] = Field(..., max_length=100)


