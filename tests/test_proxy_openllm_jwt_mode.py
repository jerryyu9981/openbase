"""GOV-MT P2 收口对齐：通用代理 openllm 腿出站鉴权模式切换（llm_upstream_auth 三档）单测.

背景：llm_proxy 已按 OPENBASE_LLM_UPSTREAM_AUTH 切换出站鉴权（jwt 档签发
ctx-jwt-v1），但通用 /proxy 的 openllm 腿仍无条件注入静态 sk- API Key；
OpenLLM 侧 P2-03 收口吊销全部静态 Key 后产生存量 401 回归。

覆盖：
- jwt 档 + 出站身份头（X-User-ID/X-Tenant-ID）：Authorization 切换为
  Bearer <ctx-jwt-v1>，claims 与出站身份头同源（sub/tenant_code/scope）；
- jwt 档无身份头（匿名/服务 Key 无主体映射）：回落静态 Key 并 WARN 留痕
  （通用 /proxy 为多通道漏斗，服务 Key 监控路径不因 fail-closed 中断）；
- api_key / shadow 档：维持静态 Key 注入（行为零变化）。
"""

import logging
import sys
import tempfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from openbase.modules.auth.context_tokens import (
    CONTEXT_CONTRACT_VERSION,
    reset_context_token_caches,
    verify_context_token,
)
from openbase.modules.protocol_headers import HEADER_TENANT_ID, HEADER_USER_ID
from openbase.modules.proxy import _inject_upstream_credentials

STRONG = "x9kQ2vR8pLmN4cJ6tWzY3uEaFhG1sBd0iK5nM7qPrS"
KID = "ob-ctx-2026a"
GLOBAL_KEY = "sk-openllm-global-key"

_KEY_DIR = Path(tempfile.mkdtemp(prefix="openbase-proxy-openllm-jwt-"))


def _generate_key_pair() -> Path:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_path = _KEY_DIR / "private.pem"
    private_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return private_path


PRIVATE_PATH = _generate_key_pair()


def _settings_module():
    # openbase/__init__.py 将包属性 settings 覆盖为实例；须经 sys.modules 取真模块
    return sys.modules["openbase.settings"]


@pytest.fixture(autouse=True)
def _reset_settings():
    """每个用例重置 settings 单例与 jti/吊销缓存，避免跨用例污染."""
    _settings_module()._settings = None
    reset_context_token_caches()
    yield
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
    }
    values.update(overrides)
    settings = _settings_module().Settings(**values)
    _settings_module()._settings = settings
    return settings


def _identity_headers() -> dict[str, str]:
    """模拟 build_outbound_headers 已装配的主体身份头."""
    return {HEADER_USER_ID: "42", HEADER_TENANT_ID: "tenant-001"}


def test_jwt_mode_mints_context_token_from_identity_headers() -> None:
    """jwt 档 + 主体身份头：出站切换 ctx-jwt-v1，claims 与身份头同源."""
    _configure(llm_upstream_auth="jwt")
    headers = _inject_upstream_credentials("openllm", _identity_headers())
    token = headers["Authorization"].removeprefix("Bearer ")
    assert token != GLOBAL_KEY
    claims = verify_context_token(token, audience="openllm")
    assert claims["sub"] == "42"
    assert claims["tenant_code"] == "tenant-001"
    assert "llm:chat" in claims["scope"]
    assert claims["contract_version"] == CONTEXT_CONTRACT_VERSION


def test_jwt_mode_without_identity_headers_falls_back_to_api_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """jwt 档无主体身份头：回落静态 Key（服务 Key 通道不中断）并 WARN 留痕."""
    _configure(llm_upstream_auth="jwt")
    with caplog.at_level(logging.WARNING, logger="openbase.proxy"):
        headers = _inject_upstream_credentials("openllm", {})
    assert headers["Authorization"] == f"Bearer {GLOBAL_KEY}"
    assert any(
        "openllm jwt mode without subject identity" in record.getMessage()
        for record in caplog.records
    )


def test_api_key_mode_keeps_static_bearer() -> None:
    """api_key 档：维持静态 API Key Bearer（行为零变化）."""
    _configure(llm_upstream_auth="api_key")
    headers = _inject_upstream_credentials("openllm", _identity_headers())
    assert headers["Authorization"] == f"Bearer {GLOBAL_KEY}"


def test_shadow_mode_keeps_static_bearer() -> None:
    """shadow 档：出站仍静态 API Key（通用代理不重复实现影子观测）."""
    _configure(llm_upstream_auth="shadow")
    headers = _inject_upstream_credentials("openllm", _identity_headers())
    assert headers["Authorization"] == f"Bearer {GLOBAL_KEY}"
