"""通用依赖注入：get_db / get_current_user / get_current_tenant / AuthMiddleware."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from openbase.core.db.session import get_db
from openbase.core.errors import BaseError, ErrorCode

logger = logging.getLogger("openbase.auth")

__all__ = [
    "get_db",
    "get_current_user",
    "get_current_tenant",
    "get_identity_context",
    "require_api_key",
    "get_proxy_identity",
    "AuthMiddleware",
]


def _mark_identity_headers_ignored(request: Request) -> None:
    """审计标注 identity_headers_ignored（请求对象无 state 时静默跳过）."""
    state = getattr(request, "state", None)
    if state is None:
        return
    try:
        state.identity_headers_ignored = True
    except Exception:  # noqa: BLE001 - 标注尽力而为
        pass


def _annotate_degraded_verify(request: Request, verification_module: Any) -> None:
    """把「DB 降级放行」留痕标注到 request.state（B4 审计标注通道）.

    verify_principal 无 Request 句柄，故经 ContextVar 承载留痕；此处读取并清除后
    标注到 request.state，供审计中间件/排查读取（尽力而为，不阻断认证）。环境门控
    （2026-10-09）后，本通道同时承载显式白名单放行与非生产/策略兼容放行（reason 区分），
    确保任何非静默放行均可被审计追溯。
    """
    try:
        trace = verification_module.consume_degraded_verify_trace()
    except Exception:  # noqa: BLE001 - 留痕读取失败不阻断认证
        logger.debug("degraded verify trace read skipped", exc_info=True)
        return
    if trace is None:
        return
    try:
        request.state.principal_db_degraded_verify = trace
    except Exception:  # noqa: BLE001 - 标注尽力而为
        logger.debug("degraded verify annotation skipped", exc_info=True)


def _attach_audit_identity(request: Request, user_ctx: dict) -> None:
    """认证解析完成后写入 request.state.identity（P2-1 §8.2/§8.3，批次 2/T5）.

    AuditMiddleware._record 读取该 state 并入审计记录 extra.identity；出站装配
    （build_outbound_headers）会以出口来源覆盖 proxy_source，本处仅覆盖普通端点
    （含 sk-agent 直连端点）的入站链路审计主体面。
    """
    if not isinstance(user_ctx, dict):
        return
    try:
        from openbase.modules.protocol_headers.identity_audit import (
            attach_outbound_identity,
        )

        attach_outbound_identity(request, user_ctx, proxy_source=None)
    except Exception:  # noqa: BLE001 - 审计附加尽力而为，不阻断认证
        logger.debug("attach audit identity skipped", exc_info=True)


class AuthMiddleware(BaseHTTPMiddleware):
    """统一鉴权中间件：管理接口必须携带有效 JWT（SR-001）.

    白名单路径（公开）：/health、/audit/health、/docs、/openapi.json、
    /redoc、/api/v1/auth/login、/api/v1/auth/refresh、/observability/status、
    /.well-known（E1-5A JWKS）、/api/v1/auth/introspect|revocations（端点层服务 Key 鉴权）。
    其余路径均要求 Authorization: Bearer <token>，无效时返回统一 401 错误格式。
    """

    PUBLIC_PREFIXES = (
        "/health",
        "/audit/health",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        # OB-AUTH-OIDC：OIDC 授权码流程端点公开（回调后签发统一 JWT）
        "/api/v1/auth/oidc",
        "/observability/status",
        # MCP：服务发现公开；工具调用由 MCP 层 API Key 鉴权（豁免 JWT）
        "/mcp/server/info",
        "/mcp/tools",
        # v1.4.1 R-367 AC-367-2：/proxy 通道由端点层做 JWT 优先 + 服务 Key 回退双通道认证
        "/api/v1/proxy",
        # E1-5A：JWKS 发布公开（签名公钥本即公开信息）
        "/.well-known",
        # E1-5A：内省/吊销增量由端点层做服务 Key 鉴权（同 /proxy 双通道范式）
        "/api/v1/auth/introspect",
        "/api/v1/auth/revocations",
        # RB-DESIGN-IDENTITY-DELEGATION：委托令牌签发由端点层做服务 Key 鉴权
        "/api/v1/auth/delegate",
    )

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        path = request.url.path
        if self._is_public_path(path):
            return await call_next(request)

        # P2-1 T3（K02 OpenBase 试点，D-V5）：非公开路径认证前先做入站身份头来源校验
        # （strip/enforce 两段式，settings 开关；默认过渡期仅不采信 + WARN 审计标注）。
        gate_response = self._inbound_identity_header_gate(request)
        if gate_response is not None:
            return gate_response

        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return self._unauthorized(request, "missing bearer token")

        from openbase.modules.auth.jwt import decode_access_token

        token = authorization.removeprefix("Bearer ").strip()
        # U1 T1（RA-01/OB-1）：sk-agent-* 为 agent 主体凭据（无 JWT 面）。中间件放行，
        # 由端点依赖 get_current_user 的 agent 校验器完成认证（fail-closed：无效即 401）。
        if token.startswith("sk-agent-"):
            return await call_next(request)
        payload = decode_access_token(token)
        if payload is None or payload.get("sub") is None:
            return self._unauthorized(request, "invalid or expired token")

        # 委托令牌（RB-DESIGN-IDENTITY-DELEGATION）：sub 为外部主体（如手机号），
        # 不对应本域 users 行；令牌由 /auth/delegate 以服务 Key 签发，目标代理按
        # aud/scope/act 复核。此处跳过本域主体验证，普通令牌路径不变。
        if isinstance(payload.get("act"), dict):
            return await call_next(request)

        # U1 T3（K04，方案 a）：中间件与依赖层共用同一主体验证器 verify_principal，
        # 每请求校验主体状态（默认生效）+ token 版本（enforce_token_version 开关，
        # 默认关，两段式发布第二段开启），消除「仅验签不验状态」路径（设计草案 §5.1）。
        try:
            await self._verify_request_principal(request, payload)
        except BaseError as exc:
            return self._error_response(request, exc)

        # 中间件不修改用户上下文（依赖层负责用户信息），此处仅做门禁
        return await call_next(request)

    @classmethod
    def _is_public_path(cls, path: str) -> bool:
        """白名单路径判定（E1-4/R14：按路径段匹配，禁止裸前缀误放行）.

        ``/health`` 只放行 ``/health`` 与 ``/health/...``，不会误放行
        ``/healthcheck-admin`` 之类的相似前缀路径。
        """
        for prefix in cls.PUBLIC_PREFIXES:
            if path == prefix or path.startswith(f"{prefix}/"):
                return True
        return False

    async def _verify_request_principal(
        self, request: Request, payload: dict
    ) -> None:
        """以请求级短会话执行共享主体验证（主体验证器共用，避免依赖层双读）.

        OIDC 直签/外域主体（sub 非数字）由本方法提前返回；DB 不可达的裁定由
        verify_principal 内部完成（生产默认 fail-closed 拒绝；非生产兼容放行；
        显式白名单则放行并留痕）。
        """
        subject_text = str(payload.get("sub") or "")
        if not subject_text.isdigit():
            return
        from openbase.core.db.session import get_session_factory
        from openbase.modules.identity import verification as principal_verification

        request_id = getattr(request.state, "request_id", None)
        session_factory = get_session_factory()
        async with session_factory() as session:
            snapshot = await principal_verification.verify_principal(
                session,
                payload,
                request_id=request_id,
                request_method=request.method,
            )
        _annotate_degraded_verify(request, principal_verification)
        # v1.4.11 性能：标注已完成门禁的主体，供 get_current_user 复用，
        # 避免同一请求内重复读库（Redis 不可用时快照缓存失效，双读即双倍 RTT）。
        request.state.verified_principal_subject = subject_text
        if snapshot is not None:
            request.state.verified_principal = snapshot

    def _inbound_identity_header_gate(self, request: Request) -> Response | None:
        """入站身份头来源门禁（P2-1 §3.4/§5.4，D-V5 试点）.

        - 无身份头 → None（继续自身认证，self_auth）；
        - X-Proxy-Source ∈ 白名单且带身份头 → None（受信编排透传，trusted）；
        - 非受信 + 带身份头：
          * enforce_inbound_identity_headers=True → 403
            ``PERM_UNTRUSTED_IDENTITY_HEADER``（门禁后强校验）；
          * strip_inbound_identity_headers=True → 物理剥除后继续自身认证；
          * 过渡期（默认）→ 仅标注 ``request.state.identity_headers_ignored`` + WARN。
        """
        from openbase.modules.protocol_headers import (
            InboundClassification,
            classify_inbound,
            inbound_identity_headers_present,
            strip_untrusted_identity_headers,
        )
        from openbase.settings import get_settings

        settings = get_settings()
        whitelist = settings.trusted_proxy_sources_list
        if not inbound_identity_headers_present(request):
            return None
        classification = classify_inbound(
            request, whitelist, enforce=settings.enforce_inbound_identity_headers
        )
        if classification in (
            InboundClassification.SELF_AUTH,
            InboundClassification.TRUSTED,
        ):
            return None
        if classification == InboundClassification.FORBIDDEN:
            proxy_source = request.headers.get("X-Proxy-Source")
            identity_headers = [
                header_name
                for header_name in (
                    "X-User-ID",
                    "X-Tenant-Id",
                    "X-Org-ID",
                    "X-User-Role",
                    "X-Agent-Id",
                    "X-On-Behalf-Of",
                )
                if request.headers.get(header_name)
            ]
            exc = BaseError(
                ErrorCode.PERM_UNTRUSTED_IDENTITY_HEADER,
                "identity headers from untrusted source",
                detail={
                    "proxy_source": proxy_source,
                    "headers": identity_headers,
                },
            )
            return self._error_response(request, exc)
        # IGNORED（过渡期/剥离期）：不采信 + 审计标注
        request.state.identity_headers_ignored = True
        logger.warning(
            "inbound identity headers ignored (untrusted source)",
            extra={
                "proxy_source": request.headers.get("X-Proxy-Source"),
                "path": request.url.path,
            },
        )
        if settings.strip_inbound_identity_headers:
            scope_headers = request.scope.get("headers") or []
            request.scope["headers"] = strip_untrusted_identity_headers(scope_headers)
        return None

    @staticmethod
    def _error_response(request: Request, exc: BaseError) -> JSONResponse:
        """统一错误响应（{code, message, detail, request_id}，与异常处理器同构）.

        同时标注 ``request.state.error_code``（C-15：响应观测的 ``resp_error_code``
        来源——中间件直接构造的响应不经统一异常处理器，故在此补标）。
        """
        request.state.error_code = exc.code.value
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": exc.code.value,
                "message": exc.message,
                "detail": exc.detail,
                "request_id": f"req-{uuid.uuid4().hex[:12]}",
            },
        )

    @staticmethod
    def _unauthorized(request: Request, message: str) -> JSONResponse:
        request.state.error_code = ErrorCode.AUTH_UNAUTHORIZED.value
        return JSONResponse(
            status_code=401,
            content={
                "code": ErrorCode.AUTH_UNAUTHORIZED.value,
                "message": message,
                "detail": None,
                "request_id": f"req-{uuid.uuid4().hex[:12]}",
            },
        )


async def get_current_user(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> dict:
    """FastAPI 依赖：解析当前登录用户.

    从请求头 Authorization: Bearer <token> 解析 JWT，加载用户信息。
    未认证或 Token 无效时抛出 AUTH_401。

    Returns:
        dict: 当前用户信息（id/username/tenant_id 等）。
    """
    from openbase.modules.auth.jwt import decode_access_token

    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        raise BaseError(ErrorCode.AUTH_UNAUTHORIZED, "missing bearer token")

    token = authorization.removeprefix("Bearer ").strip()
    # U1 T1（RA-01/OB-1）：agent 主体无 JWT 面，凭据为 sk-agent-* 密钥。
    # 走 agent 密钥校验器（DB 校验 key_hash/状态/域；无效或吊销 → 401/403 BaseError）。
    if token.startswith("sk-agent-"):
        from openbase.modules.identity.agent_keys import resolve_agent_principal

        principal = await resolve_agent_principal(session, token)
        _attach_audit_identity(request, principal)
        from openbase.modules.identity.tenant_guard import ensure_tenant_bound

        await ensure_tenant_bound(principal, request, channel="sk-agent")
        return principal
    payload = decode_access_token(token)
    if payload is None:
        raise BaseError(ErrorCode.AUTH_TOKEN_INVALID, "invalid or expired token")
    # 委托令牌（RB-DESIGN-IDENTITY-DELEGATION）仅供 llm-proxy 对话端点消费；
    # 其他端点一律 403，避免 sub 被当作本域主体使用。
    if isinstance(payload.get("act"), dict):
        raise BaseError(
            ErrorCode.PERM_FORBIDDEN,
            "delegation token is not allowed for this endpoint",
        )

    user_id = payload.get("sub")
    if user_id is None:
        raise BaseError(ErrorCode.AUTH_TOKEN_INVALID, "token missing subject")

    # U1 T3（K04，方案 a）：依赖层与中间件共用同一主体验证器 verify_principal——
    # 每请求校验主体状态（默认生效）+ token 版本（enforce_token_version 开关默认关）。
    # 消灭「仅验签不验状态」路径：仅验签通过的 JWT 不再直接进入端点（草案 §5.1/§11 T3-6）。
    from openbase.modules.identity import verification as principal_verification

    # v1.4.11 性能：AuthMiddleware 已对同一 token 的同一主体执行过门禁（存在则状态/版本
    # 均校验通过或因降级策略放行），请求内不再重复读库；未经过中间件的路径
    # （如 PUBLIC_PREFIXES 中的 /proxy）仍在此处执行完整校验。
    if getattr(request.state, "verified_principal_subject", None) != str(user_id):
        await principal_verification.verify_principal(
            session,
            payload,
            request_id=getattr(request.state, "request_id", None),
            request_method=request.method,
        )
        _annotate_degraded_verify(request, principal_verification)

    # 用户信息以 payload 中精简字段返回，详细查询由 auth 模块服务提供
    # permissions 透传（含 "*" 通配），供 require_permission 直接校验
    # v1.4.6（OB-AUTH-OIDC）：OIDC sub 为非数字字符串（IdP 侧主体），保留原值，
    # 仅对本地账号（数字 id）做 int 转换，避免 ValueError
    try:
        user_int_id = int(user_id)
    except (TypeError, ValueError):
        user_int_id = None
    # U1 T4（草案 §7.3）：返回主体上下文（sub_type/tenant_code/role/委托块），
    # 委托令牌含 on_behalf_of——主体验证器已在返回快照后完成逐跳重校验（403 拦截）。
    from openbase.modules.identity.delegation import normalize_on_behalf_of

    delegated = None
    try:
        delegated = normalize_on_behalf_of(payload.get("on_behalf_of"))
    except BaseError:
        # 结构畸形已在 verify_principal（逐跳重校验）拦截，此处兜底置 None
        delegated = None
    user_context = {
        "id": user_int_id if user_int_id is not None else str(user_id),
        "username": payload.get("username", ""),
        "tenant_id": payload.get("tenant_id"),
        "tenant_code": payload.get("tenant_code"),
        "org_id": payload.get("org_id"),
        "subject_type": payload.get("sub_type", "user"),
        "role": payload.get("role"),
        "permissions": payload.get("permissions") or [],
        "auth_method": "jwt",
        "on_behalf_of": delegated,
        "delegated": (
            {
                "subject_id": delegated["subject_id"],
                "subject_type": delegated["subject_type"],
                "tenant_code": delegated["tenant_code"],
                "role": delegated["role"],
            }
            if delegated is not None
            else None
        ),
    }
    _attach_audit_identity(request, user_context)
    from openbase.modules.identity.tenant_guard import ensure_tenant_bound

    await ensure_tenant_bound(user_context, request, channel="jwt")
    return user_context


def require_delegated_scope(*, scope: str, audience: str):
    """FastAPI 依赖工厂：允许指定 aud+scope 的委托令牌，否则回退用户 JWT.

    P3：仅对显式声明的代理端点开放（memory/profile/rag），其余端点仍由
    ``get_current_user`` 拒绝委托令牌，保持最小权限。
    """

    async def delegated_or_user(
        request: Request,
        session: AsyncSession = Depends(get_db),
    ) -> dict:
        from openbase.modules.auth.delegation_tokens import (
            delegated_user_context,
            delegation_scope_allows,
            is_delegation_payload,
        )
        from openbase.modules.auth.jwt import decode_access_token

        authorization = request.headers.get("Authorization", "")
        payload = (
            decode_access_token(authorization.removeprefix("Bearer ").strip())
            if authorization.startswith("Bearer ")
            else None
        )
        if not is_delegation_payload(payload):
            return await get_current_user(request, session)
        if str(payload.get("aud") or "") != audience:
            raise BaseError(
                ErrorCode.PERM_FORBIDDEN,
                "delegation audience mismatch",
            )
        if not delegation_scope_allows(payload, scope):
            raise BaseError(
                ErrorCode.PERM_FORBIDDEN,
                "delegation scope insufficient",
            )
        user_context = delegated_user_context(payload)
        _attach_audit_identity(request, user_context)
        from openbase.modules.identity.tenant_guard import ensure_tenant_bound

        await ensure_tenant_bound(user_context, request, channel="delegated-jwt")
        return user_context

    return delegated_or_user


async def get_current_tenant(request: Request) -> str | None:
    """FastAPI 依赖：解析当前租户上下文.

    P2-1 T3（K02 OpenBase 试点收口，§3.4/§5.4）：入站 X-Tenant-Id 头**仅在受信来源
    （X-Proxy-Source ∈ settings.trusted_proxy_sources）时优先采纳**；否则以 JWT/上下文
    为准（客户端自带头不再无校验覆盖 JWT，D-V5 试点）。非受信来源带头 → 标注
    ``request.state.identity_headers_ignored`` 供审计。

    Returns:
        租户编码（Schema 名）；未指定返回 None。
    """
    from openbase.modules.protocol_headers import (
        assert_trusted_source,
        trusted_source_of,
    )
    from openbase.settings import get_settings

    settings = get_settings()
    header = request.headers.get("X-Tenant-Id")
    source = trusted_source_of(request)
    source_trusted = assert_trusted_source(source, settings.trusted_proxy_sources_list)
    if header and source_trusted:
        return header
    if header and not source_trusted:
        # 非受信来源：不采信客户端自带头（审计标注 identity_headers_ignored）
        _mark_identity_headers_ignored(request)

    authorization = request.headers.get("Authorization", "")
    if authorization.startswith("Bearer "):
        from openbase.modules.auth.jwt import decode_access_token

        payload = decode_access_token(authorization.removeprefix("Bearer ").strip())
        if payload and (payload.get("tenant_code") or payload.get("tenant_id")):
            return str(payload.get("tenant_code") or payload["tenant_id"])
    return None


# ---- v1.4.1 四维身份上下文（R-369，对齐完整方案 2.9/2.11） ----

@dataclass
class IdentityContext:
    """四维身份上下文：用户/租户/团队/智能体.

    Attributes:
        user_id: 用户 ID（X-User-Id 或 JWT sub）。
        tenant_id: 租户（X-Tenant-Id）。
        team_id: 团队（X-Team-Id，可选）。
        agent_id: 智能体（X-Agent-Id，可选）。
    """

    user_id: int | None = None
    tenant_id: str | None = None
    team_id: str | None = None
    agent_id: str | None = None


def get_identity_context(request: Request) -> IdentityContext:
    """解析四维身份上下文（P2-1 T3 试点收口后）.

    来源优先级（§3.2/§3.4/§5.4）：
    - 入站 X-User-Id/X-Tenant-Id/X-Team-Id/X-Agent-Id **仅在受信来源携带时采纳**
      （X-Proxy-Source ∈ settings.trusted_proxy_sources；trusted 透传语义）；
    - 其余情况 JWT payload 回退（user_id/tenant_id）；
    - 非受信来源带头 → 忽略头 + 标注 ``request.state.identity_headers_ignored``（审计）。
    """
    from openbase.modules.protocol_headers import (
        assert_trusted_source,
        trusted_source_of,
    )
    from openbase.settings import get_settings

    settings = get_settings()
    source = trusted_source_of(request)
    source_trusted = assert_trusted_source(source, settings.trusted_proxy_sources_list)

    user_id = tenant_id = team_id = agent_id = None
    if source_trusted:
        user_id = request.headers.get("X-User-Id")
        tenant_id = request.headers.get("X-Tenant-Id")
        team_id = request.headers.get("X-Team-Id")
        agent_id = request.headers.get("X-Agent-Id")
    else:
        for header_name in (
            "X-User-Id",
            "X-Tenant-Id",
            "X-Team-Id",
            "X-Agent-Id",
        ):
            if request.headers.get(header_name):
                _mark_identity_headers_ignored(request)
                break

    # JWT 回退（user_id/tenant_id）
    authorization = request.headers.get("Authorization", "")
    if user_id is None and authorization.startswith("Bearer "):
        try:
            from openbase.modules.auth.jwt import decode_access_token

            payload = decode_access_token(authorization.removeprefix("Bearer ").strip())
            if payload and payload.get("sub"):
                user_id = str(payload["sub"])
        except Exception:  # noqa: BLE001
            pass
    if tenant_id is None and authorization.startswith("Bearer "):
        try:
            from openbase.modules.auth.jwt import decode_access_token

            payload = decode_access_token(authorization.removeprefix("Bearer ").strip())
            if payload and (payload.get("tenant_code") or payload.get("tenant_id")):
                tenant_id = str(payload.get("tenant_code") or payload["tenant_id"])
        except Exception:  # noqa: BLE001
            pass

    return IdentityContext(
        user_id=int(user_id) if user_id and user_id.isdigit() else None,
        tenant_id=tenant_id,
        team_id=team_id,
        agent_id=agent_id,
    )


# ---- v1.4.1 服务级 API Key 认证（R-367/368，对齐完整方案 2.5/2.7） ----

async def require_api_key(
    request: Request,
    session: AsyncSession,
) -> dict:
    """服务级 API Key 认证（网关 /proxy 双通道：JWT 优先 + Key 回退）.

    从 X-API-Key 头或 Authorization: Bearer <key> 提取 Key；
    校验有效性 + scope（system 从请求路径提取，租户从受信 ``X-Tenant-Id``
    或 JWT ``tenant_code`` 解析——E0-3/R2）。

    v1.5：校验改查 ``service_api_keys`` 表（原内存态 ApiKeyStore 重启即失效），
    因此依赖增加 ``session``。

    Args:
        request: FastAPI 请求（提取 X-API-Key 头与路径 system）。
        session: 数据库会话。

    Returns:
        通过返回凭据 dict（id/name/scope/description/created/revoked/auth_method）。

    Raises:
        BaseError: Key 无效 → AUTH_API_KEY_INVALID(401)；越 scope → PERM_API_KEY_SCOPE(403)。
    """
    key = request.headers.get("X-API-Key")
    if not key:
        authorization = request.headers.get("Authorization", "")
        if authorization.startswith("Bearer "):
            candidate = authorization.removeprefix("Bearer ").strip()
            if not candidate.startswith("jwt."):
                key = candidate  # 非 JWT 前缀视为服务 Key

    if not key:
        raise BaseError(ErrorCode.AUTH_API_KEY_INVALID, "missing api key")

    # 从路径提取 system（/api/v1/proxy/{system}/...）
    system: str | None = None
    path = request.url.path
    parts = path.split("/")
    if len(parts) >= 5 and parts[1] == "api" and parts[3] == "proxy":
        system = parts[4]

    from openbase.modules.auth.service_keys import (
        SERVICE_KEY_TOUCH_INTERVAL_SECONDS,
        ServiceKeyService,
        scope_allows,
    )

    tenant_id = await get_current_tenant(request)
    credential = await ServiceKeyService.lookup(session, key)
    if credential is None:
        raise BaseError(ErrorCode.AUTH_API_KEY_INVALID, "invalid api key")
    if not scope_allows(credential["scope"], system, tenant_id):
        raise BaseError(ErrorCode.PERM_API_KEY_SCOPE, "api key scope mismatch")
    # 租户受限 Key 必须能确定当前租户，否则「不声明租户」即可绕过站点隔离。
    scope_tenants = (credential.get("scope") or {}).get("tenants") or ["*"]
    if tenant_id is None and "*" not in scope_tenants:
        raise BaseError(
            ErrorCode.PERM_API_KEY_SCOPE,
            "api key scope mismatch",
            detail={"reason": "tenant_required", "system": system},
        )
    # 认证方式显式标记（与 identity_context 的 auth_method 取值域一致）：
    # 服务 Key 记录自带稳定 id（uuid），调用方不得以「有无 id」推断认证通道。
    # E1-1：记录最近使用时间（60s 节流；独立提交，失败仅 WARN，不阻断认证）。
    last_used_at = credential.get("last_used_at")
    if last_used_at is None or (
        time.time() - float(last_used_at) >= SERVICE_KEY_TOUCH_INTERVAL_SECONDS
    ):
        await ServiceKeyService.touch_last_used(session, credential["id"])
    # E1-7（§10.3-4）：异常检测（同 Key 多 IP / 网段跳变 / 调用量突增）。
    # 只告警不阻断认证；检测或落库失败一律降级为 WARN，不影响可用性。
    try:
        from openbase.modules.auth.key_anomaly import (
            get_tracker,
            report_anomalies,
            resolve_client_ip,
        )

        anomalies = get_tracker().observe(credential["id"], resolve_client_ip(request))
        if anomalies:
            await report_anomalies(
                session,
                credential=credential,
                anomalies=anomalies,
                request_id=getattr(request.state, "request_id", None),
            )
    except Exception as exc:  # noqa: BLE001 - 异常检测失败不阻断认证
        logger.warning(
            "service key anomaly detection failed",
            extra={"key_id": credential.get("id"), "error": str(exc) or exc.__class__.__name__},
        )
    return {
        **credential,
        "auth_method": "service-key",
        "tenant_id": tenant_id,
    }


async def get_proxy_identity(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> dict:
    """/proxy 通道双通道认证（R-367 AC-367-2）：JWT 优先 + 服务 Key 回退.

    认证通道判定：
    - X-API-Key 头存在 → 服务 Key 认证（校验路径 system scope）。
    - Authorization: Bearer <ob_k_...> → 服务 Key 认证。
    - 其余（Bearer JWT / 无头）→ JWT 用户认证（get_current_user，U1 T3 经
      依赖注入的真实会话执行 verify_principal 状态/版本门禁）。
    """
    x_api_key = request.headers.get("X-API-Key")
    authorization = request.headers.get("Authorization", "")
    bearer = authorization.removeprefix("Bearer ").strip() if authorization.startswith("Bearer ") else ""
    if x_api_key or (bearer and bearer.startswith("ob_k_")):
        identity = await require_api_key(request=request, session=session)
        # R5 入口强制（§7.7）：服务 Key 通道同样要求可确定租户；JWT 分支由
        # get_current_user 内部守卫，避免重复计数。
        from openbase.modules.identity.tenant_guard import ensure_tenant_bound

        await ensure_tenant_bound(identity, request, channel="service-key")
        return identity
    return await get_current_user(request, session)
