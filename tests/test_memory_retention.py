"""v3.2.0 AC-320-002-05 / AC-320-010-02：OpenBase 显式留存清理任务.

覆盖：dry_run 不删除、显式 expires_at 命中、policy 模式按 created_at 兜底、
删除回执与失败计数。
"""

from __future__ import annotations

import asyncio
import datetime as dt

import openbase.modules.proxy.memory_retention as retention

NOW = dt.datetime(2026, 12, 8, tzinfo=dt.timezone.utc)

ITEMS = [
    {
        "id": "m-expired",
        "memory_id": "m-expired",
        "user_id": "u1",
        "created_at": "2026-01-01T00:00:00+00:00",
        "metadata": {"expires_at": "2026-12-07T00:00:00+00:00"},
    },
    {
        "id": "m-active",
        "memory_id": "m-active",
        "user_id": "u1",
        "created_at": "2026-12-01T00:00:00+00:00",
        "metadata": {"expires_at": "2027-01-01T00:00:00+00:00"},
    },
    {
        "id": "m-noexp",
        "memory_id": "m-noexp",
        "user_id": "u1",
        "created_at": "2026-01-01T00:00:00+00:00",
        "metadata": {},
    },
]


class FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = ""

    def json(self) -> dict:
        return self._payload


class FakeClient:
    def __init__(self, forget_status: int = 200) -> None:
        self.forget_status = forget_status
        self.posts: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, params=None, headers=None):
        offset = int((params or {}).get("offset") or 0)
        limit = int((params or {}).get("limit") or 100)
        return FakeResponse(
            200, {"data": {"items": ITEMS[offset:offset + limit], "total": len(ITEMS)}}
        )

    async def post(self, url, json=None, headers=None):
        self.posts.append({"url": url, "json": json})
        if self.forget_status >= 400:
            return FakeResponse(self.forget_status, {"error": "FAILED", "message": "boom"})
        return FakeResponse(
            200,
            {
                "data": {
                    "memory_ids": [(json or {}).get("memory_id")],
                    "forgotten_count": 1,
                    "residuals": [],
                }
            },
        )


def _run(monkeypatch, fake: FakeClient, **kwargs):
    monkeypatch.setattr(retention.httpx, "AsyncClient", lambda *a, **k: fake)
    return asyncio.run(
        retention.run_retention(
            base_url="http://127.0.0.1:8020",
            timeout=5,
            headers={"X-API-Key": "k"},
            now=NOW,
            **kwargs,
        )
    )


def test_dry_run_reports_candidates_without_deleting(monkeypatch) -> None:
    fake = FakeClient()
    result = _run(monkeypatch, fake, dry_run=True)

    assert result["scanned"] == 3
    assert result["expired"] == 1
    assert result["forgotten_count"] == 0
    assert result["candidates"][0]["memory_id"] == "m-expired"
    assert result["candidates"][0]["basis"] == "metadata.expires_at"
    assert fake.posts == []


def test_explicit_mode_purges_only_expired(monkeypatch) -> None:
    fake = FakeClient()
    result = _run(monkeypatch, fake, dry_run=False)

    assert result["forgotten_count"] == 1
    assert result["failed_count"] == 0
    assert [post["json"]["memory_id"] for post in fake.posts] == ["m-expired"]
    assert fake.posts[0]["json"]["mode"] == "hard"


def test_policy_mode_applies_default_days(monkeypatch) -> None:
    fake = FakeClient()
    result = _run(monkeypatch, fake, dry_run=True, mode="policy", policy_days=90)

    ids = [candidate["memory_id"] for candidate in result["candidates"]]
    assert ids == ["m-expired", "m-noexp"]
    assert result["candidates"][1]["basis"] == "created_at+retention_days"


def test_upstream_failure_counted_not_raised(monkeypatch) -> None:
    fake = FakeClient(forget_status=500)
    result = _run(monkeypatch, fake, dry_run=False)

    assert result["forgotten_count"] == 0
    assert result["failed_count"] == 1
    assert result["receipts"][0]["status"] == 500
