/**
 * ClosenAI TypeScript 类型定义。
 *
 * 与后端 backend/models/schemas.py 保持同步。
 */

// ═══ Chat ═══

export interface ChatStreamRequest {
  content: string;
  message_type: 'reply' | 'mood_checkin';
  // 客户端本地消息 id（P2 #28）：服务端按它幂等，离线补投与在线流落到同一行
  client_message_id?: string;
}

/** 离线补投的单条消息（与后端 ChatMessageBatchItem 对齐）。 */
export interface ChatMessageBatchItem {
  client_message_id: string;
  content: string;
  message_type?: 'reply' | 'mood_checkin';
  created_at?: string;
}

// 正文复述了用户原话时随消息附带的引用依据（PRD §5.19.3 全局规范）
export interface MemoryRef {
  memory_id: string;
  created_at?: string | null;
  excerpt: string;
}

export interface ChatHistoryItem {
  id: string;
  role: 'user' | 'ai';
  content: string;
  is_ai_generated?: boolean;
  // proactive 标记主动消息（服务端 cron 生成），前端据此同步进本地 ai_messages 表
  message_type?: string | null;
  created_at: string;
  memory_refs?: MemoryRef[];
  /**
   * 本轮真正进入 prompt 的记忆。null＝旧行无法得知；[]＝本轮没有注入。
   * 它与 memory_refs（正文逐字引用依据）是两件事，不能合并。
   */
  context_memories?: MemoryRef[] | null;
  // 客户端本地 id（P2 #28）：本地缓存行与远端行靠它认成同一条
  client_message_id?: string | null;
}

export interface ChatDonePayload {
  assistant_message_id?: string | null;
}

export interface SSEEvent extends ChatDonePayload {
  type: 'token' | 'memory_context' | 'done' | 'error';
  content?: string;
  memories?: Memory[];
  message?: string;
  code?: number;
}

/** 同意台账（P2 #29）：六用途 × 文案版本 × 授予/撤回时刻。 */
export interface ConsentLedgerItem {
  purpose: string;
  version: string;
  granted: boolean;
  granted_at: string | null;
  revoked_at: string | null;
}

export interface ConsentLedger {
  version: string;
  purposes: string[];
  items: ConsentLedgerItem[];
}

export interface ConsentPurposeReceipt extends ConsentLedgerItem {
  posthog_erased?: boolean;
}

// ═══ Journey（P1-B02 第一周剧本，PRD §5.19.3）═══

export interface JourneyEventPayload {
  kind?: string;
  day_no?: number;
  language?: string;
  title?: string | null;
  body?: string;
  stats?: Record<string, unknown>;
  quotes?: { memory_id: string; text: string; date: string }[];
  evidence?: Record<string, unknown>;
  reward_key?: string | null;
  message_id?: string;
}

export interface JourneyEvent {
  id: string;
  day_no: number;
  event_kind: string;
  status: 'pending' | 'sent' | 'seen' | 'skipped';
  scheduled_at: string;
  sent_at?: string | null;
  acknowledged: boolean;
  payload: JourneyEventPayload;
  memory_refs: MemoryRef[];
}

export interface JourneyEventsResponse {
  events: JourneyEvent[];
  unseen_count: number;
}

// ═══ Memory ═══

export interface Memory {
  id: string;
  user_id: string;
  content: string;
  category: 'values' | 'preference' | 'relationship' | 'goal' | 'factual';
  status: 'current' | 'superseded' | 'reverted';
  source: 'self' | 'others' | 'hypothetical';
  conviction: number;
  created_at: string;
  superseded_at?: string;
  transition_reason?: string;
  /** 是否允许注入后续对话；缺省 true 兼容旧响应。停用不等于删除。 */
  inject_enabled?: boolean | null;
  /** 自动抽取的用户原话来源；旧记录或来源已删除时为 null/缺省。 */
  source_message_id?: string | null;
  source_excerpt?: string | null;
  /** 原话所述事件的发生时间；没有可靠时间时为 null，不得用 created_at 冒充。 */
  occurred_at?: string | null;
  archived_at?: string | null;
  /** 生命周期版本/时效/适用范围；旧服务端缺省时按 v1/global/未知有效期处理。 */
  revision?: number;
  predicate?: string | null;
  fact_type?: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
  scope_type?: string;
  scope_id?: string | null;
  /** @deprecated 已废弃：服务端恒 false，只保留给尚未同步的旧客户端类型。 */
  regressed?: boolean;
  /** 语义检索命中时的相似度（列表/详情不回传）；界面据此排序说明，不自造 */
  similarity?: number | null;
}

