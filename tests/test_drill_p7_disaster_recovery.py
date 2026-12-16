"""P7-04 D3：灾备重建演练编排脚本单测（环节计时 RTO + 一致性断言 + pending）.

覆盖：
1. 纯函数：环节结果结构 / RTO 聚合（分段计时 + 总耗时 + 最慢环节）/
   一致性断言评估；
2. 编排：run_drill 逐环节计时、fail-fast（失败后余下环节 skipped）、
   异常捕获转 failed 环节；
3. 目标分档：framework_check 离线自检（completed）/ full_drill 真机档
   pending_environment 登记（复用 run_perf_p7 档位模式）；
4. CLI：报告 JSON 落盘（schema 版本化）。
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.drill_p7_disaster_recovery import (
    DRILL_STAGES,
    PENDING_ENVIRONMENT_REASON,
    REPORT_SCHEMA,
    aggregate_rto,
    build_report,
    evaluate_consistency,
    framework_check_steps,
    main,
    run_drill,
    run_target,
    stage_result,
)

# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def test_drill_stage_order_covers_pipeline():
    assert DRILL_STAGES == (
        "backup",
        "wipe",
        "restore",
        "graph_rebuild",
        "profile_recompute",
        "profile_rollback",
        "consistency_assert",
    )


def test_stage_result_fields():
    result = stage_result("backup", "completed", 12.5, rows=3)

    assert result == {"stage": "backup", "status": "completed",
                      "elapsed_ms": 12.5, "detail": {"rows": 3}}


def test_aggregate_rto_sums_and_finds_slowest_stage():
    stages = [
        stage_result("backup", "completed", 10.0),
        stage_result("restore", "completed", 25.0),
        stage_result("graph_rebuild", "completed", 5.0),
    ]

    rto = aggregate_rto(stages)

    assert rto["total_ms"] == 40.0
    assert rto["slowest_stage"] == "restore"
    assert rto["stage_elapsed_ms"] == {"backup": 10.0, "restore": 25.0,
                                       "graph_rebuild": 5.0}


def test_aggregate_rto_empty():
    assert aggregate_rto([]) == {"total_ms": 0.0, "slowest_stage": None,
                                 "stage_elapsed_ms": {}}


def test_evaluate_consistency_all_pass():
    verdict = evaluate_consistency(
        backup_verify_problems=[],
        row_count_before=42,
        row_count_after=42,
        graph_consistent=True,
        profile_rollback_ok=True,
    )

    assert verdict["consistent"] is True
    assert verdict["failed_checks"] == []


def test_evaluate_consistency_lists_failures():
    verdict = evaluate_consistency(
        backup_verify_problems=["checksum mismatch: dump.sql"],
        row_count_before=42,
        row_count_after=40,
        graph_consistent=False,
        profile_rollback_ok=False,
    )

    assert verdict["consistent"] is False
    assert verdict["failed_checks"] == [
        "backup_verify_problems",
        "row_count_match",
        "graph_consistent",
        "profile_rollback_ok",
    ]


# ---------------------------------------------------------------------------
# 编排
# ---------------------------------------------------------------------------


def test_run_drill_times_each_stage_in_order():
    steps = {
        stage: (lambda stage=stage: {"stage": stage, "ok": True})
        for stage in DRILL_STAGES
    }

    outcomes = run_drill(steps)

    assert [outcome["stage"] for outcome in outcomes] == list(DRILL_STAGES)
    assert all(outcome["status"] == "completed" for outcome in outcomes)
    assert all(outcome["elapsed_ms"] >= 0 for outcome in outcomes)
    assert outcomes[0]["detail"] == {"stage": "backup", "ok": True}


def test_run_drill_fail_fast_marks_remaining_skipped():
    def broken_backup():
        raise RuntimeError("pg_dump unavailable")

    steps = {stage: (lambda: {"ok": True}) for stage in DRILL_STAGES}
    steps["backup"] = broken_backup

    outcomes = run_drill(steps)

    assert outcomes[0]["stage"] == "backup"
    assert outcomes[0]["status"] == "failed"
    assert "pg_dump unavailable" in outcomes[0]["error"]
    assert [outcome["status"] for outcome in outcomes[1:]] == ["skipped"] * 6


# ---------------------------------------------------------------------------
# 目标分档与报告
# ---------------------------------------------------------------------------


def test_run_target_framework_check_completed():
    outcome = run_target("framework_check")

    assert outcome["target"] == "framework_check"
    assert outcome["status"] == "completed"
    assert outcome["rto"]["slowest_stage"] is not None


def test_run_target_full_drill_pending_environment():
    outcome = run_target("full_drill")

    assert outcome["target"] == "full_drill"
    assert outcome["status"] == "pending_environment"
    assert outcome["reason"] == PENDING_ENVIRONMENT_REASON
    assert set(outcome["stages"]) == set(DRILL_STAGES)


def test_build_report_schema_and_targets():
    report = build_report(
        [{"target": "framework_check", "status": "completed"}],
        meta={"batch": "P7-04"},
    )

    assert report["schema"] == REPORT_SCHEMA
    assert report["meta"] == {"batch": "P7-04"}
    assert report["targets"]["framework_check"]["status"] == "completed"


def test_cli_framework_check_writes_report(tmp_path: Path):
    out_path = tmp_path / "p7-drill" / "framework-check.json"

    exit_code = main(
        ["--target", "framework_check", "--out", str(out_path)],
    )

    assert exit_code == 0
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["schema"] == REPORT_SCHEMA
    stages = report["targets"]["framework_check"]["stages"]
    assert len(stages) == len(DRILL_STAGES)


# ---------------------------------------------------------------------------
# framework_check 离线步骤注入
# ---------------------------------------------------------------------------


def test_framework_check_steps_cover_all_stages():
    steps = framework_check_steps()

    assert set(steps) == set(DRILL_STAGES)
    detail = steps["backup"]()
    assert detail["mode"] == "framework_check"
