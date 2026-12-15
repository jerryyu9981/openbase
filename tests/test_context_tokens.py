"""GOV-MT P1 上下文令牌（ctx-jwt-v1）单测.

覆盖 P0 契约冻结包验收项（OB-BL-06）：
- 签发/验签回路（claims 完整性、RS256 + kid）；
- 缺失/伪造/过期/错 aud/重放 jti/吊销 全部 401；
- 头与 claims 一致性（不一致 403 PERM_CLAIM_MISMATCH）；
- 租户注册表（未登记 403 PERM_TENANT_UNKNOWN）；
- 作用域缺失（401 AUTH_MISSING_SCOPE）。
"""

import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwt as jose_jwt

from openbase.core.errors import BaseError
from openbase.core.security.jwt_keys import clear_key_cache
from openbase.modules.auth.context_tokens import (
    CONTEXT_CONTRACT_VERSION,
    apply_context_claims_to_headers,
    is_context_token,
    issue_context_token,
    reset_context_token_caches,
    revoke_context_token,
    verify_context_token,
)

STRONG = "x9kQ2vR8pLmN4cJ6tWzY3uEaFhG1sBd0iK5nM7qPrS"
KID = "ob-ctx-2026a"

_KEY_DIR = Path(tempfile.mkdtemp(prefix="openbase-ctx-token-"))


