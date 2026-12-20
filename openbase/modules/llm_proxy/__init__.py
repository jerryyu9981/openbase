"""llm-proxy 模块：OpenLLM API Key Bearer 注入转发（v1.4.3 R-379）.

统一前端/调用方经 OpenBase 访问 OpenLLM 8001，无需持有 OpenLLM 密钥：

- 认证：OpenBase JWT（get_current_user），未认证返回 401。
- 转发注入：Authorization: Bearer <llm_api_key>（OpenBase 持有，OpenLLM 服务
  API Key 通道；OpenLLM 不支持 X-API-Key 头，必须 Bearer 传递）。
- 外部身份归属注入（P0-2 / Q4 最小档 / M3）：登录态下注入
  X-User-ID(sub)/X-Org-ID(org_id)/X-Proxy-Source(openbase-llm-proxy)，
  供 OpenLLM 侧 TRUSTED_PROXY_SOURCES 白名单解析到审计与请求上下文；
  匿名/服务级内部调用（无法解析到身份）不携带身份头，避免误标。
- 响应适配：统一 {code, message, data, timestamp}；上游错误码透传
  （1001 未认证 / 1003 限流 / 1004 无可用模型 / 2001 资源不存在 / 5001 内部错误）。
- SSE 透传：/chat/stream 逐事件转发（event: routing → chunk×N → done），
  不缓冲、不包装，Content-Type: text/event-stream。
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

from openbase.core.db.session import get_db
from openbase.core.deps.auth import get_current_user
from openbase.core.errors import BaseError, ErrorCode
from openbase.modules.auth.context_tokens import (
    CONTEXT_AUDIENCE_BY_SYSTEM,
    issue_context_token,
    verify_context_token,
)
from openbase.modules.auth.delegation_tokens import (
    DELEGATION_AUDIENCE,
    DELEGATION_SCOPE,
    DELEGATION_SCOPE_LLM,
    delegated_user_context,
    delegation_scope_allows,
    is_delegation_payload,
)
from openbase.modules.protocol_headers import (
    HEADER_AGENT_ID,
    HEADER_ORG_ID,
    HEADER_SUBJECT_ID,
    HEADER_TENANT_ID,
    HEADER_USER_ID,
    HEADER_USER_ROLE,
    TARGET_SYSTEM_LLM,
    build_outbound_headers,
)
from openbase.modules.proxy.upstream_observe import (
    UPSTREAM_SYSTEM_OPENLLM,
    content_type_of,
    elapsed_ms,
    publish_upstream_response,
)
from openbase.modules.proxy.upstream_tls import upstream_client_kwargs
from openbase.settings import get_settings, parse_llm_api_keys_by_tenant

logger = logging.getLogger("openbase.llm_proxy")

router = APIRouter(prefix="/api/v1/llm-proxy", tags=["llm-proxy"])

__version__ = "1.0.0"

__all__ = ["router"]

# 进程级共享 httpx 客户端：避免每个请求新建 AsyncClient 时同步加载系统证书库
# （Windows 实测 270～330ms），该开销会直接叠加到 SSE routing 首包时延上。
_shared_client: httpx.AsyncClient | None = None
_shared_client_loop: Any = None


async def _get_shared_client() -> httpx.AsyncClient:
    """返回进程级共享客户端；事件循环变化时重建，避免跨 loop 复用连接。"""

    global _shared_client, _shared_client_loop
    import asyncio

    loop = asyncio.get_running_loop()
    if _shared_client is not None and _shared_client_loop is not loop:
        try:
            await _shared_client.aclose()
        except Exception:  # noqa: BLE001 - 旧客户端关闭失败不影响主流程
            pass
        _shared_client = None
    if _shared_client is None:
        _shared_client = httpx.AsyncClient(**upstream_client_kwargs(httpx.Timeout(60.0)))
        _shared_client_loop = loop
    return _shared_client


def _now_iso() -> str:
    """生成 ISO 8601 时间戳（UTC）."""
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _upstream_config() -> tuple[str, str, float, float]:
    """读取上游 OpenLLM 配置（settings，支持 .env 覆盖）."""
    settings = get_settings()
    return (
        settings.llm_api_key,
        settings.llm_upstream_base,
        settings.llm_upstream_timeout,
        settings.llm_stream_timeout,
    )


def _select_llm_api_key(
    tenant_code: str | None,
    default_key: str,
    mapping_raw: str | None = None,
) -> str:
    """按请求租户选择 OpenLLM API Key（G7 方案 ①）.

    OpenLLM D20 要求「API Key 归属租户 == 入站 X-Tenant-ID」。优先取
    ``llm_api_keys_by_tenant[tenant_code]``；未配置/未命中 → 全局 ``llm_api_key``
    （行为零变化，兼容单租户部署）。

    Args:
        tenant_code: 出站 X-Tenant-ID（由统一身份上下文装配，同源）。
        default_key: 全局默认 Key（settings.llm_api_key）。
        mapping_raw: 可选映射 JSON（缺省读 settings，供测试注入）。

    Returns:
        str: 选中的 API Key。
    """
    if mapping_raw is None:
        mapping_raw = get_settings().llm_api_keys_by_tenant
    mapping = parse_llm_api_keys_by_tenant(mapping_raw)
    if tenant_code:
        selected = mapping.get(str(tenant_code))
        if selected:
            return selected
    return default_key


# R7（批次 3）：上下文裁剪策略白名单与预算上限（与 OpenLLM 网关同口径）
CONTEXT_POLICY_STRATEGIES: tuple[str, ...] = (
    "recent",
    "head_tail",
    "system_priority",
    "summarize_old",
)
CONTEXT_POLICY_MAX_TOKENS_LIMIT = 200_000


def _validate_context_policy(payload: dict[str, Any]) -> dict[str, Any] | None:
    """校验 chat 请求体 ``context_policy``（R7）.

    与 OpenLLM 网关同口径前置校验，避免非法参数发起上游调用：
    非对象 / 未知 strategy / max_tokens 非正或超上限 / preserve_recent_n 为负
    → 400 ``PARAM_INVALID``。

    Args:
        payload: chat 请求体（门户原样透传上游）。

    Returns:
        dict | None: 归一化后的策略（缺省为 None，表示调用方未指定）。
    """
    raw = payload.get("context_policy")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise BaseError(
            ErrorCode.PARAM_INVALID, "context_policy 必须是 JSON 对象"
        )

    strategy = str(raw.get("strategy") or "recent").strip().lower()
    if strategy not in CONTEXT_POLICY_STRATEGIES:
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            f"context_policy.strategy 不支持: {strategy}（可选 "
            f"{'/'.join(CONTEXT_POLICY_STRATEGIES)}）",
        )
    policy: dict[str, Any] = {"strategy": strategy}

    max_tokens = raw.get("max_tokens")
    if max_tokens is not None:
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int):
            raise BaseError(
                ErrorCode.PARAM_INVALID, "context_policy.max_tokens 必须是正整数"
            )
        if max_tokens <= 0 or max_tokens > CONTEXT_POLICY_MAX_TOKENS_LIMIT:
            raise BaseError(
                ErrorCode.PARAM_INVALID,
                "context_policy.max_tokens 超出范围（1~"
                f"{CONTEXT_POLICY_MAX_TOKENS_LIMIT}）",
            )
        policy["max_tokens"] = max_tokens

    preserve_recent_n = raw.get("preserve_recent_n")
    if preserve_recent_n is not None:
        if isinstance(preserve_recent_n, bool) or not isinstance(
            preserve_recent_n, int
        ):
            raise BaseError(
                ErrorCode.PARAM_INVALID,
                "context_policy.preserve_recent_n 必须是非负整数",
            )
        if preserve_recent_n < 0:
            raise BaseError(
                ErrorCode.PARAM_INVALID,
                "context_policy.preserve_recent_n 不能为负数",
            )
        policy["preserve_recent_n"] = preserve_recent_n

    return policy


def _with_context_meta(
    response: JSONResponse, policy: dict[str, Any] | None
) -> JSONResponse:
    """为 chat 响应补齐 ``context_meta``（R7 响应回显）.

    上游（OpenLLM）已返回时原样保留；缺失时补门户默认值，供前端展示当前
    裁剪策略（``applied=false`` 表示上游未提供统计）。
    """
    if response.status_code >= 400 or not response.body:
        return response
    try:
        body = json.loads(response.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return response
    if not isinstance(body, dict):
        return response
    data = body.get("data")
    if not isinstance(data, dict) or data.get("context_meta") is not None:
        return response
    data["context_meta"] = {
        "strategy": (policy or {}).get("strategy", "recent"),
        "applied": False,
        "source": "openbase-default",
    }
    return JSONResponse(status_code=response.status_code, content=body)


def _delegation_mode() -> str:
    """当前委托身份透传模式（off/shadow/on；非法值回落 shadow 并告警）."""
    raw = str(get_settings().llm_delegation_mode or "").strip().lower()
    if raw in {"off", "shadow", "on"}:
        return raw
    logger.warning("invalid llm_delegation_mode; fallback to shadow", extra={"value": raw})
    return "shadow"


def _delegation_of(user: dict | None) -> dict | None:
    """提取委托令牌上下文（非委托请求返回 None）."""
    if not isinstance(user, dict):
        return None
    if user.get("auth_method") != "delegated-jwt":
        return None
    delegation = user.get("delegation")
    return delegation if isinstance(delegation, dict) else {}


# ---------------------------------------------------------------------------
# 出站鉴权通道（GOV-MT P2 收口：OpenLLM 静态 Key → OpenBase 签发上下文令牌）
# ---------------------------------------------------------------------------

UPSTREAM_AUTH_MODES: tuple[str, ...] = ("api_key", "shadow", "jwt")


def _upstream_auth_mode() -> str:
    """出站鉴权模式（api_key/shadow/jwt；非法值回落 api_key 并告警）."""
    raw = str(get_settings().llm_upstream_auth or "").strip().lower()
    if raw in UPSTREAM_AUTH_MODES:
        return raw
    logger.warning("invalid llm_upstream_auth; fallback to api_key", extra={"value": raw})
    return "api_key"


def _issue_upstream_context_token(user: dict | None, headers: dict[str, str]) -> str:
    """签发面向 OpenLLM 的出站上下文令牌（ctx-jwt-v1，aud=openllm）.

    claims 与出站身份头**同源**（claims 权威原则）：subject/tenant_code 取自
    最终出站头（HEADER_USER_ID/HEADER_TENANT_ID），委托场景（mode=on）下与
    委托身份头一致。身份缺失或 RS256 材料未配置 → fail-closed（SYS_500），
    不静默回落静态 Key。

    Args:
        user: 入站解析的统一主体上下文（委托标记取其 delegation 块）。
        headers: 已装配的出站请求头（身份权威来源）。

    Returns:
        JWT 字符串。

    Raises:
        BaseError: 身份缺失（SYS_500）或 RS256 签发材料未配置（SYS_500）。
    """
    subject = str(headers.get(HEADER_USER_ID) or "").strip()
    tenant_code = str(headers.get(HEADER_TENANT_ID) or "").strip()
    if not subject or not tenant_code:
        raise BaseError(
            ErrorCode.SYS_INTERNAL_ERROR,
            "上下文令牌出站鉴权缺少主体/租户身份（fail-closed）",
        )
    try:
        return issue_context_token(
            subject=subject,
            audience=CONTEXT_AUDIENCE_BY_SYSTEM["openllm"],
            tenant_code=tenant_code,
            scopes=[DELEGATION_SCOPE_LLM],
            agent_id=headers.get(HEADER_AGENT_ID) or None,
            delegated=_delegation_of(user) is not None,
        )
    except ValueError as exc:
        raise BaseError(
            ErrorCode.SYS_INTERNAL_ERROR, f"上下文令牌签发失败：{exc}"
        ) from exc


def _shadow_verify_upstream_auth(user: dict | None, headers: dict[str, str]) -> None:
    """shadow 档旁路观测：签发+本地验签 ctx-jwt-v1，仅留痕不改变出站鉴权.

    任何失败（材料缺失/身份缺失/验签异常）仅 WARN，不影响主流程。
    不落令牌内容（仅 jti/租户/耗时），避免凭据写日志。
    """
    audience = CONTEXT_AUDIENCE_BY_SYSTEM["openllm"]
    tenant_code = headers.get(HEADER_TENANT_ID)
    started = time.perf_counter()
    try:
        token = _issue_upstream_context_token(user, headers)
        claims = verify_context_token(token, audience=audience)
    except Exception as exc:  # noqa: BLE001 - 影子观测不阻断主流程
        logger.warning(
            "llm-proxy upstream auth shadow unavailable",
            extra={"reason": str(exc), "tenant_code": tenant_code},
        )
        return
    logger.info(
        "llm-proxy upstream auth shadow ok",
        extra={
            "aud": audience,
            "tenant_code": tenant_code,
            "jti": claims.get("jti"),
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        },
    )


def _principal_only(user: dict | None) -> dict | None:
    """剥离委托块，仅保留执行主体（影子/关闭模式的实际转发身份）."""
    if not isinstance(user, dict):
        return user
    return {
        key: value
        for key, value in user.items()
        if key not in {"delegated", "on_behalf_of", "delegation"}
    }


def _expected_delegated_headers(user: dict) -> dict[str, str]:
    """计算「若启用委托会写入」的身份头（影子模式仅记录，不实际使用）."""
    delegated = user.get("delegated") or {}
    subject = str(delegated.get("subject_id") or "")
    tenant = str(delegated.get("tenant_code") or "")
    role = str(delegated.get("role") or "")
    actor = str(((user.get("delegation") or {}).get("act") or {}).get("sub") or "")
    expected = {
        HEADER_USER_ID: subject,
        HEADER_TENANT_ID: tenant,
        HEADER_ORG_ID: tenant,
        HEADER_USER_ROLE: role,
    }
    if subject:
        # OB-1 归一修订（2026-12-21）：与 build_outbound_headers 同构，纯 subject_id
        expected[HEADER_SUBJECT_ID] = subject
    if actor:
        expected[HEADER_AGENT_ID] = actor
    return expected


def _log_delegation(user: dict, mode: str) -> None:
    """记录委托命中：shadow 记录预期改写头，off 仅审计 claims."""
    delegation = _delegation_of(user) or {}
    act = (delegation.get("act") or {}).get("sub")
    extra = {
        "mode": mode,
        "jti": delegation.get("jti"),
        "act": act,
        "subject": delegation.get("subject"),
        "aud": delegation.get("aud"),
        "call_session_id": delegation.get("call_session_id"),
    }
    if mode == "shadow":
        extra["expected_headers"] = _expected_delegated_headers(user)
        logger.info("llm-proxy delegation shadow (not applied)", extra=extra)
    elif mode == "off":
        logger.info("llm-proxy delegation ignored (mode=off)", extra=extra)


def _build_upstream_headers(request: Request, user: dict | None) -> dict[str, str]:
    """构造转发上游的请求头（租户级 API Key Bearer + 外部身份归属注入）.

    OpenLLM 认证契约：API Key 仅经 ``Authorization: Bearer`` 传递，不支持
    X-API-Key 头（代码核验 auth_service.get_api_key_user 只读 Authorization）。

    P2-1 T1（K01）：删除 ``_extract_identity`` 二次 JWT 解码，统一经
    ``protocol_headers.inject.build_outbound_headers`` 装配（§3.5 llm-proxy 行）：
    X-User-ID/X-Tenant-ID/X-Org-ID/X-User-Role 取统一主体上下文；X-Proxy-Source 改读
    ``PROXY_SOURCE_LLM``（值不变 = ``openbase-llm-proxy``，下游白名单零迁移）；
    委托场景出站四头取委托域值 + X-Agent-Id。匿名/服务级内部调用（user=None）不携带
    身份头，避免误标。

    G7 方案 ①（2026-10-19）：身份头装配完成后按出站 ``X-Tenant-ID`` 选择租户级
    API Key（``OPENBASE_LLM_API_KEYS_BY_TENANT``）；未配置/未命中回落全局 Key。

    RB-DESIGN-IDENTITY-DELEGATION（P1）：委托令牌按 ``llm_delegation_mode`` 处理——
    ``on`` 用委托 claims 派生身份头；``shadow`` 只记录预期改写结果；``off`` 仅审计。
    后两者实际转发身份均为执行主体（服务），普通用户 JWT 路径完全不变。

    GOV-MT P2 收口：出站鉴权按 ``llm_upstream_auth`` 选择通道——``api_key`` 维持
    租户级静态 Key Bearer（默认，行为零变化）；``shadow`` 旁路签发+验签 ctx-jwt-v1
    仅观测；``jwt`` 出站 Authorization 切换为 OpenBase 签发的上下文令牌
    （aud=openllm，claims 与出站身份头同源；身份缺失/签发失败 fail-closed）。
    """
    api_key, _, _, _ = _upstream_config()
    settings = get_settings()
    mode = _delegation_mode()
    is_delegated = _delegation_of(user) is not None
    # 仅委托令牌受模式影响；普通用户 JWT（含既有 on_behalf_of 委托块）原样透传。
    if is_delegated and mode != "on":
        effective_user = _principal_only(user)
        _log_delegation(user or {}, mode)
    else:
        effective_user = user
    headers = build_outbound_headers(
        request,
        effective_user,
        target_system=TARGET_SYSTEM_LLM,
        extra_headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        enforce_org_alias=settings.enforce_org_alias,
    )
    auth_mode = _upstream_auth_mode()
    if auth_mode == "jwt":
        headers["Authorization"] = (
            f"Bearer {_issue_upstream_context_token(effective_user, headers)}"
        )
        return headers
    if auth_mode == "shadow":
        _shadow_verify_upstream_auth(effective_user, headers)
    tenant_code = headers.get(HEADER_TENANT_ID)
    headers["Authorization"] = (
        f"Bearer {_select_llm_api_key(tenant_code, api_key)}"
    )
    return headers


def _delegation_payload(request: Request) -> dict | None:
    """从 Authorization 提取已验签的委托 claims（非委托令牌返回 None）."""
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        return None
    token = authorization.removeprefix("Bearer ").strip()
    if not token or token.startswith("ob_k_") or token.startswith("sk-agent-"):
        return None
    from openbase.modules.auth.jwt import decode_access_token

    payload = decode_access_token(token)
    return payload if is_delegation_payload(payload) else None


async def get_llm_identity(
    request: Request,
    session: Any = Depends(get_db),
) -> dict:
    """llm-proxy 身份依赖：委托令牌优先，其余回落标准用户 JWT.

    委托令牌必须同时满足：签名有效（已验签）、``aud == openbase-llm-proxy``、
    ``scope`` 含 ``llm:chat``、``act.sub`` 与 ``tenant_code`` 非空。任一不满足
    → 403（fail-closed）；非委托令牌走既有 ``get_current_user``，行为不变。
    """
    payload = _delegation_payload(request)
    if payload is None:
        return await get_current_user(request, session)

    if str(payload.get("aud") or "") != DELEGATION_AUDIENCE:
        raise BaseError(
            ErrorCode.PERM_FORBIDDEN,
            "delegation audience mismatch",
            detail={"expected": DELEGATION_AUDIENCE},
        )
    if not delegation_scope_allows(payload, DELEGATION_SCOPE):
        raise BaseError(
            ErrorCode.PERM_FORBIDDEN,
            "delegation scope insufficient",
            detail={"required": DELEGATION_SCOPE},
        )
    act = payload.get("act") or {}
    if not str(act.get("sub") or "").strip():
        raise BaseError(
            ErrorCode.PERM_FORBIDDEN, "delegation actor missing", detail={"claim": "act.sub"}
        )
    if not str(payload.get("tenant_code") or "").strip():
        raise BaseError(
            ErrorCode.PERM_FORBIDDEN,
            "delegation tenant missing",
            detail={"claim": "tenant_code"},
        )
    user = delegated_user_context(payload)
    from openbase.modules.identity.tenant_guard import ensure_tenant_bound

    await ensure_tenant_bound(user, request, channel="delegated-jwt")
    return user


def _adapt_response(upstream: httpx.Response) -> JSONResponse:
    """统一响应适配 {code, message, data, timestamp}.

    2xx：code=0, message="success"，data 为上游完整响应体（OpenLLM 网关
    统一 {code,message,data,request_id} 结构，data 字段再透传）。

    非 2xx：透传上游业务码。OpenLLM 网关错误体形如
    {"code": 1001, "message": "...", "request_id": "..."}、
    {"detail": {"error": "...", "code": ...}}（FastAPI 包装）或
    OpenAI 风格 {"error": {message, type, code}}。
    提取顺序：body.code > body.error > detail.error/code > HTTP 状态码。
    retry_after 透传（1003 限流）。
    """
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"raw": upstream.text[:2000]}

    if 200 <= upstream.status_code < 300:
        # data 取上游业务 data（OpenLLM 网关 {code,message,data} 结构），
        # 上游非网关结构时透传完整响应体。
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

    # 错误码透传（OpenLLM 网关数值码 1001/1003/1004/2001/5001/4001~4005）
    code = payload.get("code") or payload.get("error")
    message = payload.get("message")
    if code is None:
        detail = payload.get("detail")
        if isinstance(detail, dict):
            code = detail.get("code") or detail.get("error") or detail.get("status")
            message = detail.get("message") or message
        elif isinstance(detail, str):
            message = detail
    if code is None and isinstance(payload.get("error"), dict):
        code = payload["error"].get("code")
        message = payload["error"].get("message") or message
    if code is None:
        code = upstream.status_code
    data: Any = None
    retry_after = payload.get("retry_after")
    if retry_after is None and isinstance(payload.get("data"), dict):
        retry_after = payload["data"].get("retry_after")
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
    headers: dict[str, str],
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    request: Request | None = None,
) -> JSONResponse:
    """转发请求至 OpenLLM 并适配响应（非 SSE；C-16 上游专段同请求汇聚）.

    headers 必须由调用方经 _build_upstream_headers(request, _user) 构造
    （含身份归属头），禁止省略。

    ``request`` 缺省 None 时仅跳过上游观测（专段挂 ``request.state``），**转发语义不变**。
    """
    _, base_url, timeout, _ = _upstream_config()
    target_url = f"{base_url.rstrip('/')}{upstream_path}"
    upstream_start = time.perf_counter()
    try:
        client = await _get_shared_client()
        upstream = await client.request(
            method, target_url,
            json=json_body, params=params,
            headers=headers,
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        publish_upstream_response(
            request,
            system=UPSTREAM_SYSTEM_OPENLLM,
            reached=False,
            duration_ms=elapsed_ms(upstream_start),
            error=str(exc),
        )
        logger.warning(
            "llm-proxy upstream unreachable",
            extra={"path": upstream_path, "error": str(exc)},
        )
        raise BaseError(
            ErrorCode.SYS_UPSTREAM_ERROR, f"OpenLLM upstream unreachable: {exc}"
        ) from exc
    publish_upstream_response(
        request,
        system=UPSTREAM_SYSTEM_OPENLLM,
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
    headers: dict[str, str],
    request: Request | None = None,
) -> StreamingResponse:
    """SSE 逐事件透传（对话流式端点；C-16 头部级专段）.

    以 httpx AsyncClient stream 读取上游事件流，逐事件写回下游：
    event: routing → event: chunk（重复） → event: done。
    不缓冲、不包装、保序；上游中断时关闭下游流并记录日志。

    C-16 观测口径：**仅记头部级字段**（状态/首字节耗时/Content-Type）——流式体
    预读会消费事件流、破坏透传语义，故 2xx 路径传 ``payload=None``（无 digest）。
    """
    _, base_url, _, stream_timeout = _upstream_config()
    target_url = f"{base_url.rstrip('/')}{upstream_path}"

    async def event_stream() -> AsyncGenerator[str, None]:
        upstream_start = time.perf_counter()
        try:
            client = await _get_shared_client()
            async with client.stream(
                "POST", target_url, json=json_body, headers=headers,
                timeout=stream_timeout,
            ) as upstream:
                if upstream.status_code >= 400:
                    body_bytes = await upstream.aread()
                    publish_upstream_response(
                        request,
                        system=UPSTREAM_SYSTEM_OPENLLM,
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
                        "llm-proxy sse upstream error",
                        extra={"path": upstream_path, "status": upstream.status_code},
                    )
                    return
                publish_upstream_response(
                    request,
                    system=UPSTREAM_SYSTEM_OPENLLM,
                    reached=True,
                    duration_ms=elapsed_ms(upstream_start),
                    status_code=upstream.status_code,
                    content_type=content_type_of(upstream),
                )
                async for line in upstream.aiter_lines():
                    if line:
                        yield f"{line}\n"
        except httpx.HTTPError as exc:
            publish_upstream_response(
                request,
                system=UPSTREAM_SYSTEM_OPENLLM,
                reached=False,
                duration_ms=elapsed_ms(upstream_start),
                error=str(exc),
            )
            logger.warning(
                "llm-proxy sse stream interrupted",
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


def _gateway_models() -> str:
    """OpenLLM 网关模型列表上游路径（统一响应 {code,message,data:{models}}）."""
    return "/openllm/v1/models"


# ---------------------------------------------------------------------------
# 业务端点
# ---------------------------------------------------------------------------


@router.get("/models")
async def llm_models(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """模型列表（GET /openllm/v1/models，API Key 通道）."""
    return await _forward(
        "GET", _gateway_models(),
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/models/{model_id}")
async def llm_model_detail(
    model_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """模型详情.

    上游 GET /api/v1/providers/models/{model_id} 需管理员 JWT（API Key 通道
    不可用，M2 待完善）。本版本降级：从网关模型列表过滤 model_id 返回，
    保持详情可走查；命中失败返回上游语义 2001 资源不存在。
    """
    response = await _forward(
        "GET", _gateway_models(), headers=_build_upstream_headers(request, _user),
        request=request,
    )
    if response.status_code >= 400:
        return response
    try:
        body = json.loads(response.body.decode("utf-8"))
    except ValueError:
        return response
    models = ((body.get("data") or {}).get("models")) or []
    for model in models:
        if model.get("id") == model_id:
            body["data"] = model
            return JSONResponse(status_code=200, content=body)
    return JSONResponse(
        status_code=404,
        content={
            "code": 2001,
            "message": "model not found",
            "data": None,
            "timestamp": _now_iso(),
        },
    )


@router.post("/chat")
async def llm_chat(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_llm_identity),
) -> JSONResponse:
    """对话（POST /openllm/v1/chat，非流式聚合端点）.

    R7：请求体 ``context_policy`` 前置校验（与 OpenLLM 同口径），响应补齐
    ``context_meta``（上游已提供时原样保留）。
    """
    policy = _validate_context_policy(payload)
    response = await _forward(
        "POST", "/openllm/v1/chat", json_body=payload,
        headers=_build_upstream_headers(request, _user),
        request=request,
    )
    return _with_context_meta(response, policy)


@router.post("/chat/stream")
async def llm_chat_stream(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_llm_identity),
) -> StreamingResponse:
    """对话流式（POST /openllm/v1/chat/stream，SSE 逐事件透传）.

    R7：``context_policy`` 前置校验；``context_meta`` 由上游随
    ``event: routing`` 事件回显（SSE 不包装、不改写）。
    """
    _validate_context_policy(payload)
    return await _forward_sse(
        "/openllm/v1/chat/stream", payload,
        _build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/health")
async def llm_health(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """OpenLLM 网关健康透传（GET /openllm/v1/health，供运维/前端监控）."""
    return await _forward(
        "GET", "/openllm/v1/health",
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


# ---------------------------------------------------------------------------
# 装配模板与保真度对比（统一前端「提示词模板」/「对比」两块功能；v1.34.0）
# ---------------------------------------------------------------------------
# 链路：**统一前端** → **本代理**（注入 OpenLLM API Key ＋ 身份头）→ OpenLLM 网关
#      `/openllm/v1/prompt/assembly/*` ⇒ 前端**不接触** OpenLLM 管理面（无本仓 JWT）。
#
# **写模板（PUT）暂不经本代理开放**（如实登记）：需先确定 OpenBase 侧的**管理员权限位**
#   （本仓角色模型与 OpenLLM 管理面不同源，贸然放行等于把「全局装配行为」交给任意登录用户）。
#   OpenLLM 网关侧**已备**该入口（`CONTEXT_ASSEMBLY_TEMPLATE_REMOTE_EDIT_ENABLED` 默认关闭
#   ＋ `X-Proxy-Source` 受信来源双门禁）；待权限位确认后，在本模块加一条带校验的路由即可。


@router.get("/prompt-assembly/template")
async def llm_assembly_template(
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """装配模板现状透传（GET /openllm/v1/prompt/assembly/template）."""
    return await _forward(
        "GET", "/openllm/v1/prompt/assembly/template",
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.post("/prompt-assembly/preview")
async def llm_assembly_preview(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """试装配预览透传（POST /openllm/v1/prompt/assembly/preview；**不调 LLM**）."""
    return await _forward(
        "POST", "/openllm/v1/prompt/assembly/preview",
        json_body=payload,
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/prompt-assembly/compare")
async def llm_assembly_compare(
    request: Request,
    _user: dict = Depends(get_current_user),
    request_id: str | None = Query(None),
    session_id: str | None = Query(None),
    request_text: str | None = Query(None),
    final_prompt: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> JSONResponse:
    """保真度对照透传（GET /openllm/v1/prompt/assembly/compare；在线按 request_id/session_id、离线直传两端文本）."""
    params = {
        key: value
        for key, value in {
            "request_id": request_id,
            "session_id": session_id,
            "request_text": request_text,
            "final_prompt": final_prompt,
            "limit": limit,
        }.items()
        if value is not None
    }
    return await _forward(
        "GET", "/openllm/v1/prompt/assembly/compare",
        params=params,
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/prompt-assembly/compare/records")
async def llm_assembly_compare_records(
    request: Request,
    _user: dict = Depends(get_current_user),
    session_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
) -> JSONResponse:
    """对照记录列表透传（GET /openllm/v1/prompt/assembly/compare/records）."""
    params = {
        key: value
        for key, value in {"session_id": session_id, "limit": limit}.items()
        if value is not None
    }
    return await _forward(
        "GET", "/openllm/v1/prompt/assembly/compare/records",
        params=params,
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


# ---------------------------------------------------------------------------
# 会话端点（对话管理页）
# ---------------------------------------------------------------------------
# 上游 /api/v1/conversations* 为 JWT 通道（M1 待完善：OpenLLM 侧需支持 API Key）。
# 本版本转发端点先行实现，联调时若上游 401 则按设计降级方案处理（模型列表 +
# 对话发起，会话历史缺口登记《OpenLLM 对接完善任务书》M1）。


@router.get("/conversations")
async def llm_conversations(
    request: Request,
    status: str | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """会话列表（GET /api/v1/conversations?status=&skip=&limit=）."""
    return await _forward(
        "GET", "/api/v1/conversations",
        params={"status": status, "skip": skip, "limit": limit},
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.post("/conversations")
async def llm_conversation_create(
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """新建会话（POST /api/v1/conversations）."""
    return await _forward(
        "POST", "/api/v1/conversations", json_body=payload,
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/conversations/{conversation_id}")
async def llm_conversation_detail(
    conversation_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """会话详情（GET /api/v1/conversations/{id}）."""
    return await _forward(
        "GET", f"/api/v1/conversations/{conversation_id}",
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.delete("/conversations/{conversation_id}")
async def llm_conversation_delete(
    conversation_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """软删除会话（DELETE /api/v1/conversations/{id}）."""
    return await _forward(
        "DELETE", f"/api/v1/conversations/{conversation_id}",
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.post("/conversations/{conversation_id}/archive")
async def llm_conversation_archive(
    conversation_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """归档/取消归档会话（POST /api/v1/conversations/{id}/archive）."""
    raw = await request.body()
    json_body: dict[str, Any] | None = None
    if raw:
        try:
            json_body = json.loads(raw.decode("utf-8"))
        except ValueError:
            json_body = None
    return await _forward(
        "POST", f"/api/v1/conversations/{conversation_id}/archive",
        json_body=json_body,
        headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.post("/conversations/{conversation_id}/messages")
async def llm_conversation_message_create(
    conversation_id: str,
    payload: dict[str, Any],
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """追加会话消息（POST /api/v1/conversations/{id}/messages）."""
    return await _forward(
        "POST", f"/api/v1/conversations/{conversation_id}/messages",
        json_body=payload, headers=_build_upstream_headers(request, _user),
        request=request,
    )


@router.get("/conversations/{conversation_id}/messages")
async def llm_conversation_messages(
    conversation_id: str,
    request: Request,
    _user: dict = Depends(get_current_user),
) -> JSONResponse:
    """会话消息列表（GET /api/v1/conversations/{id}/messages）."""
    return await _forward(
        "GET", f"/api/v1/conversations/{conversation_id}/messages",
        headers=_build_upstream_headers(request, _user),
        request=request,
    )
