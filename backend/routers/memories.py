"""
记忆路由 (P0-F02)。

端点：
    GET    /api/v1/memories                — 查询记忆列表
    GET    /api/v1/memories/{memory_id}    — 获取单条记忆
    POST   /api/v1/memories                — 创建记忆
    POST   /api/v1/memories/search         — 语义搜索
    POST   /api/v1/memories/version        — 信念演变记录
    DELETE /api/v1/memories/{memory_id}    — 删除记忆（合规：用户数据删除权）
"""
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.auth import get_current_user
from backend.core.db_route import CommitBeforeResponseRoute, add_post_commit_hook
from backend.core.errors import AppException, ErrorCode
from backend.core.response import success
from backend.database import get_db
from backend.models.schemas import (
    MemoryArchiveRequest, MemoryCreate, MemorySearchRequest, MemoryUsageRequest,
    MemoryValidityUpdate, MemoryVersionRequest,
)
from backend.repositories import memory_repository
from backend.services.memory_service import MemoryService, memory_service
from backend.models.source_event import SourceEventOutbox
from backend.services.memory_lifecycle_events import deliver_lifecycle_event
from backend.services.source_events import schedule_source_deleted

router = APIRouter(route_class=CommitBeforeResponseRoute)


def _schedule_lifecycle_publish(
    request: Request, db: AsyncSession, message_id: str | None
) -> None:
    if not message_id:
        return

    async def hook() -> None:
        # Re-read after commit on the same request session. This also keeps tests
        # using their isolated in-memory database rather than a second engine.
        row = await db.get(SourceEventOutbox, message_id)
        # A repeated idempotent PATCH points at the existing revision. Never
        # republish an already delivered event; pending/failed attempts may be
        # retried by the background/cron reconciler.
        if row is not None and row.status == "pending":
            await deliver_lifecycle_event(db, row)

    add_post_commit_hook(request, hook)


async def _schedule_pending_lifecycle_for_sources(
    request: Request, db: AsyncSession, source_ids: list[str]
) -> None:
    if not source_ids:
        return
    result = await db.execute(
        select(SourceEventOutbox.message_id).where(
            SourceEventOutbox.source_table == "memories",
            SourceEventOutbox.source_id.in_(source_ids),
            SourceEventOutbox.status == "pending",
            SourceEventOutbox.memory_revision.is_not(None),
        )
    )
    for message_id in result.scalars().all():
        _schedule_lifecycle_publish(request, db, message_id)


def get_memory_service() -> MemoryService:
    return memory_service


@router.get("/memories")
async def list_memories(
    limit: int = Query(20, ge=1, le=100),
    category: str = None,
    include_archived: bool = Query(False, description="是否包含已归档记录"),
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
):
    """查询记忆列表。支持 category 过滤；归档默认隐藏但不删除。"""
    return success(await service.list_memories(
        db, user_id, limit=limit, category=category, include_archived=include_archived
    ))


