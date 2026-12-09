# 反思入口「先问后答」改造 · Task 拆分

- 日期：2026-12-09（v2，四项决策已落定）
- 来源：`docs/reflection-input-scaffolding-proposal-2026-12-08.md`（v3）
- 状态：**TASK PLAN v2.3 / 代码任务全部 DONE（T00·T10·T11·T12·T13·T14·T20·T21·T30·T40·T60·B04）；T01·T03·T31·T42·T43 为非代码任务，按各自外部条件执行**
- 第二轮实现记录（2026-12-09）：T11 呈现态（三轻选项 + 标识）、T12 互斥、T13 派生作废、T14（15 语言 × 6 键真翻译）、T21（5 事件接入 / 第 6 个不虚接）、T40 文案、T30（+3 测试文件）；全量 **85 suites / 2170 tests 绿 + tsc exit 0 + 10/10 变异被捕获**。完整 verify 方案见 **§9**。
- 第三轮实现记录（2026-12-09）：按 `docs/voice-input-plan-b-2026-12-09.md` v2 落地 **T60 + B04**（expo-audio 录音 / qwen3-asr-flash Base64 同步转写 / 独立语音同意 / 第四池预占 / 6 次每分限流）。B04-0 真音频冒烟已过；新增后端 44 例 + 前端 41 例，**12/12 变异被捕获**；完整 verify 见 **§10**。
- 拆分原则：每个 task 单一状态（`TODO` / `BLOCKED` / `DONE`），一个 task 只做一件事，验收条件可机械判定
- 已完成前置：`backend/tests/test_proactive_copy_gate.py`（32 passed）

---

## 决策落定（2026-12-09）

| 决策 | 结论 | 影响 |
|---|---|---|
| **D1** 埋点白名单 | **路线 A：复用现有键**，后端零改动 | T20 缩为纯映射表；B03 状态转 `DONE`（零改动）；T21 保留「属性键在白名单内」单测防静默失效 |
| **D2** 既有草稿机制 | **A：降级为开场五态之一**（`draft`），仅无 proactive 时启用，同屏互斥 | T12 边界确定；保留「保存为反思」既有转化点 |
| **D3** 优先级是否重排 | **重排，但不是下调——P0-1 缩到近乎为零，预算挪给覆盖率埋点** | 见 §0.5；T10 大幅缩小；P0-2 降级链改为「看覆盖率决定」 |
| **D4** 真机听写验证 | **等服务部署/打包完成后实测** | T01 保持 `BLOCKED`，阻塞 T40/T42；不阻塞前端主体 |

### D3 的判断依据（与我最初预期相反，展开说明）

Jeffery 问「应该要改变优先级吧」，倾向是下调。我核了 proactive 三种开场的实际文案后，结论是**方向要改，但不是降**。

**proactive 三档 opener 全是完整问句**：

| opener | 实际文案（zh） | 问句 |
|---|---|---|
| `memory_opener` | 「嗨，想接着聊聊「{first}」吗？我之前一直记着。」 | ✅ |
| `mood_opener` | 「看到你最近的心情是 {mood_desc}，今天过得怎么样？」 | ✅ |
| `plain` | 「嗨，我是你的 AI 朋友。今天过得怎么样？想记录点什么吗？」 | ✅ |

拼接 `discovery_desc` 后仍以问句收尾（`discovery_service.py:88-89` 的兜底同样是问句）。

**所以「AI 已经先问了、输入框已经空了」在 proactive 存在的日子成立**——原始担忧在这部分天数已被现有产品解决。P0-1 的「接入」确实多余。

**但这不是下调的理由，因为真正的缺口换了位置：**

1. **覆盖率完全未知**。四层公式命中不足 2 层即 `skipped`（`message_generator.py:324-327`），叠加 off 档 / 剧本让路 / 危机静默 / 沉默降级 / 配额耗尽，共**六种 skipped**。「AI 已经先问了」只在部分天数成立，而**没有任何一处量化过这个比例**。
2. **在流里 ≠ 被当作开场**。proactive 混在历史气泡里，无标识、无轻选项、无未回答状态，用户可以无视它直接打字——**失败模式与空白输入框完全一致**，只是把「空白」换成了「一条可无视的气泡」。
3. **`plain` 档本身是废话级开场**。「嗨，我是你的 AI 朋友。今天过得怎么样？」正是 v3 反复强调要避免的「AI 在说废话」，它出现在四层公式命中但记忆/情绪皆空时。

**因此重排方案**：

- **P0-1 缩到近乎为零**：不插入消息、不读接口、不动后端。只做 `message_type` 透传进 `ChatMessage`（`chatHistory.ts:25-38` 漏了），约 5 行——这是识别开场的前提。
- **预算挪给覆盖率埋点**：先测两周，回答「多少天有 proactive」。**这个数字决定后面所有事**——覆盖率 80%+ 则开场态治理值得做；30% 则真正的 P0 是提高四层公式命中率或做降级链，而非给偶尔出现的东西加标识。
- **P0-2 降级链从「必做」改为「看覆盖率决定」**：其价值完全取决于覆盖率。低覆盖率下它是主角，高覆盖率下是配角。

> 一句话：v3 把力气花在「怎么让 AI 问得更好」，但真正未知的是「AI 到底问了多少天」。先测这个，再决定要不要治理呈现。

---

## 0. 拆分前的事实修正（必读，会改变 task 边界）

拆 task 前我按 v3 文档逐条比对了代码，**发现四处与代码不符**。其中两处会把 task 边界整个改掉，所以单列在前面。**这些不是 task，是 task 拆分的前提修正。**

### 修正 1 · P0-1 的前提不成立：proactive 消息**已经**在反思对话流里渲染（严重）

v3 §2.3 缺口 2 写「proactive 与反思入口断链：AI 每天生成的开场在 `chat_messages` 里，但反思屏不读；用户得点进消息中心才看到」。

**代码实证表明这条不成立：**

| 环节 | 位置 | 事实 |
|---|---|---|
| 后端历史查询不过滤类型 | `backend/repositories/chat_repository.py:173-178` | `get_history` 只按 `user_id` + `since` 过滤，**无 `message_type` 条件**——proactive 行会被返回 |
| 响应透出类型 | `backend/routers/chat.py:221` | `message_type` 已在 history 响应里 |
| 前端增量拉取全量落本地 | `frontend/src/services/chatSync.ts:76-90` | `pullChatHistory` 把**所有**返回行写进 `chatRepository`，不区分类型 |
| 反思屏合并进 messages | `frontend/src/screens/ReflectScreen.tsx:180` | `pulled.map(mapChatHistoryItem)` → 全部进 `messages` |
| 渲染无类型过滤 | `frontend/src/screens/ReflectScreen.tsx:674` | `messages.map((msg) => ...)` 直接渲染，**无 `message_type` 判断** |
| 本地缓存同样不过滤 | `ReflectScreen.tsx:153` `chatRepo.getRecent(50)` | 本地行也全量进 `messages` |

**结论：当天有 proactive 时，用户打开反思屏已经能看到这条 AI 问句。** P0-1 描述的「读不到」不存在。

**这不推翻改造价值，但把 P0-1 从「接入数据」改成「治理呈现」**：

