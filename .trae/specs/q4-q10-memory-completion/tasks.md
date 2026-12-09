# Q4–Q10 记忆能力补齐 - 实施计划

> 实施约束：每个任务先补失败回归测试，再改实现；不删除/弱化既有断言。所有付费模型调用默认关闭。涉及 OpenAPI、proto、Go golden、数据库快照或 i18n 的改动必须同步生成/重导并跑对应契约闸。

## Task 1: 冻结生命周期、predicate 与模型配置契约
- **Status**: `completed_pending_independent_review`
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 在 `contracts/rpc/ownership.md`、事件契约和 V3 领域常量中冻结 `memory.corrected/inject_changed/archived`（或等价的单一 `memory.lifecycle_changed` 操作枚举）与 source 状态映射，区分 deleted、corrected、inject_disabled、archived、active。
  - 基于 V3 `subject_key/predicate/object_value` 定义最小 predicate 词表与版本：稳定偏好、临时状态/情绪、目标、关系事件、承诺、价值观/稳定事实；明确未知值的保守降级。不得在 Python 和 Go 各维护一份可独立漂移的词表，由契约 fixture + 跨语言测试逐字比对。
  - 补齐 `backend/.env.example`、`deploy/compose/.env.example`、prod/staging/k8s 对 `DASHSCOPE_*`、`DOUBAO_*`、`EMBEDDING_PROVIDER`、可选 judge 与 worker 开关的透传；不填写真实 Key。
- **Acceptance Criteria Addressed**: AC-1, AC-3, AC-7, AC-12
- **Test Requirements**:
  - `rule` TR-1.1: 跨语言契约测试证明操作类型、predicate、字段号位和默认值唯一且向后兼容；未知操作/predicate 被拒绝。
  - `rule` TR-1.2: 配置测试覆盖两家国内 provider、独立 embedding、缺失 Key、worker/RPC/API 所需变量；扫描确认无真实秘密。
  - `rubric` TR-1.3: 权威边界清晰度；scale 1–5；1=双向写权威或词表漂移，3=有文档但存在歧义，5=迁移期/切流后权威、事件方向、默认关闭和回滚均明确；threshold >=4；证据为契约文档与独立审查。

## Task 2: 记忆审计表、事务写入与 Python 状态操作收口
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 新增 Alembic 迁移：`memory_audit_events`（或复用等价既有台账），字段包含用户、记忆、操作、操作来源、前后状态/版本 ID、原因、trace/request ID、发生时间；只存 ID/枚举/原因，不存正文。
  - 在创建、显式/自动版本、usage、archive、delete 的同一事务内写审计；幂等重复请求不新增“变化”记录，`operation_source` 持久化。
  - 将状态变更意图与既有 `source_event_outbox` 关联，保证提交后可恢复投递；补 PURGE_TARGETS、导出策略和 ORM 模型注册。
- **Acceptance Criteria Addressed**: AC-4, AC-7, AC-10
- **Test Requirements**:
  - `rule` TR-2.1: 每类实际状态变化产生且只产生一条正确审计；重复 PATCH 不重复记录；纠正持久化 explicit_user/system_conflict。
  - `rule` TR-2.2: 审计与业务写入同事务回滚；跨用户请求无审计泄漏；审计无正文/秘密；注销清单闸覆盖新表。
  - `rule` TR-2.3: 迁移 upgrade/downgrade/re-upgrade 与单 head 通过。

## Task 3: Go usage/archive 写面与审计/事件对等
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 2
- **Description**:
  - 在 Go `httpapi` 注册 `PATCH /api/v1/memories/{id}/usage` 和 `/archive`，复用 Bearer 用户归属、统一错误信封、pyquery 参数/JSON 兼容和现有 DB 连接。
  - 在 Go store 中实现条件更新、幂等时间戳语义、审计与事务性事件；不得用先 SELECT 后无条件 UPDATE 造成跨用户或并发覆盖。
  - 同步 N8 golden、OpenAPI/端点台账和 Python 转发/切流矩阵；若某环境仍由 Python 承接，明确路由归属，避免双写。
