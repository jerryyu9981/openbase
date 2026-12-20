"""DPS 主体绑定代理（B1 只读 / B2 增删改 / B3 批量）TDD 用例.

契约事实源：《OpenBase-DPS主体绑定代理-需求立项-v1.1.0》§4/§5/§8。

覆盖：
- B1：GET 只读端点 + ``dps:binding:read`` 权限门禁 + 客户端伪造身份头不生效；
- B2：POST/PATCH/DELETE 代理 + ``dps:binding:manage`` 门禁 + 写操作审计（fail-closed）；
- B3：PUT 批量覆盖 + 批量上限/主体类型校验 + 上游异常映射。

测试方式：本仓转发层替换 httpx.AsyncClient；审计与权限查询使用 SQLite
会话工厂（不连真实 PG、不触网）。
"""

from __future__ import annotations

import asyncio
import importlib

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from test_dps_proxy import UPSTREAM_BASE, FakeAsyncClient, FakeResponse

from openbase import init_app
from openbase.core.models import AuditLog, Base
from openbase.modules.auth.jwt import create_access_token
from openbase.settings import Settings

UPSTREAM_PATH = "/api/v2/subject-bindings"
READ_PERMISSION = "dps:binding:read"
MANAGE_PERMISSION = "dps:binding:manage"


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """启用 auth + dps_proxy 的应用；上游替换 + SQLite 会话工厂 + 审计落库开启."""
    settings = Settings()
    for module in ("auth", "proxy", "dps_proxy", "audit", "tenant", "config"):
        settings.enable_module(module)
    settings.dps_upstream_base = UPSTREAM_BASE
    settings.dps_default_org_id = "default-org"
    settings.dps_default_tenant_id = "default-tenant"
    settings.dps_health_check_enabled = False
    settings.strip_inbound_identity_headers = False
    settings.enforce_inbound_identity_headers = False
    settings_module = importlib.import_module("openbase.settings")
    monkeypatch.setattr(settings_module, "_settings", settings)

    # 元数据 schema 快照（SQLite 无 schema 概念）
    original_metadata_schema = Base.metadata.schema
    original_schemas = {table.name: table.schema for table in Base.metadata.tables.values()}
    Base.metadata.schema = None
    for table in Base.metadata.tables.values():
        table.schema = None

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'binding.db'}", poolclass=NullPool
    )

    async def _setup() -> None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(_setup())
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("openbase.core.db.session.get_session_factory", lambda: factory)
    monkeypatch.setenv("OPENBASE_AUDIT_DB_PERSIST", "1")

    app = init_app(settings)
    fake = FakeAsyncClient()
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: fake)
    test_client = TestClient(app)
    test_client.fake = fake  # type: ignore[attr-defined]
    test_client.factory = factory  # type: ignore[attr-defined]
    yield test_client
    asyncio.run(engine.dispose())
    Base.metadata.schema = original_metadata_schema
    for table in Base.metadata.tables.values():
        table.schema = original_schemas.get(table.name)


def _token(
    permissions: list[str],
    *,
    tenant_id: str = "tenant-001",
    subject: str = "42",
    role: str = "org_admin",
    subject_type: str = "user",
) -> str:
    """签发带权限与租户的 JWT."""
    return create_access_token(
        subject,
        username="binding-user",
        tenant_id=tenant_id,
        subject_type=subject_type,
        extra={
            "org_id": "org-001",
            "role": role,
            "permissions": permissions,
        },
    )


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _audit_rows(factory: async_sessionmaker, action: str) -> list[AuditLog]:
    """读取指定 action 的审计行（按 id 升序）."""

    async def _query() -> list[AuditLog]:
        async with factory() as session:
            statement = (
                select(AuditLog)
                .where(AuditLog.action == action)
                .order_by(AuditLog.id)
            )
            return list((await session.execute(statement)).scalars().all())

    return asyncio.run(_query())


# ---------------------------------------------------------------------------
# B1：只读端点 + 权限点 + 越权防护
# ---------------------------------------------------------------------------