- 真实问题不是「读不到」，而是**读到了但没被当作开场对待**：它混在历史气泡里，没有「这是今天的问题」的视觉/交互标识，没有轻选项，没有「未回答」状态，用户依然可以无视它直接打字。
- `ReflectScreen.tsx:145-250` 的 `loadInitial` 里还有一条**文档完全没提的既有机制**：`msgs.length === 0 && profile?.ai_consent` 时会调 `generateReflectionDraft()`（`:209-224`）插入一条 `isDraft: true` 的 AI 消息。**新用户首屏已经有一句 AI 草稿**，不是空白。
- 因此 P0-1 的正确形态是：**识别当天 proactive 行 → 提升为「今日开场」态（带标识 + 轻选项 + 埋点）**，而不是「读取并插入」。

> ⚠️ 这条必须你确认后我才能定 P0-1 的 task 内容。若你认为「已经在流里」这个事实改变了优先级，整个 P0 档可以重排。

### 修正 2 · 埋点属性全部会被白名单丢弃，P1-1 不是「只调 track」（严重）

v3 P1-1 写「**文件**：只调 `services/analytics.ts:56` `track`，不改实现」，并列出属性 `opener_source` / `latency_ms` / `input_source` / `dwell_ms` / `length`。

**这些属性名一个都不在白名单里，会被 `sanitize()` 静默丢弃**：

- `frontend/src/services/analytics.ts:22-42` `ALLOWED_PROPERTY_KEYS` 只含 23 个键：`screen` / `screen_from` / `screen_to` / `section` / `feature` / `action` / `source` / `trigger` / `result` / `reason` / `duration_ms` / `count` / `value` / `tier` / `language` / `platform` / `app_version` / `locale` / `is_new_user` / `streak_count` / `relationship_level`
- `sanitize()`（`:45-55`）对白名单外的键**直接丢弃且不报错**——事件会入队，但属性全空
- 后端 `backend/services/analytics_service.py:36-63` 有一份**必须逐字对齐**的同名白名单
- `backend/tests/test_n8_batch1_contract.py:101` 断言 Python 侧与 `go-core/internal/domain/analytics.go::AllowedPropertyKeys` **集合完全相等**

**所以 P1-1 有两条路，必须先拍板**（见 §5 决策 D1）：

- **路线 A（推荐）**：复用现有键，不动白名单。`opener_source` → `source`；`latency_ms`/`dwell_ms` → `duration_ms`；`input_source` → `section` 或 `trigger`。代价：语义靠约定，跨事件复用 `source` 需靠 `feature` 区分。
- **路线 B**：新增 `opener_source` 等键。要同时改前端 + 后端 + **Go 侧**三处白名单，并跑 `test_n8_batch1_contract.py`。代价明显更大，收益是语义清晰。

> 我倾向 A。理由：白名单的注释明确写了「多一个可以出网的键」是要付代价的，而这次要的语义用 `source` + `feature` 完全能表达。

### 修正 3 · i18n 改 15 个文件，不是 2 个（中等）

v3 §7 写「`frontend/src/i18n/locales/zh.ts` / `en.ts` 各加 5–8 个键」。

实际：`frontend/src/i18n/locales/` 下有 **15 个语言文件**（de/en/es/fr/id/it/ja/km/ko/ms/pt/ru/th/vi/zh），`reflect` 段在 15 个文件里**都是 38 个键，完全一致**。且 `frontend/__tests__/i18nLocales.test.ts` 是逐语言断言键完整性的守卫——**只改 zh/en 会让这个测试直接红**。

→ i18n 相关 task 的改动面是 15 个文件，或明确走「先 zh/en + 其余语言同值占位」并接受测试约束（该测试要求键存在，不要求翻译质量）。

### 修正 4 · 文档未提的既有草稿机制（中等，影响 P0-2）

`ReflectScreen.tsx:209-224`：无历史对话且已同意 AI 数据共享时，会调 `generateReflectionDraft()` 插入 `isDraft: true` 的 AI 消息（带「保存为反思」按钮，见 `:755-786`）。

**P0-2 降级链必须把它算进去**——否则会出现「proactive 开场」与「草稿气泡」同时存在，或降级链重复造出同类东西。草稿机制的去留需要拍板（见 §5 决策 D2）。

---

## 1. Task 总览（v2 · 按 D1–D4 重排）

| ID | Task | 端 | 状态 | 依赖 | 阻塞 | 变化 |
|---|---|---|---|---|---|---|
| T00 | 修正 v3 文档**五处**事实错误 | 文档 | `DONE` | — | — | v3.1 已落文档，五处均有代码行号支撑 |
| T01 | 真机系统听写验证 | 人工 | `BLOCKED` | 服务部署/打包 | T40 T42 | 非代码任务；checklist 已交付（§2 T01），阻塞原因不是代码 |
| **T02** | **proactive 覆盖率埋点先行** | 前端 | `DONE` | T10 透传 | T03 T12 | `reflect_opened` 已接入，属性走白名单现有键，最小实现零 UI |
| **T03** | **覆盖率基线观测（两周）** | 数据 | `BLOCKED` | T02 + 两周数据 | T11 T12 T13 | 非代码任务；基线脚本已交付并自检通过（§8），等数据 |
| **T10** | **透传 `message_type` + 开场识别** | 前端 | `DONE` | T00 | T11 T12 T13 | ~5 行透传 + ~80 行识别模块；零请求、零插入、不调 AI |
| T11 | 开场呈现态（标识 + 轻选项） | 前端 | `DONE` | T10 | T14 | 派生状态 + 三轻选项；按 Jeffery 要求实现，是否启用由 T03 数据/灰度决定 |
| T12 | 降级链与草稿机制对齐 | 前端 | `DONE` | T10 | T14 | `reconcileOpenerFlags` 硬互斥：同屏最多一条开场 |
| T13 | 奇怪用户兜底行为 | 前端 | `DONE` | T10 | T14 | 开场态派生：用户发言（含危机 fallback）自动作废 |
| T14 | i18n 15 语言文案 | 前端 | `DONE` | T11 T12 T13 | T30 | 6 键 × 15 语言真翻译，107 例守卫全过 |
| T20 | 埋点映射表定稿（路线 A） | 前端 | `DONE` | — | T21 | 落成 `reflectTracking.ts` 代码常量（不是文档表）；后端零改动 |
| T21 | 埋点接入 | 前端 | `DONE` | T20 | T31 | 五事件接入（第 6 个 A 形态不虚接）；属性走构造器 + 白名单 |
| T30 | 前端单测 | 前端 | `DONE` | T14 T21 | T50 | +3 测试文件；全量 2170 tests 绿；10/10 变异被捕获 |
| T31 | 埋点基线观测（两周） | 数据 | `BLOCKED` | T21 + 两周数据 | T43 | 非代码任务；脚本已交付，等数据 |
| T40 | 语音 A 文案引导 | 前端 | `DONE` | T01 | T50 | 只做文案 + 15 语言；不加按钮/依赖/权限 |
| T42 | 语音 A 听写兼容处理 | 前端 | `BLOCKED` | T01 真机结果 | T50 | 非代码任务：结果未出，不能假设要不要改输入框 |
| T43 | 语音 B 排期决策 | 决策 | `BLOCKED` | T31 | T60 | 非代码任务：等两周埋点数据 |
| T50 | 灰度与验收 | 全端 | `BLOCKED` | T30 T40 T42 | — | — |
| T60 | 语音 B 实现（前端） | 前端 | `DONE` | ~~T43~~ 按 Jeffery 要求提前实现 | — | expo-audio 长按录音 + multipart 上传 + 可编辑回填 + 15 语言；详见 §10 |
| B01 | 确认 proactive 无需新接口 | 后端 | `DONE` | — | — | 已核实，零改动 |
| B02 | 确认展示侧不过安全闸 | 后端 | `DONE` | — | — | 已核实，零改动 |
| B03 | 确认埋点白名单是否需改 | 后端 | `DONE` | D1 | — | **D1 选 A → 零改动，关闭** |
| B04 | 语音 B 后端 | 后端 | `DONE` | ~~T43~~ 按 Jeffery 要求提前实现 | — | 同意 v2 + ASR 端点 + 第四池预占 + 限流；契约已重导，详见 §10 |

