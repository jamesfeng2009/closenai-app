# 反思入口「先问后答」改造提案

- 日期：2026-12-08（v3.1，2026-12-09 按 task 拆分再修订）
- 状态：**PROPOSAL v3.1 / D1–D4 已拍板；T20/T00/T10/T02 已落代码，T01/T03 等外部条件**
- 范围：前端 `ReflectScreen` 输入体验 + 埋点 + 语音；不改 AI 模型、不改 onboarding、**不新增后端生成逻辑**
- 目标：消除「打开就面对空白输入框」的摩擦，让用户从「我该说什么」变成「我回答这个问题」
- v3.1 变更：按 `docs/reflection-input-scaffolding-tasks-2026-12-09.md` §0 修正五处与代码不符的断言；埋点映射按 D1 路线 A 定稿；P0-1 从「接入数据」改为「治理呈现」（proactive 已在对话流里渲染）；新增 §0.5 说明真正的未知量是**覆盖率**

## v1 → v2 变更说明

| 项 | v1 | v2 | 原因 |
|---|---|---|---|
| P0-1 做法 | 把问题**预填进用户输入框** | **AI 预置一条问句消息**，输入框保持空 | 竞品主流做法；预填要求用户先选中删除别人的文字，比空框更烦，且发送可能带上 AI 原话、溯源归属不清 |
| 落库 | 本地临时消息 | **落库**，复用现有 proactive 机制 | 上下文需要；机制现成 |
| 语音 | P2，等数据 | **P1，且拆 A/B/C 三形态** | 竞品全有；系统听写形态几乎零成本 |
| 引导时机 | 默认「写之前引导」 | 明确为**漏斗两段**：写之前引导 + 写之后追问，共用一条对话流 | 二选一是伪命题 |
| 阈值 | 先写死 `none<20%` / `edited>30%` | **先测基线再定阈值** | 原阈值无依据 |
| 证据 | Kiah Digital 博客与 meta-analysis 并列 | 降级标注为二手博客 | 证据强度不同 |

## v2 → v3 变更说明（四项拍板已落定）

| 项 | v2 | v3 | 依据 |
|---|---|---|---|
| 展示侧安全闸 | 「展示前过 `safety.filter_template`」 | **删掉。展示侧不过任何安全闸** | LLM 产出已在 `message_generator.py:355-361` 过 `check_or(scope="assertion")`；模板由人工撰写保证。`filter_template` 命中返回 `""` 且**无降级路径**——展示侧命中会让开场变空白，正好制造要消灭的问题 |
| 失效时间 | 存储方式待定 | **前端按本地日判断，不加 `expires_at` 字段** | 「过期」是展示用途的属性，不是数据的属性；零迁移、零双端 schema 同步、判据可迭代 |
| 轻选项 | 换个问法 / 换个话题 / 今天就到这 | **换个问题 / 随便说说 / 今天就到这** | 前两者语义重叠，用户真实状态是「我卡住了」而非「要换问法还是换话题」 |
| 语音 A | 「几乎零成本」 | 实现零成本，但**验证成本不为零**；加两条限定 + 真机验证项 | 覆盖率非 100%；RN 0.88 新架构受控单行听写重复 bug |

---

## 0. 一句话结论

产品已经把 onboarding 做成了「不用开口」（emoji 签到 + 三道选择题），但**每一次日常反思又把这个负担还给了用户**：`ReflectScreen` 打开就是空白输入框。改造点是让 AI 先问一句——**而这句问句你们后端已经每天在生成并落库了，只是没接到反思入口**。

---

## 1. 问题重述（与原始担忧的差异）

原始担忧：用户要手输、不知所措、不会跟 AI 沟通 → 产品没人用。

**判定：担忧成立，因果链需要修正。**

| 环节 | 判定 | 依据 |
|---|---|---|
| 手输比面对面难 | 成立 | 面对面有语气/表情/停顿可借力；打字要自己组织语言，认知负荷更高 |
| 空白输入框导致放弃 | 成立 | 见 §3 |
| 本产品 onboarding 有这个问题 | **不成立** | `OnboardingScreen.tsx:17-18` 明确落地 Growth 首页、AI 不作主体；Step 3 是三道选择题 |
| 本产品日常反思有这个问题 | **成立** | `ReflectScreen.tsx:113` `useState('')`，提示库是需主动点开的抽屉（`promptVisible` 默认 false） |
| 因此产品没人用 | **证据不足** | 陪伴类产品流失首因通常是「首次无价值感 / 无回访钩子」；本产品已有 proactive、周报、记忆回看三条回访钩子 |