// ═══ Mood ═══

export type MoodEmoji = '😊' | '😌' | '😰' | '😢' | '😡' | '😴';

export interface MoodCheckinResponse {
  id: string;
  mood_emoji: MoodEmoji;
  mood_label: string;
  ai_interpretation: string;
  streak_updated: number;
  created_at: string;
  // 深度解读（连续 3 天同情绪 / 连续 2 天负面时由后端生成；未触发为 null/缺省）
  deep_interpretation?: string | null;
}

export interface MoodTrendData {
  labels: string[];
  values: number[];
  summary: string;
}

// ── 三层次情绪分析（KG-28）──
// 字段名一律跟 `backend/models/schemas.py` 的 MoodAnalysisResponse 逐字一致：
// 这一格改名不会编译报错，只会让结果区静默显空。

export type MoodAnalysisDepth = 'light' | 'explore' | 'deep';

/** `crisis`＝命中危机词表，服务端没跑模型；`degraded`＝证据不足，只给可核对的事实。 */
export type MoodAnalysisSafety = 'ok' | 'degraded' | 'crisis';

export interface MoodAnalysisEvidence {
  source_type: 'memory' | 'reflection';
  source_id: string;
  excerpt: string;
  occurred_at: string;
}

export interface MoodAnalysisPattern {
  description: string;
  /** 0–1；服务端已夹紧，前端不再二次缩放（出现 1.4 是后端的错，不是这里该修的）。 */
  confidence: number;
}

export interface MoodAnalysisNextStep {
  text: string;
  action: 'reflect' | 'checkin' | 'goal' | 'none';
}

export interface MoodAnalysisQuota {
  used: number;
  limit: number;
}

export interface MoodAnalysisResponse {
  analysis_id: string;
  depth: MoodAnalysisDepth;
  created_at: string;
  summary: string;
  pattern: MoodAnalysisPattern | null;
  alternatives: string[];
  evidence: MoodAnalysisEvidence[];
  next_step: MoodAnalysisNextStep | null;
  safety_status: MoodAnalysisSafety;
  generation_run_id?: string | null;
  /** 危机出口服务端不给计数器（那条路径上没有「还剩几次」这件事）。 */
  quota?: MoodAnalysisQuota | null;
}

export interface MoodAnalysisRequest {
  depth: MoodAnalysisDepth;
  focus?: string | null;
  request_id?: string | null;
}

// ═══ Growth ═══

export interface GrowthMetrics {
  emotion: string;
  emotion_change: number;
  social: string;
  social_change: string;
  confidence: string;
  confidence_change: string;
  stress: string;
  stress_change: number;
  curiosity: string;
  curiosity_change: string;
  goals: string;
  goals_change: string;
}

export interface MilestoneItem {
  milestone_type: string; // streak_7 | streak_30 | streak_100 | streak_365
  days: number;
  achieved: boolean;
  achieved_at: string | null;
}

export interface GrowthDashboard {
  date: string;
  greeting: string;
  streak_count: number;
  relationship_level: string;
  level_label: string;
  level_progress: number;
  chat_count: number;
  today_mood: string | null;
  growth_metrics: GrowthMetrics;
  mood_timeline: string[];
  weekly_insight: string | null;
  yesterday_record: string | null;
  mbti_type: string | null;
  milestones: MilestoneItem[];
  streak_freeze_count: number;
  /** 洞察分级呈现（§5.20）：免费态模糊 + 解锁角标；旧缓存缺省按免费 */
  is_pro?: boolean;
  /**
   * 服务端开关快照（KG-28 §6.2.5）。整段可缺省：仪表盘有 24 小时本地缓存，
   * 升级前落盘的缓存里没有这一格，缺省一律按「关」处理（`showMoodAnalysisEntry`）。
   */
  features?: GrowthFeatures;
}

export interface GrowthFeatures {
  mood_analysis_depths?: boolean;
}

export interface WeeklyInsight {
  level: string;
  content: string;
  period: string;
}

export interface GrowthTimelineDay {
  date: string;
  value: number;
}

export interface GrowthTimeline {
  days: GrowthTimelineDay[];
}

// ═══ V3 洞察（T3-04：逐条可回溯的依据，PLAN §5.1-1/2）═══
//
// 字段名一律取 Go 的 wire 名（snake_case，`httpapi/v3_insights.go` 与
// `handlers_evidence.go` 的 json tag），不改名：改名就是把「解析不到即静默丢弃」
// 写成代码——`excerpt` 变成 `text` 之后 TS 不会报错，只是那一栏永远是空的。