**状态口径**：`TODO` 可立即开始 / `BLOCKED` 有未解依赖或未拍板 / `DONE` 已完成并验证。

**v2 关键变化**：
- **T02/T03 新增并插到最前**——覆盖率是所有后续判断的前提（D3）
- **T10 大幅缩小**——不插入消息、不读接口、不动后端，只做 `message_type` 透传 + 识别
- **T11/T12 新增依赖 T03**——覆盖率数据决定它们是否值得做、做到什么程度
- **B03 关闭**——D1 选路线 A，后端零改动

**已完成**：全部代码任务（T00·T10·T11·T12·T13·T14·T20·T21·T30·T40）。**当前可立即开始的**：无；剩余均为非代码任务（T01/T42 真机、T03/T31 等数据、T43 决策）。

---

## 2. 前端 Task 详情

### T00 · 修正 v3 文档四处事实错误

- **状态**：`TODO`
- **端**：文档
- **文件**：`docs/reflection-input-scaffolding-proposal-2026-12-08.md`
- **做什么**：按 §0 的四条修正改文档
  1. §2.3 缺口 2「反思屏不读 proactive」→ 改为「已渲染但未作为开场治理」，补六处代码位置
  2. P1-1「只调 track，不改实现」→ 改为「属性名受白名单约束」，列出两条路线
  3. §7 i18n「zh/en 各加 5–8 键」→ 改为 15 语言 + `i18nLocales.test.ts` 约束
  4. 补 `generateReflectionDraft` 既有草稿机制（`ReflectScreen.tsx:209-224`）进 §2.2 与 P0-2
  5. **新增**：§0.5 补 proactive 三档 opener 文案实证（全为问句）+ 覆盖率未知这个真实缺口
- **验收**：文档内不再出现与代码矛盾的断言；五处修正各有代码行号支撑
- **不做**：不因为修正而删掉改造目标——「开场治理」仍然要做

### T02 · proactive 覆盖率埋点先行（新增 · D3 第一优先）

- **状态**：`TODO`（**无依赖，可立即开始**）
- **端**：前端
- **文件**：`frontend/src/screens/ReflectScreen.tsx`、`frontend/src/services/chatHistory.ts`
- **为什么排第一**：整个改造的未知量不是「怎么让 AI 问得更好」，而是「**AI 到底问了多少天**」。六种 `skipped` 条件（`message_generator.py:324-327` 四层公式不足 2 层 + off 档 / 剧本让路 / 危机静默 / 沉默降级 / 配额耗尽）意味着 proactive 并非每天都有，**而这个比例从未被量化**。先测它，才知道 T11/T12 值不值得做。
- **做什么**：
  - 依赖 T10 的 `message_type` 透传（**故本 task 实际需先做那 5 行透传**，或与 T10 合并首步）
  - 进入反思屏时打点：当天有无 proactive、proactive 是否已被回答
  - 属性走白名单现有键（D1 路线 A）：
    | 事件 | 属性映射 |
    |---|---|
    | `reflect_opened` | `feature: 'reflect_opener'` + `source: proactive\|none` |
  - **最小实现**：只测覆盖率，不做开场态、不做轻选项
- **验收**：
  - 本地队列可见事件且属性**非空**（防白名单静默丢弃）
  - 断网时事件仍入队
  - 不新增任何 UI
- **不做**：不做开场标识、不做轻选项、不改降级链——那些等 T03 数据

### T03 · 覆盖率基线观测（两周）（新增）

- **状态**：`BLOCKED`（依赖 T02 上线 + 两周数据；**不是代码没写完**）
- **端**：数据
- **已交付工具**：`scripts/reflect_opener_baseline.py`（`--self-test` 已通过）
  - 聚合口径写死：覆盖率 = `result != skipped` / 总数；回答率 = `answered` / 有 proactive；无视率 = `pending` / 有 proactive
  - 三档决策规则写死在 `classify()`，**看到数据后不许改**
  - 防假绿守卫：`NO_DATA`（0 条事件）、`LOW_SAMPLE`（默认 <50 条）、零分母（`answer_rate`/`ignore_rate` 返回 null 而非 0）、聚合不自洽（`INVALID`）——四种情况都不给业务结论
  - 用法：`python3 scripts/reflect_opener_baseline.py --self-test`；线上查数需 `POSTHOG_PERSONAL_API_KEY` + `POSTHOG_PROJECT_ID`（Personal API Key，不是 capture 用的 project key）
- **做什么**：观察两周，回答三个问题
  1. **覆盖率**：多少比例的「打开反思屏」当天有 proactive？
  2. **回答率**：有 proactive 时，用户接着它写的比例？
  3. **无视率**：有 proactive 时，用户直接另起话题的比例？
- **验收**：三个数字都有，且能按「有/无 proactive」分组对比
- **决策规则**（先写死规则，避免看到数据后自我说服）：
  | 覆盖率 | 结论 | 后续动作 |
  |---|---|---|
  | **≥ 70%** | 开场态治理值得做 | T11/T12 全量做 |
  | **40%–70%** | 两者都要 | T11 做轻选项；T12 降级链补齐无 proactive 的日子 |
  | **< 40%** | 主次颠倒 | **真正的 P0 是提高 proactive 覆盖率**（放宽四层公式门槛或补降级内容），T11 降级为可选 |
- **不做**：不在无数据时拍阈值（v3 已明确否定 `none<20%` / `edited>30%` 这类无依据数字）

### T10 · 透传 `message_type` + 开场识别（v2 大幅缩小）

- **状态**：`BLOCKED`（依赖 T00）
- **端**：前端
- **文件**：`frontend/src/services/chatHistory.ts`、`frontend/src/services/reflectOpener.ts`（新增，**~40 行**，原估 80–120 行）
- **v2 缩小的原因**：D3 确认 proactive 已在流里渲染，**不需要插入消息、不需要读接口、不需要动后端**。原方案里「读取并插入」那部分整个删掉。
- **做什么**：
  - **第一步（~5 行，必做）**：`mapChatHistoryItem`（`chatHistory.ts:25-38`）**漏传 `message_type`**——补进 `ChatMessage` 接口与映射函数。这是识别开场的前提，也是 T02 的依赖。
  - `findTodayOpener(messages, now)`：从已有 `messages` 识别当天 proactive 行
    - 判据：`message_type === 'proactive'` **且** 本地日为今天 **且** 其后无用户消息
  - `resolveOpenerState(...)`：返回 `proactive` / `library` / `draft` / `placeholder` / `none` 五态之一
  - 降级链（D2 定稿）：当天 proactive → 既有 `isDraft` 草稿 → 提示库问句（失败跳过）→ 静态占位文案
  - **降级一律不用 AI 生成**（PRD P0-F01 §4「宁可不发也不发泛泛问候」）
- **验收**：
  - 单测覆盖五态 + 三种边界（当天无 proactive / 已回答 / 跨日）
  - 不发任何网络请求（提示库读取除外，失败不阻塞）
  - 断网时纯本地可跑
- **不做**：不改 `loadInitial`（那是 T11）；不新建后端接口；**不插入任何新消息**

### T11 · 开场呈现态（标识 + 轻选项）

