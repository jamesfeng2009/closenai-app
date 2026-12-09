# Q4–Q10 记忆能力补齐 - 产品需求文档

## Overview

- **Summary**: 在不持有真实模型 API Key、不执行付费调用、不使用 iOS 真机的前提下，补齐记忆评测、持久抽取、操作审计、Go 写面、V3 生命周期传播、时效软遗忘、注销/同步与无障碍代码。
- **Purpose**: 把上一轮“功能切片已完成、关键链路仍未闭环”的部分推进到可由用户配置国内模型 Key、部署 worker 后直接验收的状态；所有未运行的外部验证继续明确标记为 blocked/skipped。
- **Target Users**: 聊天用户、需要管理/纠正自己记忆的用户、运维与审计人员、后续接管 Go/V3 切流的开发者。

## Goals

- 国内 DashScope/豆包 chat、lite、embedding 与可选 judge 均通过环境变量配置，密钥只由用户填写。
- 记忆抽取离开 SSE `done` 前等待路径，由持久 worker 至少一次消费并可恢复、幂等。
- 记忆创建、纠正、停用、恢复、归档、恢复归档、删除具备归属清晰的状态变更审计。
- Go 切流后，usage/archive 写面与 Python 保持同一契约、权限、幂等和事件语义。
- Q4/Q7 可在同一冻结数据集上运行真实 embedding/LLM 与检索策略对比，输出真实 token、延迟和质量指标；默认不发起付费请求。
- 纠正、停用、归档、恢复和删除以不同生命周期语义传播到 V3，不把停用/归档伪装成删除。
- 事实可具有生效/失效时间与适用范围；过期、降权和归档只影响召回/排序，不硬删用户数据。
- 注销在隔离真实 PostgreSQL 上验证无用户数据残留；多设备可通过增量变更达到最终一致。
- Q8f 可自动化的 accessibility、安全区、键盘和动态字体代码问题在本轮修复，并留下真机验收清单。

## Non-Goals

- 不在本轮调用付费真实 embedding/LLM，不声称获得 Recall、精确率、生成质量、真实 p95 或 token 基线。
- 不代替用户进行 iOS 真机、弱网、杀进程、VoiceOver、大字体、小屏和键盘人工验收。
- 不部署、不 commit、不 push、不修改生产数据库、不切换生产流量。
- 不把 `context_memory_ids` 回填到旧消息，不新增 iOS 上传整段历史的 `history` 字段。
- 不因为低分、长期未访问或过期而物理删除记忆；不把 `inject_enabled=false` 或 `archived_at` 当成 `deleted`。
- 不让模型直接修改安全规则、人设、Skill 或权威状态，不建立 Python 与 Go 各自独立的双向事实状态机。
- 不在没有同集质量证据前把默认检索改为 `hybrid_rrf` 或开启 A5 conviction/recency。
- 不宣称 R3b/Go chat、R6 三道门、O3 Python 停写、N8 全量切流或跨设备实时推送已经完成。

## Background & Context

- 已有 DashScope/豆包/OpenAI 兼容配置；`DASHSCOPE_API_KEY`、`DASHSCOPE_BASE_URL`、模型名和独立 `EMBEDDING_PROVIDER` 已存在，但生产 compose/worker 的环境变量透传不完整。
- 当前 `extract_and_store` 仍在 SSE `done` 前 await；失败虽不阻断回复，但会拉长收尾，进程中断会丢失抽取。
- `source_event_outbox` 只表达 `source.deleted`，失败重试由 cron 补投；usage/archive/delete 没有独立审计，`operation_source` 未持久化。
- Go 已提供 memories 只读端点，但 usage/archive 写面未实现。
- V3 `source_records.status` 目前以 `active/deleted` 和现有失效传播为主；`personal_facts.predicate` 是自由字符串，并没有可直接复用的临时状态/长期偏好/目标/关系事件封闭词表。
- V3 文档支持 `valid_from/valid_to/status`，但当前 `personal_facts` 表没有生效/失效时间、适用范围列；旧 `memories` 也没有。
- 现有注销清单覆盖 ORM 中所有带 `user_id` 的表，但尚未在隔离真实 PG 上重跑；记忆列表没有增量变更游标。
- 前端已有 Switch、折叠区和部分 accessibility 属性，但详情弹层、键盘、安全区、动态字体与完整状态标签仍需逐项核查。

