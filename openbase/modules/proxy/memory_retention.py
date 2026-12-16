"""OpenMemory 显式留存清理任务（v3.2.0 AC-320-002-05 / AC-320-010-02）.

OpenMemory 只写入 ``metadata.expires_at``，不执行到期清理；留存执行由 OpenBase
以显式任务承担：

- 扫描调用方归属域内的活跃记忆（``GET /api/v1/memories`` 原生分页）；
- 按 ``metadata.expires_at`` / 行级 ``expires_at`` 判定过期；``mode=policy``
  时对无显式过期时间的记忆按 ``created_at + retention_days`` 兜底；
- 对过期记忆逐条 ``POST /api/v1/forget``（``mode=hard``），收集回执与残留；
- 返回任务 ID、扫描/过期/删除计数与逐条失败明细，供审计与对账。

任务本身不持有凭据：调用方传入已装配的转发头（沿用 memory-proxy 双层认证）。
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from typing import Any

import httpx

from openbase.core.errors import BaseError, ErrorCode
from openbase.modules.proxy.upstream_tls import upstream_client_kwargs

logger = logging.getLogger("openbase.memory_retention")

DEFAULT_PAGE_SIZE = 100
DEFAULT_MAX_ITEMS = 500


def _parse_timestamp(value: Any) -> dt.datetime | None:
    """解析 ISO 8601 时间；失败返回 None（脏数据不参与清理判定）。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def _retention_days(row: dict[str, Any], default_days: int) -> int:
    """取单条记忆的留存天数：metadata.retention_days 优先，其次策略默认值。"""
    metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    raw = metadata.get("retention_days")
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = default_days
    return max(0, days)


def _expiry_of(
    row: dict[str, Any], *, mode: str, policy_days: int
) -> tuple[dt.datetime | None, str]:
    """返回 (过期时间, 判定依据)；无法判定时返回 (None, "")。"""
    metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    for source in ("metadata.expires_at", "expires_at"):
        value = metadata.get("expires_at") if source == "metadata.expires_at" else row.get("expires_at")
        parsed = _parse_timestamp(value)
        if parsed is not None:
            return parsed, source
    if mode != "policy":
        return None, ""
    created_at = _parse_timestamp(row.get("created_at"))
    if created_at is None:
        return None, ""
    days = _retention_days(row, policy_days)
    if days <= 0:
        return None, ""
    return created_at + dt.timedelta(days=days), "created_at+retention_days"


async def _list_page(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    *,
    offset: int,
    limit: int,
) -> dict[str, Any]:
    """读取一页归属域记忆；上游错误转统一 BaseError。"""
    try:
        response = await client.get(
            f"{base_url.rstrip('/')}/api/v1/memories",
            params={"offset": offset, "limit": limit},
            headers=headers,
        )
    except httpx.HTTPError as exc:
        raise BaseError(
            ErrorCode.SYS_UPSTREAM_ERROR, f"OpenMemory upstream unreachable: {exc}"
        ) from exc
    if response.status_code >= 400:
        raise BaseError(
            ErrorCode.SYS_UPSTREAM_ERROR,
            f"OpenMemory list memories failed: HTTP {response.status_code}",
        )
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return {"items": [], "total": 0}
    return {
        "items": data.get("items") or [],
        "total": int(data.get("total") or 0),
    }


async def _forget_hard(
    client: httpx.AsyncClient,
    base_url: str,
    headers: dict[str, str],
    memory_id: str,
) -> dict[str, Any]:
    """硬删单条记忆并返回上游回执（失败不中断整批）。"""
    try:
        response = await client.post(
            f"{base_url.rstrip('/')}/api/v1/forget",
            json={"memory_id": memory_id, "mode": "hard"},
            headers=headers,
        )
    except httpx.HTTPError as exc:
        return {"memory_id": memory_id, "status": None, "error": str(exc)}
    body: Any
    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text[:500]}
    data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
    return {
        "memory_id": memory_id,
        "status": response.status_code,
        "forgotten_count": (data or {}).get("forgotten_count")
        if isinstance(data, dict)
        else None,
        "residuals": (data or {}).get("residuals") if isinstance(data, dict) else None,
        "error": None if response.status_code < 400 else (body if isinstance(body, dict) else str(body)),
    }


async def run_retention(
    *,
    base_url: str,
    timeout: float,
    headers: dict[str, str],
    dry_run: bool = True,
    mode: str = "explicit",
    policy_days: int = 90,
    max_items: int = DEFAULT_MAX_ITEMS,
    page_size: int = DEFAULT_PAGE_SIZE,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """执行一次留存清理，返回任务 ID 与回执（dry_run 只扫描不删除）。"""
    task_id = f"retention-{uuid.uuid4()}"
    started_at = dt.datetime.now(dt.timezone.utc)
    current = now or started_at
    limit = max(1, min(int(max_items or DEFAULT_MAX_ITEMS), DEFAULT_MAX_ITEMS))
    size = max(1, min(int(page_size or DEFAULT_PAGE_SIZE), 100))

    scanned = 0
    candidates: list[dict[str, Any]] = []
    async with httpx.AsyncClient(**upstream_client_kwargs(timeout)) as client:
        offset = 0
        while scanned < limit:
            page = await _list_page(
                client, base_url, headers, offset=offset, limit=min(size, limit - scanned)
            )
            items = [row for row in page.get("items") or [] if isinstance(row, dict)]
            if not items:
                break
            for row in items:
                scanned += 1
                expiry, basis = _expiry_of(row, mode=mode, policy_days=policy_days)
                if expiry is None or expiry > current:
                    continue
                candidates.append(
                    {
                        "memory_id": row.get("memory_id") or row.get("id"),
                        "user_id": row.get("user_id"),
                        "expires_at": expiry.isoformat(),
                        "basis": basis,
                    }
                )
            offset += len(items)
            if offset >= int(page.get("total") or 0):
                break

        receipts: list[dict[str, Any]] = []
        if not dry_run:
            for candidate in candidates:
                receipts.append(
                    await _forget_hard(
                        client, base_url, headers, str(candidate["memory_id"])
                    )
                )

    forgotten = [
        receipt
        for receipt in receipts
        if receipt.get("status") is not None
        and 200 <= int(receipt["status"]) < 300
        # 上游未返回 residuals 时视为无残留，避免把成功删除计为失败。
        and receipt.get("residuals") in (None, [])
    ]
    result = {
        "task_id": task_id,
        "started_at": started_at.isoformat(),
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "dry_run": bool(dry_run),
        "mode": mode,
        "policy_days": policy_days,
        "scanned": scanned,
        "expired": len(candidates),
        "forgotten_count": 0 if dry_run else len(forgotten),
        "failed_count": 0 if dry_run else len(receipts) - len(forgotten),
        "candidates": candidates[:50],
        "receipts": receipts[:50],
    }
    logger.info(
        "memory.retention.run",
        extra={
            "task_id": task_id,
            "dry_run": bool(dry_run),
            "mode": mode,
            "scanned": scanned,
            "expired": len(candidates),
            "forgotten_count": result["forgotten_count"],
            "failed_count": result["failed_count"],
        },
    )
    return result