- **状态**：`BLOCKED`（依赖 T10 **与 T03 覆盖率数据**）
- **端**：前端
- **文件**：`frontend/src/screens/ReflectScreen.tsx`
- **⚠️ T03 依赖说明**：若覆盖率 < 40%，本 task 降级为可选——给一个偶尔才出现的东西加标识是浪费。**先看数据再动手。**
- **做什么**：
  - `loadInitial`（`:145-250`）末尾接入 `resolveOpenerState`，把开场消息标记为开场态（新增 `isOpener?: boolean` 到 `ChatMessage`）
  - 开场气泡加视觉标识（复用 `styles.bubbleDraft` 同类思路，不新造设计语言）
  - 未回答时在输入框上方渲染三个轻选项：
    | 选项 | 覆盖状态 | 行为 |
    |---|---|---|
    | 换个问题 | 「这个答不上来」 | 从提示库换一条 |
    | 随便说说 | 「不想被这个问题框住」 | 输入框 placeholder 改为「想到什么写什么，不用管上面的问题」 |
    | 今天就到这 | 「今天不想写」 | 结束，不留负罪感 |
  - 「不追问第二次」：用户已回答或已选过轻选项后，不再渲染选项
- **验收**：
  - 当天有 proactive 且未回答 → 开场带标识 + 三个选项可见
  - 回答后选项消失，不重复追问
  - 输入框在开场态下**保持为空**（v3 核心取向：AI 先问，不预填）
- **不做**：不预填用户输入框；不加 loading 门闸；不把 AI 提到主 Tab

### T12 · 降级链与草稿机制对齐（D2 已选 A）

- **状态**：`BLOCKED`（依赖 T10 **与 T03 覆盖率数据**）
- **端**：前端
- **文件**：`frontend/src/screens/ReflectScreen.tsx`
- **D2 定稿**：草稿机制**降级为开场五态之一**（`draft`），仅在无 proactive 时启用，与开场态**同屏互斥**。保留「保存为反思」既有转化点（`:755-786`）。
- **⚠️ T03 依赖说明**：降级链的价值与覆盖率成反比——覆盖率高时它是配角，覆盖率低时它是主角。**先看数据再决定做到什么程度。**
- **做什么**：
  - 现状 `:209-224`：`msgs.length === 0 && profile?.ai_consent` 才生成草稿——需扩展为「无 proactive 时的降级态之一」，而非仅「无历史时」
  - 明确优先级：**proactive > draft > 提示库 > 静态占位**
  - 硬约束：**同屏最多一条开场**，`isDraft` 与 `isOpener` 不得同时为真
- **验收**：任一状态下屏幕上最多一条开场；五态优先级单测覆盖；`isDraft` 与 `isOpener` 互斥有断言
- **不做**：不改 `generateReflectionDraft` 后端实现；不移除「保存为反思」按钮

### T13 · 奇怪用户兜底行为

- **状态**：`BLOCKED`（依赖 T10）
- **端**：前端（多数为「不做处理」，少数需 UI）
- **文件**：`frontend/src/screens/ReflectScreen.tsx`
- **做什么**：按 v3 §P0-3 兜底表逐档确认行为，**大部分是「确认不做额外处理」**：

| 用户行为 | 处理 | 本 task 是否需改代码 |
|---|---|---|
| 不回答，直接说别的 | 允许，问题作废 | 否（开场态自然失效） |
| 只回「不知道」/ 单字 | 不追问第二次，给三选项 | 是（T11 已做） |
| 只发 emoji | 当情绪签到处理 | 否（已有 `MOOD_EMOJIS`） |
| 答非所问 | 不纠正，按用户话题走 | 否 |
| 长篇大论 | 正常接 | 否 |
| 危险/自伤 | 走 `crisis_intercept`，开场立刻作废 | **是——需确认开场态在危机命中时被清除** |
| 骚扰/试探 AI 身份 | 走 `banned_hit` / `attribution_hit` | 否（后端已拦） |
| 非预期语言 | 按 `language_used` fallback | 否 |

- **验收**：危机命中时开场态被清除且不渲染轻选项（这条必须单测覆盖）
- **不做**：不在前端做内容判断；不复制后端安全逻辑

### T14 · i18n 15 语言文案

- **状态**：`BLOCKED`（依赖 T11 T12 T13 的键清单）
- **端**：前端
- **文件**：`frontend/src/i18n/locales/*.ts`（**15 个**）
- **做什么**：
  - 在 `reflect` 段新增键（三个轻选项 + 开场标识 + 随便说说 placeholder + 听写引导），预计 5–8 个
  - **15 个文件都要加**——`frontend/__tests__/i18nLocales.test.ts` 逐语言断言键完整性，只改 zh/en 会直接红
  - 非中英语言可先填英文同值（该测试只要求键存在，不校验翻译质量），但需在 PR 里标注待翻译
- **验收**：`npx jest __tests__/i18nLocales.test.ts` 通过；15 语言 `reflect` 段键数一致
- **不做**：不删现有 38 个键中的任何一个

### T20 · 埋点映射表定稿（D1 已选路线 A）

- **状态**：`TODO`（**无依赖，可立即开始**）
- **端**：前端（**后端零改动** —— D1 选路线 A，B03 已关闭）
- **文件**：只写映射表，**不改** `frontend/src/services/analytics.ts` 白名单
- **做什么**：把 v3 P1-1 的六个事件属性映射到现有白名单键

| 事件 | v3 原属性 | **路线 A 映射（已定稿）** | 白名单校验 |
|---|---|---|---|
| `reflect_opened` | `opener_source` | `feature: 'reflect_opener'` + `source: proactive\|library\|draft\|placeholder\|none` | `feature` ✅ `source` ✅ |
| `reflect_opener_action` | `action` | `action: answered\|ignored\|swapped` | `action` ✅ |
| `reflect_input_started` | `latency_ms` | `duration_ms` | `duration_ms` ✅ |
| `reflect_sent` | `input_source` | `section: opener_answered\|free_text\|emoji` | `section` ✅ |
| `reflect_abandoned` | `dwell_ms` | `duration_ms` | `duration_ms` ✅ |
| `voice_dictation_used` | `length` | `value` | `value` ✅ |

- **验收**：所有属性名都在 `ALLOWED_PROPERTY_KEYS`（`analytics.ts:22-42`）内——**写一个断言脚本机械校验，不靠人眼核对**
- **不做**：不改白名单；不新增内容类属性（反思文本/情绪值绝不入埋点）

### T21 · 埋点接入

- **状态**：`BLOCKED`（依赖 T20）
- **端**：前端
- **文件**：`frontend/src/screens/ReflectScreen.tsx`、`frontend/src/components/PromptLibrarySheet.tsx`
- **做什么**：按 T20 映射表接入六个事件；现有 5 个 `track()` 调用（`ReflectScreen.tsx:337/489/514/520/812`）保持不动
- **验收**：
  - 本地队列可见全部六个事件且属性**非空**（这条是防「白名单静默丢弃」的兜底校验）
  - `analytics_consent` 未开时不出网
  - **补一条单测**：断言这六个事件的属性键全在白名单内——防止后人改属性名再次静默失效
- **不做**：不改 `track()` 实现

### T30 · 前端单测

- **状态**：`BLOCKED`（依赖 T14 T21）
- **端**：前端
- **文件**：`frontend/__tests__/` 新增（现有 66 个测试文件可参考写法）
- **做什么**：
  - `reflectOpener.test.ts`：五态 + 边界（当天无 proactive / 已回答 / 跨日 / 断网）
  - `reflectOpenerWiring.test.ts`：开场态与草稿态互斥、危机命中时开场清除
  - `reflectTracking.test.ts`：六事件属性键在白名单内
