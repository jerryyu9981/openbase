"""P7-03 生产化压测框架（跨系统多租户迭代计划 §5.8）.

职责：分档采样 + 分位数统计（口径复用 OpenLLM ``scripts/run_perf_batch.py``
的最近秩分位数）+ JSON 报告输出。目标分四档：

- ``auth_increment``：认证授权增量进程内微基准（RS256 上下文令牌验签 + jti
  重放缓存 + HS256 用户 JWT 解码 + RBAC 权限解析），无需真机环境即可执行，
  验收口径 P95 < 10ms（``P95_LIMIT_MS``）；
- ``graph_query`` / ``recall`` / ``concurrency``：真机 HTTP 档位（OpenMemory
  图查询 / 召回 / 并发档位），环境具备前统一登记 ``pending_environment``
  （环境约束 C-1~C-4 详见《生产化压测报告》）。

用法::

    python scripts/run_perf_p7.py --target auth_increment --samples 1000 \
        --out doc/test/evidence/p7-perf/auth-micro-20261216.json

退出码：0＝目标执行完成；1＝目标不存在或执行失败。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Any

REPORT_SCHEMA = "openbase-perf-p7"
TARGETS = ("auth_increment", "graph_query", "recall", "concurrency")
PENDING_ENVIRONMENT_TARGETS = ("graph_query", "recall", "concurrency")
AUTH_INCREMENT_METRICS = (
    "context_token_verify_rs256_ms",
    "jti_replay_cache_ms",
    "access_token_decode_hs256_ms",
    "rbac_resolve_ms",
)
P95_LIMIT_MS = 10.0
PENDING_ENVIRONMENT_REASON = "真机环境未具备（约束 C-1~C-4，见生产化压测报告）"


def percentile_nearest_rank(values: list[float], quantile: float) -> float:
    """最近秩分位数（nearest-rank，与 run_perf_batch 口径一致）."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, min(len(ordered), int(-(-len(ordered) * quantile // 1))))
    return ordered[rank - 1]


