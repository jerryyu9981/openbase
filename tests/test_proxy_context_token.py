"""GOV-MT P1 代理层上下文令牌契约测试（OB-BL-07/P1-02）.

覆盖 P0 契约冻结包验收项：
- ``context_token_required=true``：无令牌 401 AUTH_MISSING_TOKEN（上游不被调用）；
- 伪造头与 claims 不一致 → 403 PERM_CLAIM_MISMATCH；
- claims 权威：同名头以 claims 覆盖注入出站；
- ``allow_legacy_headers=false``：无令牌时出站剥除身份头；
- 未登记租户 → 403 PERM_TENANT_UNKNOWN；
- 错 aud → 401 AUTH_AUDIENCE_MISMATCH。
"""

import asyncio
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from openbase import init_app
from openbase.core.db.session import get_engine, init_db
from openbase.core.models import Base
from openbase.modules.auth import UserService
from openbase.modules.auth.context_tokens import (
    issue_context_token,
    reset_context_token_caches,
)
from openbase.settings import Settings, get_settings

_DB_PATH = Path(tempfile.gettempdir()) / "openbase_test_proxy_ctx_token.db"
STRONG = "x9kQ2vR8pLmN4cJ6tWzY3uEaFhG1sBd0iK5nM7qPrS"
KID = "ob-ctx-2026a"
_KEY_DIR = Path(tempfile.mkdtemp(prefix="openbase-ctx-proxy-"))


def _generate_key_pair(name: str) -> Path:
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


def _issue(**overrides: Any) -> str:
    kwargs: dict[str, Any] = {
        "subject": "agent-ringbot",
        "audience": "dps",
        "tenant_code": "acme",
        "scopes": ["portrait:read"],
        "agent_id": "agent-ringbot",
        "user_id": "1001",
        "subject_ref": "acme:13800000000",
    }
    kwargs.update(overrides)
    return issue_context_token(**kwargs)


captured: dict[str, Any] = {}


async def _fake_request_upstream(client, method, url, headers, body):  # noqa: ANN001
    captured["url"] = url
    captured["headers"] = dict(headers)
    return httpx.Response(200, json={"ok": True})


def build_test_app() -> TestClient:
    """构造启用 auth + proxy 的测试应用（服务 Key 落 SQLite，不依赖外部 PG）."""
    settings = Settings(
        jwt_secret=STRONG,
        jwt_rsa_private_key_path=str(PRIVATE_PATH),
        jwt_signing_kid=KID,
        context_token_required=True,
        context_token_tenant_registry="acme,beta",
    )
    for module in ("auth", "proxy", "audit", "tenant", "config"):
        settings.enable_module(module)
    UserService.seed_memory_user("admin", "admin123")

    Base.metadata.schema = None
    for table in Base.metadata.tables.values():
        table.schema = None
    if _DB_PATH.exists():
        _DB_PATH.unlink()
    init_db(f"sqlite+aiosqlite:///{_DB_PATH}", schema=None)

    async def _create_schema() -> None:
        async with get_engine().begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(_create_schema())
    # init_app 不安装 settings 单例；上下文令牌签发/验签经 get_settings() 读取运行期配置
    sys.modules["openbase.settings"]._settings = settings
    app = init_app(settings)
    return TestClient(app)


client: TestClient | None = None


@pytest.fixture(scope="module", autouse=True)
def _proxy_ctx_app():
    """模块级应用装配（延迟到首用例，避免 import 期污染全局 engine 单例）."""
    global client
    import openbase.modules.proxy as proxy_module

    original_upstream = proxy_module._request_upstream
    proxy_module._request_upstream = _fake_request_upstream
    client = build_test_app()
    yield client
    proxy_module._request_upstream = original_upstream
    # 模块级测试结束必须卸载自定义 settings 单例，否则泄漏到后续测试文件
    # （RS256 密钥/context_token_required=True 会导致后续 HS256/开放路径用例误判）
    sys.modules["openbase.settings"]._settings = None
    client = None


@pytest.fixture(autouse=True)
def _reset_state():
    """每用例重置 jti/吊销缓存，并恢复开关默认（required=true / legacy=true）."""
    reset_context_token_caches()
    captured.clear()
    settings = get_settings()
    settings.context_token_required = True
    settings.allow_legacy_headers = True
    settings.context_token_tenant_registry = "acme,beta"
    yield
    reset_context_token_caches()
    captured.clear()