- **验收**：`cd frontend && npx jest __tests__/reflectOpener __tests__/reflectOpenerWiring __tests__/reflectTracking` 全绿；`npx tsc --noEmit` 无错
- **不做**：不做真机 E2E

### T40 · 语音 A 文案引导

- **状态**：`BLOCKED`（依赖 T01 验证结果）
- **端**：前端
- **文件**：`frontend/src/screens/ReflectScreen.tsx` + i18n
- **做什么**：只做文案引导（提示可用键盘麦克风），**不加输入框旁的麦克风按钮**——键盘原生已有，加按钮会让用户误以为是应用内录音，凭空引出隐私预期
- **验收**：文案在 15 语言下可显示；不新增任何依赖
- **不做**：不加 `expo-av`；不加录音权限申请

### T42 · 语音 A 听写兼容处理

- **状态**：`BLOCKED`（依赖 T01）
- **端**：前端
- **文件**：`frontend/src/screens/ReflectScreen.tsx`（`:852-861` 输入框）
- **做什么**：
  - **若 T01 验证文本不重复**：本 task 降为 `DONE`，无需改动
  - **若重复**（命中 `react/react-native#59406`）：评估两条路——等 RN 修复，或本地 patch。`ReflectScreen` 依赖 `value`/`onChangeText` 做草稿、清空、预填判断，改非受控影响面大，**必须先评估再动手**
- **验收**：真机听写输入不重复；现有草稿/清空/发送逻辑无回归
- **不做**：不在未验证前改输入框受控方式

### T50 · 灰度与验收

- **状态**：`BLOCKED`（依赖 T30 T40 T42）
- **端**：全端
- **做什么**：
  - 先埋点上线（T21）跑两周基线，**再定阈值**——v3 已明确不预设 `none<20%` / `edited>30%` 这类无依据数字
  - 灰度观察：开场覆盖率、五态分布、首次输入耗时、放弃率
- **验收**：两周数据可回答「预置开场是否被回答 / 被忽略 / 被换掉」；阈值有基线支撑
- **不做**：不在无基线时拍阈值

---

## 3. 后端 Task 详情

### 后端总体结论：P0/P1 档**零改动**，但有 3 个「必须确认不需改」的检查点

v3 文档说「后端 0 处」。我核实后**认同这个结论**，但它成立的前提是三个检查点都通过。这三个检查点本身是 task。

| ID | Task | 状态 | 说明 |
|---|---|---|---|
| B01 | 确认 proactive 无需新接口 | `DONE` | 已核实，零改动 |
| B02 | 确认展示侧不过安全闸 | `DONE` | 已核实，零改动 |
| B03 | 确认埋点白名单是否需改 | `DONE` | **D1 选路线 A → 零改动，关闭** |

### B01 · 确认 proactive 无需新接口

- **状态**：`DONE`（已核实，零改动）
- **端**：后端（核查）
- **核实结论**：
  - `backend/repositories/chat_repository.py:173-178` `get_history` 不过滤 `message_type`，proactive 行会被返回
  - `backend/routers/chat.py:221` 响应已含 `message_type`
  - `frontend/src/services/chatSync.ts:76-90` 增量拉取全量落本地
  - → **前端从已有 `messages` 里识别即可，无需新接口、无需新字段、无需迁移**
- **验收**：✅ 结论已写入 §0 修正 1；后端无 diff
- **⚠️ 唯一缺口**：`mapChatHistoryItem`（`chatHistory.ts:25-38`）**没把 `message_type` 透传进 `ChatMessage`**。这是**前端**改动（T10 第一步），不是后端。

### B02 · 确认展示侧不过安全闸

- **状态**：`DONE`（已核实，零改动）
- **端**：后端（核查）
- **核实结论**：
  - LLM 产出在 `backend/services/message_generator.py:355-361` 已过 `safety_service.check_or(..., scope="assertion")`，命中即回退模板并 `mark_fallback`
  - 模板产出由人工撰写保证；`filter_template`（`backend/ai/safety.py:412`）自身定位是「静态模板文案出口的确定性闸……不调 LLM」
  - **展示侧不能过 `filter_template`**：它命中返回 `""` 且**无降级路径**，会让开场直接变空白——正好制造要消灭的问题
  - 措辞闸已由 `backend/tests/test_proactive_copy_gate.py` 覆盖（32 passed，含变异验证）
- **验收**：✅ 结论已写入 §0；后端无 diff
- **不做**：不在前端或展示侧加任何安全过滤

### B03 · 确认埋点白名单是否需改

- **状态**：`DONE`（**D1 选路线 A → 后端零改动，关闭**）
- **端**：后端
- **结论**：D1 定为路线 A（复用现有键），**后端与 Go 侧均不需改动**。
  - `backend/services/analytics_service.py:36-63` 白名单不动
  - `go-core/internal/domain/analytics.go::AllowedPropertyKeys` 不动
  - `test_n8_batch1_contract.py:101` 的集合相等断言天然满足，**无跨端对账风险**
- **验收**：✅ 后端无 diff；`pytest backend/tests/test_n8_batch1_contract.py` 无需重跑（白名单未变）
- **若将来改走路线 B 的代价**：三端同步加键，漏改 Go 侧 `test_n8_batch1_contract.py:101` 会直接红

### B04 · 语音 B 后端（2026-12-09 落地）

- **状态**：`DONE`（按 Jeffery 要求提前实现，T43 拍板流程仍未走，代码先行）
- **端**：后端
- **做什么**：`POST /voice/transcribe` multipart 上传 + `qwen3-asr-flash` Base64 同步转写；`voice_processing` 独立同意（台账 v2）；第四池按秒预占/release；6 次/分限流；魔数 + 5MB + 90s 校验；保守后处理。
- **三个已知坑的处理**：
  - 语气词：只折叠连续重复，单次「嗯」不动（`postprocess_transcript`）
  - 中英混排术语：不做字符级纠错，ITN 显式关闭，纠错权交给可编辑输入框
  - 触发方式：长按 = 听写，短按不录音（`HOLD_TO_RECORD_MS`）
- **不做**：不保留原始音频（不落持久存储；OS 临时文件随请求/进程结束消失）、不改发送链路、不加 schema 迁移。
- **方案外补的两处**：① `python-multipart` 缺失会让 FastAPI 在注册路由时直接 RuntimeError，已加进 requirements + 运行/开发锁；② SDK 58 的 `FileSystem.cacheDirectory` 与 legacy `deleteAsync` 会运行时抛错，改用 `Paths.cache` + `new File(uri).delete()`。

---

## 4. 依赖关系图（v2）

```
T00（文档修正）─────────────────────────────┐
                                            │
T02（覆盖率埋点）──→ T03（两周基线）─────────┤ ← D3：数据决定后续优先级
  ↑ 依赖 message_type 透传（T10 第一步）     │
                                            ↓
T10（透传 + 识别）──┬─→ T11（呈现态）──┐
                     ├─→ T12（草稿对齐）─┼─→ T14（i18n×15）──┐
                     └─→ T13（兜底）─────┘                    │
                                                              │
T20（映射表定稿）──→ T21（埋点接入）──────────────────────────┤
                                                              ↓
                                                          T30（单测）
                                                              │
T01（真机听写）──┬─→ T40（文案引导）──────────────────────────┤
  ↑ 等部署/打包  └─→ T42（兼容处理）──────────────────────────┤
                                                              ↓
                                                          T50（灰度验收）
                                                              │
                                                        T31（两周基线）
                                                              ↓
                                                        T43（语音 B 决策）
                                                              ↓
                                                        T60（语音 B 实现）
```