## Functional Requirements

- **FR-1 模型配置**: API、RPC、AI worker、抽取 worker 均获得运行所需模型环境变量；支持独立 embedding provider 和可选 judge；示例不含真实密钥。
- **FR-2 持久抽取**: 用户消息与抽取意图在同一数据库事务中登记；worker 租约认领、失败退避、进程重启恢复、成功/失败留痕；同一用户消息重复投递不产生重复记忆。worker 只读取登记的有界历史消息 ID，并只把当前用户消息作为事实来源。
- **FR-3 类型与时效**: 抽取结果区分稳定事实、阶段性/临时状态、情绪事件、目标、关系、承诺/价值观，并映射到冻结的 V3 predicate 词表；无法可靠分类时使用保守的短期/上下文类别，不得自动升级为长期事实。
- **FR-4 审计**: 所有记忆状态转移在同一事务写审计，记录操作者来源、原因、旧/新记忆 ID、请求/trace ID 和时间；不复制敏感正文。幂等无变化请求不伪造状态变更记录。
- **FR-5 Go 写面**: Go 的 usage/archive 路由与 Python 在请求体、返回字段、404/越权、幂等、默认列表和审计/事件上保持一致；不得出现切流后静默丢失字段或写操作。
- **FR-6 真实模型评测**: 提供默认估算、显式 `--execute` 和预算上限的评测入口；真实 embedding 使用固定模型与 512 维，真实生成固定 prompt/温度/模型，记录每例状态、差异、token、延迟和跳过原因。Q7 在同一查询、同一候选集合上比较 `vector`、`hybrid_rrf`、`weighted`，保留各通道排名。
- **FR-7 V3 生命周期**: 纠正、停用、恢复、归档、恢复归档和删除分别携带明确操作类型与版本；Go 按归属和幂等键更新 source/evidence 及依赖派生 claim。多来源派生项不得因单一来源停用而被错误撤回；恢复不得复活已被用户明确删除或纠正的旧结论。
- **FR-8 chat_messages 来源**: 只有在生产发射点、幂等指针、归属校验、删除/停用传播和回填可重跑均具备时，才允许通过显式开关向 `chat_messages` 扩展；默认关闭，不仅修改白名单。
- **FR-9 软遗忘**: 生效时间、失效时间、适用范围和衰减策略参与检索资格/排序；显式长期记忆、承诺和安全相关内容不参与普通衰减。每次降权有确定原因、策略版本和可恢复字段；过期记录仍可搜索、回看和导出。
- **FR-10 注销与同步**: 注销物理删除在隔离真实 PG 的所有用户数据表及导出文件/外部重试标记边界有实测；记忆增量接口能返回新增、修改、停用、归档、删除的变更，跨账号切换不得复用游标或缓存。
- **FR-11 iOS 无障碍与同步**: 补齐可自动化的 accessibility label/value/state、焦点与动态字体约束、弹层安全区和键盘避让；聊天/记忆在重新聚焦、下拉刷新和写操作后使用服务端最新状态。
- **FR-12 证据真实**: 更新主 `tasks.md` 和本轮规格证据，逐项区分 passed、failed、skipped、blocked；不得把 dry-run、fake model、SQLite 或 mock broker 写成真实外部验收。

## Non-Functional Requirements

