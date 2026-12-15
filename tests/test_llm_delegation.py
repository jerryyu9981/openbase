"""委托令牌签发与 llm-proxy 影子模式测试（RB-DESIGN-IDENTITY-DELEGATION P1）."""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request as StarletteRequest

from openbase import init_app
from openbase.core.db.session import get_db
from openbase.modules import llm_proxy as llm_proxy_module
from openbase.modules.auth import UserService, delegation_tokens
from openbase.modules.auth.jwt import create_access_token, decode_access_token
from openbase.modules.auth.service_keys import ServiceKeyService
from openbase.settings import Settings

UPSTREAM_BASE = "http://127.0.0.1:8001"
LLM_API_KEY = "sk-openllm-test-00000000000000000000000000000000"
SUBJECT = "18002550245"
ACTOR = "ringbot-voice"
TENANT = "tenant-1"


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
        return FakeResponse(200, {"code": 0, "message": "success", "data": {"content": "ok"}})

    async def __aenter__(self) -> FakeAsyncClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    def stream(self, method: str, url: str, **kwargs):
        raise AssertionError("stream 不在本测试范围")


class FakeSession:
    """最小 DB 会话替身：验证不依赖外部 PG/SQLite 建库."""

    def add(self, obj) -> None:  # noqa: ANN001 - 仅满足审计写入调用
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """启用 auth + llm_proxy，替换上游客户端与 DB 会话，服务 Key 打桩."""
    settings = Settings()
    for module in (
        "auth",
        "proxy",
        "llm_proxy",
        "dps_proxy",
        "rag_proxy",
        "audit",
        "tenant",
        "config",
    ):
        settings.enable_module(module)
    settings.llm_api_key = LLM_API_KEY
    settings.llm_upstream_base = UPSTREAM_BASE
    # 单测固定为影子模式，避免本机 .env 的 on 配置污染断言。
    settings.llm_delegation_mode = "shadow"
    # 让模块内 get_settings() 使用本测试实例，避免读取本机 .env。
    # 注意 openbase.settings 包属性已被 Settings 实例占用，需从 sys.modules 取模块。
    import sys

    settings_module = sys.modules["openbase.settings"]
    monkeypatch.setattr(settings_module, "_settings", settings)
    UserService.seed_memory_user("admin", "admin123")
    app = init_app(settings)

    async def fake_get_db():
        yield FakeSession()

    app.dependency_overrides[get_db] = fake_get_db

    fake = FakeAsyncClient()
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: fake)
    delegation_tokens.reset_idempotency_cache()

    async def fake_lookup(cls, session, raw_key):
        if raw_key == "ob_k_llm_only":
            return {
                "id": "key-llm",
                "name": ACTOR,
                "scope": {"system": ["llm"], "tenants": ["*"]},
                "tenant_code": TENANT,
            }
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


def _issue(client: TestClient, **overrides) -> dict:
    body = {
        "subject": SUBJECT,
        "audience": "openbase-llm-proxy",
        "scopes": ["llm:chat"],
        "ttl_seconds": 120,
        "call_session_id": "call-1",
    }
    body.update(overrides)
    resp = client.post(
        "/api/v1/auth/delegate",
        json=body,
        headers={"X-API-Key": "ob_k_test_delegate"},
    )
    return resp


def _request_scope(path: str = "/api/v1/llm-proxy/chat") -> dict:
    return {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("test", 80),
        "state": {},
    }


def _delegated_token(aud: str = "openbase-llm-proxy", scope=("llm:chat",), ttl: int = 120) -> str:
    return create_access_token(
        SUBJECT,
        tenant_code=TENANT,
        extra={
            "aud": aud,
            "scope": list(scope),
            "act": {"sub": ACTOR},
            "jti": "d-test-1",
            "role": "delegated_end_user",
            "call_session_id": "call-1",
        },
        ttl_seconds=ttl,
    )


def test_delegate_issue_returns_short_lived_token(client: TestClient) -> None:
    resp = _issue(client)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["token_type"] == "Bearer"
    assert body["subject"] == SUBJECT
    assert body["aud"] == "openbase-llm-proxy"
    assert body["expires_in"] == 120
    assert body["jti"].startswith("d-")

    payload = decode_access_token(body["access_token"])
    assert payload is not None
    assert payload["sub"] == SUBJECT
    assert payload["tenant_code"] == TENANT
    assert payload["aud"] == "openbase-llm-proxy"
    assert payload["scope"] == ["llm:chat"]
    assert payload["act"] == {"sub": ACTOR, "uid": 136}
    assert payload["role"] == "delegated_end_user"
    assert payload["exp"] - payload["iat"] == 120