**结论**：解决的是「首次开口成本」，不是重做定位，也不是把 AI 推到前台。

### 0.5 真正的缺口：不是「AI 没问」，而是「AI 问了多少天、有没有被当开场对待」

v3 曾把 P0-1 写成「proactive 与反思入口断链：反思屏不读」。这条**与代码不符**（见 §2.3 缺口 2）：后端 history 不过滤 `message_type`，前端增量拉取与本地缓存都全量进 `messages`，`ReflectScreen.tsx:674` 直接 `messages.map` 渲染——**当天有 proactive 时用户已经能看到那条 AI 问句**。

proactive 三档 opener 也全是完整问句，无需我们插入：

| opener | 实际文案（zh） | 问句 |
|---|---|---|
| `memory_opener` | 「嗨，想接着聊聊「{first}」吗？我之前一直记着。」 | ✅ |
| `mood_opener` | 「看到你最近的心情是 {mood_desc}，今天过得怎么样？」 | ✅ |
| `plain` | 「嗨，我是你的 AI 朋友。今天过得怎么样？想记录点什么吗？」 | ✅ |

拼接 `discovery_desc` 后仍以问句收尾（`message_generator.py:88-89` 兜底同样是问句）。

**所以 P0-1 的「接入」部分确实多余，但优先级不该整体下调——缺口换了位置：**

1. **覆盖率从未被量化**。四层公式命中不足 2 层即 `skipped`（`message_generator.py:324-327`），叠加 off 档 / 剧本让路 / 危机静默 / 沉默降级 / 配额耗尽，共六种 `skipped`。「AI 已经先问了」只在部分天数成立。
2. **在流里 ≠ 被当作开场**。proactive 混在历史气泡里，无标识、无轻选项、无「未回答」状态，用户可以直接无视它打字——失败模式与空白输入框完全一致，只是把「空白」换成「一条可无视的气泡」。
3. **`plain` 档本身是废话级开场**。「嗨，我是你的 AI 朋友。今天过得怎么样？」正是本文档反复强调要避免的「AI 在说废话」。

**因此先做覆盖率埋点（T02），两周基线决定 T11/T12 的取舍**：≥70% 全量做开场态治理；40–70% 两者都要；<40% 则主次颠倒——真正的 P0 是提高 proactive 覆盖率，而不是给偶尔才出现的东西加标识。阈值先写死，避免看到数据后自我说服。

---

## 2. 现状审计

### 2.1 后端已有能力（本方案全部复用，不新建）

| 能力 | 位置 | 关键约束 |
|---|---|---|
| proactive 消息落库 | `backend/models/chat.py:26` `message_type: proactive \| reply \| mood_checkin \| discovery \| follow_up` | 枚举已定型，不建议新增类型 |
| 幂等键 | `backend/models/chat.py:36` `proactive:<user_id>:<本地日>:<slot>`；唯一索引 `uq_chat_messages_proactive_key` | 防并发双写 / QStash 重试 / 多实例 |
| **一天一条铁律** | `backend/services/cron_service.py:475-477`「slot 恒 0 是刻意的——一天一条 AI 开场是 §5.19.3 的铁律，槽位多了就等于允许一天多条」 | **本方案不开新 slot** |
| 开场生成 | `backend/services/message_generator.py:250` `generate_proactive_message`；`:426` `_day1_opener`；`:445` `_build_free_proactive` | 三档 opener：`memory_opener` / `mood_opener` / `plain` |
| **宁缺毋滥** | `cron_service.py:471-473` 四层公式命中不足 2 层 → 返回 None → `skipped`：「宁可不发也不发泛泛问候」（PRD P0-F01 §4） | **意味着不是每天都有预置问句** |
| 多重静默条件 | `push_frequency=off` / 今日已发 / 有到期剧本事件 / 危机转介命中当日 / 沉默 ≥ `SILENT_STOP_DAYS` / 配额耗尽 | 全部 `skipped` |
| 存库与推送分离 | `cron_service.py` 推送分支：`push_enabled=False` 或 `important` 档时「消息仍已存库，下次打开 App 可见」 | 正好满足「不推送、打开可见」 |
| 安全闸 | `backend/ai/safety.py:290` `crisis_intercept`；`:325` `banned_hit`；`:337` `attribution_hit`；`:412` `filter_template` | 内容在生成/落库时已过闸；**展示侧不再过**（见 §4 P0-1） |

### 2.2 前端已有能力