- **NFR-1 安全与隐私**: 所有读写强制当前用户归属；他人 ID 与不存在返回不可区分的既有错误；日志、审计和评测报告不包含完整对话、记忆正文或 API Key。
- **NFR-2 可靠性**: 数据库任务与事件至少一次投递、幂等消费、有限重试和可诊断死信；进程崩溃不把任务永久留在 running。
- **NFR-3 兼容性**: 既有客户端不传新字段时行为不变；OpenAPI、proto、Go golden、TypeScript 类型和端点台账同步；旧消息 `context_memory_ids=NULL` 语义不变。
- **NFR-4 性能**: 聊天 done 不等待记忆抽取模型调用；检索仍每轮一次；衰减/时效过滤不得引入逐行 N+1 查询；未评测前不增加默认 LLM rerank。
- **NFR-5 可运维性**: 提供 worker 启动命令、健康/结构化日志、积压与失败观测、环境变量样例和显式开关；不自动部署或放量。
- **NFR-6 可测试性**: 每个状态机分支有确定性测试；真实 PG、真实 broker、真实模型和真机测试分别命名并明确 skip 条件，不能用 mock 替代后宣称外部能力通过。

## Constraints

- **Technical**: FastAPI/SQLAlchemy/PostgreSQL/pgvector、Go domain/store/httpapi、RabbitMQ/outbox/inbox、React Native/Expo；迁移必须走 Alembic 并保持单 head。
- **Architecture**: 迁移期旧 `memories` 仍是 Python 聊天链的 legacy 权威；对 V3 只发权威变更事件/投影，不允许双向独立修改。V3 已有领域门和失效传播必须复用，不在 Python 重写 pattern/insight 状态机。
- **Data**: 不物理删除用户数据，除用户明确注销或既有删除义务；审计不保存正文；旧消息引用 ID 不回填。
- **Model**: 用户稍后自行配置国内模型 Key；本轮不读取/使用真实秘密、不产生模型费用、不擅自访问付费端点。
- **Dependencies**: Q9 的完整生产切流仍受 R6/O3/N8/R3b 等既有工作项约束；真实质量结论依赖用户配置 Key 和另行批准预算；Q8f 最终结论依赖真机。

## Assumptions

- 用户会使用 DashScope，或改用豆包/OpenAI 兼容国内端点；默认保留 `text-embedding-v4` 与 512 维。
- 本轮可以新增迁移期任务表、审计表以及旧记忆上的时效/同步字段；它们不是第二套事实权威，V3 对应字段用于同一事实的未来权威模型。
- 跨设备“一致性”定义为重新聚焦/下拉刷新/增量轮询后的最终一致，不承诺 WebSocket 实时推送。
- 真实模型全量运行仍需单独预算批准；本轮只验证估算、请求构造、响应解析和报告计算。
- 若现有 V3 领域语义无法在不破坏不变量的情况下表达某类恢复/纠正，该子项保持 blocked，而不是用 `deleted` 或 Python 私有状态绕过。

## Acceptance Criteria

### AC-1: 国内模型配置可由用户独立完成
- **Type**: `rule`
- **Given**: 仓库只有环境变量样例，没有用户真实 Key
- **When**: 检查 API、RPC、worker 和评测入口的配置加载及部署透传
- **Then**: 用户只需填写对应 provider 的 Key/base_url/model 即可启用；不同进程配置一致，仓库和日志不出现秘密
- **Pass Condition**: 配置测试覆盖 DashScope 与豆包、独立 embedding provider、缺失 Key 的明确错误；compose/k8s 引用与样例一致，且无硬编码 Key
- **Evidence**: 配置单元测试、配置 diff 审查、必要的 compose config 输出（不含秘密）

### AC-2: 聊天回复不等待抽取且任务可恢复
- **Type**: `rule`
- **Given**: 一条已提交的当前用户消息和可用的持久抽取 worker
- **When**: SSE 完成、worker 延迟执行、进程在租约中崩溃或同一消息重试
- **Then**: `done` 不等待 LLM 抽取；任务最终成功或按策略重试，崩溃租约可回收，重复消息不重复建记忆，来源只指向当前用户消息
- **Pass Condition**: 确定性并发/崩溃恢复/幂等/越权/历史边界测试通过；聊天流测试证明抽取调用发生在 done 之后或完全不在请求进程执行
- **Evidence**: pytest、任务表状态记录、worker 测试日志和迁移测试

