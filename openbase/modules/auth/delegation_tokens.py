"""短时效委托令牌签发（RB-DESIGN-IDENTITY-DELEGATION；P1 影子模式）.

用途：服务主体（如 RingBot voice）凭服务 Key 为「当前通话的真实主体」申请一枚
短时效 JWT，声明 ``sub=主体``、``aud=openbase-llm-proxy``、``scope=llm:chat``、
``act.sub=执行服务``。llm-proxy 校验签名/aud/scope/act 后按 claims 派生上游
身份头；影子模式只记录预期改写结果，不改变实际转发身份。

安全边界：
- 仅服务 Key（``X-API-Key`` / ``Bearer ob_k_*``）可申请，且 Key 的 scope 必须
  覆盖目标租户与 ``llm`` 系统；
- 令牌复用统一签发器 ``create_access_token``（同一签名密钥），TTL 60～300s；
- 不新增信任请求头、不放宽入站身份头门禁。
"""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from openbase.core.db.session import get_db
from openbase.core.errors import BaseError, ErrorCode
from openbase.core.models import AuditLog
from openbase.modules.auth.jwt import create_access_token
from openbase.modules.auth.service_keys import ServiceKeyService, scope_allows
from openbase.settings import get_settings

logger = logging.getLogger("openbase.auth.delegation")

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# 委托令牌的收窄口径（与设计文档 §5.3 / P3 一致）；来源标识字面量以
# protocol_headers.constants 为唯一发布源（T1-6 静态扫描：0 处第二写法）
from openbase.modules.protocol_headers.constants import (  # noqa: E402
    PROXY_SOURCE_DPS,
    PROXY_SOURCE_LLM,
    PROXY_SOURCE_MEMORY,
    PROXY_SOURCE_RAG,
)

DELEGATION_AUDIENCE_LLM = PROXY_SOURCE_LLM
DELEGATION_AUDIENCE_MEMORY = PROXY_SOURCE_MEMORY
DELEGATION_AUDIENCE_DPS = PROXY_SOURCE_DPS
DELEGATION_AUDIENCE_RAG = PROXY_SOURCE_RAG
DELEGATION_AUDIENCES = frozenset(
    {
        DELEGATION_AUDIENCE_LLM,
        DELEGATION_AUDIENCE_MEMORY,
        DELEGATION_AUDIENCE_DPS,
        DELEGATION_AUDIENCE_RAG,
    }
)
# 兼容既有调用：默认仍为 LLM 对话代理。
DELEGATION_AUDIENCE = DELEGATION_AUDIENCE_LLM

DELEGATION_SCOPE_LLM = "llm:chat"
DELEGATION_SCOPE_MEMORY_READ = "memory:read"
DELEGATION_SCOPE_MEMORY_WRITE = "memory:write"
DELEGATION_SCOPE_PROFILE_READ = "profile:read"
DELEGATION_SCOPE_RAG_QUERY = "rag:query"
DELEGATION_SCOPE = DELEGATION_SCOPE_LLM
DELEGATION_ALLOWED_SCOPES = frozenset(
    {
        DELEGATION_SCOPE_LLM,
        DELEGATION_SCOPE_MEMORY_READ,
        DELEGATION_SCOPE_MEMORY_WRITE,
        DELEGATION_SCOPE_PROFILE_READ,
        DELEGATION_SCOPE_RAG_QUERY,
    }
)
# audience 与 scope 的绑定：防止签发“aud 与能力不匹配”的令牌。
DELEGATION_AUDIENCE_SCOPES: dict[str, frozenset[str]] = {
    DELEGATION_AUDIENCE_LLM: frozenset({DELEGATION_SCOPE_LLM}),
    DELEGATION_AUDIENCE_MEMORY: frozenset(
        {DELEGATION_SCOPE_MEMORY_READ, DELEGATION_SCOPE_MEMORY_WRITE}
    ),
    DELEGATION_AUDIENCE_DPS: frozenset({DELEGATION_SCOPE_PROFILE_READ}),
    DELEGATION_AUDIENCE_RAG: frozenset({DELEGATION_SCOPE_RAG_QUERY}),
}
# scope 对应的服务 Key 系统域（用于签发前的 Key scope 校验）。
DELEGATION_SCOPE_SYSTEMS: dict[str, str] = {
    DELEGATION_SCOPE_LLM: "llm",
    DELEGATION_SCOPE_MEMORY_READ: "memory",
    DELEGATION_SCOPE_MEMORY_WRITE: "memory",
    DELEGATION_SCOPE_PROFILE_READ: "dps",
    DELEGATION_SCOPE_RAG_QUERY: "rag",
}
# 委托角色固定为终端用户：即使令牌被误用于其他代理路由也不具备管理权限。
DELEGATION_ROLE = "delegated_end_user"