- **Acceptance Criteria Addressed**: AC-4, AC-12
- **Test Requirements**:
  - `rule` TR-3.1: Go 单测/真实 PG 测试逐字对齐 Python 成功响应、布尔/时间 null 形态、404 与跨用户行为；重复操作幂等。
  - `rule` TR-3.2: 并发 usage/archive/delete 不覆盖彼此不应覆盖的状态；审计和 outbox 与更新同事务。
  - `rule` TR-3.3: `go test ./...`、N8 回放和契约台账测试通过。

## Task 4: 聊天消息持久抽取 worker
- **Status**: `completed_code_default_off`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 新增 Python 侧事务性 `memory_extraction_jobs`（若核查现有台账可安全复用则优先复用），与用户消息同事务创建；保存当前 `source_message_id`、有界历史消息 ID、语言、状态、租约、尝试次数、可用时间、last_error 和幂等键。
  - SSE/RPC 主链不再 await LLM 抽取；提交任务后立即 done。常驻 worker 支持认领/心跳/租约回收/退避/最大尝试/死信与优雅停机，并纳入 prod、staging、k8s 和 crontab 补投（如采用 DB 轮询）。
  - worker 只按 ID 读取有界历史用于指代消解，事实来源仅限当前用户消息；以 source message + 抽取版本/内容哈希保证幂等，不重复加固或覆盖已有来源。
  - 将耗时、结果、失败原因和队列年龄写结构化日志；异常不影响聊天回复。
- **Acceptance Criteria Addressed**: AC-2, AC-3
- **Test Requirements**:
  - `rule` TR-4.1: 聊天 done 的事件顺序/耗时测试证明主流程不等待抽取 complete；用户消息与任务原子提交，回滚时无任务。
  - `rule` TR-4.2: worker 成功、模型失败、畸形输出、配额、用户注销、消息删除、租约过期、进程重启和最大尝试均有测试；running 任务可被安全回收。
  - `rule` TR-4.3: 同一任务/同一消息并发执行只产生一次有效记忆或来源补全；历史中的助手/他人/假设内容不能成为 source=self 事实。
  - `rule` TR-4.4: 部署配置测试证明 worker 默认开关与现有灰度一致、启动命令存在，未在 API 进程使用裸 asyncio.create_task。

## Task 5: 抽取类型判定、V3 FactCandidate 与保守降级
- **Status**: `blocked_incomplete_v3_candidate_bridge`
- **Priority**: high
- **Depends On**: Task 1, Task 4
- **Description**:
  - 在抽取 prompt/parser 中输出冻结的类型、主体、客体、时间与 scope 候选；只允许用户当前消息明确支持的主张，保留逐字 excerpt。
  - 将旧类别与 V3 predicate 的映射集中在契约生成/共享夹具可验证的位置；临时状态设置较短有效期/不可长期固化，目标/关系/承诺进入相应字段或候选，不把所有内容塞入 preference。
  - 在现有 MQ 候选链可用时发送 FactCandidate；不可用/开关关闭时仅保留 legacy 抽取，不伪造 V3 已接纳。Go gate 校验 predicate/时间/scope，最终置信度与状态仍由领域决定。
- **Acceptance Criteria Addressed**: AC-3, AC-9, AC-12
- **Test Requirements**:
  - `rule` TR-5.1: 每类正例、反例、未知类型、缺失证据和跨语言样本通过；“今天很累”等临时状态不得成为长期偏好。
  - `rule` TR-5.2: Python 候选字段通过 Go protojson/gate；Go 拒绝未知 predicate、无效时间区间和越界 scope。
  - `rule` TR-5.3: 候选被拒不会写 legacy 伪“V3 已确认”标记；报告区分 proposed/admitted/rejected。