### AC-3: 事实类型与 V3 predicate 有唯一映射
- **Type**: `rule`
- **Given**: 临时情绪、长期偏好、目标、关系事件和明确价值观等样本
- **When**: 抽取结果经过校验并生成 legacy 投影/V3 FactCandidate
- **Then**: 每类只映射到冻结词表中的 predicate，临时状态不会被写成永久偏好；未知值被拒绝或保守降级，Python 与 Go 不各造一套可漂移枚举
- **Pass Condition**: 跨语言契约/黄金测试和抽取负样本通过；词表来源、版本和保守降级规则有文档
- **Evidence**: 契约测试、prompt/解析测试、Go gate 测试

### AC-4: 记忆状态变化完整审计且 Go/Python 等价
- **Type**: `rule`
- **Given**: 用户对同一记忆执行创建、纠正、停用、启用、归档、恢复和删除
- **When**: 请求分别落到 Python 与 Go 写面，包括重复请求和他人 ID
- **Then**: 实际状态变化均有同事务审计和操作来源；幂等无变化不重复记；跨用户统一拒绝；两端响应与事件一致
- **Pass Condition**: 真实 HTTP/Go golden/数据库审计断言通过，OpenAPI 与端点台账更新；审计不含正文
- **Evidence**: pytest、Go test、N8 逐字回放、审计行样例（合成数据）

### AC-5: 真实模型评测代码可运行且默认零付费调用
- **Type**: `rule`
- **Given**: 未配置 Key 或用户只执行默认命令
- **When**: 运行评测 CLI
- **Then**: 只输出预计调用数/token 上限和缺少的配置，不访问网络；显式 `--execute` 且预算上限获批后才调用真实模型
- **Pass Condition**: dry-run 测试证明零出站；用脚本化 OpenAI 兼容响应验证 usage、延迟、失败和报告计算；真实模型报告状态仍为 not_run，除非用户实际提供并批准运行
- **Evidence**: CLI 输出、请求 mock 测试、报告 schema 与预算估算；不得把 mock 报告标为真实基线

### AC-6: Q7 同集对比与默认策略保护
- **Type**: `rule`
- **Given**: 同一组合法查询、同一 embedding、同一过滤后的候选集
- **When**: 分别计算 vector、hybrid_rrf、weighted
- **Then**: 报告每例各通道 ID/排名、Recall@5、注入精确率、延迟和失败/skip；未达到冻结决策门或未获用户决策时默认仍为 distance/vector，A5 关闭
- **Pass Condition**: 确定性同集测试证明比较没有换集、没有重复 embedding、指标公式正确；真实对比在无 Key 时明确 not_run
- **Evidence**: pytest、合成数据集对比报告、默认配置测试

### AC-7: V3 生命周期事件不混淆删除与停用
- **Type**: `rule`
- **Given**: 已存在 source/evidence 以及依赖它们的 fact/pattern/insight
- **When**: 纠正、停用、归档、恢复、删除事件重复、乱序或跨用户到达 Go
- **Then**: 各操作进入正确生命周期；派生 claim 按既有依赖门处理；多来源仍有活支撑时不误伤；恢复不撤销删除/纠正结论；重复消息幂等
- **Pass Condition**: 真实 PG 领域/入站测试覆盖各操作、重复、乱序、失败恢复和跨用户；现有 source.deleted 测试不回归
- **Evidence**: Go 集成测试、事件契约测试、source/evidence/派生行前后状态

