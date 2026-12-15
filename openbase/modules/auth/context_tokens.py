"""上下文令牌（ctx-jwt-v1）签发与验签（GOV-MT P1 信任锚，OB-BL-06/P1-01）.

P0 契约冻结包（doc/specs/gov-mt-p0/spec.md §3）要点：
- JWT RS256 + kid 头，OpenBase 唯一签发；TTL 300s；时钟偏移 30s；
- 必填 claims：iss/sub/aud/tenant_code/scope/jti/iat/exp/contract_version；
- ``jti`` 重放缓存 TTL ≥ 令牌 TTL；吊销后按令牌剩余寿命封禁；
- claims 权威：与请求头不一致 → 403 PERM_CLAIM_MISMATCH，不以头覆盖 claims；
- 租户注册表：配置清单后未登记租户 → 403 PERM_TENANT_UNKNOWN。

验签公钥经既有 JWKS 端点发布（GET /.well-known/jwks.json，同一 RS256 密钥材料），
下游系统以 JWKS 验签，不新增端点。
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
import uuid
from collections.abc import Mapping
from typing import Any

from jose import JWTError, jwt

from openbase.core.errors import BaseError, ErrorCode
from openbase.core.security.jwt_keys import RSA_ALGORITHM, load_key_material
from openbase.settings import get_settings

logger = logging.getLogger("openbase.auth.context_token")

CONTEXT_ISSUER = "openbase"
CONTEXT_CONTRACT_VERSION = "ctx-jwt-v1"
CONTEXT_TTL_SECONDS = 300
CONTEXT_MAX_TTL_SECONDS = 300
CONTEXT_CLOCK_SKEW_SECONDS = 30
CONTEXT_AUDIENCES = frozenset({"dps", "openmemory", "openrag", "openllm"})
CONTEXT_REQUIRED_IDENTITY_CLAIMS = ("iss", "sub", "jti")
CONTEXT_REQUIRED_SCOPE_CLAIMS = ("tenant_code", "scope")
CONTEXT_IDENTITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("X-Tenant-ID", "tenant_code"),
    ("X-Agent-Id", "agent_id"),
    ("X-User-ID", "user_id"),
    ("X-Subject-Ref", "subject_ref"),
)

# 目标系统 → 上下文令牌 aud（通用 proxy 路由 system 与契约 aud 同名）
CONTEXT_AUDIENCE_BY_SYSTEM: dict[str, str] = {
    "dps": "dps",
    "openmemory": "openmemory",
    "openrag": "openrag",
    "openllm": "openllm",
}

_ERROR_MESSAGES: dict[str, str] = {
    "missing_token": "missing token",
    "invalid": "invalid token",
    "expired": "token expired",
    "replayed": "token replayed",
    "audience": "audience mismatch",
    "missing_scope": "missing tenant/agent/user/session scope",
    "claim_mismatch": "claims and headers mismatch",
    "tenant_unknown": "tenant not registered",
}

_ERROR_CODES: dict[str, ErrorCode] = {
    "missing_token": ErrorCode.AUTH_MISSING_TOKEN,
    "invalid": ErrorCode.AUTH_INVALID_TOKEN,
    "expired": ErrorCode.AUTH_TOKEN_EXPIRED_CONTRACT,
    "replayed": ErrorCode.AUTH_TOKEN_REPLAYED,
    "audience": ErrorCode.AUTH_AUDIENCE_MISMATCH,
    "missing_scope": ErrorCode.AUTH_MISSING_SCOPE,
    "claim_mismatch": ErrorCode.PERM_CLAIM_MISMATCH,
    "tenant_unknown": ErrorCode.PERM_TENANT_UNKNOWN,
}


def _fail(reason: str, detail: dict[str, Any] | None = None) -> BaseError:
    message = _ERROR_MESSAGES.get(reason, reason)
    return BaseError(_ERROR_CODES[reason], message, detail=detail)


class _ExpiryCache:
    """线程安全 TTL 缓存（jti 重放窗口与吊销封禁共用）."""

    MAX_ENTRIES = 50_000

    def __init__(self) -> None:
        self._entries: dict[str, float] = {}
        self._lock = threading.Lock()

    def add(self, key: str, until: float) -> None:
        now = time.time()
        with self._lock:
            if len(self._entries) >= self.MAX_ENTRIES:
                expired = [k for k, v in self._entries.items() if v <= now]
                for item in expired:
                    self._entries.pop(item, None)
                if len(self._entries) >= self.MAX_ENTRIES:
                    self._entries.clear()
            self._entries[key] = until

    def contains(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            until = self._entries.get(key)
            if until is None:
                return False
            if until <= now:
                self._entries.pop(key, None)
                return False
            return True

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_seen_jti = _ExpiryCache()
_revoked_jti = _ExpiryCache()


def reset_context_token_caches() -> None:
    """清空 jti 重放缓存与吊销缓存（测试用）."""
    _seen_jti.clear()
    _revoked_jti.clear()


def revoke_context_token(jti: str) -> None:
    """吊销上下文令牌（按 jti；封禁时长覆盖令牌最大剩余寿命）.

    契约要求吊销后最迟 60s 在下游生效（下游经吊销增量端点拉取）；本仓本地
    校验即时生效，封禁 TTL 覆盖令牌最长剩余寿命（TTL 300s + 偏移 30s）。
    """
    until = time.time() + CONTEXT_TTL_SECONDS + CONTEXT_CLOCK_SKEW_SECONDS
    _revoked_jti.add(str(jti), until)
    logger.info(
        "context token revoked",
        extra={"jti": str(jti), "ban_until": until},
    )


def _signing_material() -> tuple[str, str]:
    """RS256 签发材料 ``(kid, private_pem)``；未配置则 fail-closed 抛错."""
    settings = get_settings()
    key_path = (settings.jwt_rsa_private_key_path or "").strip()
    signing_kid = (settings.jwt_signing_kid or "").strip()
    if not key_path or not signing_kid:
        raise ValueError(
            "上下文令牌要求 RS256 签发材料（OPENBASE_JWT_RSA_PRIVATE_KEY_PATH / "
            "OPENBASE_JWT_SIGNING_KID），未配置即拒绝签发（fail-closed）"
        )
    return signing_kid, load_key_material(key_path)["private_pem"]


def _validate_issue_args(
    *,
    subject: str,
    audience: str,
    tenant_code: str,
    scopes: list[str],
    ttl_seconds: int,
) -> None:
    if not str(subject or "").strip():
        raise BaseError(ErrorCode.PARAM_INVALID, "context token subject required")
    if audience not in CONTEXT_AUDIENCES:
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            "invalid context token audience",
            detail={"allowed": sorted(CONTEXT_AUDIENCES)},
        )
    if not str(tenant_code or "").strip():
        raise BaseError(ErrorCode.PARAM_INVALID, "context token tenant_code required")
    normalized_scopes = [str(scope) for scope in (scopes or []) if str(scope).strip()]
    if not normalized_scopes:
        raise BaseError(
            ErrorCode.PARAM_INVALID, "context token scope must be non-empty"
        )
    if ttl_seconds < 1 or ttl_seconds > CONTEXT_MAX_TTL_SECONDS:
        raise BaseError(
            ErrorCode.PARAM_INVALID,
            "invalid context token ttl_seconds",
            detail={"min": 1, "max": CONTEXT_MAX_TTL_SECONDS},
        )


def issue_context_token(
    *,
    subject: str,
    audience: str,
    tenant_code: str,
    scopes: list[str],
    agent_id: str | None = None,
    user_id: str | None = None,
    subject_ref: str | None = None,
    session_id: str | None = None,
    delegated: bool = False,
    ttl_seconds: int = CONTEXT_TTL_SECONDS,
) -> str:
    """签发上下文令牌（RS256 + kid；契约 TTL 默认 300s）.

    Args:
        subject: 执行主体（用户或智能体 principal）。
        audience: 目标系统（dps/openmemory/openrag/openllm，无通配）。
        tenant_code: 租户隔离键。
        scopes: ``resource:action`` 最小权限集（非空）。
        agent_id: 执行智能体（智能体调用必填，签发侧不强制）。
        user_id: 平台自然人 principal（用户级数据必填）。
        subject_ref: 租户内稳定数据归属键（``<org_code>:<normalized_phone>``）。
        session_id: 会话键（用户级记忆必填）。
        delegated: 是否委托调用。
        ttl_seconds: 有效期（1~300s；缺省 300s 契约值）。

    Returns:
        JWT 字符串。

    Raises:
        BaseError: 参数非法（PARAM_INVALID）。
        ValueError: RS256 签发材料未配置（fail-closed）。
    """
    _validate_issue_args(
        subject=subject,
        audience=audience,
        tenant_code=tenant_code,
        scopes=scopes,
        ttl_seconds=ttl_seconds,
    )
    signing_kid, private_pem = _signing_material()
    now = dt.datetime.now(dt.timezone.utc)
    epoch = int(now.timestamp())
    claims: dict[str, Any] = {
        "iss": CONTEXT_ISSUER,
        "sub": str(subject),
        "aud": audience,
        "tenant_code": str(tenant_code),
        "scope": [str(scope) for scope in scopes],
        "jti": f"ctx-{uuid.uuid4().hex[:16]}",
        "iat": epoch,
        "exp": epoch + ttl_seconds,
        "contract_version": CONTEXT_CONTRACT_VERSION,
    }
    if agent_id:
        claims["agent_id"] = str(agent_id)
    if user_id:
        claims["user_id"] = str(user_id)
    if subject_ref:
        claims["subject_ref"] = str(subject_ref)
    if session_id:
        claims["session_id"] = str(session_id)
    if delegated:
        claims["delegated"] = True
    token = jwt.encode(
        claims, private_pem, algorithm=RSA_ALGORITHM, headers={"kid": signing_kid}
    )
    logger.info(
        "context token issued",
        extra={
            "jti": claims["jti"],
            "aud": audience,
            "tenant_code": claims["tenant_code"],
            "agent_id": claims.get("agent_id"),
            "subject": claims["sub"],
            "ttl_seconds": ttl_seconds,
        },
    )
    return token


def _audience_matches(claim_value: Any, expected: str) -> bool:
    if isinstance(claim_value, (list, tuple)):
        return expected in [str(item) for item in claim_value]
    return str(claim_value) == expected


def _parse_tenant_registry(raw: str | None) -> frozenset[str]:
    return frozenset(
        {item.strip() for item in (raw or "").split(",") if item.strip()}
    )


def _check_header_consistency(
    claims: dict[str, Any], headers: Mapping[str, str] | None
) -> None:
    """claims 权威：请求头声明同名身份且与 claims 不一致 → 403（不以头覆盖 claims）."""
    if headers is None:
        return
    for header_name, claim_name in CONTEXT_IDENTITY_HEADERS:
        claim_value = claims.get(claim_name)
        header_value = headers.get(header_name)
        if claim_value and header_value and str(header_value).strip() != str(claim_value):
            raise _fail("claim_mismatch", detail={"header": header_name})


def _check_tenant_registry(tenant_code: str) -> None:
    settings = get_settings()
    registry = _parse_tenant_registry(getattr(settings, "context_token_tenant_registry", ""))
    if registry and tenant_code not in registry:
        raise _fail("tenant_unknown", detail={"tenant_code": tenant_code})


def verify_context_token(
    token: str | None,
    *,
    audience: str,
    headers: Mapping[str, str] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """验签上下文令牌并返回 claims（失败抛统一契约错误）.

    校验顺序：存在性 → 格式/签名 → 过期 → iss/契约版本 → aud → 必填身份
    claims → 作用域 → jti 吊销/重放 → 头一致性 → 租户注册表。

    Args:
        token: JWT 字符串（Bearer 载荷）。
        audience: 目标系统 aud（dps/openmemory/openrag/openllm）。
        headers: 入站请求头（做一致性校验；None 跳过）。
        request_id: 请求 ID（审计日志 extra）。

    Returns:
        claims dict。

    Raises:
        BaseError: 401 AUTH_* / 403 PERM_*（契约字面值）。
        ValueError: RS256 密钥材料未配置（fail-closed）。
    """
    text = (token or "").strip() if isinstance(token, str) else ""
    if not text:
        raise _fail("missing_token")
    if audience not in CONTEXT_AUDIENCES:
        raise _fail("audience", detail={"audience": audience})

    try:
        header = jwt.get_unverified_header(text)
    except (JWTError, ValueError):
        raise _fail("invalid") from None
    if header.get("alg") != RSA_ALGORITHM or not header.get("kid"):
        raise _fail("invalid")

    key_path = (get_settings().jwt_rsa_private_key_path or "").strip()
    signing_kid = (get_settings().jwt_signing_kid or "").strip()
    if not key_path or not signing_kid:
        raise ValueError(
            "上下文令牌验签要求 RS256 密钥材料（OPENBASE_JWT_RSA_PRIVATE_KEY_PATH / "
            "OPENBASE_JWT_SIGNING_KID），未配置即拒绝（fail-closed）"
        )
    # 只接受当前签名 kid（历史 kid 公钥不参与上下文令牌验签，轮换走双 kid 重叠窗口发布）
    if header.get("kid") != signing_kid:
        raise _fail("invalid")
    public_pem = load_key_material(key_path)["public_pem"]
    try:
        claims = jwt.decode(
            text,
            public_pem,
            algorithms=[RSA_ALGORITHM],
            options={"verify_aud": False, "verify_exp": False},
        )
    except JWTError:
        raise _fail("invalid") from None

    now = time.time()
    exp = claims.get("exp")
    iat = claims.get("iat")
    if not isinstance(exp, (int, float)) or not isinstance(iat, (int, float)):
        raise _fail("invalid")
    if now > exp + CONTEXT_CLOCK_SKEW_SECONDS:
        raise _fail("expired", detail={"exp": exp})
    if claims.get("iss") != CONTEXT_ISSUER:
        raise _fail("invalid")
    if claims.get("contract_version") != CONTEXT_CONTRACT_VERSION:
        raise _fail("invalid")
    if not _audience_matches(claims.get("aud"), audience):
        raise _fail("audience", detail={"aud": claims.get("aud"), "expected": audience})
    for claim_name in CONTEXT_REQUIRED_IDENTITY_CLAIMS:
        if not str(claims.get(claim_name) or "").strip():
            raise _fail("invalid", detail={"missing_claim": claim_name})
    for claim_name in CONTEXT_REQUIRED_SCOPE_CLAIMS:
        if not claims.get(claim_name):
            raise _fail("missing_scope", detail={"missing_claim": claim_name})
    scopes = claims.get("scope")
    if not isinstance(scopes, (list, tuple)) or not [
        str(scope) for scope in scopes if str(scope).strip()
    ]:
        raise _fail("missing_scope", detail={"missing_claim": "scope"})

    jti = str(claims["jti"])
    if _revoked_jti.contains(jti) or _seen_jti.contains(jti):
        raise _fail("replayed", detail={"jti": jti})
    _seen_jti.add(jti, exp + CONTEXT_CLOCK_SKEW_SECONDS)

    _check_header_consistency(claims, headers)
    _check_tenant_registry(str(claims["tenant_code"]))

    logger.info(
        "context token verified",
        extra={
            "jti": jti,
            "aud": audience,
            "tenant_code": claims["tenant_code"],
            "agent_id": claims.get("agent_id"),
            "subject": claims["sub"],
            "request_id": request_id,
        },
    )
    return claims


def looks_like_jwt(token: str | None) -> bool:
    """判断 Bearer 载荷是否形如 JWT（三段式；区分服务 Key/委托凭据）."""
    return bool(token) and str(token).count(".") == 2


def is_context_token(token: str | None) -> bool:
    """未验签预判是否为 ctx-jwt-v1 形态（区分普通用户 JWT 与委托令牌）.

    仅做形态判别用于路由分流，不作为信任依据；实际信任以
    ``verify_context_token`` 验签结果为准。
    """
    if not looks_like_jwt(token):
        return False
    try:
        claims = jwt.get_unverified_claims(str(token))
    except (JWTError, ValueError):
        return False
    return claims.get("contract_version") == CONTEXT_CONTRACT_VERSION


def strip_identity_headers(headers: dict[str, str]) -> dict[str, str]:
    """剥除出站身份头（allow_legacy_headers=false 且无上下文令牌时）."""
    for header_name, _claim_name in CONTEXT_IDENTITY_HEADERS:
        headers.pop(header_name, None)
    return headers


def apply_context_claims_to_headers(
    headers: dict[str, str], claims: Mapping[str, Any]
) -> dict[str, str]:
    """把已验签 claims 注入出站身份头（同名头覆盖，claims 权威）."""
    for header_name, claim_name in CONTEXT_IDENTITY_HEADERS:
        value = claims.get(claim_name)
        if value:
            headers[header_name] = str(value)
    return headers


__all__ = [
    "CONTEXT_AUDIENCES",
    "CONTEXT_AUDIENCE_BY_SYSTEM",
    "CONTEXT_CLOCK_SKEW_SECONDS",
    "CONTEXT_CONTRACT_VERSION",
    "CONTEXT_IDENTITY_HEADERS",
    "CONTEXT_ISSUER",
    "CONTEXT_TTL_SECONDS",
    "apply_context_claims_to_headers",
    "is_context_token",
    "issue_context_token",
    "looks_like_jwt",
    "reset_context_token_caches",
    "revoke_context_token",
    "strip_identity_headers",
    "verify_context_token",
]