## Task 6: Q4/Q7 真实模型评测入口、预算保护与同集比较
- **Status**: `code_complete_real_baseline_not_run`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 扩展 `backend/evals/memory`：真实 embedding 适配器固定 provider/model/dim，真实 LLM 适配器固定 model/temperature/prompt 版本并采集 usage/latency；复用现有 60 例和 runner，不另建第二套场景解释器。
  - CLI 默认 `--dry-run`：枚举将运行的 embedding/chat/judge 调用、估算 token 上限与费用需用户填写的单价；只有显式 `--execute --budget-max-calls N` 且 Key 存在才出网，超预算在运行前停止。
  - 对真实生成保存每例 required/forbidden claims 结果；可选 judge 单独配置 provider/model/prompt，无法确定时保留人工/语义评分状态，不伪造通过率。
  - Q7 在同一查询与候选集上输出 vector、hybrid_rrf、weighted 的逐例排名和指标，计算 Recall@5、注入精确率、p50/p95、embedding 次数与 token；无真实模型时报告 `not_run`/null。
  - 增加一个可重复执行的脚本化 OpenAI 兼容服务器/传输层测试，验证重试不静默放大预算、usage 缺失为 null、超时/429/畸形输出分类。
- **Acceptance Criteria Addressed**: AC-5, AC-6
- **Test Requirements**:
  - `rule` TR-6.1: dry-run 零网络且预算计算可复现；超过 max calls 在首次请求前退出；Key 缺失给出明确配置项。
  - `rule` TR-6.2: 脚本化真实协议响应下报告的 passed/failed/skipped、Recall、精确率、p50/p95、token 与每例排名计算正确；失败不被吞成 skip。
  - `rule` TR-6.3: 三组策略使用同一查询/候选/过滤；默认仍 distance/vector、A5 关闭；无质量门证据不得修改默认。
  - `rule` TR-6.4: 报告不含原始敏感正文和 Key；真实模型未运行时明确标 `real_embedding=false/real_llm=false`。

## Task 7: V3 生命周期事件与派生 claim 传播
- **Status**: `partially_complete_mq_and_derived_claims_unverified`
- **Priority**: high
- **Depends On**: Task 2, Task 3
- **Description**:
  - 扩展事件契约和 Python producer/outbox：`memory.corrected`、`memory.inject_changed`、`memory.archived`，删除继续使用 `source.deleted`；事件携带版本/操作时间/原因 ID，不携带正文。
  - Go inbound 按 operation 分发，复用 source pointer、inbox 幂等、归属和既有 `PropagateEvidenceInvalidation`；为“撤回资格但不删除来源”增加明确的 source/evidence 生命周期，不把 disabled/archived 写成 deleted。
  - 纠正使旧版本对应 evidence/fact 退出当前事实并关联新版本；停用/归档撤回后续注入资格，多来源派生项按活支撑门处理；恢复只恢复仍有效且未被删除/纠正的来源。
  - 失败时保持可重试与状态恢复，不允许首次单向翻转后永久跳过传播；补事件重放/乱序/重复测试。
- **Acceptance Criteria Addressed**: AC-7, AC-12
- **Test Requirements**:
  - `rule` TR-7.1: 各 operation 在真实 PG 上产生预期 source/evidence/fact/pattern/insight 状态；deleted 与 disabled/archived 不同义。
  - `rule` TR-7.2: 重复 event message_id 只生效一次；乱序的新/旧版本不能让旧状态覆盖新状态；跨用户事件被拒；传播失败可重试且无永久缺口。
  - `rule` TR-7.3: 多来源派生 claim 不只因单一来源停用而撤回；恢复不复活已删除/已纠正旧事实；现有 N6/T2-06 测试保持通过。

## Task 8: chat_messages 生产发射、幂等回填与来源开关
- **Status**: `not_started_q9_blocker`
- **Priority**: medium
- **Depends On**: Task 4, Task 7
- **Description**:
  - 在用户消息提交后复用持久任务/事务 outbox 发射 `chat_messages` observation 请求；source pointer 使用真实消息 ID 和 occurred_at，候选只允许引用该用户原话。
  - 提供按用户/时间/ID 限流的幂等回填入口，使用稳定 message ID 和 source unique pointer；删除/停用/归档传播复用 Task 7。
  - 仅在生产发射、回填、归属和传播测试全部通过后允许显式开关启用 `chat_messages`；默认仍 false，不能只改白名单。