### AC-8: chat_messages 扩展有完整生产前提且默认关闭
- **Type**: `rule`
- **Given**: `chat_messages` 来源开关关闭
- **When**: 普通聊天和回填执行
- **Then**: 白名单不接受该来源，行为与当前一致；开关打开前必须存在可重放发射/回填、幂等 source pointer、归属与删除传播测试
- **Pass Condition**: 默认关闭测试通过；显式开启的隔离端到端测试使用合成消息验证同一条消息不重复入账、他人消息被拒、删除后不可作为活证据
- **Evidence**: 契约测试、真实 PG/MQ 集成测试（若 broker 可用）、开关配置审查

### AC-9: 时效与衰减可解释、可恢复且不硬删
- **Type**: `rule`
- **Given**: 生效/失效时间、适用范围、类别、显式长期记忆、承诺和不同创建/观察时间
- **When**: 执行默认列表、公共搜索和聊天注入
- **Then**: 未生效/已失效或不匹配 scope 的记录不进入相应上下文；衰减只改变允许降权类别的顺序；豁免类别不受普通衰减；所有记录仍可按权限搜索、回看、导出和恢复
- **Pass Condition**: 时间边界、时区、scope、豁免、排序原因和恢复测试通过；没有自动 DELETE 或软删除副作用
- **Evidence**: pytest/真实 PG 检索测试、导出测试、策略版本与排序原因断言

### AC-10: 注销与增量同步在真实数据库上闭环
- **Type**: `rule`
- **Given**: 隔离的一次性 PostgreSQL 与两个合成用户，其中一个有所有新增表数据
- **When**: 执行注销级联，并在另一设备使用旧游标拉取记忆变更、切换账号
- **Then**: 该用户在所有用户表、新增审计/任务表和导出产物中无残留，另一用户数据不变；增量变更能传播修改/删除且不泄漏跨账号数据
- **Pass Condition**: 真实 PG 注销测试通过并逐表输出 rowcount；增量 API/iOS 合并测试覆盖旧游标、同时间戳、删除、归档、账号切换和非法游标
- **Evidence**: 真实 DB 测试报告、iOS Jest、OpenAPI/契约同步

### AC-11: iOS 新增交互具备可自动验证的无障碍与布局保护
- **Type**: `rubric`
- **Dimension**: 无障碍与多尺寸布局实现质量
- **Scale**: 1–5
- **Anchors**: 1 = 新增控件无标签/状态且键盘或安全区遮挡主要操作；3 = 主要控件有标签但动态字体/小屏仍有明显遮挡或状态不完整；5 = 所有新增控件有正确 role/label/state，长原文/大字体/小屏/键盘/安全区均有代码级约束和自动测试，真机清单可直接执行
- **Pass Threshold**: >= 4
- **Evidence**: RNTL/纯函数测试、tsc、StyleSheet/组件审查、真机验收清单；人工真机结果单独记录，不用本项代替

### AC-12: 架构边界与证据真实性保持一致
- **Type**: `rubric`
- **Dimension**: 单一权威与验证可信度
- **Scale**: 1–5
- **Anchors**: 1 = Python/Go/V3 双向写同一状态或把 mock/skip 写成通过；3 = 权威方向基本清楚但存在重复谓词或证据说明含糊；5 = 权威方向、开关、迁移和回滚明确，跨语言词表/契约一致，报告逐项区分真实运行、mock、skip 与 blocked，主任务单不提前勾选未完成总项
- **Pass Threshold**: >= 4
- **Evidence**: 架构审查、契约/迁移测试、`tasks.md` 与验收报告 diff、独立复核

## Open Questions

- [ ] 是否批准本规格采用“迁移期旧 memories 为 legacy 写权威，V3 接收生命周期投影；切流后再翻转权威”的方向？
- [ ] 真实模型评测预算与运行时间由用户在配置 Key 后另行批准；本轮是否同意只交付 dry-run/脚本化验证？
- [ ] Q9 若需要完整实现 R6/O3/N8 才能关闭所有派生洞察与生产切流，是否将这些既有大项继续保留为独立阻塞，而不在本轮假装全部完成？
