"""
ClosenAI FastAPI 应用入口。

个人成长追踪工具后端 API。
启动命令：
    uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
"""
import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.routers import auth, onboarding, journey, chat, memories, mood, growth, personality, user, discovery, subscription, cron, reflection, reflection_prompts, share, analytics, bedtime, curriculum, v3, voice
from backend.config import settings
from backend.core.logging import get_logger, setup_logging
from backend.core.middleware import TraceIdMiddleware, register_exception_handlers
from backend.core import env_isolation
from backend.services.cron_service import cron_service
from backend.services.source_events import close_producer

# 初始化日志系统（统一格式：trace_id / user_id 透传）
setup_logging("DEBUG" if settings.debug else "INFO")
logger = get_logger("closenai.main")


def _validate_startup_config() -> None:
    """启动配置校验。

    受保护档（production／prod／**staging**，T6-04 的 D-T604-3）：
    `ENVIRONMENT` 不在词表里、连的是别的档的库、JWT_SECRET/CRON_SECRET 缺失、
    DATABASE_URL 仍为 sqlite 默认 → fail-fast（启动即报错，避免带病上线后认证/定时任务静默失效）。
    development 环境仅告警，不阻断开发。
    推荐配置（Redis / QStash / Resend / Apple）缺失任何环境均仅告警（功能降级可用）。

    词表与库面隔离那两条判据本体在 `backend/core/env_isolation.py`（Go 侧的同名判据
    在 `go-core/internal/config/env_isolation.go`，两侧由用例表对账）：
    py-api 是 canonical 的**写方**，「staging 连上生产库」这一半不需要切流百分比也会双写，
    所以这道闸不能只长在 Go 那一侧。
    """
    env = settings.environment
    if not env_isolation.is_valid_environment(env):
        raise RuntimeError(
            "启动配置校验失败：ENVIRONMENT 不在词表里，读到 "
            f"{env!r}，只认 {'|'.join(env_isolation.ENVIRONMENT_VALUES)}"
            "（D-T604-2：`Production` 不是 `production`，静默落进非生产档会连鉴权口径一起换掉）"
        )
    isolation_error = env_isolation.check_db_isolation(
        env, settings.database_url,
        env_isolation.parse_fingerprints(settings.prod_db_fingerprints),
    )
    if isolation_error:
        raise RuntimeError(f"启动配置校验失败：{isolation_error}")

    protected = env_isolation.is_protected(env)
    missing_required: list[str] = []
    if not settings.jwt_secret:
        missing_required.append("JWT_SECRET")
    if not settings.cron_secret:
        missing_required.append("CRON_SECRET")
    if settings.database_url.startswith("sqlite"):
        missing_required.append("DATABASE_URL(生产禁止 sqlite 默认库)")

    recommended = {
        "REDIS_URL/REDIS_TOKEN": bool(settings.redis_url and settings.redis_token),
        "QSTASH_TOKEN": bool(settings.qstash_token),
        "QSTASH_CURRENT_SIGNING_KEY": bool(settings.qstash_current_signing_key),
        "RESEND_API_KEY": bool(settings.resend_api_key),
        "APPLE_CLIENT_ID": bool(settings.apple_client_id),
    }
    for name, configured in recommended.items():
        if not configured:
            logger.warning("启动配置校验：%s 未配置，对应功能降级/不可用", name)

    if missing_required:
        msg = f"启动配置校验失败，缺失必需配置: {', '.join(missing_required)}"
        if protected:
            raise RuntimeError(msg)
        logger.warning("%s（development 仅告警）", msg)


# 进程内 purge 兜底：扫描间隔 10 分钟，stale_hours=1 与外部 cron 口径一致
PURGE_SWEEP_INTERVAL_SECONDS = 600
PURGE_STALE_HOURS = 1


async def _purge_sweep_once() -> int:
    """跑一轮物理删除兜底扫描，返回本次删除的用户数。

    独立成函数：lifespan 循环只做调度，扫描/提交口径与
    /cron/purge-deleted-users 一致（同一 service 方法，逐用户 SAVEPOINT）。
    顺带跑 PostHog 擦除重试（T1-02）：本仓的既有判断是宿主 crontab 不可保证
    （见 test_cron_schedule_coverage 的排程对账），如果重试只挂在 cron 上，
    「外部平台残留」就会退化成「装了 crontab 才有解」——那正是本批要修的那一半承诺。
    """
    from backend.database import SessionLocal
    from backend.services.user_service import user_service

    async with SessionLocal() as session:
        purged = await user_service.purge_deleted_users(
            session, stale_hours=PURGE_STALE_HOURS
        )
        await session.commit()
    async with SessionLocal() as session:
        erasure = await user_service.retry_pending_erasures(session)
        await session.commit()
    if erasure["checked"]:
        logger.info("进程内 PostHog 擦除重试：%s", erasure)
    from backend.services.source_events import retry_pending_source_events

    async with SessionLocal() as session:
        events = await retry_pending_source_events(session)
        await session.commit()
    if events["due"]:
        logger.info("进程内 source/lifecycle outbox 补投：%s", events)
    return len(purged)