- **Acceptance Criteria Addressed**: AC-8
- **Test Requirements**:
  - `rule` TR-8.1: 开关关闭时契约拒绝/不发射且行为不变；开启后同一条消息实时与回填不重复产生 source/evidence。
  - `rule` TR-8.2: 跨用户、缺失、已删除、非 user 消息和超长/空消息被拒或安全跳过；删除后不得作为活证据。
  - `rule` TR-8.3: 回填中断可从 checkpoint 重跑且不重复；真实 PG/MQ 集成在可用环境执行，不可用时明确 skip。

## Task 9: 时效、适用范围、可解释衰减与软遗忘
- **Status**: `partially_complete_decay_and_full_write_paths_missing`
- **Priority**: high
- **Depends On**: Task 5, Task 7
- **Description**:
  - 在旧 `memories` 增加迁移期 `valid_from/valid_to/scope_json`、衰减策略版本/原因所需最小字段；V3 对应 fact 字段同步扩展，保持同一语义。明确这些列不是双向权威。
  - 抽取/纠正/手工创建可设置时间与 scope；校验 `valid_to > valid_from`、UTC 和合法 scope；未知/缺失时间不猜测失效。
  - 检索 SQL/服务统一资格谓词：当前状态、未删除、未归档（注入）、inject_enabled、有效期和 scope；普通衰减只对允许类别调整排序，承诺/价值观/安全/显式长期记忆豁免。
  - 返回可选的 `retrieval_reason`/策略版本仅用于调试/审计，不向普通用户暴露内部分数；过期/降权记录仍可搜索、详情、导出和恢复。
- **Acceptance Criteria Addressed**: AC-9, AC-10
- **Test Requirements**:
  - `rule` TR-9.1: 生效前、失效后、边界时刻、跨时区和 scope 不匹配均不进入相应上下文；公共搜索按既定 include 参数仍可找到。
  - `rule` TR-9.2: 衰减只改变允许类别顺序，豁免项不变；排序可由固定输入和策略版本复现，无自动删除/状态改写。
  - `rule` TR-9.3: 归档/过期/失效记录导出完整，恢复后资格按当前时间和用户开关重新计算；迁移和 OpenAPI/Go 响应同步。

## Task 10: 隔离真实 PG 注销级联与记忆增量同步
- **Status**: `incremental_sync_complete_full_purge_unverified`
- **Priority**: high
- **Depends On**: Task 2, Task 9
- **Description**:
  - 扩展 PURGE_TARGETS 与逐表对账，覆盖任务、审计、时效及所有新增用户数据；在一次性真实 PG 上构造全表合成数据并执行注销，输出逐表删除/残留断言。
  - 增加记忆增量读取契约（游标可基于 `updated_at,id` 与 tombstone/审计版本，不物理删除审计前需保留最小删除指针），返回当前用户的修改/停用/归档/删除；非法/过旧游标要求全量刷新。
  - iOS 记忆服务支持增量合并、刷新失败保留旧数据、账号切换清空用户态与游标；聊天历史在重新聚焦/ done 回读时避免旧响应覆盖新账号。
- **Acceptance Criteria Addressed**: AC-10
- **Test Requirements**:
  - `rule` TR-10.1: 真实 PG 注销后所有用户表 0 行、另一用户数据不变、导出文件删除/外部擦除重试按既定边界处理；不得只跑 SQLite。
  - `rule` TR-10.2: 增量测试覆盖同时间戳、更新、删除、归档、分页、过期游标和重复拉取；跨用户/伪造游标无数据泄漏。
  - `rule` TR-10.3: Jest 验证账号切换、乱序响应、下拉/聚焦刷新和本地缓存合并，不用 `[]` 覆盖尚未同步的远端来源。