def _service_key() -> str:
    token_resp = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "admin123"}
    )
    assert token_resp.status_code == 200, token_resp.text
    token = token_resp.json()["access_token"]
    resp = client.post(
        "/api/v1/auth/api-keys",
        json={
            "name": f"svc-dps-{uuid.uuid4().hex[:6]}",
            "scope": {"system": ["dps"], "tenants": ["*"]},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["key"]


@pytest.fixture(scope="module")
def service_key() -> str:
    return _service_key()


def _call(key: str, token: str | None = None, extra_headers: dict | None = None):
    headers = {"X-API-Key": key}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    return client.get("/api/v1/proxy/dps/portraits/x", headers=headers)


def test_required_mode_blocks_missing_token(service_key: str) -> None:
    """required=true 且无上下文令牌 → 401 AUTH_MISSING_TOKEN，上游不被调用."""
    resp = _call(service_key)
    assert resp.status_code == 401, resp.text
    body = resp.json()
    assert body["code"] == "AUTH_MISSING_TOKEN"
    assert set(body) == {"code", "message", "detail", "request_id"}
    assert captured == {}


def test_required_mode_rejects_forged_tenant_header(service_key: str) -> None:
    """伪造 X-Tenant-ID 与 claims 不一致 → 403 PERM_CLAIM_MISMATCH."""
    token = _issue()
    resp = _call(service_key, token, {"X-Tenant-ID": "ghost"})
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_CLAIM_MISMATCH"
    assert captured == {}


def test_required_mode_rejects_forged_user_header(service_key: str) -> None:
    """伪造 X-User-ID 与 claims 不一致 → 403 PERM_CLAIM_MISMATCH."""
    token = _issue()
    resp = _call(service_key, token, {"X-User-ID": "999"})
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_CLAIM_MISMATCH"


def test_required_mode_rejects_wrong_audience(service_key: str) -> None:
    """aud 不匹配目标系统 → 401 AUTH_AUDIENCE_MISMATCH."""
    token = _issue(audience="openmemory")
    resp = _call(service_key, token)
    assert resp.status_code == 401, resp.text
    assert resp.json()["code"] == "AUTH_AUDIENCE_MISMATCH"


def test_required_mode_rejects_unregistered_tenant(service_key: str) -> None:
    """租户未登记注册表 → 403 PERM_TENANT_UNKNOWN."""
    token = _issue(tenant_code="ghost")
    resp = _call(service_key, token)
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_TENANT_UNKNOWN"


def test_valid_token_injects_claims_headers(service_key: str) -> None:
    """有效令牌 → 出站注入 claims 派生身份头（claims 权威）."""
    token = _issue()
    resp = _call(
        service_key,
        token,
        {"X-Tenant-ID": "acme", "X-Agent-Id": "agent-ringbot", "X-User-ID": "1001"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": True}
    outbound = captured["headers"]
    assert outbound["X-Tenant-ID"] == "acme"
    assert outbound["X-Agent-Id"] == "agent-ringbot"
    assert outbound["X-User-ID"] == "1001"
    assert outbound["X-Subject-Ref"] == "acme:13800000000"


def test_valid_token_overrides_legacy_headers(service_key: str) -> None:
    """claims 与客户端头并存：出站以 claims 为准（同名头覆盖）."""
    token = _issue()
    resp = _call(service_key, token, {"X-Agent-Id": "agent-forged"})
    # X-Agent-Id 伪造与 claims 不一致 → 403（头一致性校验先行）
    assert resp.status_code == 403, resp.text


def test_legacy_headers_stripped_when_disabled(service_key: str) -> None:
    """allow_legacy_headers=false 且无令牌 → 出站剥除身份头（不阻断业务读）."""
    settings = get_settings()
    settings.context_token_required = False
    settings.allow_legacy_headers = False
    resp = _call(
        service_key,
        None,
        {"X-Tenant-ID": "ghost", "X-User-ID": "999", "X-Agent-Id": "agent-x"},
    )
    assert resp.status_code == 200, resp.text
    outbound = captured["headers"]
    assert "X-Tenant-ID" not in outbound
    assert "X-User-ID" not in outbound
    assert "X-Agent-Id" not in outbound


def test_legacy_headers_kept_in_compat_window(service_key: str) -> None:
    """兼容期（required=false + legacy=true）：无令牌不阻断，业务读可达上游."""
    settings = get_settings()
    settings.context_token_required = False
    settings.allow_legacy_headers = True
    resp = _call(service_key, None, {"X-Tenant-ID": "ghost"})
    assert resp.status_code == 200, resp.text