| 能力 | 位置 |
|---|---|
| 对话流已是真 messages | `ReflectScreen.tsx:98` `messages` state，role `ai`/`user` |
| **已有插入 AI 消息的先例** | `ReflectScreen.tsx:401-406` 情绪签到后插入 `mood-${Date.now()}`（role `ai`） |
| 提示库 | `PromptLibrarySheet.tsx`，含 question / why / follow_up；溯源带 version |
| 提示选中 UI | `ReflectScreen.tsx:824` 已渲染选中提示标题卡 |
| 主动消息本地缓存 | `MessagesScreen.tsx` 读 `ai_messages`（`aiMessagesRepo`） |
| history 已透出 `message_type` | `backend/routers/chat.py:220` |
| 埋点 | `services/analytics.ts:60` `track(event, properties)`；属性受 `ALLOWED_PROPERTY_KEYS`（`:20-43`）白名单约束，白名单外键静默丢弃 |
| **已有 Reflection 草稿机制**（v3.1 补） | `ReflectScreen.tsx` `loadInitial`：`msgs.length === 0 && profile?.ai_consent` 时调 `generateReflectionDraft()` 插入 `isDraft: true` 消息，带「保存为反思」按钮（修正前 `:209-224` / `:755-786`） |

### 2.3 缺口（v3.1 修正）

1. **`ReflectScreen.tsx:113`** `useState('')`——输入框每次进入都是空白（但**首屏不总是空白**：有 proactive 或草稿时会有 AI 消息）。
2. **proactive 已在流里，但没被当作开场治理**（v3.1 修正，原 v3 写「反思屏不读 proactive」**不成立**）：

   | 环节 | 位置（行号为 T00 修正前快照） | 事实 |
   |---|---|---|
   | 后端历史查询不过滤类型 | `backend/repositories/chat_repository.py:173-178` | `get_history` 只按 `user_id` + `since` 过滤，无 `message_type` 条件 |
   | 响应透出类型 | `backend/routers/chat.py:221` | `message_type` 已在 history 响应里 |
   | 前端增量拉取全量落本地 | `frontend/src/services/chatSync.ts:76-90` | 所有返回行写进 `chatRepository`，不区分类型 |
   | 反思屏合并进 messages | `ReflectScreen.tsx:180` | `pulled.map(mapChatHistoryItem)` → 全部进 `messages` |
   | 渲染无类型过滤 | `ReflectScreen.tsx:674` | `messages.map(...)` 直接渲染，无 `message_type` 判断 |
   | 本地缓存同样不过滤 | `ReflectScreen.tsx:153` | `chatRepo.getRecent(50)` 全量进 `messages` |

   → 真实问题是「读到了但不给开场身份」：无标识、无轻选项、无未回答状态，用户可无视后直接打字。
   → 唯一真缺口是 `mapChatHistoryItem`（`chatHistory.ts:25-38`）**漏传 `message_type`**，导致前端无法识别哪条是开场（见 T10）。
3. **提示库是抽屉**：`promptVisible` 默认 false。
4. **无输入侧埋点**：现有 `prompt_selected` / `prompt_saved` 只覆盖提示库路径；且新增属性必须走白名单现有键（见 §4 P1-1）。
5. **零语音能力**：35 个依赖中无任何录音/转写依赖。
6. **覆盖率从未被量化**（v3.1 新增）：六种 `skipped` 条件下 proactive 并非每天都有，「开场覆盖率」没有任何一处统计。见 §0.5。

---

## 3. 外部证据与竞品

### 3.1 研究证据（强度高）

| 来源 | 结论 |
|---|---|
| 2026 meta-analysis，39 项 RCT | 结构化 chatbot 对抑郁 g=0.31、焦虑 g=0.28（小但显著）；**无可信证据表明开放式 LLM chatbot 更优** |
| 2025 systematic review（rule-based vs LLM） | 约束更强的系统证据反而更强；"generative capability is not itself a therapeutic mechanism" |
| IEEE，Nuna within-subject pilot | 结构化引导（识别情绪→追溯压力源→回顾应对→明确需求）显著提升满意度，**交互尝试次数更少** |
| Computers in Human Behavior 2021；2026 "Keyhole Effect" | chatbot 界面比菜单式界面认知负荷更高、自主感更低、满意度更低，尽管主观感觉「更自然」 |

> 以上为交互设计层面的证据，**不构成临床有效性声明**。文案不得出现治疗/诊断承诺。

### 3.2 竞品做法