## Task 11: iOS 无障碍、键盘/安全区与多尺寸收口
- **Status**: `code_complete_manual_device_blocked`
- **Priority**: medium
- **Depends On**: Task 10
- **Description**:
  - 核查并补齐 MemoriesScreen/ReflectScreen 新增控件的 `accessibilityRole/Label/State/Hint`、折叠展开状态、Switch 当前值、忙碌状态和删除确认焦点。
  - 详情 Modal 使用安全区与键盘避让，长原文/纠正输入/错误提示在小屏可滚动到达；避免主要操作被键盘遮挡。动态字体不截断关键按钮，必要时设置合理 `maxFontSizeMultiplier` 并允许内容滚动，而非全局禁止字体缩放。
  - 抽取可纯测的布局/合并函数，补 RNTL 可执行测试；更新 15 语言文案（如新增），保持 StyleSheet.create 约定。
  - 在 `docs` 或现有 Q8f 任务下留下可勾选的真机人工矩阵，不伪造真机结果。
- **Acceptance Criteria Addressed**: AC-11
- **Test Requirements**:
  - `rule` TR-11.1: 所有新增可交互元素有可访问名称和正确状态；测试覆盖展开/收起、pending、失败、归档和游客操作。
  - `rule` TR-11.2: tsc、Jest、i18n key、responsiveLayout/lineHeight 测试通过；组件审查证明键盘、安全区和滚动容器存在。
  - `rubric` TR-11.3: 按 AC-11 的 1–5 锚点评分并记录证据，threshold >=4；真机人工结果仍标 pending/blocked，不以本评分替代。

## Task 12: 全量回归、契约/迁移/schema 同步与真实外部门槛报告
- **Status**: `verification_recorded_independent_review_pending`
- **Priority**: high
- **Depends On**: Task 5, Task 6, Task 7, Task 8, Task 9, Task 10, Task 11
- **Description**:
  - 重导 OpenAPI/proto/Go golden/schema/端点台账，更新 `tasks.md` 对应子项和本轮验收汇总；总项只有全部完成定义满足才可勾选。
  - 运行聚焦测试、后端全量、前端 tsc/Jest、Go 串行全包、真实 PG 迁移/注销/RRF/V3、真实 RabbitMQ 互操作、compileall、import 和单 head。
  - 生成一份验收记录，明确实际命令、passed/failed/skipped、未运行的付费模型与真机项；保留唯一既有 Node 22 vs engines 27 基线失败，除非用户另行批准修工具链。
  - 提供用户配置 Key 的具体变量清单和真实模型评测命令、预算审批参数、真机矩阵；不自动运行。
- **Acceptance Criteria Addressed**: AC-1 至 AC-12
- **Test Requirements**:
  - `rule` TR-12.1: 所有代码任务的规则证据可复现；全量测试无本次新增失败，既有失败单独分类；skip/blocked 不写成通过。
  - `rule` TR-12.2: 契约、数据库快照、迁移链、i18n 和端点台账无漂移；`git diff --check` 通过。
  - `rubric` TR-12.3: 验证真实性与证据完整性；scale 1–5；1=假绿/漏报，3=数字真实但边界不清，5=命令、环境、数字、报告和外部阻塞均可追溯；threshold >=4；证据为验收记录和独立 Review。

## 本轮执行证据（2026-12-08）

> 状态名刻意区分代码完成、默认关闭、外部阻塞和总项未完成；不得把下表中的自动测试通过解释为真实模型、真实 MQ 或 iOS 真机验收通过。

