"""rag-proxy 模块：OpenRAG JWT 门禁 + 上游认证注入转发（v1.4.4 R-380 / 任务书 M1）.

统一前端/调用方经 OpenBase 访问 OpenRAG 8010，OpenBase 为唯一认证入口：

- 认证：OpenBase JWT（get_current_user），未认证返回 401。
- 转发：OpenRAG 服务级 API Key（任务书 M1 落地）由 rag-proxy 持有同密钥，
  通过 X-API-Key 请求头注入上游；无 key 配置时不注入（向后兼容）。
- 身份头注入（P2-1 T1/K01，§3.5 rag-proxy 行）：现补四头 + X-Proxy-Source +
  X-Request-Id（原零身份头；取值只来自统一主体上下文，经
  ``protocol_headers.inject.build_outbound_headers`` 唯一装配）。
- 响应适配：统一 {code, message, data, timestamp}；错误归一化提取顺序
  body.code（非 0）> body.detail.error/code（dict）> body.detail（str）>
  body.error.code > HTTP 状态码（覆盖 OpenRAG 网关 {code,message,data} 与
  FastAPI {detail} 双格式）。
- SSE 透传：/query/stream 逐事件转发（event: start → token×N → done），
  不缓冲、不包装，Content-Type: text/event-stream。
- 文档上传：multipart 原始体透传（不解析，保持边界/编码原样）。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import time
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from openbase.core.deps.auth import get_current_user, require_delegated_scope
from openbase.core.errors import BaseError, ErrorCode
from openbase.modules.protocol_headers import (
    HEADER_AGENT_ID,
    PROXY_SOURCE_RAG,
    TARGET_SYSTEM_RAG,
    build_outbound_headers,
    validate_header_value,
)
from openbase.modules.protocol_headers.code_space import get_target_code_space
from openbase.modules.proxy.upstream_observe import (
    UPSTREAM_SYSTEM_OPENRAG,
    content_type_of,
    elapsed_ms,
    publish_upstream_response,
)
from openbase.modules.proxy.upstream_tls import upstream_client_kwargs
from openbase.settings import get_settings

logger = logging.getLogger("openbase.rag_proxy")

router = APIRouter(prefix="/api/v1/rag-proxy", tags=["rag-proxy"])

__version__ = "1.0.0"

__all__ = ["router"]


class CollectionCreate(BaseModel):
    """创建知识库请求体（AC-144-03 契约：name 必填，重复 409）."""

    name: str = Field(min_length=1, max_length=128)
    description: str | None = None
    chunk_strategy: str | None = None
    chunk_size: int | None = Field(default=512, ge=1, le=4096)
    chunk_overlap: int | None = Field(default=50, ge=0, le=1024)


class CollectionUpdate(BaseModel):
    """更新知识库请求体（对齐 OpenRAG CollectionUpdate）.

    embedding_model / embedding_dimension 不支持在线变更（上游 409），故不在此暴露，
    避免前端构造必然失败的请求；分块配置变更由上游联动重建存量文档。
    """

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    chunk_strategy: str | None = None
    chunk_size: int | None = Field(default=None, ge=100, le=8192)
    chunk_overlap: int | None = Field(default=None, ge=0, le=1024)
    reranker: str | None = None
    retrieval_strategy: str | None = None
    metadata: dict[str, Any] | None = None


class RagQuery(BaseModel):
    """RAG 查询请求体（query 必填；stream 端点在代理层强制 true）.

    collection_ids：OpenRAG 上游 query 契约要求的多集合目标（可选，
    联调确认上游单集合路径也接受 collection_ids 数组）。
    """

    query: str = Field(min_length=1, max_length=8192)
    top_k: int | None = Field(default=None, ge=1, le=100)
    filters: dict[str, Any] | None = None
    collection_ids: list[str] | None = None
    stream: bool = False


def _now_iso() -> str:
    """生成 ISO 8601 时间戳（UTC）."""
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _upstream_config() -> tuple[str, float, float, str]:
    """读取上游 OpenRAG 配置（settings，支持 .env 覆盖；任务书 M1 含服务级 API Key）."""
    settings = get_settings()
    return (
        settings.rag_upstream_base,
        settings.rag_upstream_timeout,
        settings.rag_stream_timeout,
        settings.rag_api_key,
    )


def _rag_tenant_alignment() -> tuple[str, dict[str, str]]:
    """R-387：出站租户码对齐（保留码/缺省 → 非保留兜底码）.

    登记来源已统一为 `protocol_headers.code_space`（A 批 A1/A2）：保留码集合与兜底码
    由**单一登记入口**给出（内置基线 + `OPENBASE_PROXY_CODE_MAP` 覆盖），本函数不再
    直接读散落字段。

    OpenRAG 受信入站（M2）对**保留租户码**返回 400 ``BIZ_RESERVED_TENANT_CODE_COLLISION``，
    且主体无租户声明时省略 ``X-Tenant-ID`` 亦被按保留码处理；而**不注入**身份头又会使
    写类端点恒 403 ``PERM_SERVICE_KEY_WRITE_DENIED``（DEF-BE-1410-001）。
    故出站租户码必须**恒为非保留值**。

    Returns:
        (fallback_tenant, reserved_tenant_map)：兜底码与「保留码 → 兜底码」映射。

    Raises:
        BaseError: 登记表非法或 rag 目标未登记兜底码（配置面已 fail-fast，此处为
            运行期二次防线）。
    """
    space = get_target_code_space(TARGET_SYSTEM_RAG)
    if not space.has_default:
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            "rag 目标未登记出站兜底租户码（受信入站缺少 X-Tenant-ID 会被上游按保留码拒绝）",
            detail={
                "reserved_codes": sorted(space.reserved_codes),
                "hint": "declare targets.rag.default_tenant_code in OPENBASE_PROXY_CODE_MAP",
            },
        )
    return str(space.default_tenant_code), space.reserved_map()


def _build_upstream_headers(
    request: Request | None, user: dict | None
) -> dict[str, str]:
    """构造转发上游的请求头（任务书 M1：X-API-Key + P2-1 身份头注入）.

    OpenRAG v1.8.0 APIKeyMiddleware 配置 service_api_key 后强制鉴权：
    无 X-API-Key 直连返回 401。rag-proxy 持有同密钥（settings.rag_api_key）
    注入上游；未配置 key 时保持无认证转发（向后兼容）。

    P2-1 T1（K01，§3.5 rag-proxy 行）：原零身份头 → 现补 X-User-ID/X-Tenant-ID/
    X-Org-ID/X-User-Role + X-Proxy-Source(openbase-rag-proxy) + X-Request-Id，
    取值只来自统一主体上下文（``build_outbound_headers`` 唯一装配点）。

    DEF-BE-147-005（v1.4.7）：``settings.rag_inject_identity_headers=False`` 时
    **不注入四头**（仍经同一装配点产出 X-Proxy-Source + X-Request-Id，保持串联契约）；
    该开关现为**应急回滚杠杆**（默认 True），联调环境不再关闭它。

    R-387 收口（2026-10-08，DEF-BE-1410-001）：注入时租户码恒对齐为**非保留码**——
    主体 tenant_code 非保留则原样透传，命中保留码（default/openrag-local）或无声明时
    归一/兜底为该目标登记的兜底码（见 `protocol_headers/code_space.py`）。既避开上游 400 保留码碰撞，
    又使受信入站的写类端点获授权（不再 403）。矩阵实测见
    `doc/test/evidence/manual/r387-outbound-header-matrix-20261008.json`。
    """
    _, _, _, rag_api_key = _upstream_config()
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if rag_api_key:
        headers["X-API-Key"] = rag_api_key
    settings = get_settings()
    effective_user = user if settings.rag_inject_identity_headers else None
    # 委托令牌的 delegated_end_user 仅用于 OpenBase 内部；OpenRAG 入站角色只接受
    # admin/org_admin/user/org_member/viewer。委托只开放 rag:query（只读），
    # 统一降为 "user"（readonly），避免上游 403 ROLE_UNMAPPED。
    if isinstance(effective_user, dict) and str(
        effective_user.get("auth_method") or ""
    ) == "delegated-jwt":
        delegated = (
            effective_user.get("delegated")
            if isinstance(effective_user.get("delegated"), dict)
            else {}
        )
        effective_user = {
            **effective_user,
            "role": "user",
            "delegated": {**delegated, "role": "user"},
        }
    fallback_tenant, reserved_tenant_map = _rag_tenant_alignment()
    headers = build_outbound_headers(
        request,
        effective_user,
        target_system=TARGET_SYSTEM_RAG,
        extra_headers=headers,
        enforce_org_alias=settings.enforce_org_alias,
        # R-387：主体无租户声明时的兜底码（非保留）。
        default_tenant=fallback_tenant,
        # R-387：主体租户码恰为 OpenRAG 保留码时归一到兜底码（读、写同一租户桶）。
        tenant_value_map=reserved_tenant_map,
        org_value_map=reserved_tenant_map,
    )
    # FUNC-380-11 根治（RAG-4 写凭据通道）：协议头规范 §3.6 出站契约要求
    # rag-proxy 出站携带 X-Agent-Id（执行 agent principal）。OpenRAG
    # agent_scope_required=True（RAG-4 强制段）下写路径缺该头 → 401
    # AUTH_AGENT_ID_MISSING。主体自身为 agent（identity.agent_id）时
    # build_outbound_headers 已注入 principal 维度，配置值不覆盖；主体为
    # user（服务账号形态）时按 rag_agent_id 配置补注，空则不注入（向后兼容）。
    if settings.rag_agent_id and HEADER_AGENT_ID not in headers:
        headers[HEADER_AGENT_ID] = validate_header_value(
            HEADER_AGENT_ID, settings.rag_agent_id
        )
    return headers


def _adapt_response(upstream: httpx.Response) -> JSONResponse:
    """统一响应适配 {code, message, data, timestamp} + {detail} 归一化.

    2xx：code=0, message="success"，data 为上游业务 data 字段（网关
    {code,message,data,timestamp} 结构）或完整响应体（非网关结构）。

    非 2xx：错误归一化提取顺序（覆盖 OpenRAG 双格式）：
    1. body.code（非 0）→ 网关错误体（如 5000 内部错误）；
    2. body.detail.error/code（dict）→ FastAPI detail 字典包装；
    3. body.detail（str）→ FastAPI 字符串 detail（如 "知识库不存在: xxx"）；
    4. body.error.code → OpenAI 风格错误体；
    5. 兜底：HTTP 状态码。
    上游错误码/消息透传，不映射为 OpenBase 错误码表（契约 §2.2/§4）。
    """
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"raw": upstream.text[:2000]}

    if 200 <= upstream.status_code < 300:
        data = payload.get("data", payload) if isinstance(payload, dict) else payload
        return JSONResponse(
            status_code=upstream.status_code,
            content={
                "code": 0,
                "message": "success",
                "data": data,
                "timestamp": _now_iso(),
            },
        )

    code: Any = None
    message: Any = payload.get("message") if isinstance(payload, dict) else None
    if isinstance(payload, dict):
        candidate = payload.get("code")
        if candidate is not None and candidate != 0:
            code = candidate
        detail = payload.get("detail")
        if code is None and isinstance(detail, dict):
            code = detail.get("code") or detail.get("error")
            message = detail.get("message") or message
        elif code is None and isinstance(detail, str):
            message = detail
        elif isinstance(detail, list):
            # FastAPI 422 validation error：detail 为对象数组，提取各元素 msg
            msgs = [
                str(item.get("msg", ""))
                for item in detail
                if isinstance(item, dict) and item.get("msg")
            ]
            if msgs:
                message = "; ".join(msgs)
        if code is None and isinstance(payload.get("error"), dict):
            error = payload["error"]
            code = error.get("code")
            message = error.get("message") or message
    if code is None:
        code = upstream.status_code
    return JSONResponse(
        status_code=upstream.status_code,
        content={
            "code": code,
            "message": message or "upstream error",
            "data": None,
            "timestamp": _now_iso(),
        },
    )


async def _forward(
    method: str,
    upstream_path: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    request: Request | None = None,
    user: dict | None = None,
) -> JSONResponse:
    """转发请求至 OpenRAG 并适配响应（非 SSE，任务书 M1 注入上游 API Key；C-16 专段）.

    ``request`` 缺省 None 时仅跳过上游观测（专段挂 ``request.state``），**转发语义不变**。
    """
    base_url, timeout, _, _ = _upstream_config()
    target_url = f"{base_url.rstrip('/')}{upstream_path}"
    upstream_start = time.perf_counter()
    try:
        async with httpx.AsyncClient(**upstream_client_kwargs(timeout)) as client:
            upstream = await client.request(
                method, target_url,
                json=json_body, params=params,
                headers=_build_upstream_headers(request, user),
            )
    except httpx.HTTPError as exc:
        publish_upstream_response(
            request,
            system=UPSTREAM_SYSTEM_OPENRAG,
            reached=False,
            duration_ms=elapsed_ms(upstream_start),
            error=str(exc),
        )
        logger.warning(
            "rag-proxy upstream unreachable",
            extra={"path": upstream_path, "error": str(exc)},
        )
        raise BaseError(
            ErrorCode.SYS_UPSTREAM_ERROR, f"OpenRAG upstream unreachable: {exc}"
        ) from exc
    publish_upstream_response(
        request,
        system=UPSTREAM_SYSTEM_OPENRAG,
        reached=True,
        duration_ms=elapsed_ms(upstream_start),
        status_code=upstream.status_code,
        content_type=content_type_of(upstream),
        payload=getattr(upstream, "content", None),
    )
    return _adapt_response(upstream)


async def _forward_multipart(
    upstream_path: str,
    request: Request,
    user: dict | None = None,
) -> JSONResponse:
    """multipart 原始体透传（文档上传，不解析表单保持边界/编码原样；C-16 专段）.

    FastAPI 端不声明 UploadFile（避免预解析消费流），直接读取原始 body 与
    Content-Type（含 boundary）转发上游，文件字节流完整透传。
    """
    body_bytes = await request.body()
    content_type = request.headers.get("content-type", "application/octet-stream")
    base_url, timeout, _, _ = _upstream_config()
    target_url = f"{base_url.rstrip('/')}{upstream_path}"
    upstream_start = time.perf_counter()
    try:
        async with httpx.AsyncClient(**upstream_client_kwargs(timeout)) as client:
            # 任务书 M1：multipart 透传同样注入上游 API Key（保留原始 Content-Type/boundary）
            upstream_headers = _build_upstream_headers(request, user)
            upstream_headers["Content-Type"] = content_type
            upstream = await client.request(
                "POST", target_url,
                content=body_bytes,
                headers=upstream_headers,
            )
    except httpx.HTTPError as exc:
        publish_upstream_response(
            request,
            system=UPSTREAM_SYSTEM_OPENRAG,
            reached=False,
            duration_ms=elapsed_ms(upstream_start),
            error=str(exc),
        )
        logger.warning(
            "rag-proxy multipart upstream unreachable",
            extra={"path": upstream_path, "error": str(exc)},
        )
        raise BaseError(
            ErrorCode.SYS_UPSTREAM_ERROR, f"OpenRAG upstream unreachable: {exc}"
        ) from exc
    publish_upstream_response(
        request,
        system=UPSTREAM_SYSTEM_OPENRAG,
        reached=True,
        duration_ms=elapsed_ms(upstream_start),
        status_code=upstream.status_code,
        content_type=content_type_of(upstream),
        payload=getattr(upstream, "content", None),
    )
    return _adapt_response(upstream)


async def _forward_sse(
    upstream_path: str,
    json_body: dict[str, Any],
    request: Request | None = None,
    user: dict | None = None,
) -> StreamingResponse:
    """SSE 逐事件透传（RAG 流式端点；C-16 头部级专段）.

    以 httpx AsyncClient stream 读取上游事件流，逐事件写回下游：
    event: start → event: token（重复） → event: done。
    不缓冲、不包装、保序；上游中断时关闭下游流并记录日志。

    C-16 观测口径：**仅记头部级字段**（状态/首字节耗时/Content-Type）——流式体
    预读会消费事件流、破坏透传语义，故传 ``payload=None``（无 digest）。专段在
    首个事件写出前落位，早于审计中间件结算该请求的记录。
    """
    base_url, _, stream_timeout, _ = _upstream_config()
    target_url = f"{base_url.rstrip('/')}{upstream_path}"
    json_body = {**json_body, "stream": True}
    upstream_headers = _build_upstream_headers(request, user)

    async def event_stream() -> AsyncGenerator[str, None]:
        upstream_start = time.perf_counter()
        try:
            async with httpx.AsyncClient(**upstream_client_kwargs(stream_timeout)) as client:
                async with client.stream(
                    "POST", target_url, json=json_body,
                    headers=upstream_headers,
                ) as upstream:
                    if upstream.status_code >= 400:
                        body_bytes = await upstream.aread()
                        publish_upstream_response(
                            request,
                            system=UPSTREAM_SYSTEM_OPENRAG,
                            reached=True,
                            duration_ms=elapsed_ms(upstream_start),
                            status_code=upstream.status_code,
                            content_type=content_type_of(upstream),
                            payload=body_bytes,
                        )
                        body: dict[str, Any] = {}
                        try:
                            body = json.loads(body_bytes.decode("utf-8"))
                        except ValueError:
                            body = {"message": body_bytes.decode("utf-8", "replace")[:500]}
                        yield f"event: error\ndata: {json.dumps(body, ensure_ascii=False)}\n\n"
                        logger.warning(
                            "rag-proxy sse upstream error",
                            extra={"path": upstream_path, "status": upstream.status_code},
                        )
                        return
                    publish_upstream_response(
                        request,
                        system=UPSTREAM_SYSTEM_OPENRAG,
                        reached=True,
                        duration_ms=elapsed_ms(upstream_start),
                        status_code=upstream.status_code,
                        content_type=content_type_of(upstream),
                    )
                    # done/error 为终止事件：转发完该事件块后主动结束下游流。
                    # 上游（OpenRAG）在 done 后可能保持连接不关闭，若继续等待
                    # aiter_lines 结束，前端会一直停留在「生成中」直到超时。
                    terminal_event = False
                    async for line in upstream.aiter_lines():
                        if not line:
                            if terminal_event:
                                return
                            continue
                        yield f"{line}\n"
                        normalized = line.strip()
                        if normalized.startswith("event:"):
                            terminal_event = (
                                normalized.split(":", 1)[1].strip() in {"done", "error"}
                            )
        except httpx.HTTPError as exc:
            publish_upstream_response(
                request,
                system=UPSTREAM_SYSTEM_OPENRAG,
                reached=False,
                duration_ms=elapsed_ms(upstream_start),
                error=str(exc),
            )
            logger.warning(
                "rag-proxy sse stream interrupted",
                extra={"path": upstream_path, "error": str(exc)},
            )
            yield 'event: error\ndata: {"message": "stream interrupted"}\n\n'

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# 知识库族（AC-144-03-1）
# ---------------------------------------------------------------------------


@router.get("/collections")
async def rag_collections_list(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """知识库列表（GET /api/v1/collections?page=&page_size=）."""
    return await _forward(
        "GET", "/api/v1/collections",
        params={"page": page, "page_size": page_size},
        request=request, user=_user,
    )


@router.post("/collections")
async def rag_collection_create(
    request: Request,
    payload: CollectionCreate,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """创建知识库（POST /api/v1/collections，重复名称上游 409 透传）."""
    return await _forward(
        "POST", "/api/v1/collections",
        json_body=payload.model_dump(exclude_none=True),
        request=request, user=_user,
    )


@router.get("/collections/{collection_id}")
async def rag_collection_detail(
    collection_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """知识库详情（GET /api/v1/collections/{id}）."""
    return await _forward(
        "GET", f"/api/v1/collections/{collection_id}",
        request=request, user=_user,
    )


@router.put("/collections/{collection_id}")
async def rag_collection_update(
    collection_id: str,
    payload: CollectionUpdate,
    request: Request,
    rebuild: bool = Query(False),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """更新知识库（PUT /api/v1/collections/{id}?rebuild=，上游 404/409 透传）.

    ``rebuild=true`` 时上游强制全量重建存量文档；未变更字段不提交
    （``exclude_unset``），避免把缺省值误判为显式修改。
    """
    params = {"rebuild": "true"} if rebuild else None
    return await _forward(
        "PUT", f"/api/v1/collections/{collection_id}",
        json_body=payload.model_dump(exclude_none=True, exclude_unset=True),
        params=params,
        request=request, user=_user,
    )


@router.delete("/collections/{collection_id}")
async def rag_collection_delete(
    collection_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """删除知识库（DELETE /api/v1/collections/{id}）."""
    return await _forward(
        "DELETE", f"/api/v1/collections/{collection_id}",
        request=request, user=_user,
    )


# ---------------------------------------------------------------------------
# 文档族（AC-144-03-1，上传 multipart 异步 PENDING）
# ---------------------------------------------------------------------------


@router.post("/collections/{collection_id}/documents")
async def rag_document_upload(
    collection_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """文档上传（POST /collections/{cid}/documents，multipart 原始体透传）.

    上游返回 {status: PENDING, document_id}，前端轮询状态直至完成。
    """
    return await _forward_multipart(
        f"/api/v1/collections/{collection_id}/documents", request, user=_user
    )


@router.get("/collections/{collection_id}/documents")
async def rag_documents_list(
    collection_id: str,
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status_filter: str | None = Query(None),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """文档列表（GET /collections/{cid}/documents?page=&page_size=&status_filter=）."""
    return await _forward(
        "GET", f"/api/v1/collections/{collection_id}/documents",
        params={"page": page, "page_size": page_size, "status_filter": status_filter},
        request=request, user=_user,
    )


@router.get("/collections/{collection_id}/documents/{document_id}")
async def rag_document_detail(
    collection_id: str,
    document_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """文档详情（GET /collections/{cid}/documents/{did}，上传异步 PENDING→轮询用）.

    需求 §4.3 轮询契约：GET 单文档返回 status: PENDING/PROCESSING/COMPLETED/FAILED。
    设计文档 11 端点清单遗漏本端点，按需求补足（新增端点，向后兼容）。
    """
    return await _forward(
        "GET", f"/api/v1/collections/{collection_id}/documents/{document_id}",
        request=request, user=_user,
    )


@router.post("/collections/{collection_id}/documents/{document_id}/reindex")
async def rag_document_reindex(
    collection_id: str,
    document_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """重建索引（POST /collections/{cid}/documents/{did}/reindex，R8）.

    上游把文档状态回置 PENDING 并复用既有索引任务；doc_id 不变。
    上游 429 `BIZ_REINDEX_THROTTLED` 原样透传（同文档 60 秒冷却）。
    """
    logger.info(
        "rag.document.reindex",
        extra={
            "collection_id": collection_id,
            "document_id": document_id,
            "tenant_code": _user.get("tenant_code"),
            "subject_id": _user.get("user_id") or _user.get("sub"),
            "request_id": getattr(request.state, "request_id", None),
        },
    )
    return await _forward(
        "POST", f"/api/v1/collections/{collection_id}/documents/{document_id}/reindex",
        request=request, user=_user,
    )


@router.delete("/collections/{collection_id}/documents/{document_id}")
async def rag_document_delete(
    collection_id: str,
    document_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """删除文档（DELETE /collections/{cid}/documents/{did}）."""
    return await _forward(
        "DELETE", f"/api/v1/collections/{collection_id}/documents/{document_id}",
        request=request, user=_user,
    )


# ---------------------------------------------------------------------------
# 查询族（AC-144-03-1/4：RAG 查询 / SSE 流式 / 纯检索）
# ---------------------------------------------------------------------------


def _query_body(payload: RagQuery) -> dict[str, Any]:
    """构造查询请求体：排除 None，非流式端点不携带 stream 字段."""
    body = payload.model_dump(exclude_none=True)
    body.pop("stream", None)
    return body


@router.post("/collections/{collection_id}/query")
async def rag_query(
    collection_id: str,
    request: Request,
    payload: RagQuery,
    _user: dict = Depends(
        require_delegated_scope(scope="rag:query", audience=PROXY_SOURCE_RAG)
    ),
) -> JSONResponse:
    """RAG 查询（POST /collections/{cid}/query，检索 + 生成）."""
    return await _forward(
        "POST", f"/api/v1/collections/{collection_id}/query",
        json_body=_query_body(payload),
        request=request, user=_user,
    )


@router.post("/collections/{collection_id}/query/stream")
async def rag_query_stream(
    collection_id: str,
    request: Request,
    payload: RagQuery,
    _user: dict = Depends(
        require_delegated_scope(scope="rag:query", audience=PROXY_SOURCE_RAG)
    ),
) -> StreamingResponse:
    """RAG 流式（POST /collections/{cid}/query/stream，SSE start/token/done 逐事件透传）."""
    return await _forward_sse(
        f"/api/v1/collections/{collection_id}/query/stream",
        payload.model_dump(exclude_none=True),
        request=request,
        user=_user,
    )


@router.post("/collections/{collection_id}/query/retrieve")
async def rag_query_retrieve(
    collection_id: str,
    request: Request,
    payload: RagQuery,
    _user: dict = Depends(
        require_delegated_scope(scope="rag:query", audience=PROXY_SOURCE_RAG)
    ),
) -> JSONResponse:
    """纯检索（POST /collections/{cid}/query/retrieve，返回 items 数组）."""
    return await _forward(
        "POST", f"/api/v1/collections/{collection_id}/query/retrieve",
        json_body=_query_body(payload),
        request=request, user=_user,
    )


# ---------------------------------------------------------------------------
# 健康（AC-144-01-1 透传）
# ---------------------------------------------------------------------------


@router.get("/health")
async def rag_health(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """OpenRAG 上游健康透传（GET /api/v1/system/health，供运维/前端监控）."""
    return await _forward(
        "GET", "/api/v1/system/health", request=request, user=_user
    )