def stats_summary(values: list[float]) -> dict[str, float]:
    """分位数摘要（毫秒；n/p50/p95/p99/min/max，空样本全零）."""
    if not values:
        return {"n": 0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "min": 0.0, "max": 0.0}
    return {
        "n": len(values),
        "p50": round(percentile_nearest_rank(values, 0.50), 3),
        "p95": round(percentile_nearest_rank(values, 0.95), 3),
        "p99": round(percentile_nearest_rank(values, 0.99), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
    }


def _timed(callable_, *args, **kwargs) -> float:
    started = time.perf_counter()
    callable_(*args, **kwargs)
    return (time.perf_counter() - started) * 1000


# ---------------------------------------------------------------------------
# auth_increment 档位：认证授权增量进程内微基准
# ---------------------------------------------------------------------------


def _sample_context_token_verify(tokens: list[str], index: int) -> float:
    from openbase.modules.auth.context_tokens import verify_context_token

    return _timed(verify_context_token, tokens[index], audience="dps")


def _sample_jti_replay_cache(index: int) -> float:
    from openbase.modules.auth.context_tokens import _seen_jti

    key = f"perf-jti-{index}"
    elapsed = _timed(_seen_jti.contains, key)
    _seen_jti.add(key, time.time() + 60)
    return elapsed


def _sample_access_token_decode(token: str) -> float:
    from openbase.modules.auth.jwt import decode_access_token

    return _timed(decode_access_token, token)


def _sample_rbac_resolve() -> float:
    from openbase.modules.auth.rbac import PermissionStore, has_permission, is_superadmin

    started = time.perf_counter()
    permissions = PermissionStore.permissions_for("perf-user")
    has_permission(permissions, "portrait:read")
    is_superadmin(permissions)
    return (time.perf_counter() - started) * 1000


def benchmark_auth_increment(samples: int) -> dict[str, Any]:
    """认证授权增量微基准（进程内；采样器全部离线可执行）.

    采样前完成一次性数据准备（RS256/HS256 令牌签发、RBAC 角色配置），
    不计入测量；``_seen_jti`` 增长由调用方经 ``reset_context_token_caches``
    清理（测试 fixture 已覆盖）。
    """
    if samples < 1:
        raise ValueError("samples must be >= 1")

    from openbase.modules.auth.context_tokens import issue_context_token
    from openbase.modules.auth.jwt import create_access_token
    from openbase.modules.auth.rbac import PermissionStore

    # 数据准备（不计入测量）：每个验签样本配唯一 jti 令牌（重放缓存要求）
    context_tokens = [
        issue_context_token(
            subject=f"perf-agent-{index}",
            audience="dps",
            tenant_code="acme",
            scopes=["portrait:read"],
            agent_id=f"perf-agent-{index}",
        )
        for index in range(samples)
    ]
    access_token = create_access_token(
        "1001",
        username="perf-user",
        tenant_id="acme",
        tenant_code="acme",
        extra={"permissions": ["portrait:read", "portrait:write"]},
    )
    PermissionStore.configure_roles(
        {
            "viewer": ["portrait:read"],
            "editor": ["portrait:read", "portrait:write"],
            "admin": ["system:superadmin"],
        }
    )
    for role in ("viewer", "editor"):
        PermissionStore.assign_role("perf-user", role)

    verify_samples = [
        _sample_context_token_verify(context_tokens, index) for index in range(samples)
    ]
    jti_samples = [_sample_jti_replay_cache(index) for index in range(samples)]
    hs256_samples = [_sample_access_token_decode(access_token) for _ in range(samples)]
    rbac_samples = [_sample_rbac_resolve() for _ in range(samples)]

    raw: dict[str, list[float]] = {
        "context_token_verify_rs256_ms": verify_samples,
        "jti_replay_cache_ms": jti_samples,
        "access_token_decode_hs256_ms": hs256_samples,
        "rbac_resolve_ms": rbac_samples,
    }
    return {
        "target": "auth_increment",
        "status": "completed",
        "samples": samples,
        "p95_limit_ms": P95_LIMIT_MS,
        "metrics": {name: stats_summary(values) for name, values in raw.items()},
    }


# ---------------------------------------------------------------------------
# 目标分档调度与报告组装
# ---------------------------------------------------------------------------


def run_target(target: str, samples: int) -> dict[str, Any]:
    """执行单档目标；真机档位环境未具备时登记 pending_environment."""
    if target not in TARGETS:
        raise ValueError(f"unknown perf target: {target}")
    if target == "auth_increment":
        return benchmark_auth_increment(samples)
    return {
        "target": target,
        "status": "pending_environment",
        "samples": samples,
        "reason": PENDING_ENVIRONMENT_REASON,
    }


def build_report(outcomes: list[dict[str, Any]], meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """组装 JSON 报告（schema 版本化；targets 按档位名索引）."""
    return {
        "schema": REPORT_SCHEMA,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "meta": dict(meta or {}),
        "targets": {outcome["target"]: outcome for outcome in outcomes},
    }


def _configure_ephemeral_benchmark_settings() -> None:
    """为基准进程注入临时 RS256/HS256 材料（仅测量算法开销，非生产配置）.

    微基准目标是认证链路本身的算法耗时，与生产密钥内容无关；临时密钥经
    ``key_source=ephemeral`` 如实登记到报告 meta，不冒充生产配置证据。
    """
    import secrets
    import sys
    import tempfile

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    import openbase.settings  # noqa: F401 - 触发模块加载（包属性被实例遮蔽，须经 sys.modules 取真模块）

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_dir = Path(tempfile.mkdtemp(prefix="openbase-perf-p7-keys-"))
    private_path = key_dir / "benchmark-private.pem"
    private_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    settings_module = sys.modules["openbase.settings"]
    settings_module._settings = settings_module.Settings(
        env="development",
        jwt_secret=secrets.token_urlsafe(48),
        jwt_rsa_private_key_path=str(private_path),
        jwt_signing_kid="ob-perf-ephemeral",
    )


def _print_report(report: dict[str, Any]) -> None:
    print(f"== P7-03 压测批次（schema={report['schema']}）==")
    for target, outcome in report["targets"].items():
        if outcome["status"] != "completed":
            print(f"  {target}: {outcome['status']}（{outcome.get('reason', '')}）")
            continue
        print(f"  {target}: samples={outcome['samples']} p95_limit={outcome['p95_limit_ms']}ms")
        for metric, block in outcome["metrics"].items():
            print(
                f"    {metric}: n={block['n']} P50={block['p50']}ms "
                f"P95={block['p95']}ms P99={block['p99']}ms max={block['max']}ms"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--target", default="auth_increment", choices=TARGETS)
    parser.add_argument("--samples", type=int, default=1000)
    parser.add_argument("--out", default="", help="结果 JSON 输出路径")
    args = parser.parse_args(argv)

    try:
        _configure_ephemeral_benchmark_settings()
        outcome = run_target(args.target, args.samples)
    except Exception as exc:  # noqa: BLE001 - 批次级统一退出
        print(f"[FAIL] 压测目标未完成：{exc}", file=sys.stderr)
        return 1
    report = build_report(
        [outcome], meta={"target": args.target, "key_source": "ephemeral"}
    )
    _print_report(report)
    if args.out:
        output_path = Path(args.out)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        print(f"[OK] 结果已写出: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
