"""memory-proxy 模块：OpenMemory 双层认证转发（v1.4.2 R-378）.

统一前端/调用方经 OpenBase 访问 OpenMemory 8020，无需持有 OpenMemory 密钥：

- 认证：OpenBase JWT（get_current_user），未认证返回 401。
- 转发注入：X-API-Key（OpenBase 持有）+ 透传原 JWT（Bearer）+ X-Org-ID/X-User-ID
  （供 OpenMemory RBAC/租户上下文识别）。
- 响应适配：统一 {code, message, data, timestamp}；错误码透传
  （200005 缺少 Key / 200001 JWT 无效 等 OpenMemory 语义）。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import time
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse

from openbase.core.deps.auth import get_current_user, require_delegated_scope
from openbase.core.errors import BaseError, ErrorCode
from openbase.modules.protocol_headers import (
    PROXY_SOURCE_MEMORY,
    TARGET_SYSTEM_MEMORY,
    build_outbound_headers,
)
from openbase.modules.protocol_headers.code_space import get_target_code_space
from openbase.modules.proxy.memory_retention import run_retention
from openbase.modules.proxy.upstream_observe import (
    UPSTREAM_SYSTEM_OPENMEMORY,
    content_type_of,
    elapsed_ms,
    publish_upstream_response,
)
from openbase.modules.proxy.upstream_tls import upstream_client_kwargs
from openbase.settings import get_settings

logger = logging.getLogger("openbase.memory_proxy")

router = APIRouter(prefix="/api/v1/memory-proxy", tags=["memory-proxy"])

__all__ = ["router"]


def _now_iso() -> str:
    """生成 ISO 8601 时间戳（UTC）."""
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _upstream_config() -> tuple[str, str, float]:
    """读取上游 OpenMemory 配置（settings，支持 .env 覆盖）."""
    settings = get_settings()
    return (
        settings.memory_api_key,
        settings.memory_upstream_base,
        settings.memory_upstream_timeout,
    )


def _original_bearer_token(request: Request) -> str | None:
    """读取入站 Authorization Bearer token（user JWT 双层认证第二层透传用）.

    sk-agent 场景由调用方判断不传（D-OB6-3：agent 无原 JWT，不构造伪 JWT）。
    """
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        return None
    token = authorization.removeprefix("Bearer ").strip()
    return token or None


def _effective_subject_id(user: dict) -> str:
    """有效主体 sub（委托时 = delegated.subject_id；否则 principal id）."""
    delegated = user.get("delegated")
    if isinstance(delegated, dict) and delegated.get("subject_id") is not None:
        return str(delegated["subject_id"])
    return str(user.get("id", ""))


def _is_service_agent(user: dict) -> bool:
    """无原 JWT 透传需求的主体：sk-agent 与短时效委托令牌.

    委托令牌的 aud 仅面向 OpenBase 代理端点，不能转发给 OpenMemory；
    上游身份改由 X-User-ID/X-Subject-ID 等身份头表达。
    """
    return str(user.get("auth_method") or "") in {"sk-agent", "delegated-jwt"}


def _memory_header_user(user: dict | None) -> dict | None:
    """委托场景下把角色码转换为 OpenMemory 可解释的最小权限档.

    - memory:read  → ``user``（OM READ）
    - memory:write → ``org_admin``（OM READWRITE，仅覆盖记忆读写）
    """
    if not isinstance(user, dict):
        return user
    if str(user.get("auth_method") or "") != "delegated-jwt":
        return user
    delegation = user.get("delegation") if isinstance(user.get("delegation"), dict) else {}
    scopes = {str(scope) for scope in (delegation.get("scope") or [])}
    role = "org_admin" if "memory:write" in scopes else "user"
    delegated = user.get("delegated") if isinstance(user.get("delegated"), dict) else {}
    return {
        **user,
        "role": role,
        "delegated": {**delegated, "role": role},
    }


def _downstream_user_token(user: dict) -> str | None:
    """把委托身份兑换为 OpenMemory 可接受的短时效用户 JWT.

    OpenMemory 本地校验拒绝带 aud/iss 的令牌；委托令牌面向 OpenBase 代理，
    不能直接透传。这里按 delegated 主体重新签发最小 claims（sub/tenant/exp），
    仅用于代理到上游，TTL 固定 60 秒。
    """
    delegated = user.get("delegated") if isinstance(user, dict) else None
    if not isinstance(delegated, dict):
        return None
    subject = str(delegated.get("subject_id") or "").strip()
    if not subject:
        return None
    tenant_code = str(
        delegated.get("tenant_code") or user.get("tenant_code") or ""
    ).strip() or None
    from openbase.modules.auth.jwt import create_access_token

    # 跨仓遗留问题②：delegated_subject claim 供上游 OpenMemory 网关验签后
    # 对列表端点强制主体作用域收窄（防委托通道经 owner="" 无主行集合
    # 读到全租户任意主体条目）；已验签 claim，普通用户令牌不可伪造。
    return create_access_token(
        subject,
        tenant_id=tenant_code,
        tenant_code=tenant_code,
        subject_type="user",
        extra={"delegated_subject": subject},
        ttl_seconds=60,
    )


def _build_upstream_headers(request: Request, user: dict | None) -> dict[str, str]:
    """构造转发上游的请求头（双层认证 + 身份/租户注入，P2-1 §3.5 memory 行）.

    P2-1 T1（K01）：删除 ``_extract_identity`` 二次 JWT 解码，统一经
    ``protocol_headers.inject.build_outbound_headers`` 装配：
    - X-API-Key：OpenBase 持有（服务 Key 通道，第一层认证）
    - Authorization: Bearer <原 JWT>（第二层认证；**仅 user JWT 场景**——agent 场景
      无原 JWT，不再构造伪 JWT 透传，D-OB6-3）
    - X-Org-ID / X-User-ID / X-Tenant-ID / X-User-Role / X-Proxy-Source / X-Request-Id：
      取值只来自统一主体上下文；OB-8/T7 别名收敛后 X-Org-ID == X-Tenant-ID
      （org 不再读独立 org_id/openbase-default 默认链参与隔离键）。
    - 租户兜底（A 批 A1/A2 统一登记入口 `protocol_headers/code_space.py`）：主体无租户
      声明时使用该目标登记的兜底码（memory=``tenant-1``；原为写死字面量 ``"default"``）。
      该值受**上游组织登记**约束：OpenMemory 按组织策略 fail-closed，仅接受已登记组织码。
      修复前其仅登记 ``default``（``tenant-1`` 实测 403「组织不存在或未配置策略」）；
      **已由 C1-a 跨仓修复**（编排器显式登记 ``OPENMEMORY_RBAC__ORG_POLICIES`` 含
      ``tenant-1``/``tenant-2``），故兜底码随统一码空间终态切换为 ``tenant-1``。
    """
    api_key, _, _ = _upstream_config()
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-API-Key": api_key,
    }
    if user is not None:
        if str(user.get("auth_method") or "") == "delegated-jwt":
            token = _downstream_user_token(user)
        elif not _is_service_agent(user):
            token = _original_bearer_token(request)
        else:
            token = None
        if token:
            headers["Authorization"] = f"Bearer {token}"
    settings = get_settings()
    space = get_target_code_space(TARGET_SYSTEM_MEMORY)
    return build_outbound_headers(
        request,
        _memory_header_user(user),
        target_system=TARGET_SYSTEM_MEMORY,
        extra_headers=headers,
        default_tenant=space.default_tenant_code,
        default_role="viewer",
        tenant_value_map=space.reserved_map() or None,
        org_value_map=space.reserved_map() or None,
        enforce_org_alias=settings.enforce_org_alias,
    )


def _adapt_response(upstream: httpx.Response) -> JSONResponse:
    """统一响应适配 {code, message, data, timestamp}.

    2xx：code=0, message="success"，data 为上游完整响应体（核心 API 直接
    返回模型对象，管理/错误为 E 码结构，均透传）。

    非 2xx：透传上游业务码。OpenMemory 错误体形如
    {"code": "E300005", "message": "...", "data": null, "request_id": "..."}、
    {"error": "NOT_FOUND", "message": "..."}（详情 404）、
    {"detail": {"error": "...", "message": "..."}}（pydantic 包装）或
    网关层 {"error": "AUTHENTICATION_ERROR", "message": "..."}。
    提取顺序：body.error > body.code > detail.error/status/code > HTTP 状态码。
    429/5xx 携带 retry_after 时透传到 data 供调用方退避。
    """
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"raw": upstream.text[:2000]}

    if 200 <= upstream.status_code < 300:
        return JSONResponse(
            status_code=upstream.status_code,
            content={
                "code": 0,
                "message": "success",
                "data": payload,
                "timestamp": _now_iso(),
            },
        )

    # 错误码透传
    code = payload.get("error") or payload.get("code")
    message = payload.get("message")
    if code is None:
        detail = payload.get("detail")
        if isinstance(detail, dict):
            code = detail.get("error") or detail.get("code") or detail.get("status")
            message = detail.get("message") or message
        elif isinstance(detail, str):
            message = detail
    if code is None:
        code = upstream.status_code
    data: Any = None
    retry_after = payload.get("retry_after") or (
        (payload.get("data") or {}).get("retry_after")
        if isinstance(payload.get("data"), dict) else None
    )
    if retry_after is not None:
        data = {"retry_after": retry_after}
    return JSONResponse(
        status_code=upstream.status_code,
        content={
            "code": code,
            "message": message or "upstream error",
            "data": data,
            "timestamp": _now_iso(),
        },
    )


async def _forward(
    method: str,
    upstream_path: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    files: dict[str, Any] | None = None,
    form_data: dict[str, str] | None = None,
    headers: dict[str, str],
    request: Request | None = None,
) -> JSONResponse:
    """转发请求至 OpenMemory 并适配响应（C-16 上游专段同请求汇聚）.

    files/form_data 用于 multipart/form-data 透传（多模态/语音上传端点）。
    ``request`` 缺省 None 时仅跳过上游观测（专段挂 ``request.state``），**转发语义不变**。
    """
    _, base_url, timeout = _upstream_config()
    target_url = f"{base_url.rstrip('/')}{upstream_path}"
    upstream_start = time.perf_counter()
    try:
        async with httpx.AsyncClient(**upstream_client_kwargs(timeout)) as client:
            upstream = await client.request(
                method, target_url,
                json=json_body, params=params, files=files, data=form_data,
                headers=headers,
            )
    except httpx.HTTPError as exc:
        publish_upstream_response(
            request,
            system=UPSTREAM_SYSTEM_OPENMEMORY,
            reached=False,
            duration_ms=elapsed_ms(upstream_start),
            error=str(exc),
        )
        logger.warning(
            "memory-proxy upstream unreachable",
            extra={"path": upstream_path, "error": str(exc)},
        )
        raise BaseError(
            ErrorCode.SYS_UPSTREAM_ERROR, f"OpenMemory upstream unreachable: {exc}"
        ) from exc
    publish_upstream_response(
        request,
        system=UPSTREAM_SYSTEM_OPENMEMORY,
        reached=True,
        duration_ms=elapsed_ms(upstream_start),
        status_code=upstream.status_code,
        content_type=content_type_of(upstream),
        payload=getattr(upstream, "content", None),
    )
    return _adapt_response(upstream)


async def _forward_raw(
    method: str,
    upstream_path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str],
    request: Request | None = None,
) -> tuple[int, dict[str, Any]]:
    """转发请求，返回 (上游状态码, 适配后的统一响应体)（C-16 专段随请求汇聚）.

    供需要二次加工（如列表分页）的端点复用。
    """
    _, base_url, timeout = _upstream_config()
    target_url = f"{base_url.rstrip('/')}{upstream_path}"
    upstream_start = time.perf_counter()
    try:
        async with httpx.AsyncClient(**upstream_client_kwargs(timeout)) as client:
            upstream = await client.request(
                method, target_url, json=json_body, headers=headers,
            )
    except httpx.HTTPError as exc:
        publish_upstream_response(
            request,
            system=UPSTREAM_SYSTEM_OPENMEMORY,
            reached=False,
            duration_ms=elapsed_ms(upstream_start),
            error=str(exc),
        )
        logger.warning(
            "memory-proxy upstream unreachable",
            extra={"path": upstream_path, "error": str(exc)},
        )
        raise BaseError(
            ErrorCode.SYS_UPSTREAM_ERROR, f"OpenMemory upstream unreachable: {exc}"
        ) from exc
    publish_upstream_response(
        request,
        system=UPSTREAM_SYSTEM_OPENMEMORY,
        reached=True,
        duration_ms=elapsed_ms(upstream_start),
        status_code=upstream.status_code,
        content_type=content_type_of(upstream),
        payload=getattr(upstream, "content", None),
    )
    adapted = _adapt_response(upstream)
    return adapted.status_code, json.loads(adapted.body.decode("utf-8"))


# ---------------------------------------------------------------------------
# 业务端点
# ---------------------------------------------------------------------------


def _enforce_delegated_subject(user: dict, payload: dict[str, Any]) -> None:
    """委托令牌下校验请求体主体与令牌 sub 一致，避免跨主体读写记忆."""
    delegation = user.get("delegation") if isinstance(user, dict) else None
    if not isinstance(delegation, dict):
        return
    expected = str(delegation.get("subject") or "").strip()
    requested = str(
        payload.get("user_id") or payload.get("subject_id") or ""
    ).strip()
    if expected and requested and requested != expected:
        raise BaseError(
            ErrorCode.PERM_FORBIDDEN,
            "delegated subject mismatch",
        )


@router.post("/remember")
async def memory_remember(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(
        require_delegated_scope(scope="memory:write", audience=PROXY_SOURCE_MEMORY)
    ),
) -> JSONResponse:
    """存储记忆（POST /api/v1/remember）."""
    _enforce_delegated_subject(_user, payload)
    return await _forward(
        "POST", "/api/v1/remember",
        json_body=payload, headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.post("/recall")
async def memory_recall(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(
        require_delegated_scope(scope="memory:read", audience=PROXY_SOURCE_MEMORY)
    ),
) -> JSONResponse:
    """召回记忆（POST /api/v1/recall）."""
    _enforce_delegated_subject(_user, payload)
    return await _forward(
        "POST", "/api/v1/recall",
        json_body=payload, headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.post("/forget")
async def memory_forget(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(
        require_delegated_scope(scope="memory:write", audience=PROXY_SOURCE_MEMORY)
    ),
) -> JSONResponse:
    """删除记忆（POST /api/v1/forget）."""
    _enforce_delegated_subject(_user, payload)
    return await _forward(
        "POST", "/api/v1/forget",
        json_body=payload, headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.post("/retention/run")
async def memory_retention_run(
    request: Request,
    payload: dict[str, Any] | None = None,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """执行一次显式留存清理任务（扫描过期记忆并硬删，返回任务回执）.

    供 OpenBase L1-2 维护任务/运维手动触发；``dry_run`` 默认 true，仅扫描。
    归属域来自调用方身份头，任务只清理当前租户/主体可见的过期记忆。
    """
    body = payload or {}
    mode = str(body.get("mode") or "explicit").strip().lower()
    if mode not in {"explicit", "policy"}:
        raise BaseError(ErrorCode.PARAM_INVALID, f"invalid retention mode: {mode}")
    settings = get_settings()
    _, base_url, timeout = _upstream_config()
    result = await run_retention(
        base_url=base_url,
        timeout=timeout,
        headers=_build_upstream_headers(request, _user),
        dry_run=bool(body.get("dry_run", True)),
        mode=mode,
        policy_days=int(body.get("policy_days") or settings.memory_retention_days),
        max_items=int(body.get("max_items") or settings.memory_retention_max_items),
    )
    return JSONResponse(
        status_code=200,
        content={
            "code": 0,
            "message": "success",
            "data": result,
            "timestamp": _now_iso(),
        },
    )


@router.get("/memories/{memory_id}")
async def memory_detail(
    memory_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """记忆详情（GET /api/v1/memories/{id}）."""
    response = await _forward(
        "GET", f"/api/v1/memories/{memory_id}",
        headers=_build_upstream_headers(request, _user),
        request=request,
    )
    # 字段归一化：metadata.tags 提升为顶层 tags（前端消费）
    if response.status_code < 400:
        try:
            body = json.loads(response.body.decode("utf-8"))
            data = body.get("data")
            if isinstance(data, dict) and "metadata" in data:
                meta = data.get("metadata") or {}
                if "tags" not in data:
                    data["tags"] = meta.get("tags") or []
                body["data"] = data
                response = JSONResponse(status_code=response.status_code, content=body)
        except (ValueError, TypeError):
            pass
    return response


# R4（§R4）：记忆可编辑字段白名单——其余字段丢弃并留痕，避免越权改库内字段
MEMORY_EDITABLE_FIELDS: frozenset[str] = frozenset(
    {"content", "memory_type", "metadata", "owner", "allow_ownership_change"}
)


@router.patch("/memories/{memory_id}")
async def memory_update(
    memory_id: str,
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(
        require_delegated_scope(scope="memory:write", audience=PROXY_SOURCE_MEMORY)
    ),
) -> JSONResponse:
    """编辑记忆（PATCH /api/v1/memories/{id}，R4；P4-06 委托通道对齐）.

    仅透传白名单字段（``content``/``memory_type``/``metadata``/``owner``/
    ``allow_ownership_change``）；其余字段丢弃并 WARN。owner 变更由上游按
    ``allow_ownership_change`` 做二次校验（未授权返回 400
    ``MEMORY_OWNERSHIP_CHANGE_FORBIDDEN``，跨租户返回 404，均原样透传）。
    P4-06：鉴权与其余写端点对齐 ``require_delegated_scope``——agent 委托通道
    可达上游 P4-03 agent 闸（不可变字段 403 ``PERM_IMMUTABLE_FIELD`` 原样
    透传），user JWT 回退不变。
    审计：结构化记录 ``memory.update``（字段名/主体/租户/request_id，不记内容）。
    """
    body: dict[str, Any] = {}
    dropped: list[str] = []
    for key, value in payload.items():
        if key in MEMORY_EDITABLE_FIELDS:
            body[key] = value
        else:
            dropped.append(key)
    if dropped:
        logger.warning(
            "memory update dropped non-editable fields",
            extra={"memory_id": memory_id, "fields": sorted(dropped)},
        )
    if not body:
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            "no editable field provided",
            detail={"allowed": sorted(MEMORY_EDITABLE_FIELDS)},
        )
    logger.info(
        "memory.update",
        extra={
            "memory_id": memory_id,
            "fields": sorted(body),
            "subject_id": _effective_subject_id(_user),
            "tenant_code": _user.get("tenant_code"),
            "request_id": getattr(request.state, "request_id", None),
        },
    )
    return await _forward(
        "PATCH", f"/api/v1/memories/{memory_id}",
        json_body=body, headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/memories")
async def memory_list(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    memory_type: str | None = Query(None),
    tag: str | None = Query(None),
    _user: dict = Depends(
        require_delegated_scope(scope="memory:read", audience=PROXY_SOURCE_MEMORY)
    ),
) -> JSONResponse:
    """记忆列表（分页/类型/标签过滤）.

    R6：优先调用 OpenMemory 原生 ``GET /api/v1/memories``（offset/limit/
    memory_type/tag，返回稳定 total）；上游 404/405/501 等不支持场景回退
    recall 召回 + proxy 侧过滤分页（兼容旧版本）。
    """
    user_id = _effective_subject_id(_user)
    headers = _build_upstream_headers(request, _user)

    # R6：优先走上游原生分页；上游不支持时回退 recall 适配（兼容旧版本）
    native_query: dict[str, Any] = {
        "offset": (page - 1) * page_size,
        "limit": page_size,
    }
    if memory_type:
        native_query["memory_type"] = memory_type
    if tag:
        native_query["tag"] = tag
    native_status, native_body = await _forward_raw(
        "GET", f"/api/v1/memories?{urlencode(native_query)}",
        headers=headers, request=request,
    )
    if native_status == 200:
        # _adapt_response 对 2xx 会把上游完整响应体包进 data，这里兼容两种层级
        outer = native_body.get("data")
        native_data = None
        if isinstance(outer, dict):
            if "items" in outer:
                native_data = outer
            elif isinstance(outer.get("data"), dict) and "items" in outer["data"]:
                native_data = outer["data"]
        if native_data is not None:
            return JSONResponse(
                status_code=200,
                content={
                    "code": native_body.get("code", 0),
                    "message": native_body.get("message", "success"),
                    "data": {
                        "items": native_data.get("items") or [],
                        "total": native_data.get("total", 0),
                        "page": page,
                        "page_size": page_size,
                    },
                    "timestamp": _now_iso(),
                },
            )
    elif native_status not in (404, 405, 501):
        # 上游其他错误（鉴权/限流/5xx）原样返回，不再二次召回
        return JSONResponse(status_code=native_status, content=native_body)

    payload: dict[str, Any] = {
        "query": "全部记忆",
        "user_id": user_id,
        "top_k": 500,
        "strategy": "semantic",
    }
    status_code, body = await _forward_raw(
        "POST", "/api/v1/recall",
        json_body=payload, headers=headers,
        request=request,
    )
    if status_code >= 400:
        return JSONResponse(
            status_code=status_code,
            content={"code": body.get("code", status_code),
                     "message": body.get("message", "upstream error"),
                     "data": None, "timestamp": _now_iso()},
        )
    data = body.get("data") or {}
    results = data.get("results") or []
    # 字段归一化：OpenMemory 将 tags/created_at 存入 metadata，提升为顶层
    normalized: list[dict[str, Any]] = []
    for row in results:
        meta = row.get("metadata") or {}
        normalized.append({
            **row,
            "tags": row.get("tags") or meta.get("tags") or [],
            "created_at": row.get("created_at") or meta.get("created_at"),
        })
    results = normalized
    # 本地过滤：类型 / 标签
    if memory_type:
        results = [r for r in results if r.get("memory_type") == memory_type]
    if tag:
        results = [r for r in results if tag in (r.get("tags") or [])]
    total = len(results)
    start = (page - 1) * page_size
    items = results[start:start + page_size]
    return JSONResponse(
        status_code=status_code,
        content={
            "code": body.get("code", 0),
            "message": body.get("message", "success"),
            "data": {
                "items": items,
                "total": total,
                "page": page,
                "page_size": page_size,
            },
            "timestamp": _now_iso(),
        },
    )


async def _proxy_json(
    method: str,
    upstream_path: str,
    request: Request,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    user: dict | None = None,
) -> JSONResponse:
    """认证 + 透传 JSON 类端点的通用入口（v1.4.2 R-379 完善对接）."""
    return await _forward(
        method, upstream_path,
        json_body=json_body, params=params,
        headers=_build_upstream_headers(request, user),
        request=request,
    )


async def _proxy_multipart(
    upstream_path: str,
    request: Request,
    file: UploadFile,
    form_fields: dict[str, str] | None = None,
    *,
    user: dict | None = None,
) -> JSONResponse:
    """认证 + multipart/form-data 透传（多模态/语音上传端点，R-380）.

    读取上传文件内容，构造 httpx files={"file": (filename, content, content_type)}
    透传上游；可选表单字段（metadata/description 等）经 data 透传。
    注意：Content-Type 由 httpx 按 multipart 边界自动生成，勿手动设置。
    """
    content = await file.read()
    headers = _build_upstream_headers(request, user)
    headers.pop("Content-Type", None)  # multipart 边界由 httpx 生成
    files: dict[str, Any] = {
        "file": (file.filename or "upload.bin", content,
                 file.content_type or "application/octet-stream"),
    }
    return await _forward(
        "POST", upstream_path,
        files=files, form_data=form_fields,
        headers=headers,
        request=request,
    )


@router.get("/graph/overview")
async def memory_graph_overview(
    request: Request,
    limit: int = Query(120, ge=10, le=300),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """记忆图谱快照（GET /api/v1/graph/overview，v7.8.0 P6）."""
    return await _forward(
        "GET", "/api/v1/graph/overview",
        params={"limit": limit},
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/graph/entities/search")
async def memory_graph_entity_search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(20, ge=1, le=100),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """实体模糊搜索代理（P6-03：RingBot 不直连图库，经此只读透传）."""
    return await _forward(
        "GET", "/api/v1/graph/entities/search",
        params={"q": q, "limit": limit},
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/graph/paths")
async def memory_graph_paths(
    request: Request,
    from_entity: str = Query(..., min_length=1, max_length=200),
    to_entity: str = Query(..., min_length=1, max_length=200),
    max_depth: int = Query(3, ge=1, le=5),
    limit: int = Query(20, ge=1, le=100),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """两实体间 shortestPath 代理（P6-03，深度白名单与上游一致）."""
    return await _forward(
        "GET", "/api/v1/graph/paths",
        params={
            "from_entity": from_entity,
            "to_entity": to_entity,
            "max_depth": max_depth,
            "limit": limit,
        },
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/graph/entities/{entity_key}/neighbors")
async def memory_graph_neighbors(
    request: Request,
    entity_key: str,
    relation_type: str | None = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=200),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """实体一跳 RELATED 邻居代理（P6-03；entity_key URL 编码防路径注入）."""
    upstream_path = f"/api/v1/graph/entities/{quote(entity_key, safe='')}/neighbors"
    params: dict[str, Any] = {"limit": limit}
    if relation_type is not None:
        params["relation_type"] = relation_type
    return await _forward(
        "GET", upstream_path,
        params=params,
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/graph/entities/{entity_key}/correction-chain")
async def memory_graph_correction_chain(
    request: Request,
    entity_key: str,
    relation_type: str | None = Query(None, max_length=100),
    limit: int = Query(100, ge=1, le=500),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """实体事实修正链代理（P6-03；entity_key URL 编码防路径注入）."""
    upstream_path = f"/api/v1/graph/entities/{quote(entity_key, safe='')}/correction-chain"
    params: dict[str, Any] = {"limit": limit}
    if relation_type is not None:
        params["relation_type"] = relation_type
    return await _forward(
        "GET", upstream_path,
        params=params,
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.post("/improve")
async def memory_improve(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """优化记忆（promote/compress/merge，POST /api/v1/improve）."""
    return await _proxy_json("POST", "/api/v1/improve", request, user=_user, json_body=payload)


@router.get("/sessions")
async def memory_sessions(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """会话列表（GET /api/v1/sessions）."""
    return await _proxy_json("GET", "/api/v1/sessions", request, user=_user)


@router.get("/sessions/{session_id}")
async def memory_session_detail(
    session_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """会话详情（GET /api/v1/sessions/{session_id}）."""
    return await _proxy_json("GET", f"/api/v1/sessions/{session_id}", request, user=_user)


@router.post("/sessions/{session_id}/terminate")
async def memory_session_terminate(
    session_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """终止并清空会话（POST /api/v1/sessions/{session_id}/terminate）."""
    return await _proxy_json("POST", f"/api/v1/sessions/{session_id}/terminate", request, user=_user)


@router.get("/decay/config")
async def memory_decay_get(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """获取衰减配置（GET /api/v1/decay/config）."""
    return await _proxy_json("GET", "/api/v1/decay/config", request, user=_user)


@router.put("/decay/config")
async def memory_decay_put(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """更新衰减配置（PUT /api/v1/decay/config）."""
    return await _proxy_json("PUT", "/api/v1/decay/config", request, user=_user, json_body=payload)


@router.get("/recall/traces/{trace_id}")
async def memory_recall_trace(
    trace_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """召回路径追踪（GET /api/v1/recall/traces/{trace_id}）."""
    return await _proxy_json("GET", f"/api/v1/recall/traces/{trace_id}", request, user=_user)


@router.get("/monitor")
async def memory_monitor(
    request: Request,
    range_: str = Query("24h", alias="range"),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """运行监控（GET /api/v1/monitor?range=24h）."""
    return await _proxy_json("GET", "/api/v1/monitor", request, user=_user, params={"range": range_})


@router.get("/health")
async def memory_health(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """OpenMemory 健康状态透传（GET /health，供运维/前端监控）."""
    return await _proxy_json("GET", "/health", request, user=_user)


@router.get("/health/readiness")
async def memory_health_readiness(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """OpenMemory 就绪检查透传（GET /health/readiness，需上游 API Key）."""
    return await _proxy_json("GET", "/health/readiness", request, user=_user)


@router.get("/health/liveness")
async def memory_health_liveness(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """OpenMemory 存活检查透传（GET /health/liveness，需上游 API Key）."""
    return await _proxy_json("GET", "/health/liveness", request, user=_user)


# ---------------------------------------------------------------------------
# 多模态 / 语音端点（指南 5.4/5.5，R-380）
# ---------------------------------------------------------------------------


@router.post("/memories/image")
async def memory_image_upload(
    request: Request,
    file: UploadFile = File(...),
    metadata: str | None = Form(None),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """上传图像记忆（multipart；POST /api/v1/memories/image，≤10MB）."""
    form_fields = {"metadata": metadata} if metadata is not None else None
    return await _proxy_multipart("/api/v1/memories/image", request, file, form_fields, user=_user)


@router.post("/memories/image/search")
async def memory_image_search(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """文本搜索图像记忆（JSON；POST /api/v1/memories/image/search）."""
    return await _proxy_json("POST", "/api/v1/memories/image/search", request, user=_user, json_body=payload)


@router.post("/multimodal/image-embed")
async def memory_image_embed(
    request: Request,
    file: UploadFile = File(...),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """图像嵌入（multipart；POST /api/v1/multimodal/image-embed，CLIP）."""
    return await _proxy_multipart("/api/v1/multimodal/image-embed", request, file, user=_user)


@router.post("/audio/transcribe")
async def memory_audio_transcribe(
    request: Request,
    file: UploadFile = File(...),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """语音转写（multipart；POST /api/v1/audio/transcribe，mp3/wav/ogg ≤30MB）."""
    return await _proxy_multipart("/api/v1/audio/transcribe", request, file, user=_user)


@router.post("/memories/remember-with-audio")
async def memory_remember_with_audio(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """语音记忆存储（JSON；POST /api/v1/memories/remember-with-audio）."""
    return await _proxy_json(
        "POST", "/api/v1/memories/remember-with-audio", request, user=_user, json_body=payload
    )
