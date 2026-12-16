"""P7-03 D1：认证授权增量进程内微基准回归测试.

验收口径（跨系统多租户迭代计划 §5.8 P7-03 / 非功能设计 v1.4.8 §1.1 增量目标）：
- verify_context_token（RS256 验签 + kid + claims 校验 + jti 重放缓存）；
- decode_access_token（HS256 用户 JWT 解码）；
- jti 重放缓存 contains/add；
- RBAC 权限解析（PermissionStore 角色-权限并集 + has_permission）；
- 各环节 ≥1000 次采样，P50/P95/P99 统计，断言 P95 < 10ms。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from scripts.run_perf_p7 import (
    AUTH_INCREMENT_METRICS,
    P95_LIMIT_MS,
    benchmark_auth_increment,
)

STRONG = "x9kQ2vR8pLmN4cJ6tWzY3uEaFhG1sBd0iK5nM7qPrS"
KID = "ob-authmicro-2026a"

_KEY_DIR = Path(tempfile.mkdtemp(prefix="openbase-auth-micro-"))


def _generate_key_pair() -> tuple[Path, Path]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_path = _KEY_DIR / "micro-private.pem"
    public_path = _KEY_DIR / "micro-public.pem"
    private_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public_path.write_bytes(
        private_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return private_path, public_path


PRIVATE_PATH, _PUBLIC_PATH = _generate_key_pair()


def _settings_module():
    return sys.modules["openbase.settings"]


@pytest.fixture(autouse=True)
def _reset_settings():
    """重置 settings 单例、密钥缓存与 jti/吊销缓存（微基准会写入 _seen_jti）."""
    from openbase.core.security.jwt_keys import clear_key_cache
    from openbase.modules.auth.context_tokens import reset_context_token_caches

    clear_key_cache()
    _settings_module()._settings = None
    reset_context_token_caches()
    yield
    clear_key_cache()
    _settings_module()._settings = None
    reset_context_token_caches()


def _configure() -> None:
    _settings_module()._settings = _settings_module().Settings(
        env="development",
        jwt_secret=STRONG,
        jwt_rsa_private_key_path=str(PRIVATE_PATH),
        jwt_signing_kid=KID,
    )


def test_auth_chain_full_benchmark_p95_under_10ms() -> None:
    """1000 次采样：认证授权增量全链路各环节 P95 < 10ms."""
    _configure()
    result = benchmark_auth_increment(samples=1000)
    assert result["samples"] == 1000
    for metric in AUTH_INCREMENT_METRICS:
        block = result["metrics"][metric]
        assert block["n"] == 1000
        assert 0.0 <= block["p50"] <= block["p95"] <= block["p99"], metric
        assert block["p95"] < P95_LIMIT_MS, (
            f"{metric} P95={block['p95']}ms 超出 {P95_LIMIT_MS}ms 目标"
        )


def test_auth_chain_benchmark_result_is_json_serializable() -> None:
    """微基准结果可直接作为压测报告 JSON 证据落盘."""
    import json

    _configure()
    result = benchmark_auth_increment(samples=50)
    payload = json.dumps(result, ensure_ascii=False)
    assert AUTH_INCREMENT_METRICS[0] in payload