| 产品 | 首屏输入方式 | 关键设计 |
|---|---|---|
| **Woebot** | 不给空白框 | 脚本化引导，5–10 分钟短交互；跑题温和引回 |
| **Wysa** | 企鹅从输入框后探头 | 半引导 + 工具库；语音输入；**自动日志——不写也产出内容** |
| **Rosebud** | 明确「不面对空白页」 | AI 追问 + 确认 + 洞察；语音 20+ 语言；治疗师参与设计提示 |
| **Mindsera** | **故意保留空白页** | AI 在**写完之后**介入（Go Deeper），理由 "your thoughts are central, not a chat prompt"；另提供基于历史主题生成的起始提示，可调语气/视角 |
| **Reflection.app** | AI 追问循环即产品本身 | 实时语音转写，语音/文字可中途切换 |
| **Reflectly** | CBT 三步结构 | 发生了什么 → 感觉如何 → 下一步 |
| **Day One** | 纯空白页 | 明确服务「在空白页上写得更好」的人 |

### 3.3 可抄的业内实践

- **字节/火山角色扮演指南**：开场白 50 字以内；**失效时间分析**——让 Bot 判断这条消息何时过期（早安问候到下午失效），避免推完成度极低的消息；召回开场要基于最近聊天+画像，不写死「好久不见」。
  - 「角色动作 + 环境 + 台词」那套**不抄**——本产品不是角色扮演。
- **扣子**：建议问题 3 个以下全展示、3 个以上默认随机展示 3 个、配置约 5 个。
- **通用 Agent 设计**：开场即示能（列 3–5 个典型场景，不写「你好我是 AI 助手」）；输入模糊时给选项或追问，不硬猜；轻量显式反馈（有用/没用点选回收率比五星高一个量级）；隐式反馈更值钱（是否重问 / 中途退出）。

---

## 4. 改动清单

### P0-1 · 识别当天 proactive 为「今日开场」（v3.1 重定义）

- **v3.1 修正**：原写「读取并插入 assistant 消息」——proactive **已在 `messages` 里渲染**（§2.3 缺口 2），不需要插入。P0-1 缩为「给它一个可识别的身份」，呈现态（标识/轻选项）归 T11，且 T11 依赖 T03 覆盖率基线。
- **文件**：`frontend/src/services/chatHistory.ts`（透传 `message_type`）+ `frontend/src/services/reflectOpener.ts`（新增，识别）
- **现状**：`mapChatHistoryItem` 漏传 `message_type`，前端无法区分 proactive 与普通回复；`useState('')` 输入框进入即空。
- **改为**：透传 `message_type`；`findTodayOpener(messages, now)` 从**已有** messages 里识别当天 proactive 且其后无用户消息的行；`resolveOpenerState` 返回五态之一。**不插入任何新消息，不发网络请求。**
- **判据**（与 v3 原判据一致，实现移入 `findTodayOpener`）：
  - 当天有 proactive 且其后无用户消息（含「已读未回复」）→ 识别为开场
  - 其后已有用户消息（在消息中心回复过 / 当天已发过）→ 不识别
  - `message_type != proactive` 的行不参与；跨日 proactive 不参与
- **不做的事**：
  - 不新建生成逻辑、不开新 slot（一天一条是 §5.19.3 铁律）
  - 不发推送（存库与推送已分离，天然满足）
  - 不预填进用户输入框
  - **不拆 opener 与 `discovery_desc`**：`_build_free_proactive`（`message_generator.py:461-465`）会把 opener 和发现型内容拼成一条，拆开会丢价值
- **安全：展示侧不过任何安全闸。** 内容在生成/落库时已经过完了：
  - LLM 产出（Pro/Pro+）在 `message_generator.py:355-361` 走 `safety_service.check_or(text, lang, fallback=_build_free_proactive(...), scope="assertion")`，命中即回退 Rule Engine 模板并 `mark_fallback(run_id)` 留痕
  - 模板产出（免费档 / LLM 回退 / `_day1_opener` / `_milestone_message` / `_reengage_template`）由人工撰写保证；`filter_template`（`safety.py:412`）自身定位即「静态模板文案出口的确定性闸……不调 LLM」
  - ⚠️ 不要在展示侧再过 `filter_template`：它命中返回 `""` 且**无降级路径**，会让开场直接变空白
- **加固项（已确认要做）**：给 proactive 模板库（`msg.proactive.*` / `msg.day1.*` / `msg.milestone.*` / `msg.reengage`）补「逐条过 `filter_template`」的措辞闸测试。
  - **写法约束（踩过的坑）：必须用 format 后的实际文本测，不能直接测原始模板。** 占位符会被正则误命中——`{mbti}` 命中 `label` 词表的 `'MBTI'`，`{tail}` 命中 `third` 词表的 `'TA'`（`re.IGNORECASE` 使其匹配小写 "ta"）。直接测模板会得到假阳性
  - **已实测**：zh/en 共 20 条（`day1.intro_mbti` / `day1.intro_plain` / 三个 proactive opener / `reengage` / `milestone.{7,30,100,365}`），format 后**全部通过，无真实违规**
  - 这也解释了 `test_copy_library.py:182-184` 为何只做 `.format()` 断言而不过闸——大概率踩过同样的坑