/** `evidenceWire.source`（03 §5 八类来源的键落在 `source_records.source_type`）。 */
export interface InsightEvidenceSource {
  record_id: string;
  source_type: string;
  source_table: string;
  source_id: string;
}

/** `memoryRefWire` 三键逐字沿用既有口径（contracts/frontend-compat.md:91）：改名＝依据回链静默消失。 */
export interface InsightEvidenceMemoryRef {
  memory_id: string;
  excerpt: string | null;
  created_at: string | null;
}

/** 一条依据：Go 的 `evidenceWire`（handlers_evidence.go:58-67）。 */
export interface InsightEvidenceItem {
  evidence_id: string;
  evidence_type: string;
  role: string;
  strength: number | null;
  excerpt: string | null;
  observed_at: string | null;
  source: InsightEvidenceSource;
  memory_ref: InsightEvidenceMemoryRef | null;
}

/** `timeRangeWire`。 */
export interface InsightTimeRange {
  from: string | null;
  to: string | null;
}

/** `summaryWire`：count 是**裁剪前**的活支撑总数，所以 evidence 短于 count 时 truncated 一定为 true。 */
export interface InsightEvidenceSummary {
  count: number;
  withdrawn_count: number;
  strength: number | null;
}

/** `patternGroupWire`（本票只在详情类型里在册，呈现归 T4-04）。 */
export interface InsightPatternGroup {
  id: string;
  pattern_type: string;
  scope: string | null;
  description: string;
  status: string;
  confidence: number | null;
  evidence_count: number;
  truncated: boolean;
  evidence: InsightEvidenceItem[];
}

/** 列表行：Go 的 `v3InsightListItemWire` 七键。 */
export interface InsightListItem {
  id: string;
  statement: string;
  claim_type: string;
  status: string;
  confidence: number | null;
  published_at: string;
  evidence_count: number;
}

/** `GET /api/v1/insights` 的 data：`{items, next_cursor}`，游标是不透明串。 */
export interface InsightListPage {
  items: InsightListItem[];
  next_cursor: string;
}

/** 详情：Go 的 `v3InsightDetailPayload` 十键（PLAN §5.1-2 的八字段 ＋ evidence_summary/truncated）。 */
export interface InsightDetail {
  id: string;
  statement: string;
  claim_type: string;
  status: string;
  confidence: number | null;
  time_range: InsightTimeRange | null;
  evidence_summary: InsightEvidenceSummary;
  evidence: InsightEvidenceItem[];
  truncated: boolean;
  patterns: InsightPatternGroup[];
  published_at: string | null;
}

/** 反馈回执：Go 的 `v3FeedbackPayload` 四键（T3-02；本票在册、T3-05 消费）。 */
export interface InsightFeedbackReceipt {
  feedback_id: string;
  target_status: string;
  changed: boolean;
  detail: string;
}

/** 六态反馈类型：逐字取 Go 的 `domain.FeedbackTypes`（outcome.go:125-136，02:156-163）。 */
export type InsightFeedbackType =
  | 'confirm'
  | 'partially_confirm'
  | 'reject'
  | 'correct'
  | 'outdated'
  | 'forget_from_model';

// ═══ V3 行动闭环（T4-04：洞察 → 行动 → 结果）═══
//
// 下面每一格的键名都不是这里定的：逐字抄 Go 的 `v3*Wire`／`v3*Payload`
// （internal/httpapi/v3_goals.go、v3_outcomes.go），由
// `__tests__/actionsWiring.test.ts` 拿 Go 源对账。可空时间在 Go 侧是 `*time.Time`，
// 线上就是 null —— 不许在这里写成 `string`，否则「没设截止」会渲染成一个空的日期。

