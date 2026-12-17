"""proxy 模块：四系统特色 API 代理（v1.2.0）.

统一前端只与 openbase 后端通信；本模块提供 /api/v1/proxy/{system}/{path}
代理转发到四系统（OpenLLM/OpenRAG/OpenMemory/DPS）原生 API。
后端校验 JWT 后按路由表转发，响应统一包装为 ErrorResponse 契约。

system 映射与 base_url 可通过 config 模块配置覆盖（默认指向 Dev 示例端口）。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from openbase.core.deps.auth import get_proxy_identity
from openbase.core.errors import BaseError, ErrorCode
from openbase.core.models import AuditLog
from openbase.modules.auth.context_tokens import (
    CONTEXT_AUDIENCE_BY_SYSTEM,
    CONTEXT_IDENTITY_HEADERS,
    apply_context_claims_to_headers,
    is_context_token,
    strip_identity_headers,
    verify_context_token,
)
from openbase.modules.protocol_headers import (
    HEADER_TENANT_ID,
    HEADER_USER_ID,
    TARGET_SYSTEM_DPS,
    TARGET_SYSTEM_GENERIC,
    TARGET_SYSTEM_LLM,
    TARGET_SYSTEM_MEMORY,
    TARGET_SYSTEM_RAG,
    build_outbound_headers,
)
from openbase.modules.proxy.memory_proxy import _original_bearer_token
from openbase.modules.proxy.memory_proxy import router as memory_proxy_router
from openbase.modules.proxy.upstream_observe import (
    content_type_of,
    elapsed_ms,
    publish_upstream_response,
)
from openbase.modules.proxy.upstream_tls import upstream_client_kwargs

logger = logging.getLogger("openbase.proxy")

router = APIRouter(prefix="/api/v1/proxy", tags=["proxy"])

# v1.4.2 R-378：OpenMemory 双层认证转发路由（/api/v1/memory-proxy/*）
# 通过 extra_routers 由 init_app 单独挂载（避免 include_router 前缀嵌套）
extra_routers = [memory_proxy_router]

__all__ = ["PROXY_SYSTEMS", "router", "extra_routers"]

# P2（DPS 对接任务书）：dps base_url 与 dps-proxy 收敛到同一事实源 settings.dps_upstream_base
# （默认 8000 = DPS 源码默认；编排经 OPENBASE_DPS_UPSTREAM_BASE 覆盖为 8030）。
from openbase.settings import get_settings  # noqa: E402

_settings = get_settings()

# 四系统代理路由表（base_url 可由 config 模块覆盖；此处为 Dev 默认）
PROXY_SYSTEMS: dict[str, dict] = {
    "openllm": {"base_url": "http://127.0.0.1:8001", "timeout": 10.0},
    "openrag": {"base_url": "http://127.0.0.1:8010", "timeout": 10.0},
    "openmemory": {"base_url": "http://127.0.0.1:8020", "timeout": 10.0},
    "dps": {"base_url": _settings.dps_upstream_base, "timeout": 10.0},
}


def _resolve_base_url(system: str) -> str:
    """解析系统 base_url（优先 config 模块配置，其次默认表）.

    配置键：proxy.{system}.base_url（system 级）。
    """
    try:
        from openbase.modules.config import ConfigStore

        value = ConfigStore.get(f"proxy.{system}.base_url")
        if value:
            return str(value)
    except Exception:  # noqa: BLE001
        pass
    return PROXY_SYSTEMS[system]["base_url"]


# DW-01（2026-10-28）：只读聚合端点放宽超时 + 传输级失败重试 1 次。
# 依据：全页面走查中 `/dashboard` 的 `monitoring/dashboard` 出现 1 次 502，
# 单跑 200（1.3~3.9s），属并发/链路抖动下的上游读超时。
SLOW_PATH_HINTS: tuple[str, ...] = (
    "/monitoring/dashboard",
    "/billing/v2/cost-analysis",
    "/monitoring/usage",
    "/usage/summary",
)
SLOW_PATH_TIMEOUT = 30.0
# R3 短期（§R3）：DPS 画像计算路径单列超时（settings.dps_calc_timeout，默认 30s）
DPS_CALC_PATH_HINTS: tuple[str, ...] = ("/portraits/calculate",)
_RETRYABLE_METHODS = frozenset({"GET", "HEAD"})
RETRY_BACKOFF_SEC = 0.2


def _timeout(system: str, path: str = "") -> float:
    """上游超时：慢聚合端点单独放宽（DW-01，2026-10-28）.

    `monitoring/dashboard`、成本/用量聚合需跨多表统计，并发或冷启期实测可达 4s+；
    全局 10s 在链路抖动时仍偶发 ReadError → 前端 502。仅对**只读聚合**放宽到 30s，
    其余端点保持 10s，避免把故障拖成全站等待。
    """
    base = PROXY_SYSTEMS[system]["timeout"]
    if system == "dps" and any(hint in path for hint in DPS_CALC_PATH_HINTS):
        return max(base, get_settings().dps_calc_timeout)
    if any(hint in path for hint in SLOW_PATH_HINTS):
        return max(base, SLOW_PATH_TIMEOUT)
    return base


async def _request_upstream(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
) -> httpx.Response:
    """上游请求，GET/HEAD 传输级失败重试 1 次（DW-01）.

    跨网链路抖动会让只读聚合接口偶发 ReadError/RemoteProtocolError，重试一次通常即可
    恢复；写请求不重试，避免产生重复副作用。
    """
    try:
        return await client.request(method, url, headers=headers, content=body)
    except httpx.TransportError as exc:
        if method not in _RETRYABLE_METHODS:
            raise
        logger.info(
            "proxy upstream retry",
            extra={"method": method, "url": url, "error": str(exc)},
        )
        await asyncio.sleep(RETRY_BACKOFF_SEC)
        return await client.request(method, url, headers=headers, content=body)


# 通用代理的出站目标系统（v1.9.0）：按被代理系统取对应来源常量，
# 使下游各仓的 TRUSTED_PROXY_SOURCES 白名单能够采信身份头。
# 背景：此前固定为 TARGET_SYSTEM_GENERIC（`openbase-generic-proxy`），而 OpenLLM 等
# 下游只登记各自的 `openbase-*-proxy`，导致「身份头被忽略 → 401」，聚合能力不可达。
# 安全性不变：本代理已通过 JWT/服务 Key 认证与权限校验，来源常量只表达「谁转发的」。
_TARGET_SYSTEM_BY_PROXY: dict[str, str] = {
    "openllm": TARGET_SYSTEM_LLM,
    "openrag": TARGET_SYSTEM_RAG,
    "openmemory": TARGET_SYSTEM_MEMORY,
    "dps": TARGET_SYSTEM_DPS,
}


def _target_system_of(system: str) -> str:
    """解析通用代理的出站 target_system（未知系统回落 generic）."""
    return _TARGET_SYSTEM_BY_PROXY.get(system, TARGET_SYSTEM_GENERIC)


def _inject_upstream_credentials(
    system: str,
    headers: dict[str, str],
    request: Request | None = None,
    *,
    is_service_key: bool = False,
) -> dict[str, str]:
    """按被代理系统注入上游凭据（v1.9.0；v1.2.0 DEF-04 补齐 RAG/Memory）.

    - openllm：`Authorization: Bearer <凭据>`（llm_upstream_auth=jwt 且出站身份头
      齐备 → ctx-jwt-v1（aud=openllm）；否则静态 API Key，与 llm_proxy 同规则）；
    - openrag：`X-API-Key: <rag_api_key>`（OpenRAG APIKeyMiddleware 强制鉴权）；
    - openmemory：`X-API-Key: <memory_api_key>` + 透传调用方原 JWT（双层认证；
      服务 Key 通道无原 JWT，不构造 Authorization）；
    - dps：不注入（沿用身份头 + 专段代理信任链）。

    Args:
        system: 被代理系统（PROXY_SYSTEMS 的键）。
        headers: 已装配身份头的出站头。
        request: 入站请求（用于读取原 JWT；可为 None）。
        is_service_key: 是否 ob_k_ 服务 Key 通道（该通道不透传 Authorization）。

    Returns:
        dict[str, str]: 补入凭据后的出站头（原地修改并返回）。
    """
    settings = get_settings()
    if system == "openllm":
        # GOV-MT P2 收口对齐：通用代理 openllm 腿与 llm_proxy 同口径按
        # llm_upstream_auth 模式出站——jwt 档且出站身份头齐备时签发
        # ctx-jwt-v1（aud=openllm，claims 与身份头同源），不再注入静态
        # sk- Key（OpenLLM P2-03 已吊销全部静态 Key，原实现 401 回归）；
        # 身份头缺失（匿名/服务 Key 无主体映射）回落静态 Key 并 WARN 留痕
        # （通用 /proxy 为多通道漏斗，服务 Key 监控路径不因 fail-closed 中断）；
        # api_key/shadow 档维持现状（shadow 影子观测由 llm_proxy 专属路径实现）。
        # 延迟导入：llm_proxy 依赖 openbase.modules.proxy 包，模块级导入会形成循环
        from openbase.modules.llm_proxy import (
            _issue_upstream_context_token,
            _select_llm_api_key,
            _upstream_auth_mode,
        )

        subject = str(headers.get(HEADER_USER_ID) or "").strip()
        tenant_code = str(headers.get(HEADER_TENANT_ID) or "").strip()
        auth_mode = _upstream_auth_mode()
        if auth_mode == "jwt" and subject and tenant_code:
            headers["Authorization"] = (
                f"Bearer {_issue_upstream_context_token(None, headers)}"
            )
            return headers
        if auth_mode == "jwt":
            logger.warning(
                "openllm jwt mode without subject identity; fallback to api key",
                extra={"tenant_code": tenant_code or None},
            )
        api_key = _select_llm_api_key(headers.get(HEADER_TENANT_ID), settings.llm_api_key)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
    elif system == "openrag":
        if settings.rag_api_key:
            headers["X-API-Key"] = settings.rag_api_key
    elif system == "openmemory":
        if settings.memory_api_key:
            headers["X-API-Key"] = settings.memory_api_key
        if request is not None and not is_service_key:
            token = _original_bearer_token(request)
            if token:
                headers["Authorization"] = f"Bearer {token}"
    return headers


# K03 D-V6：匿名业务写（ob_k_ 服务 Key 写路径）白名单外的 HTTP 方法
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _extract_context_token(request: Request) -> str | None:
    """提取 JWT 形态 Bearer 载荷（服务 Key/委托凭据等非 JWT 形态返回 None）."""
    authorization = request.headers.get("Authorization", "")
    if authorization.startswith("Bearer "):
        candidate = authorization.removeprefix("Bearer ").strip()
        if is_context_token(candidate):
            return candidate
    return None


def _enforce_context_token(request: Request, system: str, headers: dict[str, str]) -> None:
    """P1-02（GOV-MT ctx-jwt-v1）：上下文令牌门禁 + claims 权威出站注入.

    - 携带 ctx-jwt-v1 形态 Bearer → 验签（aud=目标系统），失败按契约抛
      401/403；成功后剥除既有出站身份头并以 claims 派生头覆盖注入；
    - 无 ctx 令牌且 ``context_token_required=true`` → 401 AUTH_MISSING_TOKEN；
    - 无 ctx 令牌且 ``allow_legacy_headers=false`` → 剥除出站身份头（收口态）；
    - 无 ctx 令牌且 ``allow_legacy_headers=true`` → 兼容期现状，身份头出现时
      WARN 留痕（不静默放行）。
    """
    settings = get_settings()
    token = _extract_context_token(request)
    if token:
        claims = verify_context_token(
            token,
            audience=CONTEXT_AUDIENCE_BY_SYSTEM.get(system, system),
            headers=request.headers,
            request_id=getattr(request.state, "request_id", None),
        )
        strip_identity_headers(headers)
        apply_context_claims_to_headers(headers, claims)
        return
    if settings.context_token_required:
        raise BaseError(ErrorCode.AUTH_MISSING_TOKEN, "missing token")
    legacy_headers_present = any(
        request.headers.get(header_name)
        for header_name, _claim_name in CONTEXT_IDENTITY_HEADERS
    )
    if not settings.allow_legacy_headers:
        strip_identity_headers(headers)
        if legacy_headers_present:
            logger.warning(
                "legacy identity headers stripped (allow_legacy_headers=false)",
                extra={"system": system, "path": request.url.path},
            )
        return
    if legacy_headers_present:
        logger.warning(
            "legacy identity headers trusted without context token (compat window)",
            extra={"system": system, "path": request.url.path},
        )


def _is_service_key_identity(identity: dict) -> bool:
    """判定 /proxy 通道认证结果是否为 ob_k_ 服务 Key.

    判据以**认证方式标记**为准（``auth_method == "service-key"``）：v1.9.2 起服务 Key
    记录带稳定 ``id``（uuid，用于按 id 吊销），此前「无主体 id」的启发式判据会把
    服务 Key 误判为用户身份 ⇒ 出站把 Key 记录 id 当 X-User-ID（D-03 回归）。
    兼容旧形态：显式凭据 dict（含 ``scope`` 且无 ``id``）仍判为服务 Key。
    """
    if not identity:
        return False
    if identity.get("auth_method") == "service-key":
        return True
    return "scope" in identity and "id" not in identity


def _resolve_service_account_subject(identity: dict) -> dict | None:
    """ob_k_ 服务 Key → 服务账号主体上下文（P2-1 §3.7 例 3 / §5.2 D-V6）.

    服务 Key 凭据（{name, scope}）命中 settings.service_account_subject_map（按 name
    精确 / name_prefix 前缀）→ 返回可装配出站身份头的服务账号主体上下文
    （X-User-ID=subject_id、X-Tenant-ID/X-Org-ID=tenant_code、X-User-Role=role）；
    未绑定/未命中 → None（出站维持仅来源标注，不构造伪主体身份头）。

    Args:
        identity: get_proxy_identity 服务 Key 凭据 dict。

    Returns:
        服务账号主体上下文 dict；无绑定返回 None。
    """
    if not _is_service_key_identity(identity):
        return None
    name = str(identity.get("name") or "")
    settings = get_settings()
    for entry in settings.parse_service_account_subject_map():
        subject_id = entry.get("subject_id")
        tenant_code = entry.get("tenant_code")
        if subject_id is None or not tenant_code:
            continue
        exact_name = entry.get("name")
        name_prefix = entry.get("name_prefix")
        matched = bool(
            (exact_name and name == str(exact_name))
            or (name_prefix and name.startswith(str(name_prefix)))
        )
        if not matched:
            continue
        return {
            "id": subject_id,
            "username": name or str(exact_name or ""),
            "subject_type": "user",
            "tenant_code": str(tenant_code),
            "org_id": str(tenant_code),
            "role": str(entry.get("role") or "viewer"),
            "permissions": [],
            "auth_method": "service-key",
        }
    return None


def _k03_exemption_active(entry: dict) -> bool:
    """C3 第二阶段 R2：到期即失效（修复 `expires_at` 此前「声明但未生效」的死字段）。

    - 无 `expires_at` → 影子期仍生效（R1 过渡段；解析期已 WARN 留痕）；
    - 非法格式 → fail-closed 视为已过期；
    - 契约见 `config/identity_exemptions.json`（R2）。
    """
    from datetime import datetime, timezone

    raw = entry.get("expires_at")
    if raw in (None, ""):
        return True
    try:
        expires = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        logger.warning("k03 bypass exemption invalid expires_at; treated as expired")
        return False
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires > datetime.now(timezone.utc)


def _k03_bypass_matches(entry: dict, *, system: str, method: str, path: str) -> bool:
    """K03 过渡豁免白名单条目匹配（system+method+path_pattern 三者命中）.

    C3 第二阶段（R2）：先判到期，**到期即不生效**（fail-closed）。
    """
    if not _k03_exemption_active(entry):
        return False
    if entry.get("system") not in (None, "*", system):
        return False
    if entry.get("method") not in (None, "*", method):
        return False
    path_pattern = entry.get("path_pattern")
    if not path_pattern or path_pattern in ("*", "/"):
        return True
    # path 形如 "chat"（路由 {path:path} 捕获相对路径），规范化为带前导 / 比对
    canonical_path = "/" + str(path).lstrip("/")
    pattern = "/" + str(path_pattern).lstrip("/")
    return (
        canonical_path == pattern
        or canonical_path.startswith(pattern)
        or canonical_path.endswith(pattern)
    )


async def _record_k03_bypass_audit(
    session: object,
    *,
    entry: dict,
    system: str,
    method: str,
    path: str,
    request_id: str | None,
) -> None:
    """白名单内匿名写放行逐条审计（action=proxy.bypass_write，detail 含 id/reason）.

    DB 不可达/不可写时降级 WARN（放行不因审计失败而阻断——过渡期语义），
    保证业务可继续而审计尽力留痕。
    """
    try:
        detail = {
            "id": entry.get("id"),
            "system": system,
            "method": method,
            "path": path,
            "reason": entry.get("reason"),
            "owner": entry.get("owner"),
            "audit": entry.get("audit"),
        }
        record = AuditLog(
            user_id=None,
            tenant_id=None,
            action="proxy.bypass_write",
            resource=system,
            resource_id=str(entry.get("id") or "")[:64] or None,
            request_id=request_id or f"req-{uuid.uuid4().hex[:12]}",
            detail=detail,
        )
        session.add(record)
        await session.commit()
        logger.info(
            "k03 bypass write audited",
            extra={"id": entry.get("id"), "system": system, "path": path},
        )
    except Exception:  # noqa: BLE001 - 审计尽力留痕，不阻断放行
        logger.warning(
            "k03 bypass audit write failed (degraded)",
            extra={"system": system, "path": path},
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            pass


@router.api_route("/{system}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(
    system: str,
    path: str,
    request: Request,
    identity: dict = Depends(get_proxy_identity),
) -> JSONResponse:
    """代理转发：JWT 优先 + 服务 Key 回退双通道认证（R-367 AC-367-2）后转发四系统原生 API.

    P2-1 T1/K01（§3.5 通用 proxy 行）：出站身份头经 ``build_outbound_headers`` 唯一
    装配——JWT 通道注入主体身份头；ob_k_ 服务 Key 通道注入 X-Proxy-Source/X-Request-Id
    （服务账号主体映射随批次 2/T5）。P2-1 T2 D-V6（K03）：ob_k_ 匿名**业务写**
    fail-closed——白名单（settings.k03_bypass_whitelist）内放行且逐条审计，
    白名单外一律 403 ``PERM_SERVICE_KEY_WRITE_DENIED``。

    支持路径参数透传；上游不可达时返回统一 SYS_502 错误包装。
    """
    if system not in PROXY_SYSTEMS:
        raise BaseError(ErrorCode.PARAM_NOT_FOUND, f"unknown proxy system: {system}")

    method = request.method
    settings = get_settings()
    is_service_key = _is_service_key_identity(identity)
    # K03 D-V6：未登记 ob_k_ 业务写 → 403 PERM_SERVICE_KEY_WRITE_DENIED
    if is_service_key and method in _WRITE_METHODS:
        bypass_entry = next(
            (
                entry
                for entry in settings.parse_k03_bypass_whitelist()
                if _k03_bypass_matches(entry, system=system, method=method, path=path)
            ),
            None,
        )
        if bypass_entry is None:
            logger.warning(
                "anonymous service-key write denied (k03)",
                extra={"system": system, "method": method, "path": path},
            )
            raise BaseError(
                ErrorCode.PERM_SERVICE_KEY_WRITE_DENIED,
                "anonymous service-key business write denied; "
                "register in k03_bypass_whitelist or migrate to sk-agent-* service account",
                detail={"system": system, "method": method, "path": path},
            )
        # 白名单内放行 + 逐条审计
        from openbase.core.db.session import get_session_factory

        async with get_session_factory()() as bypass_session:
            await _record_k03_bypass_audit(
                bypass_session,
                entry=bypass_entry,
                system=system,
                method=method,
                path=path,
                request_id=getattr(request.state, "request_id", None),
            )

    base_url = _resolve_base_url(system)
    target_url = f"{base_url.rstrip('/')}/{path}"
    headers = {
        "Content-Type": request.headers.get("Content-Type", "application/json"),
        "Accept": request.headers.get("Accept", "application/json"),
    }
    # 出站身份头唯一装配点（JWT 通道 = 主体身份；ob_k_ 通道 = 服务账号映射或仅来源标注）
    # P2-1 §3.7 例 3 / §5.2 D-V6：服务 Key 命中 service_account_subject_map → 以映射
    # 服务账号主体上下文补头；未绑定服务 Key → None（维持来源标注，不构造伪主体头）。
    if is_service_key:
        outbound_user = _resolve_service_account_subject(identity)
    else:
        outbound_user = identity
    headers = build_outbound_headers(
        request,
        outbound_user,
        target_system=_target_system_of(system),
        extra_headers=headers,
        enforce_org_alias=settings.enforce_org_alias,
    )
    # P1-02（GOV-MT ctx-jwt-v1）：上下文令牌门禁 + claims 权威头注入（可能抛 401/403）
    _enforce_context_token(request, system, headers)
    headers = _inject_upstream_credentials(
        system, headers, request, is_service_key=is_service_key
    )
    body = await request.body() if method in ("POST", "PUT", "PATCH") else None

    # C-16：上游耗时与专段观测（成功/业务错误/异常三路径共用同一结构，不新增日志点）
    upstream_start = time.perf_counter()
    try:
        async with httpx.AsyncClient(**upstream_client_kwargs(_timeout(system, path))) as client:
            upstream = await _request_upstream(
                client, method, target_url, headers, body,
            )
    except httpx.HTTPError as exc:
        unreachable = publish_upstream_response(
            request,
            system=system,
            reached=False,
            duration_ms=elapsed_ms(upstream_start),
            error=str(exc),
        ) or {}
        logger.warning(
            "proxy upstream unreachable",
            extra={"system": system, "path": path, "error": str(exc), **unreachable},
        )
        raise BaseError(ErrorCode.SYS_UPSTREAM_ERROR, f"upstream {system} unreachable") from exc

    # C-16：拿到上游响应即补记专段（含业务错误响应；摘要受 OPENBASE_CAPTURE_UPSTREAM 红线约束）
    segment = publish_upstream_response(
        request,
        system=system,
        reached=True,
        duration_ms=elapsed_ms(upstream_start),
        status_code=upstream.status_code,
        content_type=content_type_of(upstream),
        payload=getattr(upstream, "content", None),
    ) or {}

    # 上游 402（模型提供商余额不足）→ 统一包装 BIZ_MODEL_QUOTA，不暴露上游原始响应
    if upstream.status_code == 402:
        logger.info(
            "proxy upstream payment required",
            extra={"system": system, "path": path, "status": upstream.status_code, **segment},
        )
        return JSONResponse(
            status_code=402,
            content={
                "code": ErrorCode.BIZ_MODEL_QUOTA.value,
                "message": "模型服务余额不足，请联系管理员充值",
                "detail": "upstream payment required",
                "request_id": getattr(request.state, "request_id", ""),
            },
        )

    # 透传上游状态码与数据（响应体保持 JSON 透传，错误已由上游契约保证）
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"raw": upstream.text[:2000]}
    return JSONResponse(status_code=upstream.status_code, content=payload)


__version__ = "1.4.0"
