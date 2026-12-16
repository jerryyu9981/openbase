"""P7-04 D3 灾备重建演练编排脚本（跨系统多租户迭代计划 §5.8）.

职责：演练环节编排（备份 → 清库 → 恢复 → 图重建 → 画像重算/回滚 →
一致性断言）+ 逐环节计时形成 RTO 实测 + JSON 报告输出。目标分两档：

- ``framework_check``：离线自检档（无需真机环境）——演练编排纯函数
  （环节调度 / fail-fast / RTO 聚合 / 一致性断言评估）经注入步骤驱动，
  验证编排框架本身正确；
- ``full_drill``：真机端到端档——依赖 PG/Neo4j/DPS 真实服务，环境具备前
  统一登记 ``pending_environment``（复用 run_perf_p7 的档位模式）；
  环节真实实现映射：备份/恢复走 ``scripts/backup_databases.py``，
  图重建走 OpenMemory ``scripts/graph_rebuild.py``，画像重算/回滚走
  DPS ``scripts/p1_recompute_profiles.py``。

用法::

    python scripts/drill_p7_disaster_recovery.py --target framework_check \
        --out doc/test/evidence/p7-drill/framework-check-20261216.json

退出码：0＝目标执行完成；1＝目标不存在或执行失败。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPORT_SCHEMA = "openbase-drill-p7-disaster-recovery"
DRILL_STAGES: tuple[str, ...] = (
    "backup",
    "wipe",
    "restore",
    "graph_rebuild",
    "profile_recompute",
    "profile_rollback",
    "consistency_assert",
)
PENDING_ENVIRONMENT_REASON = "真机环境未具备（PG/Neo4j/DPS 服务未就绪，见灾备重建演练报告）"

#: full_drill 各环节的真实实现映射（环境具备后接线，登记用途）
PENDING_STAGE_STEPS: dict[str, str] = {
    "backup": "scripts/backup_databases.py backup_database（pg_dump 逻辑备份）",
    "wipe": "psql 清库（演练库，非生产库）",
    "restore": "scripts/backup_databases.py restore_database（psql ON_ERROR_STOP）",
    "graph_rebuild": "OpenMemory scripts/graph_rebuild.py rebuild_graph（幂等重放）",
    "profile_recompute": "DPS scripts/p1_recompute_profiles.py 画像重算",
    "profile_rollback": "DPS scripts/p1_recompute_profiles.py 旧分快照回滚",
    "consistency_assert": "行数/校验和/图重建/画像回滚一致性断言",
}


# ---------------------------------------------------------------------------
# 纯函数：环节结果 / RTO 聚合 / 一致性断言
# ---------------------------------------------------------------------------


def stage_result(
    stage: str,
    status: str,
    elapsed_ms: float,
    *,
    error: str | None = None,
    **detail: Any,
) -> dict[str, Any]:
    """单环节结果（status: completed/failed/skipped/pending；error 仅失败时出现）."""
    result: dict[str, Any] = {
        "stage": stage,
        "status": status,
        "elapsed_ms": round(elapsed_ms, 3),
        "detail": dict(detail),
    }
    if error is not None:
        result["error"] = error
    return result


def aggregate_rto(stages: list[dict[str, Any]]) -> dict[str, Any]:
    """RTO 聚合：分段耗时 + 总耗时 + 最慢环节（RTO 瓶颈定位）."""
    stage_elapsed = {item["stage"]: item["elapsed_ms"] for item in stages}
    if not stage_elapsed:
        return {"total_ms": 0.0, "slowest_stage": None, "stage_elapsed_ms": {}}
    slowest = max(stage_elapsed, key=lambda stage: stage_elapsed[stage])
    return {
        "total_ms": round(sum(stage_elapsed.values()), 3),
        "slowest_stage": slowest,
        "stage_elapsed_ms": stage_elapsed,
    }


def evaluate_consistency(
    *,
    backup_verify_problems: list[str],
    row_count_before: int,
    row_count_after: int,
    graph_consistent: bool,
    profile_rollback_ok: bool,
) -> dict[str, Any]:
    """一致性断言评估：备份校验和/行数还原/图重建/画像回滚四项.

    Returns:
        ``{"consistent": bool, "failed_checks": [...]}``。
    """
    failed: list[str] = []
    if backup_verify_problems:
        failed.append("backup_verify_problems")
    if row_count_before != row_count_after:
        failed.append("row_count_match")
    if not graph_consistent:
        failed.append("graph_consistent")
    if not profile_rollback_ok:
        failed.append("profile_rollback_ok")
    return {"consistent": not failed, "failed_checks": failed}


# ---------------------------------------------------------------------------
# 编排：逐环节计时 + fail-fast
# ---------------------------------------------------------------------------


def run_drill(steps: dict[str, Callable[[], dict[str, Any]]]) -> list[dict[str, Any]]:
    """按 DRILL_STAGES 顺序驱动各环节并计时；失败即停，余下环节 skipped."""
    outcomes: list[dict[str, Any]] = []
    aborted = False
    for stage in DRILL_STAGES:
        if aborted:
            outcomes.append(stage_result(stage, "skipped", 0.0))
            continue
        started = time.perf_counter()
        try:
            detail = steps[stage]()
        except Exception as exc:  # noqa: BLE001  # 环节失败转为 failed 记录
            elapsed = (time.perf_counter() - started) * 1000
            outcomes.append(stage_result(stage, "failed", elapsed, error=str(exc)))
            aborted = True
            continue
        elapsed = (time.perf_counter() - started) * 1000
        completed = stage_result(stage, "completed", elapsed)
        completed["detail"] = detail
        outcomes.append(completed)
    return outcomes


def framework_check_steps() -> dict[str, Callable[[], dict[str, Any]]]:
    """离线自检步骤（无外部依赖）：验证编排框架本身正确."""
    def make_step(stage: str) -> Callable[[], dict[str, Any]]:
        def step() -> dict[str, Any]:
            return {"mode": "framework_check", "stage": stage}

        return step

    def consistency_assert() -> dict[str, Any]:
        return evaluate_consistency(
            backup_verify_problems=[],
            row_count_before=0,
            row_count_after=0,
            graph_consistent=True,
            profile_rollback_ok=True,
        )

    steps = {stage: make_step(stage) for stage in DRILL_STAGES}
    steps["consistency_assert"] = consistency_assert
    return steps


# ---------------------------------------------------------------------------
# 目标分档与报告
# ---------------------------------------------------------------------------


def run_target(target: str) -> dict[str, Any]:
    """执行单档目标；真机档环境未具备时登记 pending_environment."""
    if target == "framework_check":
        outcomes = run_drill(framework_check_steps())
        final_detail = outcomes[-1]["detail"]
        return {
            "target": target,
            "status": "completed",
            "stages": outcomes,
            "rto": aggregate_rto(outcomes),
            "consistency": final_detail,
        }
    if target == "full_drill":
        return {
            "target": target,
            "status": "pending_environment",
            "reason": PENDING_ENVIRONMENT_REASON,
            "stages": {
                stage: {"status": "pending", "real_step": PENDING_STAGE_STEPS[stage]}
                for stage in DRILL_STAGES
            },
        }
    raise ValueError(f"unknown drill target: {target}")


def build_report(
    outcomes: list[dict[str, Any]], meta: dict[str, Any] | None = None
) -> dict[str, Any]:
    """组装 JSON 报告（schema 版本化；targets 按目标名索引）。"""
    return {
        "schema": REPORT_SCHEMA,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "meta": dict(meta or {}),
        "targets": {outcome["target"]: outcome for outcome in outcomes},
    }


def _print_report(report: dict[str, Any]) -> None:
    print(f"== P7-04 灾备重建演练批次（schema={report['schema']}）==")
    for target, outcome in report["targets"].items():
        if outcome["status"] != "completed":
            print(f"  {target}: {outcome['status']}（{outcome.get('reason', '')}）")
            continue
        rto = outcome["rto"]
        print(
            f"  {target}: stages={len(outcome['stages'])} "
            f"total_ms={rto['total_ms']} slowest={rto['slowest_stage']}"
        )
        for item in outcome["stages"]:
            print(
                f"    {item['stage']}: {item['status']} "
                f"{item['elapsed_ms']}ms"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--target", default="framework_check", choices=("framework_check", "full_drill")
    )
    parser.add_argument("--out", default="", help="结果 JSON 输出路径")
    args = parser.parse_args(argv)

    try:
        outcome = run_target(args.target)
    except Exception as exc:  # noqa: BLE001 - 批次级统一退出
        print(f"[FAIL] 演练目标未完成：{exc}", file=sys.stderr)
        return 1
    report = build_report([outcome], meta={"target": args.target})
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
