"""
ClosenAI 后端配置管理。

通过环境变量读取配置，提供合理的默认值。
"""
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings

# backend 目录绝对路径（保证从任何位置运行都能定位 .env）
BASE_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    """应用配置。通过环境变量或 .env 文件加载。"""

    # 应用配置
    app_name: str = "ClosenAI"
    app_tagline: str = "记录你的人生 · 理解你的模式 · 陪你一起成长"
    debug: bool = False
    # 运行环境：只有四个逐字小写值（T6-04 的词表闸，判据在 backend/core/env_isolation.py）。
    #   development  默认，允许 X-User-Id 设备身份透传
    #   staging      与 production 同档（强制 JWT、缺密钥拒启），但库面必须是它自己的库
    #   production / prod   强制 JWT Bearer 鉴权
    # 词表外的值（含 `Production` 这种大小写错）一律拒绝启动：原先 Python 用 .lower()，
    # Go 用逐字比较，两侧会把同一个值读成两个档（D-T604-2）。
    environment: str = "development"

    # API 配置
    api_v1_prefix: str = "/api/v1"

    # CORS
    cors_origins: List[str] = ["http://localhost:8081", "http://localhost:19006", "https://closenai.app"]

    # 数据库
    database_url: str = "sqlite+aiosqlite:///./closenai.db"
    # T6-04：生产库指纹黑名单（逗号分隔的 host／dbname／project ref）。
    # 键名**不带 CLOSEN_ 前缀**——那个前缀在本仓的含义是「只有 Go 认得的键」
    # （对照 CLOSEN_PY_API_URL 与 config.go 里 GoServiceToken 那条注释），
    # 而这个键两侧都要读：py-api 同样是 canonical 的写方，只挡 Go 等于把双写的门开一半。
    # 判据与逐格用例表在 backend/core/env_isolation.py ＋ go-core/testdata/env_isolation_cases.json。
    prod_db_fingerprints: str = ""
    supabase_url: str = ""
    supabase_service_key: str = ""

    # JWT（access + refresh 共用 secret，仅有效期不同）
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = 30
    jwt_refresh_expire_days: int = 30

    # 邮件（Resend，邮箱验证码 / 密码重置）
    resend_api_key: str = ""
    email_from: str = "ClosenAI <noreply@closenai.app>"

    # Apple 登录（验 identityToken 的 audience；App Store Connect → Services ID）
    apple_client_id: str = ""

    # LLM（多 Provider）
    # 可切换：dashscope / doubao / gemini / openai
    llm_provider: str = "dashscope"
    # DashScope（通义千问）
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    dashscope_model: str = "qwen3.6-flash"
    dashscope_lite_model: str = "qwen-flash"
    dashscope_embedding_model: str = "text-embedding-v4"
    # 豆包（火山方舟）
    doubao_api_key: str = ""
    doubao_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    doubao_model: str = ""
    doubao_lite_model: str = ""
    doubao_embedding_model: str = ""  # 火山方舟 embedding 端点 id/模型名（切换 doubao 时必填）
    # Gemini（保留）
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_lite_model: str = "gemini-2.5-flash-lite"
    gemini_embedding_model: str = "text-embedding-004"
    # OpenAI 兼容自定义
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model: str = ""
    openai_lite_model: str = ""
    openai_embedding_model: str = "text-embedding-3-small"
    # 高质量档（可选）：低频、非流式、预算充足的调用才用（如 token.agi.bar 的 k3.1-pro）。
    # 留空 = 未配置，主路径不受任何影响；调用方显式传 model=get_pro_model() 才会走到。
    openai_pro_model: str = ""
    # LLM 调用硬预算。OpenAI SDK 默认 timeout=600s + max_retries=2：一次端点卡住
    # 能让请求（以及事务里的行锁）挂到半小时，重试还会把成本翻三倍。lite 子调用
    # 实测秒级返回，30s 足够；重试交给业务层显式决定，不留给 SDK 静默重放。
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 0
    # Embedding 独立 provider（空 = 跟随 llm_provider，保持 B12 语义不变）
    # 用途：chat 换到第三方 OpenAI 兼容端点、向量仍留 DashScope。
    # 背景：代理类端点常只放行 chat 模型（如 token.agi.bar 的 key 白名单只含 3 个 chat 模型，
    # 打 /v1/embeddings 返回 403），若 embedding 跟着切，_embed_or_none 会静默吞错 → 全链路失忆。
    embedding_provider: str = ""

    # 支持语言（多语言，15 种：13 种首发 + vi 越南语 + km 高棉语）
    supported_languages: List[str] = [
        "en", "zh", "es", "ko", "ja", "ru",
        "id", "ms", "th", "de", "fr", "it", "pt",
        "vi", "km",
    ]

    # 向量维度（memories.embedding 使用 512 维 halfvec，与 DashScope text-embedding-v4 对齐）
    # 注意：v4（Qwen3-Embedding，100+ 语种含 vi/km，MRL 支持 128-2048 截断）与 v3 向量空间不兼容；
    # 512 维为 MRL 推荐截断点之一，召回损失 <1%，存储/索引较 768 维 float4 节省 ~66%（Supabase 免费版 500MB 约束下的性价比最优解）
    embedding_dim: int = 512

    # 记忆注入位次（A5，2026-10-17）。
    # `distance`（默认）＝ spec `.trellis/spec/memory-layer.md` §2.2 逐字口径：只按向量距离排。
    # `weighted` 只在 `memory_service.get_memory_context` 返回前置重已取回的那一批行——
    # 成员集合仍由向量距离决定（top-5 是回归识别 `similarity > 0.80` 的取数窗口，不动它），
    # 只有先后吃 conviction 与年龄。权重不进 SQL 是刻意的：三条规范（memory-layer §2.2/§4.2、
    # context-engineering §3.4、PRD 的信念强度节）都没给过加权式，未标定就改 `ORDER BY`
    # 等于用一条自造数字换掉一条有出处的口径。
    # 下面三个数字是**占位、不是门**（同 P-4 处理方式）：真实分布标定归跟踪器 #59，
    # 标定后只改这里的默认值；`w_c = w_r = 0` 时加权分退化为相似度，与 `distance` 同序。
    memory_inject_rank: str = "distance"  # distance | weighted
    memory_inject_conviction_weight: float = 0.1
    memory_inject_recency_weight: float = 0.1
    # 时间衰减半衰期（天）：距 created_at 满一个半衰期 ⇒ 新近项减半
    memory_inject_decay_half_life_days: int = 90

    # Go Core 内部面代理（T3-03，ADR-001/002：客户端只认 /api/v1，Go 只暴露 /internal/v3）。
    # 两个都默认留空，且**故意**不写 http://go-api:8080 这种"看起来能用"的默认值：
    # 那会让配置缺失长成一次 5 秒连接超时（用户等满超时无缘无故看到 503），
    # 而留空长成拨号之前就 503（判据见 services/v3_proxy.py 的 build_headers／dial_target）。
    # 密钥与 Go 侧 internal/config/config.go 的 GO_SERVICE_TOKEN 是同一个键名，两侧同值。
    go_api_url: str = ""
    go_service_token: str = ""

    # Redis (Upstash)
    redis_url: str = ""
    redis_token: str = ""

    # QStash
    qstash_token: str = ""
    qstash_url: str = ""
    # QStash 回调验签密钥（Signing Keys，支持轮换：current 验不过再试 next）
    qstash_current_signing_key: str = ""
    qstash_next_signing_key: str = ""
    # 后端公网基础 URL（QStash publish 的回调目标，如 https://api.closenai.app）
    backend_base_url: str = ""

    # 推送
    apns_key_id: str = ""
    apns_team_id: str = ""
    apns_private_key: str = ""
    apns_topic: str = ""
    # FCM legacy server key（已废弃，仅作 HTTP v1 未配置时的回退）
    fcm_server_key: str = ""
    # FCM HTTP v1 service account JSON（内容为单行 JSON 串或 JSON 文件路径；配置后优先走 v1）
    fcm_service_account_json: str = ""

    # IAP
    app_store_shared_secret: str = ""
    app_store_env: str = "sandbox"  # sandbox | production
    # 试用到期前提醒提前量（小时，PRD P1-F02 §4：7 天免费试用，到期前 24 小时提醒）
    trial_remind_hours: int = 24

    # 分享（P1-F04 §5：分享落地 → App Store 下载页）。
    # 默认一律留空：这里原先写死的是 `id6740000000` 占位（U3-b 之前的状态），
    # 而它会被拼进用户发出去的分享文案与 PDF，点进去是 404——归因和口碑都断在这里。
    # 上架后由 APP_STORE_URL 注入真链；没注入时走 `share_landing_url` 的站点回落。
    app_store_url: str = ""
    # 分享卡深链站点（M4 / 决策点 3）：https://closenai.app/r/{referral_code}
    # Universal Links 生效需两件事同时成立：站点在 `site/` 部署后于
    # /.well-known/apple-app-site-association 直出 JSON（见 site/_headers），
    # 且 App 侧带 applinks 权限（frontend/app.json 的 ios.associatedDomains）。
    site_url: str = "https://closenai.app"

    @property
    def share_landing_url(self) -> str:
        """分享落地的唯一取法（U3-b）：上架前给站点，上架后给 App Store。

        消费方一律读这里、不读 `app_store_url`：直接读原字段会在未配置时发出空链，
        分享文案尾部少一个 URL 而 PDF/卡片照样生成成功——那种坏法没有报错，只有用户点不动。
        Go 侧同一条口径在 `go-core/internal/config/config.go` 的 `ShareLandingURL()`。
        """
        return self.app_store_url or self.site_url

    # 公开端点 GET /share/resolve/{code} 的防批量探测（#38）。
    # 该端点无鉴权、无副作用，且每次带一次 DB 查询：不限流等于免费提供一个
    # 可以按 IP 慢慢跑字典的入口。真实落地页用量是个位数，60 次/5 分钟足够宽。
    share_resolve_window_seconds: int = 300
    share_resolve_limit: int = 60
    # 客户端 IP 取值口径。只信 CF-Connecting-IP（Cloudflare 覆盖写入，客户端伪造不了）；
    # X-Forwarded-For 由调用方任意伪造，故需显式开启本开关才采信——开启的前提是
    # 应用真的只在可信代理之后（否则改一个 header 就能绕过限流）。
    trust_forwarded_for: bool = False

    # 配额（每日额度判定统一由 services/quota_service.py 执行。双口径，PRD P1-F02 §2：
    # ① 对话轮数 = chat/stream 的 user 消息数；② 统一池 = 主动消息 + 签到解读。
    # pro / pro_plus 为高限（≈不限，防异常调用打爆 LLM 成本的熔断上限））
    free_daily_messages: int = 5       # 免费统一池每日额度（主动消息 + 签到解读）
    free_daily_chat_rounds: int = 10   # 免费每日对话轮次
    pro_daily_messages: int = 100      # Pro 统一池每日高限
    pro_plus_daily_messages: int = 1000  # Pro+ 统一池每日高限
    pro_daily_chat_rounds: int = 100   # Pro 每日对话轮次高限
    pro_plus_daily_chat_rounds: int = 1000  # Pro+ 每日对话轮次高限
    free_personality_refreshes: int = 3  # 免费性格画像刷新（总计）
    pro_personality_refreshes: int = 5   # Pro 性格画像刷新（每月）

    # KG-28 三层次情绪分析（方案 §6.2.4）：**独立配额维度**，从 ai_generation_runs 按
    # purpose 计数，不挤占上面那个统一池——一次「深潜」若吃掉 5 条主动消息额度的一半，
    # 用户当天就再收不到主动消息，实验读数也会被这条耦合污染。
    free_daily_mood_analyses: int = 1
    pro_daily_mood_analyses: int = 20
    pro_plus_daily_mood_analyses: int = 50
    # 实验开关（§6.2.5）。默认关：关时 POST /mood/analysis 在**任何业务判定之前**返回
    # 40402（不暴露这个功能存在），GET /growth/dashboard 的 features.mood_analysis_depths
    # 为 false，前端不渲染三档选择器。回滚＝删掉 ConfigMap 里这一行，不删数据。
    mood_analysis_depths_enabled: bool = False

    # 语音 B / B04：独立第四池，按时长（秒）计，不吃对话轮数/统一池/情绪池。
    # 数值按体验拍的（free 180s ≈ 0.04 元成本），上线两周看实际用量再调。
    free_daily_voice_seconds: int = 180
    pro_daily_voice_seconds: int = 900
    pro_plus_daily_voice_seconds: int = 1800
    voice_transcribe_per_minute: int = 6  # 防单账号瞬时刷量（配额是日总量，挡不住 1 分钟 100 次）
    voice_max_audio_bytes: int = 5 * 1024 * 1024  # Base64 后约 6.7MB，低于 ASR 10MB 上限
    voice_min_duration_ms: int = 800
    voice_max_duration_ms: int = 90_000
    # ASR 独立配置：模态不同于 chat/embedding，不塞进 ai/llm.py 的 MODEL_CONSTRAINTS。
    # 稳定别名，不写死日期快照（qwen3-asr-flash-2025-09-08 之类会下线）。
    asr_model: str = "qwen3-asr-flash"
    asr_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    asr_api_key: str = ""  # 留空回退 dashscope_api_key（同一厂商）
    asr_timeout_seconds: float = 30.0

    # 定时任务
    cron_secret: str = ""
    health_check_interval: int = 5       # /health 保热间隔（分钟）
    # 进程内物理删除兜底循环（见 main.py 的 _purge_sweeper）：
    # 外部 cron（/cron/purge-deleted-users）作为第二道，二者都调用同一幂等扫描。
    purge_loop_enabled: bool = True
    # 事件后主动跟进窗口（天，PRD P0-F07）：记录创建满 start 天且未超 end 天时，
    # 每日 cron 生成「上次你提到...现在怎么样了？」式跟进消息（默认 3-7 天）
    follow_up_window_start_days: int = 3
    follow_up_window_end_days: int = 7

    # 通用数据导出（T1-01，Baseline §2.2-6「带走」／§3 P0「数据导出入口真实可用」）。
    # 空 ⇒ 落在仓库根的 data/exports（宿主上由 compose/k8s 挂卷覆盖，见 EXPORT_DIR）。
    # 这一层默认值给的是「开发机能跑」，不是「生产能持久」——生产的目录必须在编排里显式给。
    export_dir: str = ""
    # 单 job 产物上限（Baseline §16 的失败形状：超限要显式 failed，不能让 zip 悄悄截断）
    export_max_bytes: int = 200 * 1024 * 1024
    # ready 之后保留天数；到期由 /cron/export-jobs 置 expired 并删文件（§14.2「保存周期」
    # 要在隐私政策里说清楚的那一个数字，两边必须同值）
    export_retention_days: int = 7
    # 限频：同一用户在 window 小时数内只允许一个未失败的 job（判据见 export_service.create_job）
    export_request_window_hours: int = 24
    # cron 侧的失败重试上限：attempts 满这个数才置 failed（重启后还得算，所以落库不算内存）
    export_max_attempts: int = 3
    # running 超过这个分钟数视为进程崩在半路：退回 queued 或直接 failed
    export_stale_running_minutes: int = 30

    # PostHog 侧擦除重试（T1-02）：purge_user 里 erase_person_data 失败会写
    # posthog_erasure_retries 一行，由 /cron/purge-deleted-users（每小时）与进程内
    # 兜底循环（每 10 分钟）重试。两个数字都是这张表的「存活边界」：
    # 退避决定多久再试一次，上限决定多久放弃并告警（超上限打 ERROR 后删行，终态只留日志）。
    posthog_erasure_retry_interval_minutes: int = 60
    posthog_erasure_retry_max_days: int = 7
    # 一轮重试最多处理多少行。上限存在的理由很实际：一次 cron 不能因为积压把 HTTP 请求
    # 变成分钟级的对外调用串（同一 CommitBeforeResponseRoute 口径，见 T1-01 的长事务理由）。
    posthog_erasure_retry_batch: int = 50

    # 付费交付审计（T1-04，Baseline §4.3「线上监控能发现付款成功但交付失败」）。
    # grace_hours ＝ 付费后给多久宽限：买断当天没点导出属正常，不足以判成"交付失败"；
    # 过了这个点还没有任何成功导出行，才进审计的未交付计数。
    delivery_audit_grace_hours: int = 24
    # 告警阈值按「超过 N 人才红」理解：默认 0 ⇒ 一个人付费却没拿到交付就告警。
    # 独立运营期没有"容忍若干失败"这回事，把阈值调高只会把信号调成噪声。
    delivery_audit_alert_threshold: int = 0

    @property
    def export_dir_path(self) -> Path:
        """导出产物的落盘目录（唯一取法，别在业务代码里各自拼 Path）。

        与 `share_landing_url` 同一个理由：消费方读属性而不是读裸字段，未配置时才会
        得到一个确定的可写默认值，而不是空串拼出来的相对路径（相对谁取决于启动目录）。
        """
        return Path(self.export_dir) if self.export_dir else BASE_DIR.parent / "data" / "exports"

    # PostHog（行为分析 + 错误追踪，Cloud·EU；生产才启用，key 为空则服务内 no-op）
    posthog_api_key: str = ""
    posthog_host: str = "https://eu.i.posthog.com"
    # 注销时的 PostHog 侧抹除（Personal API，与上面的 capture key 不同源）：
    # 空 → 跳过删除并告警（事件留在分析平台 = 注销不彻底，GDPR 风险）。
    posthog_personal_api_key: str = ""

    model_config = {
        "env_file": BASE_DIR / ".env",
        "env_file_encoding": "utf-8",
    }


settings = Settings()