TTL_MIN_SECONDS = 60
TTL_MAX_SECONDS = 300
TTL_DEFAULT_SECONDS = 120

SUBJECT_PATTERN = re.compile(r"^[A-Za-z0-9._:@-]{1,64}$")

# 幂等窗口（同服务 Key + 主体 + 通话会话，10s 内复用同一令牌）
_IDEMPOTENCY_WINDOW_SECONDS = 10
_IDEMPOTENCY_MAX_ENTRIES = 10_000
_idempotency_cache: dict[tuple[str, str, str], tuple[str, str, float]] = {}
_idempotency_lock = threading.Lock()


class DelegateTokenRequest(BaseModel):
    """委托令牌申请体（设计文档 §5.2）."""

    subject: str
    audience: str = DELEGATION_AUDIENCE
    scopes: list[str] = [DELEGATION_SCOPE]
    ttl_seconds: int = TTL_DEFAULT_SECONDS
    call_session_id: str | None = None


class DelegateTokenResponse(BaseModel):
    """委托令牌响应."""

    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    subject: str
    jti: str
    aud: str


def is_delegation_payload(payload: dict[str, Any] | None) -> bool:
    """判断 JWT payload 是否为委托令牌形态（携带 act 执行主体块）."""
    return isinstance(payload, dict) and isinstance(payload.get("act"), dict)


def delegation_scope_allows(payload: dict[str, Any], scope: str) -> bool:
    """校验委托令牌 scope 是否包含指定权限（scope 为列表或字符串）."""
    raw = payload.get("scope")
    if isinstance(raw, str):
        return raw == scope
    return isinstance(raw, (list, tuple)) and scope in [str(item) for item in raw]


def delegated_user_context(payload: dict[str, Any]) -> dict[str, Any]:
    """把已验签的委托 claims 转为统一主体上下文（供 llm-proxy 装配出站头）.

    约定：``id/subject_type=agent`` 使 ``build_outbound_headers`` 写入
    ``X-Agent-Id=act.sub``；``delegated`` 块承载有效主体（``sub``）与租户。
    """
    act = payload.get("act") or {}
    actor = str(act.get("sub") or "").strip()
    tenant_code = str(payload.get("tenant_code") or "").strip() or None
    subject = str(payload.get("sub") or "")
    return {
        "id": actor,
        "username": actor,
        "tenant_id": tenant_code,
        "tenant_code": tenant_code,
        "org_id": tenant_code,
        "subject_type": "agent",
        "role": DELEGATION_ROLE,
        "permissions": [],
        "auth_method": "delegated-jwt",
        "delegated": {
            "subject_id": subject,
            "subject_type": "user",
            "tenant_code": tenant_code,
            "role": DELEGATION_ROLE,
        },
        # 仅供 llm-proxy 影子模式与审计引用，不参与出站头装配。
        "delegation": {
            "aud": payload.get("aud"),
            "scope": payload.get("scope"),
            "act": {"sub": actor, "uid": act.get("uid")},
            "jti": payload.get("jti"),
            "subject": subject,
            "call_session_id": payload.get("call_session_id"),
        },
    }


def _authenticate_service_key(request: Request) -> str:
    """提取服务凭据（仅接受服务 Key，不接受用户 JWT）."""
    raw = request.headers.get("X-API-Key")
    if not raw:
        authorization = request.headers.get("Authorization", "")
        if authorization.startswith("Bearer "):
            candidate = authorization.removeprefix("Bearer ").strip()
            # JWT / agent 密钥不属于服务 Key 通道
            if candidate and not candidate.startswith("jwt.") and not candidate.startswith("sk-agent-"):
                raw = candidate
    if not raw:
        raise BaseError(ErrorCode.AUTH_API_KEY_INVALID, "missing api key")
    return raw


async def _load_credential(request: Request, session: AsyncSession) -> dict[str, Any]:
    """读取并校验服务 Key 凭据（存在性/吊销/过期）."""
    raw = _authenticate_service_key(request)
    credential = await ServiceKeyService.lookup(session, raw)
    if credential is None:
        raise BaseError(ErrorCode.AUTH_API_KEY_INVALID, "invalid api key")
    return credential