def test_delegate_idempotent_within_session(client: TestClient) -> None:
    first = _issue(client)
    second = _issue(client)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["jti"] == second.json()["jti"]
    assert first.json()["access_token"] == second.json()["access_token"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"subject": "bad subject !"},
        {"audience": "other-service"},
        {"scopes": ["llm:admin"]},
        {"scopes": []},
        {"ttl_seconds": 30},
        {"ttl_seconds": 301},
    ],
)
def test_delegate_rejects_invalid_request(client: TestClient, overrides: dict) -> None:
    resp = _issue(client, **overrides)
    assert resp.status_code == 400, resp.text


def test_delegate_rejects_invalid_service_key(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/auth/delegate",
        json={"subject": SUBJECT},
        headers={"X-API-Key": "ob_k_wrong"},
    )
    assert resp.status_code == 401, resp.text


def test_llm_chat_shadow_logs_expected_headers_without_switching(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    token = _issue(client).json()["access_token"]
    caplog.set_level(logging.INFO, logger="openbase.llm_proxy")

    resp = client.post(
        "/api/v1/llm-proxy/chat",
        json={"model": "m", "messages": []},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text

    call = client.fake.request_calls[0]  # type: ignore[attr-defined]
    headers = call["headers"]
    # 影子模式：实际转发仍为执行服务主体，不切换为来电者身份
    assert headers["X-User-ID"] == ACTOR
    assert headers["X-Agent-Id"] == ACTOR
    assert headers["X-Tenant-ID"] == TENANT
    assert headers["X-Subject-ID"] == f"{TENANT}_{ACTOR}"

    records = [r for r in caplog.records if "delegation shadow" in r.getMessage()]
    assert records, "影子模式未记录预期改写日志"
    expected = records[0].expected_headers
    assert expected["X-User-ID"] == SUBJECT
    assert expected["X-Subject-ID"] == f"{TENANT}_{SUBJECT}"
    assert expected["X-Agent-Id"] == ACTOR
    assert expected["X-User-Role"] == "delegated_end_user"


def test_build_headers_on_mode_applies_delegated_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_proxy_module, "_delegation_mode", lambda: "on")
    user = delegation_tokens.delegated_user_context(decode_access_token(_delegated_token()))
    headers = llm_proxy_module._build_upstream_headers(
        StarletteRequest(_request_scope()), user
    )
    assert headers["X-User-ID"] == SUBJECT
    assert headers["X-Subject-ID"] == f"{TENANT}_{SUBJECT}"
    assert headers["X-Tenant-ID"] == TENANT
    assert headers["X-Org-ID"] == TENANT
    assert headers["X-User-Role"] == "delegated_end_user"
    assert headers["X-Agent-Id"] == ACTOR
    assert headers["Authorization"].startswith("Bearer sk-openllm-")


def test_build_headers_shadow_keeps_service_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_proxy_module, "_delegation_mode", lambda: "shadow")
    user = delegation_tokens.delegated_user_context(decode_access_token(_delegated_token()))
    headers = llm_proxy_module._build_upstream_headers(
        StarletteRequest(_request_scope()), user
    )
    assert headers["X-User-ID"] == ACTOR
    assert headers["X-Subject-ID"] == f"{TENANT}_{ACTOR}"
    assert headers["X-Agent-Id"] == ACTOR