def _generate_key_pair(name: str) -> tuple[Path, Path]:
    """生成 RSA 密钥对并写 PEM 文件，返回 (私钥路径, 公钥路径)."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_path = _KEY_DIR / f"{name}-private.pem"
    public_path = _KEY_DIR / f"{name}-public.pem"
    private_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public_path.write_bytes(
        private_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return private_path, public_path


PRIVATE_PATH, PUBLIC_PATH = _generate_key_pair("current")


def _settings_module():
    # openbase/__init__.py 将包属性 settings 覆盖为实例；须经 sys.modules 取真模块
    return sys.modules["openbase.settings"]


@pytest.fixture(autouse=True)
def _reset_settings():
    """每个用例重置 settings 单例、密钥缓存与 jti/吊销缓存，避免跨用例污染."""
    clear_key_cache()
    _settings_module()._settings = None
    reset_context_token_caches()
    yield
    clear_key_cache()
    _settings_module()._settings = None
    reset_context_token_caches()


def _configure(**overrides) -> object:
    """构造并注入带 RS256 配置的 settings 单例."""
    values: dict[str, object] = {
        "env": "development",
        "jwt_secret": STRONG,
        "jwt_rsa_private_key_path": str(PRIVATE_PATH),
        "jwt_signing_kid": KID,
    }
    values.update(overrides)
    settings = _settings_module().Settings(**values)
    _settings_module()._settings = settings
    return settings


def _issue(**overrides) -> str:
    kwargs: dict[str, object] = {
        "subject": "agent-ringbot",
        "audience": "dps",
        "tenant_code": "acme",
        "scopes": ["portrait:read"],
        "agent_id": "agent-ringbot",
    }
    kwargs.update(overrides)
    return issue_context_token(**kwargs)  # type: ignore[arg-type]


def _error_code(callable_, *args, **kwargs) -> str:
    with pytest.raises(BaseError) as exc_info:
        callable_(*args, **kwargs)
    return exc_info.value.code.value


# ---------------------------------------------------------------------------
# 签发 / 验签回路
# ---------------------------------------------------------------------------


def test_issue_and_verify_roundtrip_returns_claims() -> None:
    _configure()
    token = _issue(user_id="1001", subject_ref="acme:13800000000")
    claims = verify_context_token(token, audience="dps")
    assert claims["iss"] == "openbase"
    assert claims["sub"] == "agent-ringbot"
    assert claims["aud"] == "dps"
    assert claims["tenant_code"] == "acme"
    assert claims["agent_id"] == "agent-ringbot"
    assert claims["user_id"] == "1001"
    assert claims["subject_ref"] == "acme:13800000000"
    assert claims["scope"] == ["portrait:read"]
    assert claims["contract_version"] == CONTEXT_CONTRACT_VERSION
    assert claims["jti"]
    assert claims["exp"] - claims["iat"] == 300


def test_issued_header_is_rs256_with_kid() -> None:
    _configure()
    token = _issue()
    header = jose_jwt.get_unverified_header(token)
    assert header["alg"] == "RS256"
    assert header["kid"] == KID


def test_issue_rejects_unknown_audience() -> None:
    _configure()
    assert _error_code(
        _issue, audience="openbase-llm-proxy"
    ) == "PARAM_INVALID"


def test_issue_requires_key_material_fail_closed() -> None:
    """未配置 RSA 私钥/kid → 拒绝签发（fail-closed）."""
    _settings_module()._settings = _settings_module().Settings(
        env="development", jwt_secret=STRONG
    )
    with pytest.raises(ValueError):
        _issue()


def test_jwks_document_publishes_signing_kid() -> None:
    _configure()
    from openbase.modules.auth.jwt import jwks_document

    kids = {key.get("kid") for key in jwks_document()["keys"]}
    assert KID in kids


# ---------------------------------------------------------------------------
# 401 族：缺失 / 伪造 / 过期 / 错 aud / 重放 / 吊销
# ---------------------------------------------------------------------------


def test_verify_missing_token() -> None:
    _configure()
    assert _error_code(verify_context_token, "", audience="dps") == "AUTH_MISSING_TOKEN"
    assert (
        _error_code(verify_context_token, None, audience="dps") == "AUTH_MISSING_TOKEN"
    )


def test_verify_tampered_signature() -> None:
    _configure()
    token = _issue()
    tampered = token[:-6] + ("aaaaaa" if not token.endswith("aaaaaa") else "bbbbbb")
    assert _error_code(verify_context_token, tampered, audience="dps") == (
        "AUTH_INVALID_TOKEN"
    )


def test_verify_garbage_token() -> None:
    _configure()
    assert _error_code(verify_context_token, "not-a-jwt", audience="dps") == (
        "AUTH_INVALID_TOKEN"
    )


def test_verify_expired_token() -> None:
    _configure()
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "openbase",
            "sub": "agent-ringbot",
            "aud": "dps",
            "tenant_code": "acme",
            "scope": ["portrait:read"],
            "jti": "ctx-expired",
            "iat": now - 600,
            "exp": now - 300,
            "contract_version": CONTEXT_CONTRACT_VERSION,
        },
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": KID},
    )
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_TOKEN_EXPIRED"
    )


def test_verify_wrong_audience() -> None:
    _configure()
    token = _issue(audience="openmemory")
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_AUDIENCE_MISMATCH"
    )


def test_verify_audience_list_matches() -> None:
    _configure()
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "openbase",
            "sub": "agent-ringbot",
            "aud": ["dps", "openmemory"],
            "tenant_code": "acme",
            "scope": ["portrait:read"],
            "jti": "ctx-aud-list",
            "iat": now,
            "exp": now + 300,
            "contract_version": CONTEXT_CONTRACT_VERSION,
        },
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": KID},
    )
    claims = verify_context_token(token, audience="openmemory")
    assert claims["aud"] == ["dps", "openmemory"]


def test_verify_replayed_jti_rejected() -> None:
    _configure()
    token = _issue()
    verify_context_token(token, audience="dps")
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_TOKEN_REPLAYED"
    )


def test_verify_revoked_jti_rejected() -> None:
    _configure()
    token = _issue()
    claims = verify_context_token(token, audience="dps")
    revoke_context_token(str(claims["jti"]))
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_TOKEN_REPLAYED"
    )


def test_verify_wrong_issuer_rejected() -> None:
    _configure()
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "evil",
            "sub": "agent",
            "aud": "dps",
            "tenant_code": "acme",
            "scope": ["portrait:read"],
            "jti": "ctx-iss",
            "iat": now,
            "exp": now + 300,
            "contract_version": CONTEXT_CONTRACT_VERSION,
        },
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": KID},
    )
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_INVALID_TOKEN"
    )


def test_verify_wrong_contract_version_rejected() -> None:
    _configure()
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "openbase",
            "sub": "agent",
            "aud": "dps",
            "tenant_code": "acme",
            "scope": ["portrait:read"],
            "jti": "ctx-cv",
            "iat": now,
            "exp": now + 300,
            "contract_version": "ctx-jwt-v0",
        },
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": KID},
    )
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_INVALID_TOKEN"
    )


def test_verify_hs256_token_rejected() -> None:
    """算法白名单：上下文令牌只接受 RS256."""
    _configure()
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "openbase",
            "sub": "agent",
            "aud": "dps",
            "tenant_code": "acme",
            "scope": ["portrait:read"],
            "jti": "ctx-hs",
            "iat": now,
            "exp": now + 300,
            "contract_version": CONTEXT_CONTRACT_VERSION,
        },
        STRONG,
        algorithm="HS256",
    )
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_INVALID_TOKEN"
    )


# ---------------------------------------------------------------------------
# 作用域 / 头一致性 / 租户注册表
# ---------------------------------------------------------------------------


def test_verify_missing_tenant_code_scope() -> None:
    _configure()
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "openbase",
            "sub": "agent",
            "aud": "dps",
            "scope": ["portrait:read"],
            "jti": "ctx-no-tenant",
            "iat": now,
            "exp": now + 300,
            "contract_version": CONTEXT_CONTRACT_VERSION,
        },
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": KID},
    )
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_MISSING_SCOPE"
    )


def test_verify_empty_scope_rejected() -> None:
    """scope 为空数组 → 401 AUTH_MISSING_SCOPE（验签侧拒绝，签发侧 PARAM_INVALID 先拦）."""
    _configure()
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "openbase",
            "sub": "agent",
            "aud": "dps",
            "tenant_code": "acme",
            "scope": [],
            "jti": "ctx-empty-scope",
            "iat": now,
            "exp": now + 300,
            "contract_version": CONTEXT_CONTRACT_VERSION,
        },
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": KID},
    )
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_MISSING_SCOPE"
    )


def test_issue_empty_scope_rejected() -> None:
    _configure()
    assert _error_code(_issue, scopes=[]) == "PARAM_INVALID"


def test_verify_header_mismatch_tenant() -> None:
    _configure()
    token = _issue()
    with pytest.raises(BaseError) as exc_info:
        verify_context_token(
            token, audience="dps", headers={"X-Tenant-ID": "other-tenant"}
        )
    assert exc_info.value.code.value == "PERM_CLAIM_MISMATCH"
    assert exc_info.value.detail["header"] == "X-Tenant-ID"


def test_verify_header_mismatch_agent() -> None:
    _configure()
    token = _issue()
    with pytest.raises(BaseError) as exc_info:
        verify_context_token(
            token, audience="dps", headers={"X-Agent-Id": "agent-other"}
        )
    assert exc_info.value.code.value == "PERM_CLAIM_MISMATCH"


def test_verify_matching_headers_pass() -> None:
    _configure()
    token = _issue(user_id="1001")
    claims = verify_context_token(
        token,
        audience="dps",
        headers={"X-Tenant-ID": "acme", "X-Agent-Id": "agent-ringbot", "X-User-ID": "1001"},
    )
    assert claims["tenant_code"] == "acme"


def test_verify_unregistered_tenant_rejected() -> None:
    _configure(context_token_tenant_registry="acme,beta")
    token = _issue(tenant_code="ghost")
    with pytest.raises(BaseError) as exc_info:
        verify_context_token(token, audience="dps")
    assert exc_info.value.code.value == "PERM_TENANT_UNKNOWN"


def test_verify_registered_tenant_passes() -> None:
    _configure(context_token_tenant_registry="acme,beta")
    token = _issue()
    claims = verify_context_token(token, audience="dps")
    assert claims["tenant_code"] == "acme"


def test_verify_empty_registry_skips_check() -> None:
    _configure(context_token_tenant_registry="")
    token = _issue(tenant_code="any-tenant")
    claims = verify_context_token(token, audience="dps")
    assert claims["tenant_code"] == "any-tenant"


# ---------------------------------------------------------------------------
# 签发参数校验 / 边界分支（覆盖率补齐）
# ---------------------------------------------------------------------------


def test_issue_rejects_missing_subject_and_tenant() -> None:
    _configure()
    assert _error_code(_issue, subject="") == "PARAM_INVALID"
    assert _error_code(_issue, subject="   ") == "PARAM_INVALID"
    assert _error_code(_issue, tenant_code="") == "PARAM_INVALID"


def test_issue_rejects_invalid_ttl() -> None:
    _configure()
    assert _error_code(_issue, ttl_seconds=0) == "PARAM_INVALID"
    assert _error_code(_issue, ttl_seconds=301) == "PARAM_INVALID"


def test_issue_with_all_optional_claims() -> None:
    _configure()
    token = _issue(
        session_id="sess-1",
        delegated=True,
        user_id="1001",
        subject_ref="acme:13800000000",
        ttl_seconds=60,
    )
    claims = verify_context_token(token, audience="dps")
    assert claims["session_id"] == "sess-1"
    assert claims["delegated"] is True
    assert claims["exp"] - claims["iat"] == 60


def test_verify_rejects_invalid_audience_argument() -> None:
    _configure()
    token = _issue()
    assert _error_code(verify_context_token, token, audience="unknown-sys") == (
        "AUTH_AUDIENCE_MISMATCH"
    )


def test_verify_requires_key_material_fail_closed() -> None:
    """RS256 形态令牌 + 未配置密钥材料 → ValueError（fail-closed，先于签名校验）."""
    _settings_module()._settings = _settings_module().Settings(
        env="development", jwt_secret=STRONG
    )
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "openbase",
            "sub": "agent",
            "aud": "dps",
            "tenant_code": "acme",
            "scope": ["portrait:read"],
            "jti": "ctx-nomaterial",
            "iat": now,
            "exp": now + 300,
            "contract_version": CONTEXT_CONTRACT_VERSION,
        },
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": KID},
    )
    with pytest.raises(ValueError):
        verify_context_token(token, audience="dps")


def test_verify_rejects_unknown_kid() -> None:
    _configure()
    now = int(time.time())
    token = jose_jwt.encode(
        {
            "iss": "openbase",
            "sub": "agent",
            "aud": "dps",
            "tenant_code": "acme",
            "scope": ["portrait:read"],
            "jti": "ctx-kid",
            "iat": now,
            "exp": now + 300,
            "contract_version": CONTEXT_CONTRACT_VERSION,
        },
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": "rotated-old-kid"},
    )
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_INVALID_TOKEN"
    )


def test_verify_rejects_non_numeric_iat_exp() -> None:
    _configure()
    token = _make_claims_token({"iat": "not-a-number", "exp": "not-a-number"})
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_INVALID_TOKEN"
    )


def test_verify_rejects_missing_sub_claim() -> None:
    _configure()
    token = _make_claims_token({"sub": ""})
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_INVALID_TOKEN"
    )


def test_verify_rejects_non_list_scope() -> None:
    _configure()
    token = _make_claims_token({"scope": "portrait:read"})
    assert _error_code(verify_context_token, token, audience="dps") == (
        "AUTH_MISSING_SCOPE"
    )


def test_is_context_token_shape_detection() -> None:
    _configure()
    token = _issue()
    assert is_context_token(token) is True
    assert is_context_token(None) is False
    assert is_context_token("ob_k_service-key") is False
    # 三段式但载荷非合法 JWT → False（不抛错）
    assert is_context_token("a.b.c") is False
    # 三段式合法 JWT 但非 ctx 契约版本 → False（普通用户 JWT/委托令牌）
    plain = jose_jwt.encode({"sub": "1", "type": "access"}, STRONG, algorithm="HS256")
    assert is_context_token(plain) is False


def test_apply_claims_skips_absent_optional_headers() -> None:
    headers: dict[str, str] = {}
    apply_context_claims_to_headers(headers, {"tenant_code": "acme"})
    assert headers == {"X-Tenant-ID": "acme"}


def test_expiry_cache_evicts_expired_entries_on_overflow() -> None:
    from openbase.modules.auth import context_tokens as context_tokens_module

    cache = context_tokens_module._ExpiryCache()
    expired_until = time.time() - 1
    monkeypatch_target = context_tokens_module._ExpiryCache
    original_max = monkeypatch_target.MAX_ENTRIES
    monkeypatch_target.MAX_ENTRIES = 3
    try:
        for index in range(3):
            cache.add(f"expired-{index}", expired_until)
        # 第 4 次 add 触发满员清理：过期条目先被逐出，不触发 clear 兜底
        cache.add("fresh", time.time() + 60)
        assert cache.contains("fresh") is True
        assert cache.contains("expired-0") is False
        # 全部未过期且满员 → clear 兜底分支
        for index in range(3):
            cache.add(f"live-{index}", time.time() + 60)
        cache.add("overflow", time.time() + 60)
        assert cache.contains("overflow") is True
    finally:
        monkeypatch_target.MAX_ENTRIES = original_max


def test_expiry_cache_contains_evicts_expired_entry() -> None:
    from openbase.modules.auth import context_tokens as context_tokens_module

    cache = context_tokens_module._ExpiryCache()
    cache.add("gone", time.time() - 1)
    assert cache.contains("gone") is False
    # 逐出后重复 contains 仍为 False（条目已删除）
    assert cache.contains("gone") is False


def _make_claims_token(overrides: dict) -> str:
    """以合法签名构造指定 claims 覆盖的上下文令牌（验签侧边界用）."""
    now = int(time.time())
    claims: dict = {
        "iss": "openbase",
        "sub": "agent",
        "aud": "dps",
        "tenant_code": "acme",
        "scope": ["portrait:read"],
        "jti": f"ctx-{uuid.uuid4().hex[:8]}",
        "iat": now,
        "exp": now + 300,
        "contract_version": CONTEXT_CONTRACT_VERSION,
    }
    claims.update(overrides)
    return jose_jwt.encode(
        claims,
        PRIVATE_PATH.read_text(encoding="utf-8"),
        algorithm="RS256",
        headers={"kid": KID},
    )
