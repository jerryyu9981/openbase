"""P7-03 压测框架 scripts/run_perf_p7.py 单测.

覆盖（跨系统多租户迭代计划 §5.8 P7-03 D2）：
- 分位数统计纯函数（最近秩分位数，口径复用 OpenLLM run_perf_batch）；
- 认证授权增量微基准采样器（进程内，可离线执行）；
- JSON 报告组装（真机档位环境不具备时登记 pending_environment）。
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
    PENDING_ENVIRONMENT_TARGETS,
    TARGETS,
    benchmark_auth_increment,
    build_report,
    percentile_nearest_rank,
    run_target,
    stats_summary,
)

STRONG = "x9kQ2vR8pLmN4cJ6tWzY3uEaFhG1sBd0iK5nM7qPrS"
KID = "ob-perf-2026a"

_KEY_DIR = Path(tempfile.mkdtemp(prefix="openbase-perf-p7-"))


def _generate_key_pair() -> tuple[Path, Path]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_path = _KEY_DIR / "perf-private.pem"
    public_path = _KEY_DIR / "perf-public.pem"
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
    """每个用例重置 settings 单例与密钥缓存，避免跨用例污染."""
    from openbase.core.security.jwt_keys import clear_key_cache
    from openbase.modules.auth.context_tokens import reset_context_token_caches

    clear_key_cache()
    _settings_module()._settings = None
    reset_context_token_caches()
    yield
    clear_key_cache()
    _settings_module()._settings = None
    reset_context_token_caches()


def _configure_rs256() -> None:
    _settings_module()._settings = _settings_module().Settings(
        env="development",
        jwt_secret=STRONG,
        jwt_rsa_private_key_path=str(PRIVATE_PATH),
        jwt_signing_kid=KID,
    )


# ---------------------------------------------------------------------------
# 分位数统计纯函数（口径 = run_perf_batch 最近秩）
# ---------------------------------------------------------------------------


def test_percentile_empty_returns_zero() -> None:
    assert percentile_nearest_rank([], 0.95) == 0.0


def test_percentile_single_value() -> None:
    assert percentile_nearest_rank([3.5], 0.95) == 3.5


def test_percentile_nearest_rank_matches_run_perf_batch() -> None:
    """n=100 取第 ceil(0.95*100)=95 个；n=20 取第 19 个（最近秩）."""
    values = [float(i) for i in range(1, 101)]
    assert percentile_nearest_rank(values, 0.50) == 50.0
    assert percentile_nearest_rank(values, 0.95) == 95.0
    assert percentile_nearest_rank(values, 0.99) == 99.0
    twenty = [10.0] * 18 + [500.0, 600.0]
    assert percentile_nearest_rank(twenty, 0.95) == 500.0
    assert percentile_nearest_rank(twenty, 0.99) == 600.0
    assert percentile_nearest_rank(twenty, 0.90) == 10.0


def test_percentile_does_not_mutate_input() -> None:
    values = [3.0, 1.0, 2.0]
    percentile_nearest_rank(values, 0.5)
    assert values == [3.0, 1.0, 2.0]


def test_stats_summary_shape_and_rounding() -> None:
    values = [float(value) for value in range(1, 1001)]
    summary = stats_summary(values)
    assert summary["n"] == 1000
    for key in ("p50", "p95", "p99", "min", "max"):
        assert key in summary
    assert summary["min"] == 1.0
    assert summary["max"] == 1000.0
    assert summary["p50"] == values[499]
    assert summary["p95"] == values[949]
    assert summary["p99"] == values[989]


def test_stats_summary_empty_is_zeroed() -> None:
    summary = stats_summary([])
    assert summary == {
        "n": 0,
        "p50": 0.0,
        "p95": 0.0,
        "p99": 0.0,
        "min": 0.0,
        "max": 0.0,
    }


# ---------------------------------------------------------------------------
# 认证授权增量微基准（进程内）
# ---------------------------------------------------------------------------


def test_auth_increment_benchmark_covers_all_metrics() -> None:
    _configure_rs256()
    result = benchmark_auth_increment(samples=20)
    assert set(result["metrics"]) == set(AUTH_INCREMENT_METRICS)
    for metric in AUTH_INCREMENT_METRICS:
        block = result["metrics"][metric]
        assert block["n"] == 20
        assert block["p95"] >= 0.0


def test_auth_increment_benchmark_p95_under_limit() -> None:
    """P7-03 D1 验收口径：认证授权增量各环节 P95 < 10ms（进程内微基准）."""
    _configure_rs256()
    result = benchmark_auth_increment(samples=1000)
    assert result["samples"] == 1000
    for metric in AUTH_INCREMENT_METRICS:
        assert result["metrics"][metric]["p95"] < P95_LIMIT_MS, metric


# ---------------------------------------------------------------------------
# 目标分档与 JSON 报告
# ---------------------------------------------------------------------------


def test_targets_registry_covers_four_tiers() -> None:
    assert TARGETS == ("auth_increment", "graph_query", "recall", "concurrency")
    assert PENDING_ENVIRONMENT_TARGETS == ("graph_query", "recall", "concurrency")


def test_run_target_pending_environment_without_env() -> None:
    outcome = run_target("graph_query", samples=10)
    assert outcome["target"] == "graph_query"
    assert outcome["status"] == "pending_environment"
    assert outcome["reason"]


def test_run_target_rejects_unknown() -> None:
    with pytest.raises(ValueError):
        run_target("unknown", samples=10)


def test_build_report_structure_is_json_serializable() -> None:
    import json

    _configure_rs256()
    outcomes = [run_target(target, samples=10) for target in TARGETS]
    report = build_report(outcomes, meta={"version": "v1.14.0"})
    json.dumps(report, ensure_ascii=False)
    assert report["schema"] == "openbase-perf-p7"
    assert report["meta"]["version"] == "v1.14.0"
    assert len(report["targets"]) == len(TARGETS)
    auth_block = report["targets"]["auth_increment"]
    assert auth_block["status"] == "completed"
    assert set(auth_block["metrics"]) == set(AUTH_INCREMENT_METRICS)
    for target in PENDING_ENVIRONMENT_TARGETS:
        assert report["targets"][target]["status"] == "pending_environment"
