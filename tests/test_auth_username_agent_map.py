"""username↔agent_id 授权映射 → agent_id claim 注入单测（ENV-380-02）.

背景：RingBot 服务用户 ``ringbot-memory``（OpenBase sub=136）需要以 agent
归域（``metadata.agent_id=ringbot``）写入记忆；OpenMemory IdentityGate 的
agent principal 来自受信身份头 ``X-Agent-Id``，而该头由 OpenBase proxy 自
JWT ``agent_id`` claim 注入——用户 JWT claims 缺 ``agent_id`` → 出站无该头
→ dialtest 双用例失败（ENV-380-02）。

契约（AUTH-MAP-01）：
- ``settings.auth_username_agent_map``（OPENBASE_ 前缀环境变量/.env：
  JSON ``{"<username>": "<agent_id>"}``）命中的用户，登录/刷新签发的
  access + refresh claims 均注入 ``agent_id``；
- 未配置 / 未命中 / JSON 非法 → 不注入，签发行为零变化；
- claims 注入经既有 ``issue_token_pair(extra=...)`` 通道，无新签发路径。
"""
from unittest.mock import patch

import pytest
from pydantic import Field

from openbase.modules.auth.jwt import (
    create_access_token,
    create_refresh_token,
    decode_access_token,
    decode_refresh_token,
    username_agent_claim,
)


def test_mapped_username_yields_agent_claim():
    with patch("openbase.modules.auth.jwt.get_settings") as mock_settings:
        mock_settings.return_value.auth_username_agent_map = '{"ringbot-memory": "ringbot"}'
        assert username_agent_claim("ringbot-memory") == {"agent_id": "ringbot"}
        assert username_agent_claim("other-user") == {}
        assert username_agent_claim("") == {}


def test_unconfigured_or_invalid_map_is_inert():
    with patch("openbase.modules.auth.jwt.get_settings") as mock_settings:
        mock_settings.return_value.auth_username_agent_map = ""
        assert username_agent_claim("ringbot-memory") == {}
        mock_settings.return_value.auth_username_agent_map = "not-json"
        assert username_agent_claim("ringbot-memory") == {}
        mock_settings.return_value.auth_username_agent_map = '{"ringbot-memory": 123}'
        assert username_agent_claim("ringbot-memory") == {}


def test_issue_pair_carries_agent_id_into_both_tokens():
    # extra 通道（issue_token_pair → create_access_token/create_refresh_token）
    # 将 agent_id 写入 access 与 refresh claims（refresh fidelity 闭环）。
    access = create_access_token(
        "136",
        username="ringbot-memory",
        tenant_id="t1",
        extra={"agent_id": "ringbot", "org_id": "tenant-1", "role": "org_admin"},
    )
    refresh = create_refresh_token(
        "136",
        tenant_id="t1",
        username="ringbot-memory",
        extra={"agent_id": "ringbot", "org_id": "tenant-1", "role": "org_admin"},
    )
    access_payload = decode_access_token(access)
    refresh_payload = decode_refresh_token(refresh)
    assert access_payload["agent_id"] == "ringbot"
    assert refresh_payload["agent_id"] == "ringbot"
    assert access_payload["username"] == "ringbot-memory"


@pytest.mark.asyncio
async def test_issue_token_pair_refresh_inherits_agent_claim(monkeypatch):
    """issue_token_pair 级别：映射用户的 refresh token 同样携带 agent_id（ENV-380-02）."""
    from openbase.modules.auth import jwt as auth_jwt
    from openbase.settings import Settings

    class _MappedSettings(Settings):
        auth_username_agent_map: str = Field(default='{"ringbot-memory": "ringbot"}')

    class _PlainSettings(Settings):
        auth_username_agent_map: str = Field(default="")

    monkeypatch.setattr(auth_jwt, "get_settings", lambda: _MappedSettings())
    access, refresh = auth_jwt.issue_token_pair(
        subject="136",
        username="ringbot-memory",
        tenant_id="1",
        tenant_code="tenant-1",
        role="org_admin",
    )
    access_payload = decode_access_token(access)
    refresh_payload = decode_refresh_token(refresh)
    assert access_payload["agent_id"] == "ringbot"
    assert refresh_payload["agent_id"] == "ringbot"
    # 未映射用户 refresh 不注入
    monkeypatch.setattr(auth_jwt, "get_settings", lambda: _PlainSettings())
    access2, refresh2 = auth_jwt.issue_token_pair(
        subject="9", username="plain-user", tenant_id="1", tenant_code="tenant-1"
    )
    assert "agent_id" not in decode_access_token(access2)
    assert "agent_id" not in decode_refresh_token(refresh2)