def _resolve_tenant(credential: dict[str, Any], request: Request) -> str:
    """解析委托租户：Key 归属租户优先，其次受 Key scope 约束的显式租户."""
    key_tenant = str(credential.get("tenant_code") or "").strip()
    if key_tenant:
        return key_tenant
    scope_tenants = (credential.get("scope") or {}).get("tenants") or ["*"]
    if "*" in scope_tenants:
        header_tenant = str(request.headers.get("X-Tenant-ID") or "").strip()
        if header_tenant:
            return header_tenant
        default_tenant = str(get_settings().default_tenant_code or "").strip()
        if default_tenant:
            return default_tenant
        raise BaseError(
            ErrorCode.PERM_API_KEY_SCOPE,
            "tenant required for delegation",
            detail={"reason": "tenant_required"},
        )
    if len(scope_tenants) == 1:
        return str(scope_tenants[0])
    raise BaseError(
        ErrorCode.PERM_API_KEY_SCOPE,
        "tenant required for delegation",
        detail={"reason": "tenant_ambiguous", "tenants": list(scope_tenants)},
    )


def _validate_request(req: DelegateTokenRequest) -> None:
    """校验申请参数（subject/audience/scopes/ttl）."""
    if not SUBJECT_PATTERN.fullmatch(req.subject or ""):
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            "invalid delegation subject",
            detail={"pattern": SUBJECT_PATTERN.pattern},
        )
    if req.audience not in DELEGATION_AUDIENCES:
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            "invalid delegation audience",
            detail={"allowed": sorted(DELEGATION_AUDIENCES)},
        )
    scopes = [str(scope) for scope in (req.scopes or [])]
    allowed_scopes = DELEGATION_AUDIENCE_SCOPES.get(req.audience, frozenset())
    if not scopes or any(scope not in allowed_scopes for scope in scopes):
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            "invalid delegation scopes",
            detail={
                "audience": req.audience,
                "allowed": sorted(allowed_scopes),
            },
        )
    if req.ttl_seconds < TTL_MIN_SECONDS or req.ttl_seconds > TTL_MAX_SECONDS:
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            "invalid delegation ttl_seconds",
            detail={"min": TTL_MIN_SECONDS, "max": TTL_MAX_SECONDS},
        )


def _cache_key(
    credential: dict[str, Any], req: DelegateTokenRequest
) -> tuple[str, str, str, str, tuple[str, ...]] | None:
    """幂等键；未提供通话会话时不启用幂等复用.

    同时纳入 audience 与 scopes：同一通话会按能力申请多枚令牌，
    不能因 session 相同而复用错误的 audience/scope。
    """
    if not req.call_session_id:
        return None
    return (
        str(credential.get("id") or ""),
        req.subject,
        req.call_session_id,
        req.audience,
        tuple(sorted(str(scope) for scope in (req.scopes or []))),
    )


def _cached_token(
    key: tuple[str, str, str, str, tuple[str, ...]],
) -> tuple[str, str, int] | None:
    """读取幂等窗口内仍有效的令牌."""
    now = time.time()
    with _idempotency_lock:
        entry = _idempotency_cache.get(key)
        if entry is None:
            return None
        token, jti, expires_at = entry
        if expires_at <= now:
            _idempotency_cache.pop(key, None)
            return None
        return token, jti, int(expires_at - now)


def _remember_token(
    key: tuple[str, str, str, str, tuple[str, ...]], token: str, jti: str
) -> None:
    """记录幂等令牌（仅短窗口，避免内存增长）."""
    now = time.time()
    with _idempotency_lock:
        if len(_idempotency_cache) >= _IDEMPOTENCY_MAX_ENTRIES:
            expired = [k for k, v in _idempotency_cache.items() if v[2] <= now]
            for item in expired:
                _idempotency_cache.pop(item, None)
            if len(_idempotency_cache) >= _IDEMPOTENCY_MAX_ENTRIES:
                _idempotency_cache.clear()
        _idempotency_cache[key] = (
            token,
            jti,
            now + min(_IDEMPOTENCY_WINDOW_SECONDS, TTL_MIN_SECONDS),
        )


def reset_idempotency_cache() -> None:
    """测试用：清空幂等缓存."""
    with _idempotency_lock:
        _idempotency_cache.clear()