| Task | 已完成证据 | 未完成 / 不得宣称 |
|---|---|---|
| 1 | `contracts/memory_lifecycle.json` 冻结 operation/revision 语义；模型 provider/base URL/key 变量与部署默认值补齐；默认 `distance`、A5 关闭；配置测试 3 passed。 | 真实国内模型连通性、embedding 维度/费用与生成质量未验证；Key 由用户配置。 |
| 2 | `memory_audit_events` 与 `memories.revision`；created/corrected/usage/inject/archive/delete/validity 同事务审计；no-op 不写 revision/audit/outbox；trace/request/operation_source；UTC 归一化；迁移往返、血缘、导出/注销测试。 | 真实 RabbitMQ 投递不属于本任务本地事务证据；全表注销见 Task 10。 |
| 3 | Go usage/archive/validity + `/memories/changes`；共享旧表/审计/outbox；真实 PG 成功、幂等、跨用户 404、revision 乱序、并发停用、分页/墓碑/latest；Go 全包通过。 | Go 尚未接管聊天抽取与 V3 候选；未做生产切流。 |
| 4 | 同事务入队、条件认领、租约回收、fenced completion、退避/dead-letter、逐字 source excerpt、部署开关默认 0；SQLite 30 passed，真实 PG 3 passed。 | 真实 LLM 抽取质量、进程崩溃/积压/生产并发未验收；生产 worker 默认关闭；离线批量语言传递未单独验收。 |
| 5 | 未知 fact type 保守降级，不猜有效期；legacy 与 V3 边界未被伪造接通。 | V3 FactCandidate/admitted 桥接、predicate/protojson/gate 与 proposed/admitted/rejected 报告未完成；`V3_CANDIDATES_ADMITTED=False`。 |
| 6 | OpenAI 兼容真实 HTTP 适配器、首请求前 key/预算检查、共享硬预算、usage/latency/error 记录、Q4/Q7 dry-run 与 `--execute` 门；22 adapter + 44 dataset tests。 | 未调用真实 embedding/LLM；Recall、精确率、生成质量、p50/p95、token 基线均 `not_run/null`。 |
| 7 | lifecycle event/outbox/routing/inbox 严格校验；`source_lifecycle_state` 可重建 revision 投影；deleted 与 corrected/inject/archive/validity 语义分离；修复 cron 统一补投误把 lifecycle 当 deleted 的分流缺陷，新增混合 pending 回归（producer 51 passed，lifecycle/MQ 相关 97 passed）。 | 真实 MQ、inbox 重放/失败重试、多来源派生 claim 不被单来源停用误撤回、恢复不复活旧事实均未完整验收。 |
| 8 | 无生产发射；未扩大白名单或伪造双写。 | `chat_messages` observation、稳定 source pointer、幂等回填 checkpoint、删除/停用传播均未开始；Q9 总项保持未完成。 |
| 9 | memories/personal_facts 四列；validity 全量替换 API；NULL 未知、valid_to 排他、UTC、scope 白名单；旧记忆注入与 Go `ListInjectableFacts` 时间/scope 门；公共搜索不过滤；真实 PG 边界测试。 | 抽取/纠正/手工创建完整写路径、自动衰减/豁免/策略版本、retrieval_reason、personal_facts 生产注入调用与恢复后重算未完成。 |
| 10 | PURGE_TARGETS 覆盖新表；合成用户真实 PG 注销通过；Python/Go changes 游标 `(updated_at,id)`、latest、空页回传、同时间戳、tombstone `memory=null`、跨用户隔离；iOS 增量合并/账号切换/乱序保护/下拉刷新；Jest 全绿。 | 所有用户表 0 行+另一用户不变+真实导出 zip/外部擦除的全量注销未实测；过期游标全量刷新策略、真实多端并发/跨设备一致性未验收。 |
| 11 | Memories/Reflect role/label/state、Modal 安全区、键盘避让、滚动容器、触控高度、字体上限与 15 语言文案；相关布局测试通过。 | 未做 iOS 真机、VoiceOver、弱网、大字体、键盘、安全区、删除焦点与多账号人工验收；Q8f 不勾选。 |
| 12 | OpenAPI 115 paths/124 operations、endpoints/cutover/events、N8 golden、PG16 schema 与 sqlc 已同步；Go 全包通过；前端 79 suites/2092 tests；后端聚焦 124 passed/2 skipped，全量 2250 passed/87 skipped/4 failed；compileall 与 diff check 通过。 | 4 failed = 既有 Node22/engines27 + R3/R5/V3 跨进程哨兵未运行，均不得写成通过；独立 Review 后再收口。 |