**关键路径（v2.2 现状）**：全部代码任务 ✅ → **T03/T31（两周数据，BLOCKED）** → T43 决策 → T50 灰度；T01 真机 → T42 → T50（并行）

> **注意**：关键路径上现在有一个**两周的数据等待**。这是 D3 的代价——但比「给一个偶尔才出现的东西加标识」便宜。

**已完成**：全部代码任务（T00/T10/T11/T12/T13/T14/T20/T21/T30/T40）。**当前可立即开始的**：无，剩余均依赖真机或两周数据。

**被 T03 阻塞的**：T11、T12 —— 覆盖率数据决定它们是否值得做、做到什么程度

**被部署阻塞的**：T01 → T40/T42（D4）

---

## 5. 决策记录（已全部落定）

### D1 · 埋点属性路线 → **A（复用现有键）** ✅

- **结论**：复用现有白名单键，`opener_source`→`source`、`latency_ms`/`dwell_ms`→`duration_ms`、`input_source`→`section`、`length`→`value`
- **影响**：后端零改动、无跨端对账风险；B03 关闭
- **代价**：语义靠 `feature` + `source` 组合约定，需在 T20 映射表里写清楚

### D2 · 既有草稿机制 → **A（降级为五态之一）** ✅

- **结论**：草稿降级为开场五态之一（`draft`），仅无 proactive 时启用，同屏互斥
- **影响**：保留「保存为反思」既有转化点（`ReflectScreen.tsx:755-786`）；T12 边界确定
- **优先级链**：proactive > draft > 提示库 > 静态占位

### D3 · 优先级是否重排 → **重排，但不是下调** ✅

- **Jeffery 的倾向**：应该下调优先级
- **我的结论**：方向要改，但**不是降**——P0-1 缩到近乎为零，预算挪给覆盖率埋点
- **依据**（详见文档开头 §决策落定）：
  1. proactive 三档 opener **全是完整问句**（`memory_opener` / `mood_opener` / `plain` 均已实证），所以「AI 已先问、输入框已空」在有 proactive 的日子成立 → P0-1 的「接入」确实多余
  2. **但覆盖率从未被量化**——六种 `skipped` 条件（`message_generator.py:324-327` + off 档 / 剧本让路 / 危机静默 / 沉默降级 / 配额耗尽）意味着 proactive 并非每天都有
  3. **在流里 ≠ 被当作开场**——无标识、无轻选项、无未回答状态，失败模式与空白输入框一致
  4. `plain` 档本身是废话级开场（「嗨，我是你的 AI 朋友。今天过得怎么样？」），正是 v3 要避免的
- **重排结果**：
  - T10 大幅缩小（~120 行 → ~40 行，只做透传 + 识别）
  - **T02/T03 新增并插到最前**——覆盖率是所有后续判断的前提
  - T11/T12 新增依赖 T03，并写死决策规则（≥70% 全量做 / 40–70% 两者都要 / <40% 主次颠倒）

### D4 · 真机听写验证 → **等服务部署/打包后实测** ✅

- **结论**：T01 保持 `BLOCKED`，阻塞 T40/T42；**不阻塞前端主体**
- **验证内容**（部署后约 10 分钟）：
  1. 进反思屏，说一句话，再点一次麦克风键，**文本是否出现两遍**
  2. 麦克风键是否可见
- **影响**：语音 A 的两个 task 顺延；前端主体（T00/T02/T10/T20）不受影响

---

## 6. 建议动手顺序（v2.1 · ✅ 表示本轮已完成）

1. ✅ **T20** 映射表定稿——落成 `src/services/reflectTracking.ts` 代码常量（非文档表）
2. ✅ **T00** v3 文档五处事实修正（v3.1）
3. ✅ **T10 第一步** ~5 行 `message_type` 透传 + `reflectOpener.ts` 五态识别
4. ✅ **T02** 覆盖率埋点最小实现（未上线；上线由你决定）
5. ⏳ **T03**（等两周数据）—— **期间不要动 T11/T12**
6. 按 T03 数据决定：**T11 / T12 / T13 / T14**（覆盖率 ≥70% 全量做；<40% 则改攻 proactive 覆盖率本身）
7. **T21**（完整埋点接入，可与 6 并行）
8. **T30**（单测）
9. **T01**（你，部署/打包后）→ **T40 / T42**
10. **T50**（灰度）
11. **T43 → T60**（语音 B，独立排期）

---

## 7. 明确不做

- 不改 onboarding 流程与落地页
- 不把 AI 对话提到主 Tab
- 不预填用户输入框（v3 核心取向：AI 先问，输入框保持空）
- 不加 loading 门闸（开场是加法，失败不该让用户等）
- 不开新 proactive slot（违反 §5.19.3 一天一条铁律）
- 不为填满入口而用 AI 生成泛泛问候（违反 P0-F01 §4）
- 不拆 opener 与 `discovery_desc`（`message_generator.py:461-465` 拼成一条，拆开会丢价值）
- 不新增 `message_type` 枚举值
- 不加 `expires_at` 字段（前端按本地日判断）
- 不在展示侧过任何安全闸
- 不新增内容类埋点属性

---

## 8. Verify 设计：怎么证明测试不是假绿

### 8.1 四层验证结构（本轮已实现 1–3 层，第 4 层靠人/数据）

| 层 | 防的假绿 | 文件 / 工具 | 状态 |
|---|---|---|---|
| L1 纯函数 | 五态判据写错、跨日/已回答边界漏判 | `__tests__/reflectOpener.test.ts`（17 例） | ✅ 35 例全绿（含 L2/L3） |
| L2 数据链路 | **函数对但 `message_type` 没透传**——手工构造 ChatMessage 的测试会漏掉 | `reflectOpener.test.ts` 末组：真实 `mapChatHistoryItem` → `findTodayOpener` | ✅ |
| L3 埋点契约 | `track()` 被调用 ≠ 属性真的落库；白名单外键被 `sanitize()` 静默丢弃 | `reflectTracking.test.ts`：spy `enqueue` → 真 SQLite 读回 + 静默丢弃对照实验 | ✅ |
| L3.5 接线 | 纯函数/映射表对了但没接进 `loadInitial`，或绕过映射表内联属性 | `reflectOpenerWiring.test.ts`：源码结构断言 | ✅ |
| L4 变异验证 | **上面所有测试本身是不是假的** | `frontend/scripts/verify-opener-mutations.sh` | ✅ 4/4 变异被捕获 |
| L5 真机 / 基线 | 代码层全绿但真机行为不同、数据不支持结论 | T01 checklist / T03 基线脚本 | ⏳ 外部条件 |

### 8.2 关键设计决策：映射表是代码，不是文档

T20 原写「只写映射表」。若映射表留在文档表格里，测试无法驱动它——文档写 `source`，代码写 `opener_source`，测试照样绿。因此定稿落成 `src/services/reflectTracking.ts` 的 `REFLECT_TRACKING_KEYS` + `reflectOpenedProperties()`，并让 `analytics.ts` export 同一份 `ALLOWED_PROPERTY_KEYS` 供契约测试读取。**测试读的是生产代码用的同一份集合，不是复制表**——复制表两边一起改还会绿，正是要防的假绿。

### 8.3 变异验证结果（2026-12-09 实跑，含 T11–T21 扩展）