async def _purge_sweeper() -> None:
    """进程内注销数据物理删除兜底循环。

    注销链路是「软删除即时失效 + 异步 purge」：QStash 投递失败 / 未配置 /
    宿主 crontab 未生效时，软删记录会永久残留（个人数据留存 = 合规风险）。
    本循环每 10 分钟扫一次 stale 软删用户，与 /cron/purge-deleted-users 复用
    同一实现（已删表 rowcount=0 天然幂等），多 worker 并发扫描无副作用，
    外部 cron 保留作第二道。

    单轮异常只告警不退出（循环必须活着）；CancelledError 必须透传以便停机。
    """
    while True:
        try:
            count = await _purge_sweep_once()
            if count:
                logger.info("进程内 purge 兜底：物理删除 %d 个用户", count)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 兜底循环不能因单轮失败终止
            logger.warning("进程内 purge 兜底失败（下一轮重试）: %s", exc)
        await asyncio.sleep(PURGE_SWEEP_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _validate_startup_config()
    purge_task: asyncio.Task | None = None
    if settings.purge_loop_enabled:
        purge_task = asyncio.create_task(_purge_sweeper(), name="purge-sweeper")
    try:
        schedule_id = await cron_service.register_follow_up_schedule()
        if schedule_id:
            logger.info("lifespan 已注册 follow-up 调度 schedule=%s", schedule_id)
    except Exception as exc:  # noqa: BLE001 - 调度注册失败不影响应用启动
        logger.warning("lifespan follow-up 调度注册失败（可后续手动注册）: %s", exc)
    try:
        yield
    finally:
        if purge_task:
            purge_task.cancel()
            with suppress(asyncio.CancelledError):
                await purge_task
        # T2-06：事件生产者那条长连接。开关关时进程压根没建过它，close_producer()
        # 自己是 no-op，所以这一格不需要读开关——读开关只会多一条「日志里没有但代码里
        # 有分支」的形状。
        with suppress(Exception):
            await close_producer()
        logger.info("lifespan 已停止进程内 purge 兜底循环")


app = FastAPI(
    title=settings.app_name,
    description=settings.app_tagline,
    version="1.0.0",
    lifespan=lifespan,
)

# CORS 配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Trace-Id"],
)

# TraceId 中间件（最外层，保证所有日志都有 trace_id）
app.add_middleware(TraceIdMiddleware)

# 全局异常处理（统一响应格式）
register_exception_handlers(app)

# 注册路由
app.include_router(auth.router, prefix="/api/v1", tags=["auth"])
app.include_router(onboarding.router, prefix="/api/v1", tags=["onboarding"])
app.include_router(journey.router, prefix="/api/v1", tags=["journey"])
app.include_router(chat.router, prefix="/api/v1", tags=["chat"])
app.include_router(memories.router, prefix="/api/v1", tags=["memories"])
app.include_router(mood.router, prefix="/api/v1", tags=["mood"])
app.include_router(growth.router, prefix="/api/v1", tags=["growth"])
app.include_router(bedtime.router, prefix="/api/v1", tags=["bedtime"])
app.include_router(curriculum.router, prefix="/api/v1", tags=["curriculum"])
app.include_router(personality.router, prefix="/api/v1", tags=["personality"])
app.include_router(user.router, prefix="/api/v1", tags=["user"])
app.include_router(discovery.router, prefix="/api/v1", tags=["discovery"])
app.include_router(subscription.router, prefix="/api/v1", tags=["subscription"])
app.include_router(reflection.router, prefix="/api/v1", tags=["reflections"])
# KG-26 提示库：前缀不带 `/reflections`，这样它不落在 N8 那一刀的 path 里（理由见该文件头）。
app.include_router(reflection_prompts.router, prefix="/api/v1", tags=["reflections"])
app.include_router(cron.router, prefix="/api/v1", tags=["cron"])
app.include_router(share.router, prefix="/api/v1", tags=["share"])
app.include_router(analytics.router, prefix="/api/v1", tags=["analytics"])
# 语音 B / B04：multipart 上传 + qwen3-asr-flash 同步转写，不落持久存储。
app.include_router(voice.router, prefix="/api/v1", tags=["voice"])
# T3-03：洞察面的 BFF 代理。前缀与其余 17 个 router 同一口径（由 main 统一带），
# tags 用 "v3" 登记这一面归属的批次面，契约表（contracts/endpoints.md）按 tag 分组读它。
app.include_router(v3.router, prefix="/api/v1", tags=["v3"])


@app.get("/health")
async def health_check():
    """健康检查端点（供外部探活/手动调用）。

    2026-10-18 复核（T0-02）：现役调度源是 `deploy/schedule/crontab`——13 条排程里
    `/api/v1/cron/health` 有一条每 5 分钟保热，`vercel.json` 同日退役。本路径自身
    不在 crontab 里，今天真的在调它的是 k3s 的存活/就绪探针
    （`deploy/k8s/40-py-api.yaml:32-41`）。无消费方的 `settings.health_check_interval`
    按 tasks.md 的 T 桶「只登记不顺手删」；排程口径归 `tests/test_cron_schedule_coverage.py`。
    """
    from backend.core.response import success

    return success({
        "status": "ok",
        "app": settings.app_name,
        "version": "1.0.0",
    })