@router.get("/memories/changes")
async def list_memory_changes(
    cursor: str | None = Query(None, max_length=512),
    limit: int = Query(100, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
):
    """Incremental final-consistency feed; deleted rows are content-free tombstones."""
    from backend.services.memory_sync import InvalidSyncCursor, list_memory_changes as changes

    try:
        page = await changes(db, user_id, cursor=cursor, limit=limit)
    except InvalidSyncCursor as exc:
        raise AppException(ErrorCode.BAD_REQUEST, str(exc)) from exc
    return success(page)


@router.get("/memories/{memory_id}")
async def get_memory(
    memory_id: str,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
):
    """获取单条记忆详情。"""
    memory = await service.get_memory(db, memory_id, user_id)
    if not memory:
        raise AppException(ErrorCode.MEMORY_NOT_FOUND, "记忆不存在 / Memory not found")
    return success(memory)


@router.post("/memories")
async def create_memory(
    request: MemoryCreate,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
):
    """创建记忆（含向量化 + 渐变漂移检测）。"""
    return success(
        await service.create_memory(
            db,
            user_id,
            content=request.content,
            category=request.category,
            source=request.source,
            conviction=request.conviction,
            emotion_context=None,
            operation_source="explicit_user",
            trace_id=getattr(http_request.state, "trace_id", ""),
            request_id=getattr(http_request.state, "request_id", ""),
        )
    )


@router.post("/memories/search")
async def search_memories(
    request: MemorySearchRequest,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
):
    """
    语义搜索记忆。

    使用 pgvector cosine similarity 搜索。
    默认排除 superseded 记忆，除非 include_superseded=true。
    """
    return success(
        await service.semantic_search(
            db, user_id, request.query, request.limit, request.include_superseded,
            categories=request.categories,
            since=request.since,
            until=request.until,
            person=request.person,
        )
    )


@router.post("/memories/version")
async def version_memory(
    request: MemoryVersionRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
):
    """
    记录信念演变。

    转变类型：
    - gradual: 渐变漂移
    - sudden: 突然转变
    - revert: 回归到之前状态
    """
    memory = await service.record_version(
        db, user_id, str(request.memory_id), request.transition_type, request.reason, request.emotion_context,
        new_content=request.new_content,
        operation_source="explicit_user",
        trace_id=getattr(http_request.state, "trace_id", ""),
        request_id=getattr(http_request.state, "request_id", ""),
    )
    source_ids = [str(request.memory_id)]
    if memory.id != request.memory_id:
        source_ids.append(memory.id)
    await _schedule_pending_lifecycle_for_sources(http_request, db, source_ids)
    payload = memory.model_dump(mode="json")
    # 既有客户端从 data.memory_id 取新版本；同时保留完整 MemoryResponse 字段。
    payload["memory_id"] = memory.id
    return success(payload)


@router.patch("/memories/{memory_id}/usage")
async def update_memory_usage(
    memory_id: str,
    request: MemoryUsageRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
):
    """停用/重新启用对话注入；幂等，不删除、不改变版本状态。"""
    payload = await service.set_inject_enabled(
        db, memory_id, user_id, request.inject_enabled,
        trace_id=getattr(http_request.state, "trace_id", ""),
        request_id=getattr(http_request.state, "request_id", ""),
    )
    _schedule_lifecycle_publish(
        http_request, db, f"memsrc-{memory_id}-r{payload.revision}"
    )
    return success(payload)


@router.patch("/memories/{memory_id}/archive")
async def update_memory_archive(
    memory_id: str,
    request: MemoryArchiveRequest,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
):
    """归档/恢复：退出日常列表与注入，仍可通过 include_archived 搜索和回看。"""
    payload = await service.set_archived(
        db, memory_id, user_id, request.archived,
        trace_id=getattr(http_request.state, "trace_id", ""),
        request_id=getattr(http_request.state, "request_id", ""),
    )
    _schedule_lifecycle_publish(
        http_request, db, f"memsrc-{memory_id}-r{payload.revision}"
    )
    return success(payload)


@router.patch("/memories/{memory_id}/validity")
async def update_memory_validity(
    memory_id: str,
    request: MemoryValidityUpdate,
    http_request: Request,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
    service: MemoryService = Depends(get_memory_service),
):
    """Set applicability/validity; expired memories remain searchable/exportable."""
    from backend.services.memory_lifecycle import validate_validity

    try:
        validate_validity(
            valid_from=request.valid_from,
            valid_to=request.valid_to,
            scope_type=request.scope_type,
        )
    except ValueError as exc:
        raise AppException(ErrorCode.BAD_REQUEST, str(exc)) from exc
    payload = await service.set_validity(
        db, memory_id, user_id,
        valid_from=request.valid_from,
        valid_to=request.valid_to,
        scope_type=request.scope_type,
        scope_id=request.scope_id,
        trace_id=getattr(http_request.state, "trace_id", ""),
        request_id=getattr(http_request.state, "request_id", ""),
    )
    _schedule_lifecycle_publish(
        http_request, db, f"memsrc-{memory_id}-r{payload.revision}"
    )
    return success(payload)


@router.delete("/memories/{memory_id}")
async def delete_memory(
    memory_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),
):
    """删除单条记忆（合规：用户可随时删除自己的数据）。

    T2-06：`source_records` 是薄指针，删掉这一行**不会**让已入账的依据自己失效，
    所以这里登记一条 `source.deleted`，由路由层在提交之后投给 Go 的传播面。
    顺序是有判据的：投在提交前＝Go 读到的还是翻转前的自己。
    """
    memory = await memory_repository.get(db, memory_id, user_id)
    deleted = await memory_repository.delete(db, memory_id, user_id)
    if not deleted or memory is None:
        raise AppException(ErrorCode.MEMORY_NOT_FOUND, "记忆不存在 / Memory not found")
    from backend.services.memory_lifecycle_transition import record_existing_transition

    await record_existing_transition(
        db, memory, operation="deleted", operation_source="explicit_user",
        trace_id=getattr(request.state, "trace_id", ""),
        request_id=getattr(request.state, "request_id", ""),
        # Legacy deterministic source.deleted remains the only deletion wire event.
        enqueue_event=False,
    )
    await schedule_source_deleted(request, db, user_id=user_id, source_id=memory_id)
    return success({"deleted": True})