async def _write_audit(
    session: AsyncSession,
    *,
    credential: dict[str, Any],
    req: DelegateTokenRequest,
    tenant_code: str,
    jti: str,
    request: Request,
) -> None:
    """写委托签发审计（尽力而为；失败不阻断签发）."""
    request_id = getattr(request.state, "request_id", None) or f"req-{uuid.uuid4().hex[:12]}"
    record = AuditLog(
        user_id=None,
        tenant_id=None,
        action="auth.delegation.issue",
        resource="delegation",
        resource_id=jti,
        request_id=str(request_id),
        detail={
            "issuer": {
                "service_key_id": credential.get("id"),
                "name": credential.get("name"),
            },
            "act": {
                "sub": credential.get("name") or credential.get("id"),
                "uid": credential.get("created_by"),
            },
            "subject": req.subject,
            "aud": req.audience,
            "scope": list(req.scopes),
            "tenant_code": tenant_code,
            "call_session_id": req.call_session_id,
            "jti": jti,
        },
    )
    try:
        session.add(record)
        await session.commit()
    except Exception as exc:  # noqa: BLE001 - 审计失败不阻断委托签发
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - rollback 失败仅记录
            pass
        logger.warning(
            "delegation audit persist failed",
            extra={"jti": jti, "error": str(exc) or exc.__class__.__name__},
        )


@router.post("/delegate", response_model=DelegateTokenResponse)
async def issue_delegate_token(
    req: DelegateTokenRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> DelegateTokenResponse:
    """申请短时效委托令牌（服务 Key 鉴权）.

    校验顺序：服务 Key → 租户（Key 归属/scope）→ 参数 → 幂等复用 → 签发 + 审计。
    """
    credential = await _load_credential(request, session)
    tenant_code = _resolve_tenant(credential, request)
    _validate_request(req)
    required_systems = sorted(
        {DELEGATION_SCOPE_SYSTEMS[str(scope)] for scope in req.scopes}
    )
    for system in required_systems:
        if not scope_allows(credential.get("scope"), system, tenant_code):
            raise BaseError(
                ErrorCode.PERM_API_KEY_SCOPE,
                "api key scope mismatch",
                detail={
                    "reason": f"{system}_scope_required",
                    "required_systems": required_systems,
                },
            )

    cache_key = _cache_key(credential, req)
    if cache_key is not None:
        cached = _cached_token(cache_key)
        if cached is not None:
            token, jti, remaining = cached
            return DelegateTokenResponse(
                access_token=token,
                expires_in=remaining,
                subject=req.subject,
                jti=jti,
                aud=req.audience,
            )

    settings = get_settings()
    actor = str(credential.get("name") or credential.get("id") or "")
    # act.uid = 服务 Key 归属主体（授权人）。下游 M1 身份面（如 DPS 仅消费
    # X-User-ID）据此按服务主体授权，同时保留 sub 作为委托数据主体。
    actor_uid = credential.get("created_by")
    act_claim: dict[str, Any] = {"sub": actor}
    if actor_uid is not None:
        act_claim["uid"] = actor_uid
    jti = f"d-{uuid.uuid4().hex[:16]}"
    token = create_access_token(
        subject=req.subject,
        username="",
        tenant_code=tenant_code,
        subject_type="user",
        extra={
            "aud": req.audience,
            "scope": list(req.scopes),
            "act": act_claim,
            "jti": jti,
            "role": DELEGATION_ROLE,
            "iss": settings.jwt_issuer or "openbase-auth",
            "call_session_id": req.call_session_id,
        },
        ttl_seconds=req.ttl_seconds,
    )
    if cache_key is not None:
        _remember_token(cache_key, token, jti)
    await _write_audit(
        session,
        credential=credential,
        req=req,
        tenant_code=tenant_code,
        jti=jti,
        request=request,
    )
    logger.info(
        "delegation token issued",
        extra={
            "jti": jti,
            "act": actor,
            "subject": req.subject,
            "tenant_code": tenant_code,
            "call_session_id": req.call_session_id,
            "ttl_seconds": req.ttl_seconds,
        },
    )
    return DelegateTokenResponse(
        access_token=token,
        expires_in=req.ttl_seconds,
        subject=req.subject,
        jti=jti,
        aud=req.audience,
    )


__all__ = [
    "DELEGATION_ALLOWED_SCOPES",
    "DELEGATION_AUDIENCE",
    "DELEGATION_AUDIENCE_DPS",
    "DELEGATION_AUDIENCE_LLM",
    "DELEGATION_AUDIENCE_MEMORY",
    "DELEGATION_AUDIENCE_RAG",
    "DELEGATION_AUDIENCES",
    "DELEGATION_ROLE",
    "DELEGATION_SCOPE",
    "DELEGATION_SCOPE_LLM",
    "DELEGATION_SCOPE_MEMORY_READ",
    "DELEGATION_SCOPE_MEMORY_WRITE",
    "DELEGATION_SCOPE_PROFILE_READ",
    "DELEGATION_SCOPE_RAG_QUERY",
    "delegated_user_context",
    "delegation_scope_allows",
    "is_delegation_payload",
    "reset_idempotency_cache",
    "router",
]