def test_get_binding_forwards_filters(client: TestClient) -> None:
    """GET 转发到上游 ``/api/v2/subject-bindings`` 且透传筛选参数."""
    token = _token([READ_PERMISSION])
    resp = client.get(
        "/api/v1/dps-proxy/subject-bindings?subject_id=S1&person_id=P1",
        headers=_auth(token),
    )
    assert resp.status_code == 200, resp.text
    call = client.fake.request_calls[0]  # type: ignore[attr-defined]
    assert call["method"] == "GET"
    assert call["url"] == f"{UPSTREAM_BASE}{UPSTREAM_PATH}"
    assert call["params"] == {"subject_id": "S1", "person_id": "P1"}


def test_get_binding_requires_read_permission(client: TestClient) -> None:
    """无 ``dps:binding:read`` → 403 PERM_DPS_BINDING_FORBIDDEN."""
    token = _token([MANAGE_PERMISSION])
    resp = client.get("/api/v1/dps-proxy/subject-bindings", headers=_auth(token))
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_DPS_BINDING_FORBIDDEN"
    assert not client.fake.request_calls  # type: ignore[attr-defined]


def test_get_binding_requires_auth(client: TestClient) -> None:
    """未认证 → 401（不进入端点）."""
    resp = client.get("/api/v1/dps-proxy/subject-bindings")
    assert resp.status_code == 401


def test_get_binding_ignores_forged_identity_headers(client: TestClient) -> None:
    """客户端伪造 X-Tenant-ID / X-User-ID 不生效，出站头取自认证上下文."""
    token = _token([READ_PERMISSION])
    resp = client.get(
        "/api/v1/dps-proxy/subject-bindings",
        headers={
            **_auth(token),
            "X-Tenant-ID": "evil-tenant",
            "X-User-ID": "evil-user",
        },
    )
    assert resp.status_code == 200, resp.text
    outbound = client.fake.request_calls[0]["headers"]  # type: ignore[attr-defined]
    assert outbound["X-Tenant-ID"] == "tenant-001"
    assert outbound["X-User-ID"] == "42"
    # OB-1 归一：纯 subject_id（复合值形态废止）
    assert outbound["X-Subject-ID"] == "42"


def test_get_binding_upstream_unreachable_maps_to_biz_error(client: TestClient) -> None:
    """只读端点上游不可达同样映射 502 BIZ_DPS_BINDING_UPSTREAM_ERROR."""
    token = _token([READ_PERMISSION])
    client.fake.fail_with = httpx.ConnectError("upstream down")  # type: ignore[attr-defined]
    resp = client.get("/api/v1/dps-proxy/subject-bindings", headers=_auth(token))
    assert resp.status_code == 502, resp.text
    assert resp.json()["code"] == "BIZ_DPS_BINDING_UPSTREAM_ERROR"


# ---------------------------------------------------------------------------
# B2：创建 / 修改 / 删除
# ---------------------------------------------------------------------------


def test_post_binding_returns_201_and_writes_audit(client: TestClient) -> None:
    """POST 成功返回 201，透传请求体，并写 dps.binding.create 审计."""
    token = _token([MANAGE_PERMISSION])
    body = {
        "subject_id": "S1",
        "subject_type": "agent",
        "person_id": "P1",
        "relation": "manager",
        "source": "manual",
    }
    resp = client.post(
        "/api/v1/dps-proxy/subject-bindings", json=body, headers=_auth(token)
    )
    assert resp.status_code == 201, resp.text
    call = client.fake.request_calls[0]  # type: ignore[attr-defined]
    assert call["method"] == "POST"
    assert call["url"] == f"{UPSTREAM_BASE}{UPSTREAM_PATH}"
    assert call["json"] == body

    rows = _audit_rows(client.factory, "dps.binding.create")  # type: ignore[attr-defined]
    assert len(rows) == 1
    detail = rows[0].detail
    assert detail["tenant_id"] == "tenant-001"
    assert detail["subject_id"] == "S1"
    assert detail["person_id"] == "P1"
    assert detail["action"] == "create"