```
bash frontend/scripts/verify-opener-mutations.sh
基线 OK
PASS 删掉 message_type 透传 / 去掉跨日判据 / 映射表改用白名单外键 / 埋点绕过映射表
PASS 互斥失效：有开场时不清草稿标记
PASS 派生状态退化：showOptions 恒真（不追问第二次失效）
PASS 危机场景失效：不再按 messages 重算开场态
PASS 三个轻选项少一个 / T21 埋点漏接 reflect_sent / i18n 某语言漏一个键
结论：10/10 变异均被捕获，这组测试没有假绿。
```

脚本在 `mktemp` 临时副本上改代码，**不碰工作区**；以后改了实现/测试，重跑一次即可确认闸门仍有效。

### 8.4 一键验收命令

```bash
cd frontend
npx jest --watchman=false --runInBand      # 全量
npx tsc --noEmit
bash scripts/verify-opener-mutations.sh    # 10/10
cd ..
python3 scripts/reflect_opener_baseline.py --self-test
```

最新全量回归：**85 suites / 2170 tests 全绿，tsc exit 0**（见 §9 的分层明细）。

### 8.5 T01 真机听写验证清单（你执行，约 10 分钟）

前置：app 已部署/打包到真机，账号已登录且 `ai_consent = true`。

1. 进 Reflect 屏，点输入框唤起系统键盘。
2. **麦克风键是否可见**？（iOS 需「设置 → 通用 → 键盘 → 启用听写」开启；第三方键盘可能没有；屏幕使用时间/语言包也会影响）
3. 说第一句（例：「今天去公园散步了」），等转写完成。
4. **关键判定**：再点一次麦克风键，说第二句（例：「心情还不错」）。检查输入框里第二句**是否出现两遍**或夹带重复片段。
5. 记录四项：设备型号 / iOS 版本 / 键盘类型（原生 or 第三方）/ 是否启用新架构。
6. 判定：
   - **重复** → 命中 `react/react-native#59406` 组合，T42 必须先评估（等 RN 修复 vs 本地 patch；`ReflectScreen` 依赖受控 `value`/`onChangeText`，改非受控影响面大）
   - **不重复** → T42 降为 `DONE`，只做 T40 文案引导
   - **麦克风键不可见** → 语音 A 覆盖率受限，提前讨论 T60 语音 B

### 8.6 当前仍未验证的盲区（别把上面的绿当成全部）

- 六个事件**在本地入队 + 属性非空**已验证，**从 PostHog 端到端到达**未验证（出网链路靠既有 analytics 测试，本次没跑真环境）。
- 埋点代码已写但**未上线**，两周基线数据为 0 —— T11/T12 的「是否值得做」仍应由 T03 数据决定；本轮按 Jeffery 要求先把实现备好，开关权在灰度。
- `voice_dictation_used` 在 A 形态**刻意不埋**：系统键盘听写事件 app 收不到，接了就是假数据；等 T60 语音 B 才有真实触发点。
- 多端时钟偏差：开场按本地日判断，跨时区/改系统时间的边界未实测（文档已记为已知代价）。
- UI 层是**源码结构断言 + 纯逻辑单测**，没有真机渲染测试（node jest 渲染不了 RN 组件）；真机走查清单见 §8.5。

---

## 9. T11–T21 Verify 方案（完整版 · 2026-12-09 第二轮）

### 9.1 每个功能点 → 验证手段 → 防的假绿（逐项对照）

| 功能 | 验证手段 | 文件 | 防的假绿 |
|---|---|---|---|
| T11 开场标识 + 三轻选项 | 纯逻辑单测 + 源码接线 | `reflectOpenerPresentation.test.ts` / `reflectOpenerV2Wiring.test.ts` | 按钮在代码里但没渲染；渲染了但没接处理函数 |
| T11 不追问第二次 | `resolved=true` 单测 + 变异「showOptions 恒真」 | 同上 | 选过选项还继续追问 |
| T12 草稿互斥 | `reconcileOpenerFlags` 单测 + 变异「不清草稿标记」 | 同上 | 同屏两条开场（红色气泡 + 草稿气泡） |
| T13 危机后开场作废 | 「其后加用户消息 → 开场作废」单测 + 变异「不按 messages 重算」 | 同上 + `reflectOpenerV2Wiring.test.ts` | 存布尔状态漏清，危机消息后还追问题 |
| T14 i18n 15 语言 | 既有 5 道守卫 + 变异「某语言漏一键」 | `i18nLocales.test.ts`（107 例） | 占位英文蒙混过关；单语言漏键静默回退 |
| T21 五事件埋点 | 构造器键集对映射表 + 真实 track→SQLite 读回 + 接线断言 | `reflectTrackingV2.test.ts` / `reflectOpenerV2Wiring.test.ts` | 属性被白名单静默丢弃；事件名写对但没调 track |
| T21 abandon 只报一次 | `sentThisFocusRef` / `abandonedTrackedRef` 接线断言 | `reflectOpenerV2Wiring.test.ts` | 发过消息还报放弃；一次停留报多次 |
| T40 语音 A 文案 | 文案存在 + 「无麦克风按钮/权限/录音依赖」反向断言 | `reflectOpenerV2Wiring.test.ts` | 加了按钮引出应用内录音的隐私预期 |
| 全链路 | **10/10 变异验证** | `verify-opener-mutations.sh` | 上面所有断言本身是摆设 |

### 9.2 关键设计决策：开场态是派生状态，不是布尔标记

T13 要求「危机命中时开场立刻作废」。后端 `chat.py` **没有**单独的 crisis 错误码，危机是生成时用 fallback 处理的。若前端存一个 `isOpenerShown` 布尔，就得在所有消息出口手动清它——漏一处就会在危机回复后继续追问题。

改为：每次渲染从 `messages` 重算 `findTodayOpener`。用户一旦发言（包括危机内容触发的 fallback 回复），开场自然带着「其后有用户消息」而作废。唯一需要存的状态是 `openerResolved`（选过轻选项但还没发消息），专门挡「不追问第二次」。这个决策让 T13 从「靠记得清标记」变成「结构上不可能追问」，并且可直接单测。

### 9.3 i18n 的两个反直觉点（踩过的坑）

1. **不能填英文占位**。任务文档 T14 原写「非中英语言可先填英文同值，测试只要求键存在」——错。`i18nLocales.test.ts` 有 5 道闸：键集同构、值非空、占位符一致、逐字同英文会红、非拉丁语言必须含本文字、不能有连续 ≥3 英文虚词。15 语言 × 6 键全部真翻译，107 例守卫全过。
2. **新增键必须 15 文件同时加**。漏一个语言就静默回退成英文——变异验证里专门做了一次「de 漏 openerBadge」，守卫立刻红。

### 9.4 voice_dictation_used 为什么没接（不虚接原则）

A 形态用系统键盘听写，事件发生在 OS 层，React Native 收不到回调。给它接一个 `track()` 只会产生永远为 0 的假数据，比没有更糟——它会让两周基线看起来「语音没人用」，而真实情况是「根本没埋」。映射表保留该键是 T20 口径完整；构造器刻意不提供，并有测试反向守着（`reflectTrackingV2.test.ts`）。等 T60 语音 B（应用内录音）才有真实触发点。

### 9.5 本轮实测数字