- **失效时间：前端按本地日判断，不加 `expires_at` 字段。** 理由：「过期」是**展示用途**的属性，不是**数据**的属性——同一行 proactive 在消息中心永远是有效历史，只在 Reflect 入口不适合当开场。附带收益：零迁移（`chat_messages` 是热表且 `test_canonical_schema.py` 对账列与索引名）、零双端 schema 同步（前端有 SQLite 镜像）、判据可迭代（规则必随基线调整，改代码比改迁移便宜一个数量级）
  - 已知代价：依赖客户端时钟（绕过无收益，不重要）；多端可能重复显示（被双判据挡住）；**服务端不知道开场被消费过**——将来若要做服务端开场效果统计，再落 `consumed_at`，那时才知道真正需要什么字段
- **验收（T10）**：`mapChatHistoryItem` 输出的 `ChatMessage` 带 `message_type`；五态单测覆盖当天有/无 proactive、已回答、跨日；不发任何网络请求；断网纯本地可跑。**呈现态验收归 T11**，依赖 T03 覆盖率基线。
- **验收（整体）**：当天有 proactive 时进入 Reflect，开场是 AI 问句且输入框为空；无 proactive 时走 P0-2 降级；断网时用本地 `ai_messages` 缓存

### P0-2 · 降级链（必做；D2 定稿为「五态之一」）

当天 proactive 被各种条件 `skipped` 时（off 档 / 剧本让路 / 危机静默 / 沉默降级 / 配额耗尽 / 四层公式命中不足 2 层），入口不能退回空白。v3.1 补入**既有 `generateReflectionDraft()` 草稿机制**（原 v3 完全没提，见 §2.2），D2 拍板将其降级为五态之一：

1. 当天 proactive 消息 → 2. **既有 `isDraft` 草稿**（仅无 proactive 时启用）→ 3. 提示库问句（`listReflectionPrompts()`，异步，失败跳过）→ 4. 静态占位文案（i18n，非 AI 生成）

**硬约束：同屏最多一条开场**，`isDraft` 与 `isOpener` 不得同时为真；保留「保存为反思」既有转化点（`ReflectScreen.tsx:755-786`，行号 T00 修正前快照）。优先级 `proactive > draft > library > placeholder`，T10 提供判据函数，T11/T12 负责呈现。

**关键约束：降级时一律不用 AI 生成。** 「宁可不发也不发泛泛问候」（PRD P0-F01 §4）是既定的克制原则，不能为了填满入口而生成泛泛内容——那正好制造用户最讨厌的「AI 在说废话」。

### P0-3 · 奇怪用户兜底（必做）

**核心原则：问题是一次性邀请，不是必填表单。不接茬不算失败。**

| 用户行为 | 处理 | 依赖 |
|---|---|---|
| 不回答，直接说别的 | 允许，问题作废，AI 按新话题走 | — |
| 只回「不知道」「没什么」/ 单字 | **不追问第二次**，给 3 个轻选项（见下） | 新增 i18n |
| 只发 emoji | 当情绪签到处理，不当回答 | 已有 `MOOD_EMOJIS` |
| 答非所问（问 A 答 B） | 不纠正，按 B 走——用户真实话题比我的问题重要 | — |
| 长篇大论 | 正常接，不打断 | — |
| 危险 / 自伤内容 | 走 `crisis_intercept`，预置问题立刻作废 | `safety.py:290` |
| 骚扰 / 试探 AI 身份 | 走 `banned_hit` / `attribution_hit` | `safety.py:325/337` |
| 非预期语言 | 按 `language_used` fallback，与提示库现有口径一致 | 已有 |

**三个轻选项**（语义互不重叠，各覆盖一种用户状态；符合「3 个以下全展示」惯例）：

| 选项 | 覆盖的用户状态 | 行为 |
|---|---|---|
| 换个问题 | 「这个答不上来」 | 从提示库换一条问句（可能同 cluster 也可能跨 cluster） |
| 随便说说 | 「不想被这个问题框住」 | 输入框 placeholder 改为「想到什么写什么，不用管上面的问题」，与「答非所问」档同源 |
| 今天就到这 | 「今天不想写」 | 结束，不留负罪感 |

