"""P4-06 OpenBase 代理契约测试（gov-mt-p0 §5.5 P4-06）。

契约：remember/recall/PATCH/list/forget 五端点，**代理通道（经 OpenBase
/api/v1/memory-proxy/*）与直连通道（OpenMemory 原生端点）行为一致**：

- 代理只透传语义、不改变行为：上游状态码与业务错误码保真透传
  （伪造 metadata 作用域字段 → 403 ``PERM_CLAIM_MISMATCH``；agent 改不可变
  字段 → 403 ``PERM_IMMUTABLE_FIELD``；跨作用域 → 404）；
- 代理注入作用域身份头（X-Tenant-ID/X-Agent-Id/X-User-ID），同租户 A/B
  智能体的隔离语义由身份头在上游生效；
- 直连写 403（OpenMemory P4-05 契约）：代理通道持服务 Key + X-Proxy-Source
  放行，直连通道写请求 → ``PERM_WRITE_PATH_FORBIDDEN``；
- 上游不可达 → 502 fail-closed，无本地写回退。

上游用契约模拟器（按 OpenMemory P4 已落地语义，见 OpenMemory 实施方案
v1.0.0 §3）模拟，避免跨仓联调依赖。
"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from openbase import init_app
from openbase.modules.auth import UserService
from openbase.modules.auth.jwt import create_access_token
from openbase.modules.protocol_headers.constants import PROXY_SOURCE_MEMORY
from openbase.settings import Settings

UPSTREAM_BASE = "http://127.0.0.1:8020"
API_KEY = "openbase-gw-key-20260830"
SUBJECT = "18002550245"
ACTOR_AGENT_A = "agent-a"
TENANT = "tenant-1"

#: OpenMemory P4-01 作用域六键（契约对齐：src/openmemory/memory/scope_metadata.py）
SCOPE_KEYS = (
    "tenant_code",
    "agent_id",
    "user_id",
    "session_id",
    "turn_id",
    "schema_version",
)


class FakeResponse:
    """模拟 httpx.Response（含 content/headers，供上游观测汇聚）."""

    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload, ensure_ascii=False)
        self.content = self.text.encode()
        self.headers = {"content-type": "application/json"}

    def json(self) -> dict:
        return self._payload


class ContractUpstreamClient:
    """OpenMemory P4 契约语义模拟上游（双通道一致的基准实现）.

    - 代理通道（带 X-API-Key + X-Proxy-Source）：按 OpenMemory P4 语义处理；
    - 直连通道（无 X-API-Key / X-Proxy-Source）：写方法一律 403
      ``PERM_WRITE_PATH_FORBIDDEN``（P4-05 写路径收口）。
    """

    def __init__(self, *args, **kwargs):
        self.request_calls: list[dict] = []
        self.fail_with: Exception | None = None

    async def __aenter__(self) -> ContractUpstreamClient:
        return self

    async def __aexit__(self, *args) -> None:
        return None

    async def request(self, method: str, url: str, **kwargs) -> FakeResponse:
        self.request_calls.append({"method": method, "url": url, **kwargs})
        if self.fail_with is not None:
            raise self.fail_with
        headers = kwargs.get("headers") or {}
        body = kwargs.get("json") or {}
        path = urlparse(url).path
        # 直连通道（绕过 OpenBase）：写方法一律拒绝（P4-05）
        if not headers.get("X-API-Key") or not headers.get("X-Proxy-Source"):
            if method in {"POST", "PATCH", "PUT", "DELETE"}:
                return FakeResponse(
                    403,
                    {
                        "code": "PERM_WRITE_PATH_FORBIDDEN",
                        "message": "direct write forbidden; use OpenBase proxy",
                    },
                )
            return FakeResponse(
                401, {"error": "AUTHENTICATION_ERROR", "message": "missing service key"}
            )
        tenant = headers.get("X-Tenant-ID")
        if not tenant:
            return FakeResponse(
                401, {"code": "AUTH_TENANT_ID_MISSING", "message": "missing tenant"}
            )
        agent = headers.get("X-Agent-Id")
        meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}

        if method == "POST" and path == "/api/v1/remember":
            # P4-02：请求侧作用域字段与 claims 不一致 → 403
            if agent and meta.get("agent_id") and str(meta["agent_id"]) != agent:
                return FakeResponse(
                    403,
                    {
                        "code": "PERM_CLAIM_MISMATCH",
                        "message": "metadata.agent_id conflicts with claims",
                    },
                )
            if meta.get("tenant_code") and str(meta["tenant_code"]) != tenant:
                return FakeResponse(
                    403,
                    {
                        "code": "PERM_CLAIM_MISMATCH",
                        "message": "metadata.tenant_code conflicts with claims",
                    },
                )
            return FakeResponse(200, {"memory_id": "mem-p4-1", "status": "success"})

        if method == "POST" and path == "/api/v1/recall":
            # agent 维度过滤：A/B 智能体互不可见（由 X-Agent-Id 语义在上游生效）
            scope_prefix = f"mem-{agent}" if agent else "mem-u"
            return FakeResponse(
                200,
                {"results": [{"memory_id": f"{scope_prefix}-1"}], "filters": body.get("filters")},
            )

        if method == "PATCH" and path.startswith("/api/v1/memories/"):
            # P4-03：agent 禁改 owner/supersedes/作用域
            if agent:
                immutable = [k for k in ("owner", "user_id", "agent_id") if k in body]
                immutable += [f"metadata.{k}" for k in (*SCOPE_KEYS, "supersedes") if k in meta]
                if immutable:
                    return FakeResponse(
                        403,
                        {
                            "code": "PERM_IMMUTABLE_FIELD",
                            "message": "immutable fields",
                            "data": {"fields": immutable},
                        },
                    )
            return FakeResponse(200, {"memory_id": path.rsplit("/", 1)[-1], "status": "success"})

        if method == "GET" and path == "/api/v1/memories":
            query = parse_qs(urlparse(url).query)
            return FakeResponse(
                200,
                {
                    "items": [],
                    "total": 0,
                    "offset": int(query.get("offset", ["0"])[0]),
                    "limit": int(query.get("limit", ["20"])[0]),
                },
            )

        if method == "POST" and path == "/api/v1/forget":
            return FakeResponse(
                200, {"memory_ids": ["mem-p4-1"], "status": "success", "mode": "soft"}
            )

        return FakeResponse(404, {"error": "NOT_FOUND", "message": "unknown path"})


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """启用 auth+proxy 的应用，替换上游为契约模拟器."""
    settings = Settings()
    for module in ("auth", "proxy", "audit", "tenant", "config"):
        settings.enable_module(module)
    settings.memory_api_key = API_KEY
    settings.memory_upstream_base = UPSTREAM_BASE
    import sys

    monkeypatch.setattr(sys.modules["openbase.settings"], "_settings", settings)
    UserService.seed_memory_user("admin", "admin123")
    app = init_app(settings)
    upstream = ContractUpstreamClient()
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: upstream)
    tc = TestClient(app)
    tc.upstream = upstream  # type: ignore[attr-defined]
    return tc


def _user_token(client: TestClient) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _agent_token(scope: tuple[str, ...], actor: str = ACTOR_AGENT_A) -> str:
    """铸造面向 memory-proxy 的委托令牌（subject_type=agent，§3.6 形态 A）."""
    return create_access_token(
        SUBJECT,
        tenant_code=TENANT,
        extra={
            "aud": PROXY_SOURCE_MEMORY,
            "scope": list(scope),
            "act": {"sub": actor},
            "jti": "d-p4-1",
            "role": "delegated_end_user",
            "call_session_id": "call-p4",
        },
        ttl_seconds=120,
    )


# ---------------------------------------------------------------------------
# remember：作用域头注入 + 伪造作用域字段被服务端拒绝（透传保真）
# ---------------------------------------------------------------------------


def test_remember_forwards_agent_scope_headers(client: TestClient) -> None:
    """代理 remember：注入 X-Tenant-ID/X-Agent-Id/X-User-ID + 服务 Key，body 原样透传."""
    payload = {
        "content": "p4-06 remember",
        "user_id": SUBJECT,
        "metadata": {"turn_id": "t-1", "session_id": "s-1"},
    }
    resp = client.post(
        "/api/v1/memory-proxy/remember",
        json=payload,
        headers={"Authorization": f"Bearer {_agent_token(('memory:write',))}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0
    assert body["data"]["memory_id"] == "mem-p4-1"

    call = client.upstream.request_calls[0]  # type: ignore[attr-defined]
    assert call["method"] == "POST"
    assert call["url"] == f"{UPSTREAM_BASE}/api/v1/remember"
    headers = call["headers"]
    assert headers["X-API-Key"] == API_KEY
    assert headers["X-Tenant-ID"] == TENANT
    assert headers["X-Agent-Id"] == ACTOR_AGENT_A
    assert headers["X-User-ID"] == SUBJECT
    assert headers.get("X-Proxy-Source")
    assert call["json"] == payload  # body 双通道透传一致（含 metadata 作用域键）


def test_remember_forged_agent_id_rejected_via_proxy(client: TestClient) -> None:
    """伪造 metadata.agent_id → 上游 403 PERM_CLAIM_MISMATCH，代理保真透传."""
    resp = client.post(
        "/api/v1/memory-proxy/remember",
        json={"content": "p4-06 forged", "metadata": {"agent_id": "agent-evil"}},
        headers={"Authorization": f"Bearer {_agent_token(('memory:write',))}"},
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_CLAIM_MISMATCH"


def test_remember_forged_tenant_rejected_via_proxy(client: TestClient) -> None:
    """伪造 metadata.tenant_code → 403 PERM_CLAIM_MISMATCH（服务端权威覆盖语义）."""
    resp = client.post(
        "/api/v1/memory-proxy/remember",
        json={"content": "p4-06 forged tenant", "metadata": {"tenant_code": "tenant-9"}},
        headers={"Authorization": f"Bearer {_agent_token(('memory:write',))}"},
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_CLAIM_MISMATCH"


# ---------------------------------------------------------------------------
# recall：filters 透传 + agent 过滤头（A/B 互不可见语义在上游生效）
# ---------------------------------------------------------------------------


def test_recall_filters_passthrough_with_agent_header(client: TestClient) -> None:
    """recall：filters 原样透传；X-Agent-Id 注入（同租户 A/B 隔离语义）."""
    filters = {"session_id": "s-1", "tags": ["work"]}
    resp = client.post(
        "/api/v1/memory-proxy/recall",
        json={"query": "p4-06", "filters": filters},
        headers={"Authorization": f"Bearer {_agent_token(('memory:read',))}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0
    # A/B 隔离：结果仅含 agent-a 作用域（由代理注入的 X-Agent-Id 决定）
    assert body["data"]["results"][0]["memory_id"] == "mem-agent-a-1"
    assert body["data"]["filters"] == filters

    call = client.upstream.request_calls[0]  # type: ignore[attr-defined]
    assert call["headers"]["X-Agent-Id"] == ACTOR_AGENT_A
    assert call["json"]["filters"] == filters


# ---------------------------------------------------------------------------
# PATCH：白名单 + supersedes 透传 + agent 不可变字段 403 保真
# ---------------------------------------------------------------------------


def test_patch_agent_owner_change_403_preserved(client: TestClient) -> None:
    """agent 经代理 PATCH owner → 上游 403 PERM_IMMUTABLE_FIELD 透传."""
    resp = client.patch(
        "/api/v1/memory-proxy/memories/mem-p4-1",
        json={"owner": "bob"},
        headers={"Authorization": f"Bearer {_agent_token(('memory:write',))}"},
    )
    assert resp.status_code == 403, resp.text
    body = resp.json()
    # 适配器契约：错误码字符串保真透传（data 细节不透传，见 _adapt_response）
    assert body["code"] == "PERM_IMMUTABLE_FIELD"


def test_patch_supersedes_metadata_passthrough(client: TestClient) -> None:
    """user 通道 PATCH：metadata（含 supersedes）白名单透传，双通道一致."""
    resp = client.patch(
        "/api/v1/memory-proxy/memories/mem-p4-1",
        json={"content": "updated", "metadata": {"supersedes": "mem-p4-0"}},
        headers={"Authorization": f"Bearer {_user_token(client)}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["code"] == 0

    call = client.upstream.request_calls[-1]  # type: ignore[attr-defined]
    assert call["json"]["metadata"] == {"supersedes": "mem-p4-0"}


def test_patch_drops_non_editable_fields(client: TestClient) -> None:
    """PATCH 白名单外的字段被代理丢弃（直连上游本就忽略，行为一致且提前收敛）."""
    resp = client.patch(
        "/api/v1/memory-proxy/memories/mem-p4-1",
        json={"content": "ok", "tenant_code": "hack"},
        headers={"Authorization": f"Bearer {_user_token(client)}"},
    )
    assert resp.status_code == 200, resp.text

    call = client.upstream.request_calls[-1]  # type: ignore[attr-defined]
    assert "tenant_code" not in call["json"]
    assert call["json"]["content"] == "ok"


# ---------------------------------------------------------------------------
# list / forget：原生分页转发 + 透传
# ---------------------------------------------------------------------------


def test_list_pagination_forwarded(client: TestClient) -> None:
    """list：page/page_size → 上游 offset/limit 原生分页，统一信封返回."""
    resp = client.get(
        "/api/v1/memory-proxy/memories",
        params={"page": 2, "page_size": 5},
        headers={"Authorization": f"Bearer {_user_token(client)}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0
    assert body["data"]["items"] == []

    call = client.upstream.request_calls[-1]  # type: ignore[attr-defined]
    assert call["url"] == f"{UPSTREAM_BASE}/api/v1/memories?offset=5&limit=5"


def test_forget_passthrough(client: TestClient) -> None:
    """forget：代理通道放行并统一信封返回（代理持服务 Key，非直连）."""
    resp = client.post(
        "/api/v1/memory-proxy/forget",
        json={"memory_id": "mem-p4-1", "mode": "soft"},
        headers={"Authorization": f"Bearer {_agent_token(('memory:write',))}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["memory_ids"] == ["mem-p4-1"]


# ---------------------------------------------------------------------------
# 双通道差异契约：直连写 403；上游不可达 fail-closed
# ---------------------------------------------------------------------------


def test_direct_channel_write_forbidden() -> None:
    """直连通道（无服务 Key/X-Proxy-Source）写请求 → 403 PERM_WRITE_PATH_FORBIDDEN."""
    upstream = ContractUpstreamClient()
    direct = asyncio.run(
        upstream.request(
            "POST",
            f"{UPSTREAM_BASE}/api/v1/remember",
            json={"content": "direct"},
            headers={"X-Tenant-ID": TENANT, "X-User-ID": SUBJECT},
        )
    )
    assert direct.status_code == 403
    assert direct.json()["code"] == "PERM_WRITE_PATH_FORBIDDEN"


def test_upstream_unreachable_fails_closed_502(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上游不可达 → 502 SYS_502，无本地写回退（不静默放行）."""
    client.upstream.fail_with = httpx.ConnectError("upstream down")  # type: ignore[attr-defined]
    resp = client.post(
        "/api/v1/memory-proxy/remember",
        json={"content": "p4-06 unreachable"},
        headers={"Authorization": f"Bearer {_user_token(client)}"},
    )
    assert resp.status_code == 502, resp.text
    assert resp.json()["code"] == "SYS_502"