def test_delegate_token_rejected_on_non_chat_endpoint(client: TestClient) -> None:
    token = _issue(client).json()["access_token"]
    resp = client.get(
        "/api/v1/llm-proxy/models",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403, resp.text


def test_chat_rejects_delegate_token_with_wrong_audience(client: TestClient) -> None:
    token = _delegated_token(aud="other-service")
    resp = client.post(
        "/api/v1/llm-proxy/chat",
        json={"model": "m", "messages": []},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_FORBIDDEN"


def test_chat_rejects_delegate_token_without_llm_scope(client: TestClient) -> None:
    token = _delegated_token(scope=("memory:read",))
    resp = client.post(
        "/api/v1/llm-proxy/chat",
        json={"model": "m", "messages": []},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403, resp.text


def test_chat_expired_delegate_token_returns_401(client: TestClient) -> None:
    token = _delegated_token(ttl=-10)
    resp = client.post(
        "/api/v1/llm-proxy/chat",
        json={"model": "m", "messages": []},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 401, resp.text


# ---------------------------------------------------------------- P3 代理委托
def test_issue_memory_token_and_key_scope_enforced(client: TestClient) -> None:
    ok = _issue(
        client,
        audience="openbase-memory-proxy",
        scopes=["memory:read", "memory:write"],
        call_session_id="call-memory",
    )
    assert ok.status_code == 200, ok.text
    payload = decode_access_token(ok.json()["access_token"])
    assert payload is not None
    assert payload["aud"] == "openbase-memory-proxy"
    assert payload["scope"] == ["memory:read", "memory:write"]

    denied = client.post(
        "/api/v1/auth/delegate",
        json={
            "subject": SUBJECT,
            "audience": "openbase-memory-proxy",
            "scopes": ["memory:read"],
            "ttl_seconds": 120,
            "call_session_id": "call-memory",
        },
        headers={"X-API-Key": "ob_k_llm_only"},
    )
    assert denied.status_code == 403, denied.text


def test_issue_rejects_mismatched_audience_scope(client: TestClient) -> None:
    resp = _issue(
        client,
        audience="openbase-memory-proxy",
        scopes=["llm:chat"],
        call_session_id="call-bad",
    )
    assert resp.status_code in (400, 422), resp.text


def test_idempotency_distinguishes_audience_and_scopes(client: TestClient) -> None:
    llm = _issue(client).json()
    memory = _issue(
        client,
        audience="openbase-memory-proxy",
        scopes=["memory:read"],
        call_session_id="call-1",
    ).json()
    assert llm["access_token"] != memory["access_token"]
    assert llm["jti"] != memory["jti"]


def test_memory_proxy_accepts_delegated_subject(client: TestClient) -> None:
    token = _issue(
        client,
        audience="openbase-memory-proxy",
        scopes=["memory:read"],
        call_session_id="call-memory",
    ).json()["access_token"]
    resp = client.post(
        "/api/v1/memory-proxy/recall",
        json={"query": "hi", "user_id": SUBJECT},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text


def test_memory_proxy_rejects_delegated_subject_mismatch(client: TestClient) -> None:
    token = _issue(
        client,
        audience="openbase-memory-proxy",
        scopes=["memory:read"],
        call_session_id="call-memory",
    ).json()["access_token"]
    resp = client.post(
        "/api/v1/memory-proxy/recall",
        json={"query": "hi", "user_id": "19999999999"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403, resp.text


def test_memory_proxy_rejects_wrong_audience_or_scope(client: TestClient) -> None:
    wrong_aud = _issue(
        client,
        audience="openbase-dps-proxy",
        scopes=["profile:read"],
        call_session_id="call-x",
    ).json()["access_token"]
    resp = client.post(
        "/api/v1/memory-proxy/recall",
        json={"query": "hi", "user_id": SUBJECT},
        headers={"Authorization": f"Bearer {wrong_aud}"},
    )
    assert resp.status_code == 403, resp.text

    wrong_scope = _issue(
        client,
        audience="openbase-memory-proxy",
        scopes=["memory:write"],
        call_session_id="call-y",
    ).json()["access_token"]
    resp = client.post(
        "/api/v1/memory-proxy/recall",
        json={"query": "hi", "user_id": SUBJECT},
        headers={"Authorization": f"Bearer {wrong_scope}"},
    )
    assert resp.status_code == 403, resp.text


def test_dps_proxy_accepts_profile_scope_and_checks_subject(client: TestClient) -> None:
    token = _issue(
        client,
        audience="openbase-dps-proxy",
        scopes=["profile:read"],
        call_session_id="call-profile",
    ).json()["access_token"]
    ok = client.get(
        f"/api/v1/dps-proxy/portraits/by-external/{SUBJECT}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ok.status_code == 200, ok.text
    call = [c for c in client.fake.request_calls if "/portrait/" in c["url"]][-1]  # type: ignore[attr-defined]
    headers = call["headers"]
    # DPS M1 仅消费 X-User-ID：委托时填 Key 归属主体（act.uid），并降级为只读角色
    assert headers["X-User-ID"] == "136"
    assert headers["X-Subject-ID"] == f"{TENANT}_{SUBJECT}"
    assert headers["X-Agent-Id"] == ACTOR
    assert headers["X-User-Role"] == "user"

    denied = client.get(
        "/api/v1/dps-proxy/portraits/by-external/19999999999",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert denied.status_code == 403, denied.text


def test_rag_proxy_accepts_rag_scope(client: TestClient) -> None:
    token = _issue(
        client,
        audience="openbase-rag-proxy",
        scopes=["rag:query"],
        call_session_id="call-rag",
    ).json()["access_token"]
    resp = client.post(
        "/api/v1/rag-proxy/collections/c1/query/retrieve",
        json={"query": "hi"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    call = [c for c in client.fake.request_calls if "retrieve" in c["url"]][-1]  # type: ignore[attr-defined]
    # OpenRAG 不识别 delegated_end_user，委托只读需降为 user 防止 ROLE_UNMAPPED
    assert call["headers"]["X-User-Role"] == "user"
