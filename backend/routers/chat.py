"""
对话路由 (P0-F01)。

端点：
    POST /api/v1/chat/stream         — SSE 流式对话
    GET  /api/v1/chat/history        — 对话历史（可带 since 增量拉取）
    POST /api/v1/chat/messages/batch — 离线消息补投（按客户端 id 幂等）

注：主动消息生成仅供 cron 内部链路调用（services/message_generator），
不暴露 HTTP 端点——避免绕过 ai_consent / 配额校验被脚本化刷 LLM 成本。
"""
import json
import logging
from datetime import datetime
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.auth import get_current_user
from backend.core.db_route import CommitBeforeResponseRoute
from backend.core.errors import AppException, ErrorCode
from backend.core.language import get_request_language
from backend.core.response import success
from backend.database import get_db
from backend.models.schemas import ChatMessageBatchRequest, ChatStreamRequest
from backend.repositories import chat_repository, memory_repository, user_repository
from backend.services.chat_service import chat_service
from backend.services.commitment_service import commitment_service
from backend.services.memory_extraction_job_service import enqueue_for_message
from backend.services.message_generator import MessageGenerator, message_generator
from backend.services.user_service import user_service

logger = logging.getLogger("closenai.chat")

router = APIRouter(route_class=CommitBeforeResponseRoute)


def get_message_generator() -> MessageGenerator:
    return message_generator


def _sse_event(event_type: str, payload: dict) -> str:
    """格式化 SSE 事件行：data: {type, **payload}\\n\\n。"""
    return f"data: {json.dumps({'type': event_type, **payload})}\n\n"


def _stream_headers() -> dict:
    """SSE 流式响应标准头。"""
    return {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }


@router.post("/chat/stream", response_class=StreamingResponse)
async def stream_chat(
    request: ChatStreamRequest,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    language: str = Depends(get_request_language),
    generator: MessageGenerator = Depends(get_message_generator),
):
    """
    SSE 流式对话。

    0. AI 数据共享同意检查（合规 5.1.2(i)：未同意返回 403 AI_CONSENT_REQUIRED）
    1. 配额检查（免费用户每日 5 条，用户本地时区 00:00 重置）
    2. 保存用户消息
    3. 查询记忆上下文 + 注入
    4. 调用 LLM 流式生成（SSE 逐 token）
    5. 保存 AI 回复
    """
    # 合规前置检查：未同意数据共享则直接 403（在进入 SSE 流之前，前端按信封错误处理）
    await user_service.require_ai_consent(db, user_id)

    # 阶段一事务编排已下沉 chat_service（router 不持有事务边界/不直连 repository）：
    # 配额校验 + 扣减 + 用户消息落库在独立短事务内原子完成（B6：避免行锁横跨 LLM 流）。
    try:
        current_user_message_id = await chat_service.prepare_chat_turn(
            user_id,
            request.content,
            request.message_type,
            client_message_id=request.client_message_id,
            language=language,
        )
    except AppException as e:
        if e.code == int(ErrorCode.QUOTA_EXCEEDED):
            # 配额超限：返回只含错误事件的 SSE 流（保持客户端 SSE 错误处理契约）
            async def quota_error_stream():
                yield _sse_event("error", {
                    "code": int(ErrorCode.QUOTA_EXCEEDED),
                    "message": e.message,
                })
            return StreamingResponse(
                quota_error_stream(),
                media_type="text/event-stream",
                headers=_stream_headers(),
            )
        raise

    # 阶段二（无锁 SSE 流式生成）：用请求级 db session，不持有用户行锁，
    # 同用户并发请求不被 LLM 耗时（3-10s）阻塞。AI 回复写入与记忆提取由 get_db
    # 在流结束后统一 commit；阶段一已 commit 的用户消息对 db 可见（READ COMMITTED）。
    async def event_stream():
        assistant_message_id = None
        try:
            # Q1/Q2：历史与记忆各取一次；同一快照供 prompt、SSE 和落库使用。
            context = await generator.assemble_chat_context(
                db,
                user_id,
                request.content,
                current_message_id=current_user_message_id,
            )
            if context.memories:
                yield _sse_event("memory_context", {"memories": context.memory_event_payload()})

            # 流式生成（PRD：端到端响应 < 3s，不做人为延迟）
            full = []
            async for chunk in generator.emit_chat_tokens(
                db=db,
                user_id=user_id,
                user_input=request.content,
                language=language,
                context=context,
            ):
                full.append(chunk)
                yield _sse_event("token", {"content": chunk})

            # memory_ids 仍是正文引用；context_memory_ids 才是本轮实际注入集合。
            reply = "".join(full)
            if reply:
                assistant = await chat_repository.create(
                    db,
                    user_id,
                    "assistant",
                    reply,
                    message_type="reply",
                    ai_generated=True,
                    context_memory_ids=context.injected_memory_ids,
                )
                assistant_message_id = assistant.id

            # Q4：抽取已在 prepare_chat_turn 中与用户消息同事务持久化。这里在
            # done 前绝不 await LLM；独立 DB worker 按 source_message_id 重读来源。

            # 承诺捕获与负向退出（§5.18）：Rule 抽取零 LLM，内部降级不阻断
            await commitment_service.on_user_message(db, user_id, request.content)

            yield _sse_event("done", {"assistant_message_id": assistant_message_id})

        except Exception:
            # 脱敏：内部异常细节只落日志，不下发客户端
            logger.exception("chat stream 失败 user=%s", user_id)
            yield _sse_event("error", {
                "code": int(ErrorCode.INTERNAL_ERROR),
                "message": "生成失败，请稍后再试 / Generation failed, please try again later",
            })

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers=_stream_headers(),
    )