> 「换个问法」与「换个话题」已合并为「换个问题」：用户真实状态是「我卡住了」，不是「我需要换问法还是换话题」，两个语义重叠的选项并排会显得在凑数。

反复追问等于审问——这是最该避免的失败模式。

### P0-4 · 提示库从「抽屉」变「换一条」（必做）

- **文件**：`ReflectScreen.tsx`、`PromptLibrarySheet.tsx`
- **改为**：P0-2 降级到提示库时，直接设 `activePrompt` + `promptVersion`，复用 `ReflectScreen.tsx:824` 已有的选中提示卡
- **风险**：降级来自提示库时才有 `activePrompt`；来自 proactive 时**不得伪造** `promptMeta` 上送，溯源保持 null
- **i18n**：`reflect.promptSwap` 已存在；入口按钮文案从「找提示」类改为「换一条」类，`zh/en` 需确认

### P1-1 · 埋点（T20 定稿：路线 A，后端零改动）

- **文件**：只调 `services/analytics.ts:60` `track`，**不改白名单实现**。
- **v3.1 修正**：原表六个属性名（`opener_source` / `latency_ms` / `input_source` / `dwell_ms` / `length`）**一个都不在白名单里**，`sanitize()`（`:45-54`）会静默丢弃——事件入队但属性全空。D1 拍板路线 A：复用现有键，前后端与 Go 侧白名单均不动。

| 事件 | v3 原属性 | **路线 A 定稿映射** | 白名单校验 |
|---|---|---|---|
| `reflect_opened` | `opener_source` | `feature: 'reflect_opener'` + `source: proactive\|library\|draft\|placeholder\|none` + `result: pending\|answered\|skipped` | `feature` ✅ `source` ✅ `result` ✅ |
| `reflect_opener_action` | `action` | `feature: 'reflect_opener'` + `action: answered\|ignored\|swapped` | `feature` ✅ `action` ✅ |
| `reflect_input_started` | `latency_ms` | `feature: 'reflect_opener'` + `duration_ms` | `feature` ✅ `duration_ms` ✅ |
| `reflect_sent` | `input_source` | `feature: 'reflect_opener'` + `section: opener_answered\|free_text\|emoji` | `feature` ✅ `section` ✅ |
| `reflect_abandoned` | `dwell_ms` | `feature: 'reflect_opener'` + `duration_ms` | `feature` ✅ `duration_ms` ✅ |
| `voice_dictation_used` | `length` | `value` | `value` ✅（仅 B 形态；A 形态系统键盘事件 app 收不到，不虚接） |

**为什么 `reflect_opened` 比 v3 多一个 `result` 维度**（T20 相对任务列表的增强，理由写在这里便于审计）：
T03 要回答三个数字——覆盖率、回答率、无视率。只用呈现态 `source` 无法区分「有 proactive 但已回答」与「当天完全没有 proactive」（两者呈现态都不是 `proactive`）。加 `result` 后可机械聚合：

- 覆盖率 = `result != 'skipped'` / 全部 `reflect_opened`
- 回答率 = `result = 'answered'` / `result != 'skipped'`
- 无视率 = `result = 'pending'` / `result != 'skipped'`（开场仍挂着没被接）

两者都由 T10 的 `findTodayOpener` 一次判定得出，不增加接口或请求。

- **不做**：不改白名单；不新增内容类属性（反思文本 / 情绪值绝不入埋点）；不用人眼核对属性名——写机械断言脚本校验（见 T30/T21）。
- **验收**：本地 SQLite 队列可见事件且属性**非空**（防白名单静默丢弃）；`analytics_consent` 未开时不出网；白名单外键的对照事件属性必须被丢弃（证明断言对回归敏感）。

### P1-2 · 语音 A 形态：系统听写（必做，但有前置验证）

**澄清：语音 A 就是语音输入**，只是实现方式不同——不自己录音+转写，而是用系统键盘的听写。用户体验是：点输入框 → 点键盘麦克风 → 说话 → 文字进输入框。iOS app 照做语音输入。

- **做法**：依赖 iOS/Android 键盘自带麦克风，`TextInput` 原生可用
- **实现代价**：**几乎零**——无新依赖、无音频上传、无新隐私链路
- **改动**：只做文案引导（提示可用键盘麦克风），**不加输入框旁的麦克风按钮**——键盘原生已有，加按钮会让用户误以为是应用内录音，凭空引出隐私预期
- **限定 1 · 覆盖率不是 100%**：需用户在「设置 → 通用 → 键盘 → 启用听写」开启。麦克风键消失的常见原因：
  - 听写开关本身是关的
  - 屏幕使用时间限制了 Siri & Dictation
  - 用了第三方键盘（Gboard、SwiftKey 不一定带苹果听写键）
  - 语言包未下载
  - 外接键盘时屏幕键盘消失（可用妙控键盘听写键，或连按两下 Control）
  - iOS 15+ 短听写在设备端运行，不需联网
  - → A 服务的是**已有听写习惯的用户**，要覆盖全量仍需 B
