"""JWT 签发/验证工具.

U1 T2（RA-02/OB-4）：签发侧收敛为单一签发器 ``issue_token_pair`` ——
login/refresh/OIDC bound/直签共用同一路径（同一 tenant_code/sub_type/tvn/role 注入，
禁止双路径分叉）；access/refresh token 增量携带 tenant_code/sub_type/tvn 等全量 claim
（兼容：新参数全部可选，既有调用方/存量 v0 令牌形态不变）。

E1-5A（非对称签名）：配置 ``jwt_rsa_private_key_path`` 后新签发一律 RS256（kid 头 +
iss/aud claim），验签算法白名单 ``{RS256, jwt_algorithm}``；RS256 以内置 JWKS
（多 kid）选公钥，HS256 回落 ``jwt_secret``/``jwt_secret_previous``（存量双验签过渡）。
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from jose import JWTError, jwt

from openbase.core.security.jwt_keys import (
    RSA_ALGORITHM,
    build_jwks,
    load_key_material,
    public_pem_for_kid,
)
from openbase.settings import get_settings

# 与 openbase/modules/identity/state_machine.py 内联同值（避免顶层循环导入）
_SUBJECT_TYPE_USER = "user"


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _sign_secret() -> str:
    """当前签发密钥；未配置则抛错（fail-closed，v1.7.0）. """
    secret = get_settings().jwt_secret or ""
    if len(secret) < 32:
        raise ValueError(
            "JWT 签发密钥未配置或过弱（fail-closed）：请配置 OPENBASE_JWT_SECRET"
        )
    return secret


def _verify_secrets() -> list[str]:
    """验签密钥列表：当前密钥 + 旧密钥（轮换宽限，v1.7.0）.

    轮换流程：先配置新密钥（签发切新）+ 旧密钥写入 jwt_secret_previous（验签保留），
    过渡期后移除 jwt_secret_previous 即完成零中断轮换。
    """
    settings = get_settings()
    secrets = [s for s in (settings.jwt_secret or "", settings.jwt_secret_previous or "")]
    return secrets or [""]


def _signing_material() -> tuple[str, str] | None:
    """RS256 签发材料 ``(kid, private_pem)``；未配置私钥路径 → None（回落 HS256）."""
    settings = get_settings()
    key_path = (settings.jwt_rsa_private_key_path or "").strip()
    if not key_path:
        return None
    signing_kid = (settings.jwt_signing_kid or "").strip()
    return signing_kid, load_key_material(key_path)["private_pem"]


def _encode(claims: dict[str, Any]) -> str:
    """统一签发入口：RS256 注入 iss/aud（kid 头）；未配置 PEM 时保持 HS256 存量形态.

    D-03 收口：``jwt_require_rs256=True`` 时禁止 HS256 签发（fail-closed）；
    启动门禁已保证该模式下私钥路径与签名 kid 存在，此处为防御性兜底。
    """
    settings = get_settings()
    payload = dict(claims)
    material = _signing_material()
    if material is None and settings.jwt_require_rs256:
        raise ValueError(
            "jwt_require_rs256 已启用但未配置 RSA 私钥路径，拒绝 HS256 签发（fail-closed）"
        )
    if material is not None:
        # 非对称签发通道一律携带标准 claim（验签侧强校验，见 _decode_rs256）；
        # HS256 存量通道不注入 iss/aud，避免破坏既有直接解码方（过渡期零影响）。
        if settings.jwt_issuer:
            payload.setdefault("iss", settings.jwt_issuer)
        if settings.jwt_audience:
            payload.setdefault("aud", settings.jwt_audience)
        signing_kid, private_pem = material
        return jwt.encode(
            payload, private_pem, algorithm=RSA_ALGORITHM, headers={"kid": signing_kid}
        )
    return jwt.encode(payload, _sign_secret(), algorithm=settings.jwt_algorithm)


def jwks_document() -> dict[str, Any]:
    """当前 JWKS 文档（公开端点发布；未配置 RS256 时 keys 为空列表）."""
    settings = get_settings()
    return build_jwks(
        private_key_path=(settings.jwt_rsa_private_key_path or "").strip(),
        signing_kid=(settings.jwt_signing_kid or "").strip(),
        extra_public_keys_raw=settings.jwt_jwks_public_keys,
    )


def _audience_matches(claim_value: Any, expected: str) -> bool:
    """aud 可能是字符串或数组；任一命中即为通过."""
    if isinstance(claim_value, (list, tuple)):
        return expected in [str(item) for item in claim_value]
    return str(claim_value) == expected


def _decode_rs256(token: str, kid: str | None) -> dict[str, Any] | None:
    """以内置 JWKS（多 kid）验签 RS256；缺失 iss/aud 一律拒绝（fail-closed）.

    D-03 收口：``jwt_require_rs256=True`` 时只接受当前签名 kid（历史 kid 公钥
    视同移除），且令牌必须携带 kid 头，杜绝旧密钥签发的存量令牌继续生效。
    """
    settings = get_settings()
    require_rs256 = bool(settings.jwt_require_rs256)
    if require_rs256 and not kid:
        return None
    extra_public_keys_raw = "" if require_rs256 else settings.jwt_jwks_public_keys
    public_pem = public_pem_for_kid(
        kid,
        private_key_path=(settings.jwt_rsa_private_key_path or "").strip(),
        signing_kid=(settings.jwt_signing_kid or "").strip(),
        extra_public_keys_raw=extra_public_keys_raw,
    )
    if public_pem is None:
        return None
    try:
        payload = jwt.decode(
            token,
            public_pem,
            algorithms=[RSA_ALGORITHM],
            options={"verify_aud": False, "verify_iss": False},
        )
    except JWTError:
        return None
    if settings.jwt_issuer and payload.get("iss") != settings.jwt_issuer:
        return None
    if settings.jwt_audience and not _audience_matches(
        payload.get("aud"), settings.jwt_audience
    ):
        # 委托令牌的 aud 收窄到下游代理（如 openbase-llm-proxy），由目标代理复核；
        # 仅放行本方签名且携带 act（执行主体）的令牌，普通令牌 audience 校验不变。
        if not isinstance(payload.get("act"), dict):
            return None
    return payload


def create_access_token(
    subject: str,
    username: str = "",
    tenant_id: str | None = None,
    subject_type: str = _SUBJECT_TYPE_USER,
    token_version: int | None = None,
    tenant_code: str | None = None,
    extra: dict[str, Any] | None = None,
    ttl_seconds: int | None = None,
) -> str:
    """签发访问 Token（默认有效期 2h）.

    Args:
        subject: 用户 ID（字符串）。
        username: 用户名（冗余进 payload 减少查询）。
        tenant_id: 租户 id（可选）。
        subject_type: 主体具象（user/agent；写 sub_type claim）。
        token_version: 主体 token 版本快照（写 tvn claim；吊销方案 a）。
        tenant_code: 租户唯一隔离键（冗余 claim，RA-02 全量注入目标）。
        extra: 附加声明。
        ttl_seconds: 显式有效期（秒；缺省用 settings.jwt_expire_seconds）。
            委托令牌等短时效令牌使用，避免为一次性形态新增签发器。

    Returns:
        JWT 字符串。
    """
    settings = get_settings()
    now = _now()
    expires_in = ttl_seconds if ttl_seconds is not None else settings.jwt_expire_seconds
    claims: dict[str, Any] = {
        "sub": subject,
        "username": username,
        "iat": now,
        "exp": now + dt.timedelta(seconds=expires_in),
        "type": "access",
    }
    if tenant_id:
        claims["tenant_id"] = tenant_id
    if subject_type:
        claims["sub_type"] = subject_type
    if token_version is not None:
        claims["tvn"] = token_version
    if tenant_code:
        claims["tenant_code"] = tenant_code
    if extra:
        claims.update(extra)
    return _encode(claims)


def create_refresh_token(
    subject: str,
    tenant_id: str | None = None,
    username: str = "",
    subject_type: str = _SUBJECT_TYPE_USER,
    token_version: int | None = None,
    tenant_code: str | None = None,
    role: str | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    """签发刷新 Token（默认有效期 7d；U1 T2 起携带全量 claim，修 refresh fidelity）.

    Args:
        subject: 用户 ID（字符串）。
        tenant_id: 租户 id（可选）。
        username: 用户名（冗余）。
        subject_type: 主体具象（写 sub_type claim）。
        token_version: 主体 token 版本快照（写 tvn claim）。
        tenant_code: 租户隔离键（写 tenant_code claim）。
        role: 角色码（写 role claim，refresh 链不再回落 viewer）。
        extra: 附加声明（U1 T4：委托场景携带 on_behalf_of 委托块）。

    Returns:
        JWT 字符串（type=refresh）。
    """
    settings = get_settings()
    now = _now()
    claims: dict[str, Any] = {
        "sub": subject,
        "username": username,
        "iat": now,
        "exp": now + dt.timedelta(seconds=settings.refresh_expire_seconds),
        "type": "refresh",
    }
    if tenant_id:
        claims["tenant_id"] = tenant_id
    if subject_type:
        claims["sub_type"] = subject_type
    if token_version is not None:
        claims["tvn"] = token_version
    if tenant_code:
        claims["tenant_code"] = tenant_code
    if role:
        claims["role"] = role
    if extra:
        claims.update(extra)
    return _encode(claims)


def username_agent_claim(username: str) -> dict[str, str]:
    """AUTH-MAP-01（ENV-380-02）：username↔agent_id 授权映射 → agent_id claim 注入块.

    ``settings.auth_username_agent_map``（JSON：``{"<username>": "<agent_id>"}``）
    命中的用户，登录/刷新签发的 access + refresh claims 均注入 ``agent_id``；
    OpenBase proxy 出站身份面据此装配 ``X-Agent-Id``（OpenMemory IdentityGate
    agent principal 裁决的事实源）。未配置 / 未命中 / JSON 非法 / 值非字符串
    → 空 dict，签发行为零变化。
    """
    raw = (get_settings().auth_username_agent_map or "").strip()
    if not raw or not username:
        return {}
    try:
        mapping = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(mapping, dict):
        return {}
    agent_id = mapping.get(username)
    if not isinstance(agent_id, str) or not agent_id.strip():
        return {}
    return {"agent_id": agent_id.strip()}


def issue_token_pair(
    *,
    subject: str,
    username: str = "",
    tenant_id: str | None = None,
    tenant_code: str | None = None,
    token_version: int | None = None,
    role: str = "viewer",
    subject_type: str = _SUBJECT_TYPE_USER,
    extra: dict[str, Any] | None = None,
    delegated: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """单一签发器：统一注入 tenant_code/sub_type/tvn/role 并签发 access+refresh（草案 §5.1/§6）.

    login/refresh/OIDC bound/OIDC 降级直签全部经本函数签发（立项 §6.3 同路径要求）：
    - org_id 为兼容别名 = tenant_code（无 code 时回退 tenant_id）；
    - refresh token 携带 username/role/tenant_code/sub_type/tvn（fidelity 闭环）；
    - 存量 v0 令牌（无 tvn/tenant_code）在签发链升级由调用方（refresh）处理。
    - U1 T4（草案 §7.1/§7.3）：delegated 非空时 access/refresh 均嵌入
      ``on_behalf_of`` claim（归属校验由 identity.delegation 于签名前完成）。

    Args:
        subject: 主体 sub（users.id 或 OIDC IdP sub 字符串）。
        username: 用户名。
        tenant_id: 租户 id（可选）。
        tenant_code: 租户隔离键（100% 注入目标）。
        token_version: 主体 token 版本快照（缺省不入 tvn，v0 形态）。
        role: 角色码。
        subject_type: 主体具象（user/agent）。
        extra: 附加 claim（追加覆盖，如 OIDC 场景）。
        delegated: on_behalf_of 委托块（可选；已由委托校验器核准后传入）。

    Returns:
        (access_token, refresh_token)。
    """
    org_value = tenant_code or tenant_id
    claims_extra: dict[str, Any] = {"org_id": org_value, "role": role}
    if extra:
        claims_extra.update(extra)
    # AUTH-MAP-01（ENV-380-02）：统一签发器按 username 映射注入 agent_id claim，
    # login/refresh/OIDC/委托全路径一致（出站 X-Agent-Id 事实源）。
    claims_extra.update(username_agent_claim(username))
    if delegated:
        claims_extra["on_behalf_of"] = delegated

    access = create_access_token(
        subject,
        username=username,
        tenant_id=tenant_id,
        subject_type=subject_type,
        token_version=token_version,
        tenant_code=tenant_code,
        extra=claims_extra,
    )
    # AUTH-MAP-01（ENV-380-02）：refresh 继承 agent_id claim（fidelity 闭环：
    # RingBot 以 refresh 刷新出的 access 必须同样携带 agent_id，否则出站
    # X-Agent-Id 断档）；org_id/role 不追加，保持既有 refresh claims 形态。
    refresh_extra: dict[str, Any] = {}
    if "agent_id" in claims_extra:
        refresh_extra["agent_id"] = claims_extra["agent_id"]
    if delegated:
        refresh_extra["on_behalf_of"] = delegated
    refresh = create_refresh_token(
        subject,
        tenant_id,
        username=username,
        subject_type=subject_type,
        token_version=token_version,
        tenant_code=tenant_code,
        role=role,
        extra=refresh_extra or None,
    )
    return access, refresh


def _decode_any(token: str) -> dict[str, Any] | None:
    """按 alg 白名单验签解码（RS256 走内置 JWKS；HS256 走密钥列表宽限）.

    算法白名单 = ``{RS256, settings.jwt_algorithm}``：杜绝 ``alg=none`` 及以
    HMAC 密钥验 RS256 的算法混淆攻击。

    D-03 收口：``jwt_require_rs256=True`` 时白名单收敛为 ``{RS256}``，HS256 存量
    令牌一律拒绝（不再回落 ``jwt_secret`` / ``jwt_secret_previous``）。

    Returns:
        payload；签名/算法/过期无效返回 None。
    """
    settings = get_settings()
    try:
        header = jwt.get_unverified_header(token)
    except (JWTError, ValueError):
        return None
    algorithm = str(header.get("alg") or "")
    if settings.jwt_require_rs256:
        if algorithm != RSA_ALGORITHM:
            return None
        return _decode_rs256(token, header.get("kid"))
    if algorithm not in {RSA_ALGORITHM, settings.jwt_algorithm}:
        return None
    if algorithm == RSA_ALGORITHM:
        return _decode_rs256(token, header.get("kid"))
    for secret in _verify_secrets():
        try:
            # 委托令牌携带 aud（收窄到下游代理），HS256 存量通道不校验 audience；
            # 存量 HS256 令牌本身不含 aud，此开关对其零影响。
            return jwt.decode(
                token,
                secret,
                algorithms=[settings.jwt_algorithm],
                options={"verify_aud": False},
            )
        except JWTError:
            continue
    return None


def decode_any_token(token: str) -> dict[str, Any] | None:
    """验签解码（不校验 token 类型；内省端点用）.

    Args:
        token: JWT 字符串。

    Returns:
        payload；无效/过期返回 None。
    """
    return _decode_any(token)


def decode_access_token(token: str) -> dict[str, Any] | None:
    """解码并校验访问 Token.

    Args:
        token: JWT 字符串。

    Returns:
        payload；无效/过期/类型错误返回 None。
    """
    payload = _decode_any(token)
    if payload is None:
        return None
    if payload.get("type") != "access":
        return None
    return payload


def decode_refresh_token(token: str) -> dict[str, Any] | None:
    """解码并校验刷新 Token.

    Returns:
        payload；无效/过期/类型错误返回 None。
    """
    payload = _decode_any(token)
    if payload is None:
        return None
    if payload.get("type") != "refresh":
        return None
    return payload