/** 目标列表行：Go 的 `v3GoalItemWire` 九键。 */
export interface GoalItem {
  id: string;
  title: string;
  description: string;
  status: string;
  started_at: string | null;
  target_at: string | null;
  completed_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** `GET /api/v1/goals` 的 data：这一面没有游标，只有 truncated（T4-02 的口径）。 */
export interface GoalListPage {
  items: GoalItem[];
  truncated: boolean;
}

/** 行动列表行：Go 的 `v3ActionItemWire` 十键。 */
export interface ActionItem {
  id: string;
  title: string;
  description: string;
  status: string;
  due_at: string | null;
  completed_at: string | null;
  skipped_at: string | null;
  /** null ⇒ 这一颗没挂在目标下；空串是「挂在一颗标题为空的目标下」，两件事。 */
  goal_id: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** `GET /api/v1/actions` 的 data。 */
export interface ActionListPage {
  items: ActionItem[];
  truncated: boolean;
}

/** 目标写回执：Go 的 `v3GoalWritePayload` 六键。 */
export interface GoalReceipt {
  goal_id: string;
  status: string;
  changed: boolean;
  event_id: string;
  model_version: number;
  detail: string;
}

/** 行动写回执：Go 的 `v3ActionWritePayload` 七键。 */
export interface ActionWriteReceipt {
  action_id: string;
  goal_id: string | null;
  status: string;
  changed: boolean;
  event_id: string;
  model_version: number;
  detail: string;
}

/**
 * 三个生命周期动词：逐字取 Go 的 `domain.lifecycleVerbs`（goal.go:56-60）。
 *
 * 发状态词（`status=completed`）而不是动词，调用方就能拼出 `status=skipped` 打到目标上
 * ——那一列在 personal_goals 里根本不存在（v3_goals.go 的 `v3TransitionRequest` 头注释）。
 */
export type ActionTransition = 'complete' | 'skip' | 'cancel';

/**
 * 屏上「结果如何」四选一：逐字取 Go 六值里的四格（outcome.go:68-73）。
 *
 * `mixed`／`not_relevant` 不在屏上，不是漏了两档而是这一屏的问题只有四句答案
 * （工单 §怎么做.3「变好/没变化/变差/说不清」）；「说不清」落 `unknown`，
 * 因为缺省值也是它（action_outcome.go:96-99）。
 */
export type ActionResultChoice = 'better' | 'same' | 'worse' | 'unknown';

/** 结果回执：Go 的 `v3OutcomePayload` 十键。 */
export interface ActionOutcomeReceipt {
  outcome_id: string;
  action_id: string;
  outcome_type: string;
  result: string;
  status: string;
  changed: boolean;
  model_version: number;
  completed_target: string;
  operation_id: string;
  detail: string;
}

// ═══ Relationship (P0-F04：关系等级 / 徽章 / 时间线) ═══

/** 等级信息（/growth/level.current 与 relationship-timeline.level 共用）。 */
export interface RelationshipLevelInfo {
  level: number; // 1-4
  label: string; // 后端本地化等级名（如 熟悉 L2 / Familiar L2）
  progress: number; // 0-1，到下一级进度
  active_days: number;
  next_threshold: number | null;
  days_to_next: number;
  unlocks: string[]; // 后端本地化解锁能力列表（§5.15a：首位为该级情感回报）
  reward?: string | null; // §5.15a 情感回报文案；L1 无回报时为 null
}

export interface LevelDetail {
  current: RelationshipLevelInfo;
  levels: Array<{
    level: number;
    label: string;
    threshold: number;
    unlocks: string[];
    reward?: string | null;
    reached: boolean;
  }>;
  note: string; // 等级说明（名称无恋爱含义）
}

export interface BadgeItem {
  milestone_type: string; // streak_7 | streak_30 | streak_100 | streak_365
  days: number;
  name: string; // 后端本地化徽章名
  achieved: boolean;
  achieved_at: string | null;
}

export interface RelationshipTimelineEvent {
  type: 'milestone' | 'record';
  milestone_type?: string;
  record_type?: string;
  title: string; // 后端本地化标题
  content?: string;
  tags?: string[];
  date: string; // YYYY-MM-DD（用户本地日历日）
  created_at: string | null;
}

export interface RelationshipTimeline {
  days_known: number;
  chat_count: number;
  event_count: number;
  level: RelationshipLevelInfo;
  events: RelationshipTimelineEvent[];
}

export interface TimelineDaySummary {
  date: string;
  has_data: boolean;
  mood: { emoji: string; label: string; value: number; interpretation: string | null } | null;
  color: string; // 情绪色块 hex
  chat_count: number;
  records: Array<{ record_type: string; content: string; tags: string[] }>;
  milestones: Array<{ date: string; milestone_type: string; name: string }>;
}

// ═══ 成长记录列表 / 推荐话题 (P0-F07 §6) ═══

/**
 * GET /growth/records 的单条。
 * tags 是后端落库/即时打标的中文规范名（情绪/关系/工作/目标/沟通/成长），
 * 不是本地化串——展示名要过前端那张 tag → i18n key 映射。
 */
export interface GrowthRecordItem {
  id: string;
  record_type: string;
  content: string;
  tags: string[];
  created_at: string | null; // list_records 走 datetime.isoformat() ⇒ 带 +00:00 偏移
}

/** GET /growth/topics 的单条：topic 是后端按 X-Language 选好的整句文案。 */
export interface GrowthTopic {
  tag: string;
  count: number;
  topic: string;
}

/**
 * GET /growth/memory-card 的响应（P2 #31）。
 * `card_text` 由服务端 LLM 写、失败回退模板；`has_data=false` 时两者都为 null/空，
 * 由前端展示空态（不要自己造「那天什么都没有」的文案以外的判断）。
 */
export interface GrowthMemoryCardMood {
  emoji: string;
  label: string;
  interpretation?: string | null;
}

export interface GrowthMemoryCard {
  /** 服务端按用户时区算出的目标日（YYYY-MM-DD） */
  date: string;
  days_ago: number;
  has_data: boolean;
  mood: GrowthMemoryCardMood | null;
  records: { record_type: string; content: string }[];
  memories: string[];
  card_text: string | null;
}

// ═══ Reflection (P0-F04) ═══

export interface ReflectionDraft {
  draft: string;
  related_memory_ids: string[] | null;
}

/**
 * `GET/POST /reflections` 的响应形状，与 Go `reflectionPayload` 逐字段对齐。
 *
 * KG-26 的提示溯源**只在请求侧**（`PromptTraceability`）：后端把它写进
 * `growth_records.metadata_json`，但不从响应里透传——响应加字段要先改 Go 并重录
 * 字节夹具，那是 N8 切流的一票，不属于提示库这一批。
 */
export interface ReflectionItem {
  id: string;
  content: string;
  related_memory_ids: string[] | null;
  created_at: string;
}

// ═══ Personality ═══

/** 主要性格框架（P0-F05：画像页与解读以所选框架为主）。占星已按 PRD v2.1 移除，不在选项内。 */
export type PrimaryFramework = 'mbti' | 'enneagram';

export interface PersonalityProfile {
  id: string;
  mbti_type: string | null;
  mbti_label: string | null;
  observations: string[];
  unique_traits: string | null;
  version: number;
  refresh_quota_remaining: number;
  cold_start_progress: number | null;
  cold_start_stage: number | null; // 阶段下标 0-4，前端按下标高亮
  enneagram_type: string | null;   // 九型人格编号（1-9）
  created_at: string;
  // ── 对话式发现（P0-F05）渐进字段：后端逐步补齐，前端缺省降级到 cold_start_* ──
  stage?: string | null;                    // 阶段 key（icebreaking/observing/exploring/revealing/applying）
  signals_count?: number | null;            // 已采集的性格信号数
  estimated_completion_days?: number | null; // 预计画像完成所需天数
  dimension_signals?: Record<string, number> | null; // EI/SN/TF/JP 各维度倾向强度 0-1（0.5 为均衡）
  primary_framework?: PrimaryFramework | null;       // 用户选择的主要框架
}

export interface PersonalityRefreshResult {
  success: boolean;
  profile: PersonalityProfile | null;
  message: string;
}

// ── 对话式评估（PRD P0-F06：8 题问答）──

export interface AssessmentQuestion {
  index: number;
  total: number;
  dimension: string; // EI | SN | TF | JP
  text: string;
  options: Record<string, string>; // { a, b, neutral }
}

export interface AssessmentState {
  status: 'not_started' | 'in_progress' | 'completed';
  current_index: number;
  total: number;
  question: AssessmentQuestion | null;
}

export interface AssessmentAnswerResult {
  completed: boolean;
  next_question: AssessmentQuestion | null;
  profile: PersonalityProfile | null;
  message: string;
}

export interface ComboReport {
  content: string;
  cached: boolean;
  generated_at: string;
  personality_type: string | null;
  enneagram_type: string | null;
}

// ── 九型人格渐进式评估（PRD P1-F03：36 题，可跨会话断点续答）──

export interface EnneagramQuestion {
  index: number;               // 0 起
  total: number;               // 总题数（36）
  text: string;
  options: Record<string, string>; // { a, b, neutral }，按用户语言下发
}

export interface EnneagramResult {
  enneagram_type: string;      // 1-9
  type_label: string;          // 按用户语言的类型名
  combo_name: string | null;   // MBTI×九型组合名（命中关联表时）
  combo_mbti: string | null;   // 组合对应的 16 型类型
}

export interface EnneagramState {
  status: 'not_started' | 'in_progress' | 'completed';
  current_index: number;       // 下一题下标（= 已答题数）
  total: number;
  question: EnneagramQuestion | null;
  result: EnneagramResult | null;
}

export interface EnneagramAnswerResult {
  completed: boolean;
  next_question: EnneagramQuestion | null;
  result: EnneagramResult | null; // 完成时返回
  message: string;
}

// ═══ User ═══

export type UserTier = 'free' | 'pro' | 'pro_plus';

/** AI 对话风格（P1-F04，后端三枚举校验）。 */
export type ConversationStyle = 'warm' | 'rational' | 'philosophical';

export interface UserProfile {
  id: string;
  name: string | null;
  username?: string | null; // 登录用户名（账号安全页展示）
  mbti_type: string | null;
  language: string | null;
  streak_count: number;
  relationship_level: string;
  chat_count: number;
  tier: UserTier;
  daily_quota_used: number;
  daily_quota_total: number;
  ai_consent: boolean;
  // 匿名行为分析同意：与 ai_consent 独立，两件事分开同意也分开撤回
  analytics_consent: boolean;
  push_time?: string | null;
  conversation_style?: ConversationStyle | null;
  primary_framework?: PrimaryFramework | null; // 主要性格框架（P0-F05）
  // 推送频率（U3-a）：后端 PATCH 后仍走 get_profile 回显，所以读的路径与写的路径同一个类型
  push_frequency?: PushFrequency | null;
  // 推送总开关（D-G6）：后端七处闸按这列决定投不投主动消息，响应里此前一直没回显
  push_enabled?: boolean | null;
  // 免打扰时段（T5-02）：用户本地 HH:MM，任一为 null 即关闭——与后端 users.quiet_start
  // 的 NULL＝关闭口径一致，前端不要用 00:00 当「关闭」的哨兵值。
  quiet_start?: string | null;
  quiet_end?: string | null;
}

/**
 * 通用数据导出任务（T1-01 · Baseline §2.2-6「带走」）。
 *
 * 字段逐字对齐 backend/services/export_service.py 的 `_export_view`，状态集合同
 * backend/models/export.py 的 `EXPORT_STATUSES`——异步 job 的五个状态是给用户看的
 * 五句话（排队中／生成中／可下载／失败／已过期），任何一侧改名另一侧就读不懂。
 * `download_path` 只在 download_ready 为真时出现，前端不自己拼 URL（拼错了才知道
 * 后端换了前缀）。
 */
export type ExportJobStatus = 'queued' | 'running' | 'ready' | 'failed' | 'expired';

export interface ExportJob {
  job_id: string;
  scope: string;
  status: ExportJobStatus;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  expires_at: string | null;
  byte_size: number;
  error_code: string | null;
  attempts: number;
  download_ready: boolean;
  file_name: string | null;
  download_path?: string;
}

/** `GET /user/export` 的响应：最近若干条任务＋保存周期（周期由后端给，界面不自己写）。 */
export interface ExportJobList {
  jobs: ExportJob[];
  retention_days: number;
}

/**
 * 主动消息推送频率（U3-a）：与 backend/models/schemas.py 的
 * `Literal["daily", "important", "off"]` 同集，读写两侧共用这一个类型以防漂移。
 */
export type PushFrequency = 'daily' | 'important' | 'off';

export interface UserSettings {
  name?: string;
  chat_style?: string;
  push_time?: string;
  timezone?: string;
  language?: string;
  push_frequency?: PushFrequency;
  push_enabled?: boolean;
  // 免打扰时段（T5-02）：开启必须同时给 quiet_start 与 quiet_end（后端 40001 校验），
  // 关闭只发 quiet_hours_enabled=false，两列由后端一起写回 NULL。
  quiet_start?: string;
  quiet_end?: string;
  quiet_hours_enabled?: boolean;
  mbti_type?: string;
  conversation_style?: ConversationStyle;
  primary_framework?: PrimaryFramework;
}

// ═══ Onboarding 性格初读卡 (P1-B01 / 架构方案 §二 M1) ═══

/** 快问答案：q = 题目 id，option = 选项 id（与 backend/data/first_read/{zh,en}.json 对齐） */
export interface FirstReadAnswer {
  q: 'conflict' | 'uncertainty' | 'night';
  option: string;
}

/** 初读卡内容（POST/GET /onboarding/first-read 的 data；后端 card_payload 展平而来） */
export interface FirstReadCard {
  id?: string;
  card_type?: string;
  assertions: string[];
  summary: string;
  closer: string;
  persona_type?: string | null;
  language?: string;
  share_url?: string;
  created_at?: string;
}

// ═══ Share (P1-F04) ═══

// `quote`（KG-30）不走 getPersonalityCard：它是「你自己写下的一句」的本地预览卡，
// 正文由入口带进来，导出时只把 source_type/source_id 交给后端取原文。
export type ShareCardVariant = 'classic' | 'minimal' | 'combo' | 'memory' | 'quote';

// 金句卡的来源（KG-30）：与 `backend/models/schemas.py` 的 QuoteCardRequest.source_type
// 同一枚举，两侧各改各的会让「前端能点的那两种来源」和「后端肯出的那两种」分叉。
export type QuoteSourceType = 'memory' | 'reflection';
export type SharePeriod = 'weekly' | 'monthly' | 'quarterly' | 'yearly';

export interface PersonalityCard {
  card_type: string;
  variant: ShareCardVariant;
  layout: 'full' | 'compact' | 'combo';
  user_name: string;
  mbti_type: string | null;
  mbti_label: string | null;
  tagline: string;
  unique_traits: string | null;
  streak_count: number;
  relationship_level: string;
  // 带本人推荐码的分享深链（M4 / 决策点 3）；分享文案末尾同此链接，不要再指向 app_store_url
  share_url: string;
  exported_at: string;
  share_text: string;
  observations?: string[];
  dimensions?: { mbti: string | null; enneagram: string | null };
  combo_insight?: string | null;
}

export interface ShareReport {
  period: string;
  period_label: string;
  range: string;
  insight_level: string;
  mood_distribution: Record<string, number>;
  mood_trend: string;
  content: string;
  chat_count?: number;
  share_url?: string;
}

/**
 * 年度报告卡（架构方案 §二 M4 的 year_in_review 模板位）。
 *
 * 字段逐字对齐后端 `share_service.export_year_in_review` 的载荷（零 LLM，
 * 每个数字都是已落库事实的计数）；`in_progress` 为真表示年份就是今年，
 * 此时 `range` 只截到今天。免费卡，不做 Pro 门控。
 */
export interface YearInReviewCard {
  card_type: string;
  year: number;
  language: string;
  in_progress: boolean;
  period_label: string;
  range: string;
  stats: {
    checkin_count: number;
    checkin_days: number;
    chat_count: number;
    memory_count: number;
    reflection_count: number;
    milestone_count: number;
    longest_streak_days: number;
  };
  top_moods: { label: string; count: number }[];
  busiest_day: { day: string; count: number } | null;
  first_record_date: string | null;
  milestones: { type: string; name: string; achieved_on: string }[];
  personality: { mbti: string | null; enneagram: string | null };
  exported_at: string;
  share_url: string;
  share_text: string;
}

// ═══ Growth Report / Pattern (P1-F03) ═══

export interface PatternDiscovery {
  content: string;
}

// ═══ IAP ═══

export interface SubscriptionStatus {
  tier: UserTier;
  is_active: boolean;
  expires_at: string | null;
  product_id: string | null;
  auto_renew: boolean;
  is_trial: boolean;
}

export type LifeArchiveScope = '1y' | 'all' | 'legacy';

export interface LifeArchiveEntitlement {
  product_id: string;
  scope: LifeArchiveScope;
  transaction_id: string;
  purchase_date: string | null;
  environment: string | null;
}

export interface ReceiptVerifyResult {
  valid: boolean;
  // 收据类型：subscription（自动续期订阅）/ entitlement（Life Archive 一次性买断）。
  // 买断响应里 tier 保持用户当前订阅档位，前端不得据此显示"订阅已生效"。
  kind: 'subscription' | 'entitlement';
  tier: UserTier | null;
  expires_at: string | null;
  is_trial: boolean;
  product_id?: string | null;
  scope?: LifeArchiveScope | null;
  entitlements?: LifeArchiveEntitlement[];
  message: string;
}

export interface EntitlementsResult {
  entitlements: LifeArchiveEntitlement[];
  owned_scopes: LifeArchiveScope[];
  best_scope: LifeArchiveScope | null;
}

// T1-03（2026-10-18）：`LifeArchiveChapter`／`LifeArchiveResult` 随那条零调用的导出封装
// 一并删除——`POST /share/life-archive` 仍是服务端能力，但档案浏览屏未立项，
// 前端零消费者的类型留在类型面就是台账噪声（理由登记在 contracts/endpoints.md 的「前端调用」列）。

// ═══ Share 深链（M4）═══

/** GET /share/link：本人推荐码与深链，App 内各分享入口统一取这里，不各自拼 URL。 */
export interface ShareLink {
  referral_code: string;
  link: string;
  app_store_url: string;
}

// ═══ 记忆考古（§10.1 ① · C4 首页每日主位）═══

/** GET /share/on-this-day 的单条候选：某年今天你说过的原话（零 LLM，字段逐字对齐 share_service.on_this_day）。 */
/** 回忆卡色环数据：原话那一日的首个签到（服务端按用户时区同窗口取，非今天）。 */
export interface MemoryDayMood {
  emoji: string;
  label: string;
  /** 情绪值 1–5（服务端 MOOD_MAP 口径，表外 emoji 折中为 3）。 */
  value: number;
}

export interface OnThisDayCandidate {
  memory_id: string;
  content: string;
  /** 距今年数（1=一年前）；候选按它升序，同年内按落库序。 */
  years_ago: number;
  created_at: string | null;
  /** 当日无签到 → null：色环走中性降级，不拿别日签到冒充当天。 */
  mood?: MemoryDayMood | null;
}

export interface OnThisDayResponse {
  /** 服务端按用户时区算出的「今天」（YYYY-MM-DD），前端不自算周年。 */
  date: string;
  candidates: OnThisDayCandidate[];
}

// ═══ Growth Curriculum（§5.17 · C2 首页次位）═══

/** 当周 7 张主题卡之一（未生成的天后端不出行）。 */
export interface CurriculumDayCard {
  id: string;
  /** 展示日（YYYY-MM-DD，ISO 周一起算）。 */
  date: string;
  /** 编码后的全局序（ISO 周序*7 + 周内序），跨周单调。 */
  day_no: number;
  /** 展示日 ≤ 今天。 */
  revealed: boolean;
  /** 已点击进对话（payload.read_at）。 */
  read: boolean;
  memory_refs: MemoryRef[];
  title: string | null;
  assertion: string | null;
  question: string | null;
}

export interface CurriculumWeekResponse {
  week_start: string;
  days: CurriculumDayCard[];
  /** 已揭晓未读张数。 */
  unread_count: number;
}

// ═══ 睡前复盘（§5.16 S1 · C1 Screen 26）═══

/** step1 的当日参考摘要：服务端零 LLM 拼装（签到/对话数/每日洞察/当日记忆数）。 */
export interface BedtimeDigest {
  has_data: boolean;
  mood: { emoji: string; label: string } | null;
  chat_count: number;
  insight: string | null;
  memory_count: number;
}

/** 三步内容（存 growth_records.metadata_json，缺步即该步未提交）。 */
export interface BedtimeSteps {
  step1?: { text: string | null; skipped: boolean };
  step2?: { content: string; memory_refs: MemoryRef[] };
  step3?: { content: string };
}

export interface BedtimeRecord {
  id: string;
  /** step3 已提交。 */
  completed: boolean;
  content: string;
  steps: BedtimeSteps;
  created_at: string | null;
}

export interface BedtimeTodayResponse {
  date: string;
  completed: boolean;
  record: BedtimeRecord | null;
  digest: BedtimeDigest;
  /** 昨日归档（23:59 后未完成即成为昨天那条）；无则 null。 */
  yesterday: BedtimeRecord | null;
}

/** step1 命中危机触发词时的转介载荷（reply 已由服务端按用户语言出稿，前端不再自译）。 */
export interface BedtimeCrisis {
  kind: string;
  reply: string;
  hotline: string;
  advice_blocked: boolean;
}

/** POST /bedtime/step 出参按步分形；危机分支无 step 键。 */
export type BedtimeStepResponse =
  | { step: 1; skipped: boolean; digest: BedtimeDigest; record: BedtimeRecord }
  | { step: 2; content: string; memory_refs: MemoryRef[]; record: BedtimeRecord }
  | { step: 3; content: string; completed: true; record: BedtimeRecord }
  | { intercepted: true; crisis: BedtimeCrisis };

// ═══ Auth ═══

export type CodePurpose = 'register' | 'login' | 'reset';

export interface AuthUser {
  id: string;
  email: string | null;
  username: string | null;
  name: string | null;
  tier: UserTier;
  email_verified: boolean;
}

export interface AuthResponse {
  access_token: string;
  refresh_token: string;
  user: AuthUser;
}

// ═══ Navigation ═══

export type TabName = 'home' | 'explore' | 'reflect' | 'profile';

export interface TabConfig {
  name: TabName;
  icon: string;
  label: string;
}