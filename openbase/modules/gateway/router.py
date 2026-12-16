"""gateway 模块路由（对齐 API 接口设计 v1.4.0 §2）.

/api/v1/services —— 服务发现（注册/列表/下线/健康/连通性）
/api/v1/gateway/aggregate —— 聚合编排执行
全部端点 JWT 鉴权 + gateway:* 权限点。
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Request

from openbase.modules.auth.rbac import require_permission
from openbase.modules.gateway.aggregate import execute_aggregate
from openbase.modules.gateway.discovery import ServiceInstance
from openbase.modules.gateway.schemas import (
    AggregateRequest,
    ServiceInstanceOut,
    ServiceRegisterRequest,
)
from openbase.modules.proxy.upstream_tls import (
    upstream_base_for,
    upstream_client_kwargs,
)

logger = logging.getLogger("openbase.gateway")

router = APIRouter(prefix="/api/v1", tags=["gateway"])

__all__ = ["router"]


def _ok(data: Any) -> dict[str, Any]:
    """统一响应信封 {code, message, data}（对齐 API 接口设计 v1.4.0 §2）.

    v1.4.6+（网关页可达性走查修复）：此前网关端点返回裸对象（{"systems":...}），
    与统一契约及前端 gatewayApi（data.data 解包）不匹配 → /gateway/services 崩溃。
    """
    return {"code": 0, "message": "success", "data": data}


def _provider():
    """获取全局 Provider 单例（惰性初始化）."""
    from openbase.modules.gateway import get_provider

    return get_provider()


def _to_out(instance: ServiceInstance) -> ServiceInstanceOut:
    return ServiceInstanceOut(
        system=instance.system,
        instance_id=instance.instance_id,
        host=instance.host,
        port=instance.port,
        weight=instance.weight,
        healthy=instance.healthy,
        last_heartbeat=instance.last_heartbeat,
        consecutive_failures=instance.consecutive_failures,
        meta=instance.meta,
    )


# ---- 服务发现 API ----

@router.get(
    "/services",
    response_model=dict[str, Any],
    dependencies=[Depends(require_permission("gateway:view"))],
)
async def list_all_services() -> dict[str, Any]:
    """全部服务实例列表（含健康状态）."""
    provider = _provider()
    systems: list[dict[str, Any]] = []
    for system in ("openllm", "openrag", "openmemory", "dps"):
        instances = provider.list_instances(system)
        if instances:
            systems.append({"system": system, "instances": [_to_out(i).model_dump() for i in instances]})
    return _ok({"systems": systems})


@router.get(
    "/services/{system}",
    response_model=dict[str, Any],
    dependencies=[Depends(require_permission("gateway:view"))],
)
async def list_system_services(system: str) -> dict[str, Any]:
    """指定系统实例列表."""
    provider = _provider()
    instances = provider.list_instances(system)
    return _ok({"instances": [_to_out(i).model_dump() for i in instances]})


@router.post(
    "/services",
    response_model=dict[str, Any],
    dependencies=[Depends(require_permission("gateway:register"))],
)
async def register_service(req: ServiceRegisterRequest) -> dict[str, Any]:
    """实例注册（四系统启动时调用）."""
    provider = _provider()
    instance = provider.register_instance(
        system=req.system,
        instance_id=req.instance_id or f"{req.host}:{req.port}",
        host=req.host,
        port=req.port,
        weight=req.weight,
    )
    instance.meta = req.meta
    return _ok(_to_out(instance).model_dump())


@router.delete(
    "/services/{system}/{instance_id}",
    response_model=dict[str, Any],
    dependencies=[Depends(require_permission("gateway:register"))],
)
async def deregister_service(system: str, instance_id: str) -> dict[str, Any]:
    """实例下线."""
    provider = _provider()
    provider.deregister_instance(system, instance_id)
    return _ok({"deleted": instance_id})


@router.get(
    "/gateway/health",
    response_model=dict[str, Any],
    dependencies=[Depends(require_permission("gateway:view"))],
)
async def gateway_health() -> dict[str, Any]:
    """网关发现层健康状态（与 /services 同源聚合，避免注册表视图不一致）."""
    provider = _provider()
    systems: list[dict[str, Any]] = []
    for system in ("openllm", "openrag", "openmemory", "dps"):
        instances = provider.list_instances(system)
        if not instances:
            continue
        healthy = sum(1 for i in instances if i.healthy)
        systems.append(
            {
                "system": system,
                "healthy": healthy > 0,
                "instance_count": len(instances),
                "health_rate": round(healthy / len(instances), 2) if instances else 0.0,
            }
        )
    return _ok({"systems": systems})


# 各系统健康探测候选路径（按顺序回退；实例 meta.health_path 优先）。
# DPS 仅暴露 /health/liveness|readiness|startup 与 /healthz，/health 为 404。
_HEALTH_PATHS: dict[str, tuple[str, ...]] = {
    "dps": ("/health/liveness", "/health"),
}
_DEFAULT_HEALTH_PATHS: tuple[str, ...] = ("/health",)


async def _probe_health(target: ServiceInstance) -> tuple[bool, float | None]:
    """探测实例健康（候选路径逐个尝试，任一 2xx 即可达）.

    Args:
        target: 待探测实例。

    Returns:
        (reachable, latency_ms)；全部失败时 latency_ms 为 None。
    """
    meta_path = str(target.meta.get("health_path") or "").strip()
    paths = (meta_path, *_HEALTH_PATHS.get(target.system, _DEFAULT_HEALTH_PATHS)) if meta_path else _HEALTH_PATHS.get(
        target.system, _DEFAULT_HEALTH_PATHS
    )
    started = time.monotonic()
    captured_urls: list[str] = []
    # P7-01：探活协议跟随上游配置（https 上游 → https 探测，明文归零）
    scheme = "https" if str(upstream_base_for(target.system) or "").startswith("https://") else "http"
    probe_client_kwargs = upstream_client_kwargs(2.0)
    async with httpx.AsyncClient(**probe_client_kwargs) as client:
        for path in dict.fromkeys(paths):
            url = f"{scheme}://{target.host}:{target.port}{path}"
            captured_urls.append(url)
            try:
                response = await client.get(url)
            except httpx.HTTPError:
                continue
            if 200 <= response.status_code < 300:
                return True, round((time.monotonic() - started) * 1000, 1)
    return False, None


@router.get(
    "/gateway/ping",
    response_model=dict[str, Any],
    dependencies=[Depends(require_permission("gateway:view"))],
)
async def gateway_ping() -> dict[str, Any]:
    """四系统连通性一键检测."""
    provider = _provider()
    results: list[dict[str, Any]] = []
    for system in ("openllm", "openrag", "openmemory", "dps"):
        instances = provider.list_instances(system)
        if not instances:
            results.append({"system": system, "reachable": False, "latency_ms": None})
            continue
        reachable, latency_ms = await _probe_health(instances[0])
        results.append({"system": system, "reachable": reachable, "latency_ms": latency_ms})
    return _ok({"results": results})


# ---- 聚合编排 API ----

@router.post(
    "/gateway/aggregate",
    response_model=dict[str, Any],
    dependencies=[Depends(require_permission("gateway:aggregate"))],
)
async def aggregate(request: Request, payload: AggregateRequest) -> dict[str, Any]:
    """聚合编排执行（代码式并发聚合）.

    子步骤经本服务 /api/v1/proxy 转发，故必须以**绝对地址**回连自身，
    并把调用方 Authorization 透传下去（代理层据此装配身份头与上游凭据）。
    """
    proxy_base = str(request.base_url).rstrip("/") + "/api/v1/proxy"
    authorization = request.headers.get("authorization")
    forward_headers = {"Authorization": authorization} if authorization else {}
    result = await execute_aggregate(
        payload.model_dump(), proxy_base=proxy_base, forward_headers=forward_headers
    )
    return _ok(result)