- **限定 2 · 可能命中的 RN bug**：`react/react-native#59406`（2026-10-23）——**iOS 16+ 新架构下，受控单行 TextInput 结束听写会把文本插入两次**。根因：`RCTTextInputComponentView` 只在 `textInputMode.primaryLanguage == "dictation"` 时回退纯文本比较，iOS 16+ 不再报告该值；旧架构检查 `dictationRecognizing`（#37188 修复 #36045），Fabric 不检查。
  - **本项目命中该组合**：RN 0.88.1 + Expo SDK 58.1.1，`app.json` 未显式设 `newArchEnabled`（SDK 55+ 默认新架构）
  - **缓解因素**：`ReflectScreen.tsx:852-861` 的输入框是**受控 + multiline**（`value={input} onChangeText={setInput} multiline`）。issue 标题与根因指向 single-line（`RCTTextInputComponentView`），multiline 走 `RCTMultilineTextInputComponentView`，**可能不受影响——但必须实测，不能假设**
- **⚠️ 前置验证项（先做，10 分钟）**：在真机 iOS 上测现有输入框 + 系统听写两件事：
  1. 说一句话后再点麦克风键，**文本是否重复**
  2. 麦克风键是否可见
  - 若重复：改造代价大（`ReflectScreen` 依赖 `value`/`onChangeText` 做草稿、清空、预填判断，改非受控影响面大），需评估等 RN 修复或本地 patch
  - 若不重复：A 照做
- **验收**：真机验证通过；系统听写可用时能正常输入；不可用时不报错

### P2 · 语音 B 形态：应用内录音 + 转写（独立排期）

- **依赖**：新增 `expo-av` + ASR 服务
- **代价**：音频上传、独立同意档（现有 `AIConsentModal` 只覆盖文本）、包体积
- **三个已知坑**：
  - 语气词删除**不能误删承担逻辑功能的词**
  - 中英混排术语要原样保留（模型倾向按音近字「纠正」）
  - 触发用长按=听写 / 双击=指令
- **C 形态（保留原始音频）不建议**：嗓音、语气、背景声可定位用户，隐私最重

### 明确不做

- 不改 onboarding 流程与落地页
- 不把 AI 对话提到主 Tab
- 不加 loading 门闸（开场是加法，失败不该让用户等）
- 不开新 proactive slot（违反 §5.19.3 一天一条铁律）
- 不为填满入口而用 AI 生成泛泛问候（违反 P0-F01 §4）
- 不拆 opener 与 `discovery_desc`
- 不新增 `message_type` 枚举值

---

## 5. 风险与边界

| 风险 | 处理 |
|---|---|
| 一天一条 proactive 已被消息中心消费，Reflect 再显示一次会重复 | 用「当天未在 Reflect 发过消息 + proactive 未被回复」双判据 |
| proactive 带 `discovery_desc`，不是纯问句 | 整条显示，不拆——发现型内容是价值本身 |
| 大量 `skipped` 导致开场长期为空 | 降级链 P0-2；且**接受**这种情况——克制是既定产品原则 |
| 开场显得「AI 在没话找话」 | 复用既有四层公式生成结果，不新增生成；开场可被忽略（不追第二次） |
| 预置内容触及敏感状态 | 只做描述性提问，不做判断/归因；内容在生成时已过闸，**展示侧不再过** |
| **系统听写在受控输入框重复插入文本** | 前置真机验证（P1-2）；若命中，评估等 RN 修复或本地 patch |
| 系统听写覆盖率非 100%（用户未开启 / 第三方键盘 / 屏幕使用时间限制） | A 定位为「已有听写习惯用户的零成本兜底」；全量覆盖靠 B |
| 语音 B 隐私 | 独立同意档；不保留原始音频 |
| 多语言（**15 语言**，v3.1 修正：`locales/` 下 16 个 .ts 含 `index.ts` 汇总入口） | opener 已有 `copy.t("msg", ...)` 机制；新增键必须 15 个语言文件全加，否则 `frontend/__tests__/i18nLocales.test.ts` 逐语言键集断言直接红（只改 zh/en 不行）；非中英语言可先填英文同值，但 PR 需标注待翻译 |