### Rubric 初评（待独立 Review 调整）

- TR-11.3 代码与自动检查：**4/5**。理由：可访问名称/状态、键盘/安全区/滚动与字体约束已有代码和 Jest 证据；未做真机人工矩阵，因此不是 5，也不代替 AC-11 真机验收。
- TR-12.3 验证真实性与证据完整性：**4/5**。理由：命令、隔离 PG16、通过/失败/skip 数字和外部阻塞均如实记录；扣分项是真实 MQ/跨进程环境与真机未运行，独立 Review 尚未完成。

### 用户配置 Key 后的复现入口（不在本轮自动执行）

1. 在 `backend/.env`（本地）或部署 secret/服务器 `.env` 填 `DASHSCOPE_API_KEY`；如用豆包 chat，则 `LLM_PROVIDER=doubao`、`DOUBAO_API_KEY`，向量仍用通义时另设 `EMBEDDING_PROVIDER=dashscope` 并保留通义 Key。不要把 Key 写入 iOS、git 或评测报告。
2. 核对 `DASHSCOPE_BASE_URL`、`DASHSCOPE_MODEL`、`DASHSCOPE_LITE_MODEL`、`DASHSCOPE_EMBEDDING_MODEL=text-embedding-v4`、`EMBEDDING_DIM=512`（当前 memories 为 halfvec(512)）；模型名以账号实际开通为准。
3. 先 dry-run：`.venv/bin/python -m backend.evals.memory.real_cli --suite all --output /tmp/memory-eval-plan.json`。
4. 用户明确批准调用量后，例如：`.venv/bin/python -m backend.evals.memory.real_cli --suite q4 --execute --budget-max-calls 50 --output /tmp/memory-q4-real.json`。50 只是示例，必须按 dry-run 的 `planned_calls_max` 设置；`--enable-judge` 会额外增加调用。
5. 当前 Q7 执行器只对**固定候选集**计算三种排名与 embedding 指标，报告明确 `真实 pgvector 检索执行器未接入`；它不能作为线上 Recall@5、检索 p50/p95 或启用 hybrid/weighted 的最终证据。达到同集 10 queries / 20 relevant items 且接入真实 pgvector 执行后，再按质量门决策。
6. worker 默认关闭。只有在模型预算、队列/PG 备份、日志脱敏和积压告警确认后，才把 `CLOSEN_MEMORY_EXTRACTION_WORKER` 置 1 并扩容 compose/k8s；不要在 API 进程用裸 asyncio task 替代。

### Q8f 真机人工矩阵（全部待验收，不得预勾）

- [ ] iPhone 小屏与大屏各一台：动态字体调至最大辅助档位，记忆列表、详情、纠正输入、归档/恢复/删除按钮不截断，可滚动到达。
- [ ] VoiceOver：列表/详情/开关/折叠/重试/忙碌/删除确认的名称、角色、展开与选中状态正确，焦点不丢失、不被 Modal 困住。
- [ ] 键盘：纠正与聊天输入聚焦时不遮挡当前输入/主按钮，返回键/下滑收起后布局恢复，无双重滚动或焦点跳动。
- [ ] 安全区：刘海/灵动岛/底部 Home 条下 Header、Modal 主按钮和 FlatList 末项不被遮挡；横竖屏切换无异常。
- [ ] 弱网/离线：聚焦刷新失败保留旧记忆且显示失败态，下拉可重试；加载中、空态、游客态不互相闪烁，不用空列表覆盖未同步数据。
- [ ] 多账号/并发：账号切换后不显示上一用户 rows/detail/cursor；两端新增、纠正、归档、停用、删除与增量游标最终一致。
- [ ] 杀进程/恢复：同步中终止并重进，不重复创建/纠正，不丢本地未同步输入；删除 tombstone 不泄漏正文。