def test_post_binding_invalid_subject_type_returns_422(client: TestClient) -> None:
    """subject_type 非 user/agent → 422（AC-2.3），不转发上游."""
    token = _token([MANAGE_PERMISSION])
    resp = client.post(
        "/api/v1/dps-proxy/subject-bindings",
        json={"subject_id": "S1", "subject_type": "robot", "person_id": "P1"},
        headers=_auth(token),
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "PARAM_DPS_BINDING_INVALID"
    assert not client.fake.request_calls  # type: ignore[attr-defined]


def test_post_binding_requires_manage_permission(client: TestClient) -> None:
    """仅持读权限 → 403，不转发上游、不写审计."""
    token = _token([READ_PERMISSION])
    resp = client.post(
        "/api/v1/dps-proxy/subject-bindings",
        json={"subject_id": "S1", "person_id": "P1"},
        headers=_auth(token),
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_DPS_BINDING_FORBIDDEN"
    assert not client.fake.request_calls  # type: ignore[attr-defined]
    assert not _audit_rows(client.factory, "dps.binding.create")  # type: ignore[attr-defined]


def test_post_binding_conflict_passthrough(client: TestClient) -> None:
    """上游 409 PARAM_SUBJECT_BINDING_CONFLICT 语义保真透传."""
    token = _token([MANAGE_PERMISSION])
    client.fake.set_responses([  # type: ignore[attr-defined]
        FakeResponse(
            409,
            {"code": "PARAM_SUBJECT_BINDING_CONFLICT", "message": "binding exists"},
        )
    ])
    resp = client.post(
        "/api/v1/dps-proxy/subject-bindings",
        json={"subject_id": "S1", "person_id": "P1"},
        headers=_auth(token),
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "PARAM_SUBJECT_BINDING_CONFLICT"


def test_post_binding_audit_unavailable_rejects_without_forward(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """审计通道不可用 → 503 SYS_503（detail.source=audit_db），且不产生写操作."""
    monkeypatch.setenv("OPENBASE_AUDIT_DB_PERSIST", "0")
    token = _token([MANAGE_PERMISSION])
    resp = client.post(
        "/api/v1/dps-proxy/subject-bindings",
        json={"subject_id": "S1", "person_id": "P1"},
        headers=_auth(token),
    )
    assert resp.status_code == 503, resp.text
    body = resp.json()
    assert body["code"] == "SYS_503"
    assert (body.get("detail") or {}).get("source") == "audit_db"
    assert not client.fake.request_calls  # type: ignore[attr-defined]


def test_patch_binding_forwards_and_audits(client: TestClient) -> None:
    """PATCH 转发 binding_id + 请求体，并写 dps.binding.update 审计."""
    token = _token([MANAGE_PERMISSION])
    resp = client.patch(
        "/api/v1/dps-proxy/subject-bindings/B1",
        json={"relation": "viewer", "status": "inactive"},
        headers=_auth(token),
    )
    assert resp.status_code == 200, resp.text
    call = client.fake.request_calls[0]  # type: ignore[attr-defined]
    assert call["method"] == "PATCH"
    assert call["url"] == f"{UPSTREAM_BASE}{UPSTREAM_PATH}/B1"
    assert call["json"] == {"relation": "viewer", "status": "inactive"}

    rows = _audit_rows(client.factory, "dps.binding.update")  # type: ignore[attr-defined]
    assert len(rows) == 1
    assert rows[0].detail["binding_id"] == "B1"
    assert rows[0].detail["action"] == "update"


def test_delete_binding_forwards_and_audits(client: TestClient) -> None:
    """DELETE 转发 binding_id，并写 dps.binding.delete 审计（软删由上游执行）."""
    token = _token([MANAGE_PERMISSION])
    resp = client.delete(
        "/api/v1/dps-proxy/subject-bindings/B1", headers=_auth(token)
    )
    assert resp.status_code == 200, resp.text
    call = client.fake.request_calls[0]  # type: ignore[attr-defined]
    assert call["method"] == "DELETE"
    assert call["url"] == f"{UPSTREAM_BASE}{UPSTREAM_PATH}/B1"

    rows = _audit_rows(client.factory, "dps.binding.delete")  # type: ignore[attr-defined]
    assert len(rows) == 1
    assert rows[0].detail["binding_id"] == "B1"
    assert rows[0].detail["action"] == "delete"


def test_patch_binding_not_found_passthrough(client: TestClient) -> None:
    """上游 404 BIZ_SUBJECT_BINDING_NOT_FOUND → 404 语义保真（不泄露存在性）."""
    token = _token([MANAGE_PERMISSION])
    client.fake.set_responses([  # type: ignore[attr-defined]
        FakeResponse(
            404,
            {"code": "BIZ_SUBJECT_BINDING_NOT_FOUND", "message": "not found"},
        )
    ])
    resp = client.patch(
        "/api/v1/dps-proxy/subject-bindings/NOPE",
        json={"status": "inactive"},
        headers=_auth(token),
    )
    assert resp.status_code == 404, resp.text
    assert resp.json()["code"] == "BIZ_SUBJECT_BINDING_NOT_FOUND"


def test_write_upstream_unreachable_maps_to_biz_error(client: TestClient) -> None:
    """上游不可达 → 502 BIZ_DPS_BINDING_UPSTREAM_ERROR."""
    token = _token([MANAGE_PERMISSION])
    client.fake.fail_with = httpx.ConnectError("upstream down")  # type: ignore[attr-defined]
    resp = client.post(
        "/api/v1/dps-proxy/subject-bindings",
        json={"subject_id": "S1", "person_id": "P1"},
        headers=_auth(token),
    )
    assert resp.status_code == 502, resp.text
    assert resp.json()["code"] == "BIZ_DPS_BINDING_UPSTREAM_ERROR"


def test_agent_subject_with_manage_permission_can_write(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sk-agent-* 主体持 dps:binding:manage 时可调用写接口（R2 裁定）."""
    async def _fake_agent_principal(_session, _raw_key: str) -> dict:
        return {
            "id": 7,
            "username": "ringbot",
            "subject_type": "agent",
            "tenant_id": "tenant-001",
            "tenant_code": "tenant-001",
            "role": "org_admin",
            "permissions": [MANAGE_PERMISSION],
            "auth_method": "sk-agent",
        }

    monkeypatch.setattr(
        "openbase.modules.identity.agent_keys.resolve_agent_principal",
        _fake_agent_principal,
    )
    resp = client.post(
        "/api/v1/dps-proxy/subject-bindings",
        json={"subject_id": "S1", "person_id": "P1", "subject_type": "agent"},
        headers=_auth("sk-agent-test-token"),
    )
    assert resp.status_code == 201, resp.text
    call = client.fake.request_calls[0]  # type: ignore[attr-defined]
    assert call["headers"]["X-Tenant-ID"] == "tenant-001"
    assert call["headers"]["X-Agent-Id"] == "7"
    rows = _audit_rows(client.factory, "dps.binding.create")  # type: ignore[attr-defined]
    assert rows[0].detail["subject_type"] == "agent"


# ---------------------------------------------------------------------------
# B3：批量覆盖 + 全量回归门禁
# ---------------------------------------------------------------------------


def test_put_batch_forwards_and_audits(client: TestClient) -> None:
    """PUT /batch 转发请求体并写 dps.binding.batch 审计."""
    token = _token([MANAGE_PERMISSION])
    body = {
        "subject_id": "S1",
        "subject_type": "agent",
        "source": "auto",
        "bindings": [
            {"person_id": "P1", "relation": "self"},
            {"person_id": "P2", "relation": "self"},
        ],
    }
    resp = client.put(
        "/api/v1/dps-proxy/subject-bindings/batch", json=body, headers=_auth(token)
    )
    assert resp.status_code == 200, resp.text
    call = client.fake.request_calls[0]  # type: ignore[attr-defined]
    assert call["method"] == "PUT"
    assert call["url"] == f"{UPSTREAM_BASE}{UPSTREAM_PATH}/batch"
    assert call["json"] == body

    rows = _audit_rows(client.factory, "dps.binding.batch")  # type: ignore[attr-defined]
    assert len(rows) == 1
    detail = rows[0].detail
    assert detail["subject_id"] == "S1"
    assert detail["count"] == 2
    assert detail["action"] == "batch"


def test_put_batch_over_limit_returns_422(client: TestClient) -> None:
    """批量 >500 → 422（AC-4.1），不转发上游."""
    token = _token([MANAGE_PERMISSION])
    body = {
        "subject_id": "S1",
        "bindings": [{"person_id": f"P{index}"} for index in range(501)],
    }
    resp = client.put(
        "/api/v1/dps-proxy/subject-bindings/batch", json=body, headers=_auth(token)
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "PARAM_DPS_BINDING_INVALID"
    assert not client.fake.request_calls  # type: ignore[attr-defined]


def test_put_batch_invalid_subject_type_returns_422(client: TestClient) -> None:
    """批量 subject_type 非 user/agent → 422，不转发上游."""
    token = _token([MANAGE_PERMISSION])
    resp = client.put(
        "/api/v1/dps-proxy/subject-bindings/batch",
        json={"subject_id": "S1", "subject_type": "robot", "bindings": []},
        headers=_auth(token),
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "PARAM_DPS_BINDING_INVALID"
    assert not client.fake.request_calls  # type: ignore[attr-defined]


def test_put_batch_requires_manage_permission(client: TestClient) -> None:
    """批量覆盖仅持读权限 → 403，不转发上游."""
    token = _token([READ_PERMISSION])
    resp = client.put(
        "/api/v1/dps-proxy/subject-bindings/batch",
        json={"subject_id": "S1", "bindings": []},
        headers=_auth(token),
    )
    assert resp.status_code == 403, resp.text
    assert resp.json()["code"] == "PERM_DPS_BINDING_FORBIDDEN"
    assert not client.fake.request_calls  # type: ignore[attr-defined]


def test_binding_routes_registered_static_first() -> None:
    """5 条路由精确注册；``/batch`` 静态段先于 ``/{binding_id}`` 动态段（DT-04）."""
    from openbase.modules import dps_proxy

    expected = {
        ("/api/v1/dps-proxy/subject-bindings", "GET"),
        ("/api/v1/dps-proxy/subject-bindings", "POST"),
        ("/api/v1/dps-proxy/subject-bindings/{binding_id}", "PATCH"),
        ("/api/v1/dps-proxy/subject-bindings/{binding_id}", "DELETE"),
        ("/api/v1/dps-proxy/subject-bindings/batch", "PUT"),
    }
    registered = {
        (route.path, method)
        for route in dps_proxy.router.routes
        for method in (getattr(route, "methods", None) or set())
    }
    assert expected <= registered

    paths = [route.path for route in dps_proxy.router.routes]
    batch_index = paths.index("/api/v1/dps-proxy/subject-bindings/batch")
    dynamic_index = paths.index("/api/v1/dps-proxy/subject-bindings/{binding_id}")
    assert batch_index < dynamic_index


def test_record_binding_audit_commit_failure_raises_source_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """审计落库失败 → SYS_503（detail.source=audit_db），保证写前审计不变式."""
    from types import SimpleNamespace

    from openbase.core.errors import BaseError, ErrorCode
    from openbase.modules.dps_proxy import _record_binding_audit

    class _FailingSession:
        def add(self, _obj) -> None:
            return None

        async def commit(self) -> None:
            raise RuntimeError("audit db down")

    class _SessionContext:
        async def __aenter__(self):
            return _FailingSession()

        async def __aexit__(self, *_exc) -> bool:
            return False

    monkeypatch.setattr(
        "openbase.core.db.session.get_session_factory", lambda: _SessionContext
    )
    monkeypatch.setenv("OPENBASE_AUDIT_DB_PERSIST", "1")
    request = SimpleNamespace(state=SimpleNamespace(request_id="req-audit-fail"))
    with pytest.raises(BaseError) as raised:
        asyncio.run(
            _record_binding_audit(
                action="dps.binding.create",
                user={"id": 42},
                request=request,  # type: ignore[arg-type]
                detail={"tenant_id": "tenant-001", "subject_id": "S1"},
            )
        )
    assert raised.value.code == ErrorCode.SYS_SOURCE_UNAVAILABLE
    assert raised.value.detail["source"] == "audit_db"
    assert raised.value.detail["reason"] == "audit persist failed"


def test_forward_binding_preserves_non_sys_base_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非上游不可达的 BaseError（如身份头冲突）必须原样上抛，不被错误改写."""
    from types import SimpleNamespace

    from openbase.core.errors import BaseError, ErrorCode
    from openbase.modules.dps_proxy import _forward_binding

    async def _raise_permission_error(*_args, **_kwargs):
        raise BaseError(ErrorCode.PERM_DPS_BINDING_FORBIDDEN, "denied")

    monkeypatch.setattr("openbase.modules.dps_proxy._forward", _raise_permission_error)
    request = SimpleNamespace(state=SimpleNamespace(request_id="req-forward"))
    with pytest.raises(BaseError) as raised:
        asyncio.run(
            _forward_binding(
                "PATCH",
                "/api/v2/subject-bindings/B1",
                payload={"status": "inactive"},
                headers={},
                request=request,  # type: ignore[arg-type]
            )
        )
    assert raised.value.code == ErrorCode.PERM_DPS_BINDING_FORBIDDEN
