"""跨仓遗留问题②：委托兑换短 JWT 携带 delegated_subject claim（OpenBase 侧）。

方案依据《RingBot-跨仓遗留问题解决方案-v3.8.0》§3.3 方案一：
``_downstream_user_token`` 签发的代理短 JWT 增加 ``delegated_subject`` claim，
上游 OpenMemory 网关验签后据此对 ``GET /api/v1/memories`` 强制主体作用域收窄
（修复委托通道经 owner="" 无主行集合读到全租户任意主体条目的跨主体泄露）。

安全约束：claim 只能来自 OpenBase 网关签发的兑换 JWT（已验签），普通用户
JWT 无该 claim，不触发收窄；伪造签名在上游验签处 401。
"""

from __future__ import annotations

from openbase.modules.auth.jwt import decode_access_token
from openbase.modules.proxy.memory_proxy import _downstream_user_token


def _delegated_user(subject: str = "136", tenant: str = "T1") -> dict:
    return {
        "tenant_code": tenant,
        "delegated": {"subject_id": subject, "tenant_code": tenant},
    }


def test_downstream_token_carries_delegated_subject_claim() -> None:
    token = _downstream_user_token(_delegated_user(subject="136", tenant="T1"))
    assert token
    payload = decode_access_token(token)
    assert payload is not None
    assert payload["sub"] == "136"
    assert payload["delegated_subject"] == "136"
    assert payload["tenant_code"] == "T1"
    # 代理短 JWT 仍为 60s 时效（既有语义不变）
    assert payload["exp"] - payload["iat"] == 60


def test_downstream_token_without_delegation_returns_none() -> None:
    """无委托主体 → 不签发（既有行为回归保护）。"""
    assert _downstream_user_token({}) is None
    assert _downstream_user_token({"delegated": {}}) is None
    assert _downstream_user_token({"delegated": {"subject_id": ""}}) is None
    assert _downstream_user_token(None) is None


def test_downstream_token_delegated_subject_is_not_forgeable_by_users() -> None:
    """普通用户 JWT（无 delegated claim）不含 delegated_subject。

    上游收窄仅由兑换链路的 claim 触发；普通令牌不携带 → 不收窄，
    claims 主体过滤口径保持不变（方案 §3.4-2）。
    """
    from openbase.modules.auth.jwt import create_access_token

    token = create_access_token("136", tenant_code="T1", ttl_seconds=60)
    payload = decode_access_token(token)
    assert payload is not None
    assert "delegated_subject" not in payload