- 新增 3 个测试文件：`reflectOpenerPresentation.test.ts`（10 例）、`reflectTrackingV2.test.ts`（14 例）、`reflectOpenerV2Wiring.test.ts`（18 例）；更新既有 `q8AccessibilityLayout.test.ts` 的 placeholder 断言（无障碍名称改为与可见文案同源）。
- i18n 守卫：107 例全过（15 语言 × 6 新键 + 占位符/文字/英文虚词闸）。
- 全量：**85 suites / 2170 tests 全绿**，`tsc --noEmit` exit 0。
- 变异验证：**10/10 被捕获**（4 项第一轮 + 6 项本轮新增）。

### 9.6 仍然没验证的（不要把绿当成全部）

- 六个事件只验到本地队列 + 属性非空，**PostHog 端到端到达**没跑真环境。
- **没有真机 UI 渲染测试**：node jest 渲染不了 RN 组件，UI 靠源码结构断言 + 纯逻辑单测兜底；真机走查清单见 §8.5。
- T31 两周基线、T43 语音 B 排期、T42 真机听写兼容 —— 这三个不是代码任务，按各自外部条件执行。

---

## 10. T60 + B04 Verify 方案（语音 B · 2026-12-09）

### 10.1 B04-0 冒烟：选型是否被证伪

方案 §7 把 B04-0 排在最前，因为它是**唯一能证伪 qwen3-asr-flash 选型**的环节。2026-12-09 实跑：

- 用 macOS `say -v Eddy/Meijia` 合成中文语音 → `ffmpeg` 转 16kHz 单声道；第一次音色不读中文只输出 1s，改用 `Meijia` 后 6.156s。
- `data:audio/mpeg;base64,...` 直塞 `dashscope.aliyuncs.com/compatible-mode/v1/chat/completions`，`asr_options.enable_itn=false`，HTTP 200。
- 原文：「今天我想记录一下，我完成了一百二十三个任务。感觉很不错。」
- 识别结果：「今天我想记录一下，我完成了一百二十三个任务，感觉很不错。」——**「一百二十三」没有被 ITN 改成 123**，Base64 路径成立。
- 体积：49,580 B 原始 → 66,131 B 编码，距官方 10MB 上限有充足余量。

成本与限流复核：官方华北2单价 0.00022 元/秒、RPM 100；代码用稳定别名 `qwen3-asr-flash`，不写死日期快照。

### 10.2 功能点 → 验证手段 → 防的假绿

| 功能 | 验证手段 | 文件 | 防的假绿 |
|---|---|---|---|
| 同意独立 + v2 版本 | 台账逐场景单测（缺行 / v1 / 撤回 / 只同意 AI） | `test_voice_consent.py` | 复用 `ai_consent` 布尔位放行；升版后老表态继续生效 |
| ASR 请求体 | 真发到假 HTTP 客户端，逐字段断言 | `test_voice_asr.py` | `enable_itn` 或 `input_audio.data` 写错；密钥/转写文本进日志 |
| 魔数 / 大小 / 时长 | 逐格用例 + 端点 400 断言 | `test_voice_processing.py` / `test_voice_endpoint.py` | 信 Content-Type；未调 ASR 就烧钱 |
| 配额第四池 | meta 求和 + 预占并发 + 三档上限 | `test_voice_quota.py` | 沿用 `func.count()` 数行数；并发读到同一个 used |
| 限流 6 次/分 | 端点连打 7 次 | `test_voice_endpoint.py` | 只靠日配额，1 分钟打 100 次 |
| 失败 release | ASR 抛错后读 Redis 计数 | `test_voice_endpoint.py` | 额度泄漏到 TTL（90s 预占不归还） |
| 后处理保守 | 重复语气词折叠 / 单次保留 / 术语数字原样 | `test_voice_processing.py` | 把「嗯？」删成「？」；把 ClosenAI 改成 close night |
| multipart header | 真走 `request()` 看 fetch 收到的 headers | `voiceApi.test.ts` | 写死 `Content-Type: application/json` → boundary 丢失，请求必挂 |
| 转写回填可编辑 | 纯函数 + ReflectScreen 接线断言 | `voiceRecorder.test.ts` / `voiceWiring.test.ts` | 转写后自动发送；中文之间乱插空格 |
| 录音边界 / 清理 | 权限、误触、90s、切后台、临时文件 | `voiceRecorder.test.ts` / `voiceWiring.test.ts` | 组件写了但没挂；失败后白说一遍还不留音频 |
| 15 语言 | i18n 5 道守卫 + 逐文件键断言 | `i18nLocales.test.ts` / `voiceWiring.test.ts` | 占位英文、单语言漏键静默回退 |
| 全链路 | **12/12 变异验证** | `scripts/verify-voice-mutations.sh` | 上面所有断言本身是摆设 |

### 10.3 两个与方案不同的实现决策（都有证据）

1. **`meta` 求和在 Python 侧做，不写 SQL JSON 算子**。`meta` 是 `Text` 不是 JSON 列：`json_extract` 只认 SQLite，`->>` 只认 PG，写任一边都会在另一边炸。先按同条件筛行再 parse+sum，单用户单日量级可接受；日均上万次再改为加列（方案里的路线 B）。
2. **校验顺序把格式检查放在配额预占之前**。方案写的是「预占 → 格式」，但坏请求若先预占就得靠 `finally` 归还；放在前面让坏请求根本不占额度，ASR 成本同样为零。`finally` 仍在，变异验证专门验过「漏 release」会被抓。

另外两处方案没写、实测发现的坑：`python-multipart` 缺失会让 FastAPI **在导入期**炸（已进 requirements + 两份锁）；SDK 58 的 `FileSystem.cacheDirectory` / legacy `deleteAsync` 会**运行时**抛错（改用 `Paths.cache` + `new File(uri).delete()`）。

### 10.4 实测数字

- 后端新增 4 组测试：`test_voice_consent.py` / `test_voice_asr.py` / `test_voice_quota.py` / `test_voice_processing.py` / `test_voice_endpoint.py`（共 **44 例**）；前端新增 3 组共 **41 例**，另更新 `reflectTrackingV2.test.ts`、`consentLedgerWiring.test.ts` 两处过时断言。
- 全量：前端 **88 suites / 2211 tests 全绿**，`tsc --noEmit` exit 0；后端 **2303 passed / 60 skipped**。
- 变异：`bash scripts/verify-voice-mutations.sh` **12/12 被捕获**（前端 5 + 后端 7），工作区零改动。
- 契约：端点 123 → 124，`openapi.json` / `endpoints.md` 已重导，`test_contract_freeze.py` 10/10 绿。

### 10.5 仍然没验证的（不要把绿当成全部）

- **没有真机录音测试**：`expo-audio` 状态机、长按手势、AppState 打断靠纯逻辑 + 源码结构断言，node jest 渲染不了 RN 组件。权限弹窗、音频文件真实生成与删除仍需真机走查。
- **没有端到端 PostHog 到达验证**：`voice_dictation_used` 只验到本地入队与属性非空。
- **多语言识别质量没验**：B04-0 只测中文与数字形态，未测 15 语言逐语种准确率。
- **后端全量的 5 fails / 65 errors 不是本轮引入**：65 errors 是沙箱文件代理对 pytest 临时目录的 EEXIST 拦截；5 fails 中 `test_ci_workflow_versions` 的 Node 27 门槛在 `HEAD` 版 `package-lock.json` 里就存在（已用 `git show HEAD:` 核对），其余 4 个是 memory eval / proto / R5 broker 的历史用例。本轮涉及的 `test_db_commit_boundary`、`test_python_lock`、`test_keyword_claims_audit`（文案行号台账 9 处已同步）三条均已转绿。
- T43 正式拍板流程未走，代码按 Jeffery 要求提前实现；灰度开关权仍在部署侧。