@router.get("/chat/history")
async def chat_history(
    limit: int = Query(20, ge=1, le=100),
    since: datetime | None = Query(None, description="增量拉取：只返回该时刻之后的新消息"),
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
):
    """查询对话历史（role 映射为前端契约 user/ai，附 AI 生成标识用于合规标注）。

    memory_refs：正文引用了用户原话的消息（第一周剧本等模板直出触达）附引用依据，
    前端据此渲染「记忆依据 ▾」（PRD §5.19.3 引用依据全局规范：每句可回溯到原话+日期）。
    归属校验在 memory_repository.list_by_ids 内强制，解析不到的 ID 直接丢弃。
    """
    messages = await chat_repository.get_history(db, user_id, limit=limit, since=since)

    wanted = {
        mid
        for m in messages
        for raw in (m.memory_ids, m.context_memory_ids)
        for mid in (raw or "").split(",")
        if mid
    }
    by_id = {}
    if wanted:
        by_id = {
            mem.id: mem for mem in await memory_repository.list_by_ids(db, user_id, list(wanted))
        }

    history = []
    # 首屏取最近 N 条（仓储倒序）→ 反转为时间正序；增量批次仓储已按正序发，
    # 不能再反转，否则水位翻页的先后顺序又反了。
    ordered = messages if since is not None else list(reversed(messages))
    for m in ordered:
        def _refs(raw: str | None):
            return [
                {
                    "memory_id": mem.id,
                    "created_at": mem.created_at,
                    "excerpt": " ".join(mem.content.split()),
                }
                for mem in (by_id.get(mid) for mid in (raw or "").split(",") if mid)
                if mem is not None
            ]

        refs = _refs(m.memory_ids)
        # Q2 冻结口径：旧行 NULL → null；本轮已知空集合（空串）→ []。
        context_refs = None if m.context_memory_ids is None else _refs(m.context_memory_ids)
        history.append(
            {
                "id": m.id,
                "role": "ai" if m.role == "assistant" else "user",
                "content": m.content,
                "is_ai_generated": bool(getattr(m, "ai_generated", m.role == "assistant")),
                # message_type=proactive 标记主动消息，前端据此同步进本地 ai_messages 表（消息中心）
                "message_type": getattr(m, "message_type", None),
                # 客户端本地 id（P2 #28）：前端据此把本地缓存行与远端行认成同一条
                "client_message_id": getattr(m, "client_message_id", None),
                "created_at": m.created_at,
                "memory_refs": refs,
                "context_memories": context_refs,
            }
        )
    return success(history)


@router.post("/chat/messages/batch")
async def sync_chat_messages(
    payload: ChatMessageBatchRequest,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
):
    """离线消息补投（P2 #28）：客户端把本地 outbox 里没送出去的用户消息一次交上来。

    判据与在线流对齐：
    - 先过 AI 数据共享同意（同 `/chat/stream`），未同意 403，正文不上送；
    - 按 (user_id, client_message_id) 幂等：在线已由 SSE 落过库的那条会落进
      `existing`，不会因为补投再出现一次；
    - 不消耗对话配额：这里只补存历史，没有 LLM 调用；配额是对话轮次的成本。
    """
    await user_service.require_ai_consent(db, user_id)

    created: list[str] = []
    existing: list[str] = []
    for item in payload.messages:
        message, is_new = await chat_repository.create_from_client(
            db,
            user_id,
            item.client_message_id,
            item.content,
            message_type=item.message_type,
            created_at=item.created_at,
        )
        if is_new:
            await enqueue_for_message(db, user_id=user_id, message=message)
        (created if is_new else existing).append(item.client_message_id)

    if created:
        await user_repository.increment_chat_count(db, user_id, by=len(created))

    return success({"created": created, "existing": existing})