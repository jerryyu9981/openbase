"""GOV-MT P2 收口：llm_proxy 出站鉴权切换（llm_upstream_auth 三档）单测.

覆盖：
- api_key（默认）：Bearer <llm_api_key> 行为零变化；
- 非法配置值回落 api_key 并告警；
- shadow：出站仍 API Key，旁路签发+本地验签 ctx-jwt-v1（aud=openllm）观测；
  RS256 材料缺失仅 WARN 不阻断主流程；
- jwt：出站 Authorization 切换为 Bearer <ctx-jwt-v1>，claims 与出站身份头同源
  （sub==X-User-ID、tenant_code==X-Tenant-ID、scope 含 llm:chat）；
  身份缺失 / RS256 材料缺失 fail-closed（SYS_500）。
"""

import logging
import sys
import tempfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.requests import Request as StarletteRequest

from openbase.core.errors import BaseError
from openbase.core.security.jwt_keys import clear_key_cache
from openbase.modules import llm_proxy as llm_proxy_module
from openbase.modules.auth.context_tokens import (
    CONTEXT_CONTRACT_VERSION,
    reset_context_token_caches,
    verify_context_token,
)

STRONG = "x9kQ2vR8pLmN4cJ6tWzY3uEaFhG1sBd0iK5nM7qPrS"
KID = "ob-ctx-2026a"
GLOBAL_KEY = "sk-openllm-global-key"

_KEY_DIR = Path(tempfile.mkdtemp(prefix="openbase-llm-upstream-auth-"))


def _generate_key_pair(name: str) -> Path:
    """生成 RSA 密钥对并写 PEM 文件，返回私钥路径."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_path = _KEY_DIR / f"{name}-private.pem"
    private_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return private_path


PRIVATE_PATH = _generate_key_pair("current")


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
    """构造并注入 settings 单例（RS256 材料默认齐备，llm 配置可覆盖）."""
    values: dict[str, object] = {
        "env": "development",
        "jwt_secret": STRONG,
        "jwt_rsa_private_key_path": str(PRIVATE_PATH),
        "jwt_signing_kid": KID,
        "llm_api_key": GLOBAL_KEY,
        # 显式固定默认档：避免本地 .env（OPENBASE_LLM_UPSTREAM_AUTH=jwt）泄漏进测试
        "llm_upstream_auth": "api_key",
    }
    values.update(overrides)
    settings = _settings_module().Settings(**values)
    _settings_module()._settings = settings
    return settings


def _make_request() -> StarletteRequest:
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/openllm/v1/models",
        "raw_path": b"/openllm/v1/models",
        "query_string": b"",
        "root_path": "",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("test", 80),
        "state": {},
    }
    return StarletteRequest(scope)


def _user() -> dict:
    return {"id": "42", "tenant_code": "tenant-001", "role": "admin"}


def test_default_mode_uses_api_key_bearer() -> None:
    """默认（api_key 档）：出站 Authorization 保持既有租户级 API Key Bearer."""
    _configure()
    headers = llm_proxy_module._build_upstream_headers(_make_request(), _user())
    assert headers["Authorization"] == f"Bearer {GLOBAL_KEY}"
    assert headers["X-Tenant-ID"] == "tenant-001"


def test_invalid_mode_falls_back_to_api_key(caplog: pytest.LogCaptureFixture) -> None:
    """非法配置值 → 回落 api_key 并告警（与 llm_delegation_mode 同口径）."""
    _configure(llm_upstream_auth="bogus")
    with caplog.at_level(logging.WARNING, logger="openbase.llm_proxy"):
        headers = llm_proxy_module._build_upstream_headers(_make_request(), _user())
    assert headers["Authorization"] == f"Bearer {GLOBAL_KEY}"
    assert any(
        "invalid llm_upstream_auth" in record.getMessage()
        for record in caplog.records
    )


def test_shadow_mode_keeps_api_key_and_logs_verification(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """shadow 档：出站仍 API Key；旁路签发+验签 ctx-jwt-v1 成功并留痕."""
    _configure(llm_upstream_auth="shadow")
    with caplog.at_level(logging.INFO, logger="openbase.llm_proxy"):
        headers = llm_proxy_module._build_upstream_headers(_make_request(), _user())
    assert headers["Authorization"] == f"Bearer {GLOBAL_KEY}"
    assert any(
        "llm-proxy upstream auth shadow ok" in record.getMessage()
        for record in caplog.records
    )


def test_shadow_mode_without_rs256_warns_and_keeps_api_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """shadow 档 RS256 材料缺失：仅 WARN 观测，不阻断、不改变出站鉴权."""
    _configure(llm_upstream_auth="shadow", jwt_rsa_private_key_path="")
    with caplog.at_level(logging.WARNING, logger="openbase.llm_proxy"):
        headers = llm_proxy_module._build_upstream_headers(_make_request(), _user())
    assert headers["Authorization"] == f"Bearer {GLOBAL_KEY}"
    assert any(
        "llm-proxy upstream auth shadow unavailable" in record.getMessage()
        for record in caplog.records
    )


def test_jwt_mode_replaces_authorization_with_context_token() -> None:
    """jwt 档：出站切换为 ctx-jwt-v1；claims 与出站身份头同源（claims 权威）."""
    _configure(llm_upstream_auth="jwt")
    headers = llm_proxy_module._build_upstream_headers(_make_request(), _user())
    token = headers["Authorization"].removeprefix("Bearer ")
    assert token != GLOBAL_KEY
    claims = verify_context_token(token, audience="openllm")
    assert claims["sub"] == headers["X-User-ID"] == "42"
    assert claims["tenant_code"] == headers["X-Tenant-ID"] == "tenant-001"
    assert "llm:chat" in claims["scope"]
    assert claims["contract_version"] == CONTEXT_CONTRACT_VERSION


def test_jwt_mode_fail_closed_without_identity() -> None:
    """jwt 档匿名/无身份来源（user=None）：无法构造 claims → fail-closed 拒绝."""
    _configure(llm_upstream_auth="jwt")
    with pytest.raises(BaseError) as exc_info:
        llm_proxy_module._build_upstream_headers(_make_request(), None)
    assert exc_info.value.code.value == "SYS_500"


def test_jwt_mode_fail_closed_without_rs256() -> None:
    """jwt 档 RS256 材料未配置：签发即拒绝（fail-closed），不回落静态 Key."""
    _configure(llm_upstream_auth="jwt", jwt_rsa_private_key_path="")
    with pytest.raises(BaseError) as exc_info:
        llm_proxy_module._build_upstream_headers(_make_request(), _user())
    assert exc_info.value.code.value == "SYS_500"