---

## 6. 待确认 / 待拍板

### 6.1 已落定（2026-12-09）

1. ✅ 失效时间：**前端按本地日判断**，不加 `expires_at`
2. ✅ 展示侧安全闸：**不过**，删掉 v2 那条
3. ✅ 轻选项：**换个问题 / 随便说说 / 今天就到这**
4. ✅ 语音 A：**只做文案引导**，不加麦克风按钮
5. ✅ proactive 模板库措辞闸测试：**已完成**（`backend/tests/test_proactive_copy_gate.py`，32 passed）。实测 15 语言 × 9 类模板 format 后全部通过，无真实违规；变异验证确认能捕获因果越界、黑名单、tail 违规三类问题
6. ✅ 语音 B：**可提前排期**，不必等埋点基线
7. ✅ **D1 埋点属性路线 = A（复用现有白名单键）**：后端与 Go 侧零改动，B03 关闭
8. ✅ **D2 既有草稿机制 = A（降级为五态之一）**：`proactive > draft > library > placeholder`，同屏互斥，保留「保存为反思」按钮
9. ✅ **D3 优先级重排（不是下调）**：P0-1 缩为 `message_type` 透传 + 识别（~5 行透传 + ~40 行识别），预算挪给 T02/T03 覆盖率埋点；T11/T12 依赖 T03 数据，阈值写死 ≥70% / 40–70% / <40%
10. ✅ **D4 真机听写验证 = 等服务部署/打包后实测**：阻塞 T40/T42，不阻塞前端主体

### 6.2 仍需确认（都不是代码任务）

1. **T01 真机听写验证**（阻塞 T40/T42，**依赖部署/打包**）：现有受控 multiline 输入框 + 系统听写，文本是否重复？麦克风键是否可见？验证清单见 `docs/reflection-input-scaffolding-tasks-2026-12-09.md` T01。
2. **T03 两周基线观测**（依赖 T02 上线，**需等两周数据**）：覆盖率 / 回答率 / 无视率三个数字；观测查询与决策规则见 task 文档 T03。
3. **语音 B 的提前触发条件**：若 A 的覆盖率实测很低（用户普遍未开启系统听写 / 用第三方键盘），B 优先级提前。建议把 `voice_dictation_used` 埋点先上，两周后看覆盖率再定——不必等全部埋点基线。

---

## 7. 预计改动面

| 文件 | 改动 |
|---|---|
| `frontend/src/services/chatHistory.ts` | `ChatMessage` 加 `message_type?: string \| null`；`mapChatHistoryItem` 透传 `h.message_type`（T10，~5 行） |
| `frontend/src/services/reflectOpener.ts`（新增） | ~60 行：五态识别 + 本地日判据，**不读接口、不插消息、不调 AI** |
| `frontend/src/screens/ReflectScreen.tsx` | T02：`loadInitial` 合并后打 `reflect_opened`；T11/T12（等 T03 数据）才做呈现态与草稿对齐 |
| `frontend/__tests__/` | T30：`reflectOpener.test.ts` / `reflectOpenerWiring.test.ts` / `reflectTracking.test.ts`（防假绿，含白名单静默丢弃对照） |
| `frontend/src/components/PromptLibrarySheet.tsx` | 0–1 处（i18n 文案，T14） |
| `frontend/src/i18n/locales/*.ts` | **15 个文件**各加 5–8 个键（v3.1 修正，原写 zh/en 各加；T14） |
| 后端 | **0 处**（P0/P1-1/P1-2）；P2 语音需新增依赖与同意档 |
| `backend/tests/` | ✅ **已完成**：`test_proactive_copy_gate.py`（32 passed，含变异验证） |

无 schema 迁移、无依赖变更（P2 除外）、无白名单变更（D1 路线 A）。

### 动手顺序（v2 · D3 重排）

1. **T20 / T00**（文档，零依赖）—— 本次已完成
2. **T10 第一步**：`message_type` 透传（T02 前提）—— 本次已完成
3. **T10 识别 + T02 覆盖率埋点** → 上线 —— 本次已完成
4. **T03 等两周数据**——期间不动 T11/T12（这是 D3 的代价，比给偶尔出现的东西加标识便宜）
5. 按 T03 数据决定 T11 / T12 / T13 / T14（≥70% 全量做；<40% 改攻 proactive 覆盖率本身）
6. **T21** 完整埋点接入（可与第 5 步并行）→ **T30** 单测 → **T50** 灰度
7. **T01**（部署/打包后你实测）→ **T40 / T42**
8. **T43 → T60** 语音 B（独立排期）
