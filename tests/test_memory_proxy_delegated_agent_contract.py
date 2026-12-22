"""委托通道 metadata.agent_id 落值契约测试（ENV-380-08③ / 方案文档 §4.1）.

契约基座：《OpenMemory 记忆归属主键统一跨仓架构约定书》v1.0.2 §A2 落值责任面——
``metadata.agent_id`` 落值方 = 调用方请求 payload（RingBot 经 memory-proxy 写入时
请求体 metadata 携带），OpenBase 网关段**透传不剥离不伪造**，OpenMemory 服务端
透传落列不盖戳。本文件锁定网关段（memory-proxy）契约：

1. 委托通道写路径：payload 携带 metadata.agent_id → 出站请求体原值透传；
2. 委托通道缺省形态：payload 不带 agent_id → 出站不注入（不伪造归属）；
3. 用户 JWT 直写通道：网关不注入 agent_id（claims 主体无 agent_id 口径）；
   调用方显式携带时同样透传（代理为透明转发，值域责任在调用方）。
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from openbase import init_app
from openbase.modules.auth import UserService, delegation_tokens
from openbase.modules.auth.service_keys import ServiceKeyService
from openbase.settings import Settings

SUBJECT = "18002550245"
TENANT = "tenant-1"
ACTOR = "ringbot-voice"
DELEGATION_AGENT = "ringbot-voice-delegation-p3"


class FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload, ensure_ascii=False)
        self.content = self.text.encode()
        self.headers = {"content-type": "application/json"}

    def json(self) -> dict:
        return self._payload


class FakeAsyncClient:
    def __init__(self, *args, **kwargs):
        self.request_calls: list[dict] = []

    async def request(self, method: str, url: str, **kwargs) -> FakeResponse:
        self.request_calls.append({"method": method, "url": url, **kwargs})
        return FakeResponse(
            200,
            {"memory_id": "mem-agent-contract", "status": "success", "memory": None},
        )

    async def __aenter__(self) -> FakeAsyncClient:
        return self

    async def __aexit__(self, *args) -> None:
        return None


class FakeSession:
    def add(self, obj) -> None:  # noqa: ANN001 - 仅满足审计写入调用
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """启用 auth + proxy（memory_proxy 归属 proxy 模块），上游 httpx 打桩."""
    settings = Settings()
    for module in ("auth", "proxy", "audit", "tenant", "config"):
        settings.enable_module(module)
    import sys

    settings_module = sys.modules["openbase.settings"]
    monkeypatch.setattr(settings_module, "_settings", settings)
    UserService.seed_memory_user("admin", "admin123")
    app = init_app(settings)

    from openbase.core.db.session import get_db

    async def fake_get_db():
        yield FakeSession()

    app.dependency_overrides[get_db] = fake_get_db

    fake = FakeAsyncClient()
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: fake)
    delegation_tokens.reset_idempotency_cache()

    async def fake_lookup(cls, session, raw_key):  # noqa: ANN001
        if raw_key != "ob_k_test_delegate":
            return None
        return {
            "id": "key-1",
            "name": ACTOR,
            "scope": {"system": ["*"], "tenants": ["*"]},
            "tenant_code": TENANT,
            "created_by": 136,
        }

    monkeypatch.setattr(ServiceKeyService, "lookup", classmethod(fake_lookup))
    tc = TestClient(app)
    tc.fake = fake  # type: ignore[attr-defined]
    return tc


def _user_token(client: TestClient) -> str:
    resp = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "admin123"}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _delegated_token(client: TestClient) -> str:
    resp = client.post(
        "/api/v1/auth/delegate",
        json={
            "subject": SUBJECT,
            "audience": "openbase-memory-proxy",
            "scopes": ["memory:write"],
            "ttl_seconds": 120,
            "call_session_id": "call-agent-contract",
        },
        headers={"X-API-Key": "ob_k_test_delegate"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _upstream_body(client: TestClient) -> dict:
    calls = client.fake.request_calls  # type: ignore[attr-defined]
    assert calls, "上游转发未发生"
    return calls[-1]["json"]


def test_delegated_write_passthrough_agent_id(client: TestClient) -> None:
    """委托通道：payload 携带 metadata.agent_id → 出站原值透传（不剥离不伪造）."""
    resp = client.post(
        "/api/v1/memory-proxy/remember",
        json={
            "content": "委托通道 agent_id 透传契约",
            "user_id": SUBJECT,
            "metadata": {"agent_id": DELEGATION_AGENT, "turn_id": "t-1"},
        },
        headers={"Authorization": f"Bearer {_delegated_token(client)}"},
    )
    assert resp.status_code == 200, resp.text
    body = _upstream_body(client)
    assert body["metadata"]["agent_id"] == DELEGATION_AGENT


def test_delegated_write_without_agent_id_not_forged(client: TestClient) -> None:
    """委托通道缺省形态：payload 不带 agent_id → 出站不注入（不伪造归属）."""
    resp = client.post(
        "/api/v1/memory-proxy/remember",
        json={"content": "委托通道无 agent_id", "user_id": SUBJECT},
        headers={"Authorization": f"Bearer {_delegated_token(client)}"},
    )
    assert resp.status_code == 200, resp.text
    body = _upstream_body(client)
    metadata = body.get("metadata") or {}
    assert not metadata.get("agent_id")


def test_user_channel_no_agent_id_injection(client: TestClient) -> None:
    """用户 JWT 直写通道：网关不注入 agent_id（claims 主体无 agent_id 口径）."""
    resp = client.post(
        "/api/v1/memory-proxy/remember",
        json={"content": "用户通道不注入 agent_id", "user_id": "1"},
        headers={"Authorization": f"Bearer {_user_token(client)}"},
    )
    assert resp.status_code == 200, resp.text
    body = _upstream_body(client)
    metadata = body.get("metadata") or {}
    assert not metadata.get("agent_id")


def test_user_channel_explicit_agent_id_passthrough(client: TestClient) -> None:
    """用户通道显式携带：透明转发原则，调用方值原样透传（值域责任在调用方）."""
    resp = client.post(
        "/api/v1/memory-proxy/remember",
        json={
            "content": "用户通道显式 agent_id 透传",
            "user_id": "1",
            "metadata": {"agent_id": "caller-explicit-agent"},
        },
        headers={"Authorization": f"Bearer {_user_token(client)}"},
    )
    assert resp.status_code == 200, resp.text
    body = _upstream_body(client)
    assert body["metadata"]["agent_id"] == "caller-explicit-agent"
