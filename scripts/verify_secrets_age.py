"""P7-02 密钥轮换到期检查脚本（交付物：90 天轮换机制）.

按「全系统密钥台账」口径校验各密钥年龄：
- 年龄 ≤ max_age_days（默认 90）→ OK；
- 超 max_age_days 但未超宽限（grace_days，默认 7）→ WARN；
- 超宽限或 ``rotated_at`` 缺失/不可解析 → ERROR。

清单为 JSON 数组（不含任何密钥明文，只登记引用与时间）::

    [
      {"name": "openbase-jwt-rs256", "rotated_at": "2026-12-16T00:00:00+0000",
       "max_age_days": 90, "grace_days": 7, "ref": "OPENBASE_JWT_RSA_PRIVATE_KEY_PATH"}
    ]

用法::

    python scripts/verify_secrets_age.py --manifest ./secrets-manifest.json [--strict]

退出码：0 = 全部 OK/WARN；1 = 存在 ERROR（或 --strict 时 WARN 也计 1）。
可接入启动前检查/巡检任务，支撑「90 天轮换、轮换不影响可用性」的常态化校验。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

DEFAULT_MAX_AGE_DAYS = 90
DEFAULT_GRACE_DAYS = 7


def _parse_timestamp(raw: str) -> dt.datetime | None:
    """解析 ISO 8601 时间戳（容忍 Z 后缀/缺时区按 UTC）；失败返回 None."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def evaluate_secret_ages(entries: list[dict], now: dt.datetime) -> dict:
    """按台账口径计算各密钥年龄分级（纯函数，供测试与 CLI 复用）.

    Args:
        entries: 台账清单条目（name/rotated_at 必填；max_age_days/grace_days 可缺省）。
        now: 评估基准时间（tz-aware UTC）。

    Returns:
        {ok: [name], warn: [name], error: [name], detail: {name: 原因}, exit_code}。
    """
    ok: list[str] = []
    warn: list[str] = []
    error: list[str] = []
    detail: dict[str, str] = {}
    for entry in entries:
        name = str(entry.get("name") or "")
        rotated_at = _parse_timestamp(str(entry.get("rotated_at") or ""))
        if not name:
            error.append("(unnamed)")
            detail["(unnamed)"] = "条目缺 name"
            continue
        if rotated_at is None:
            error.append(name)
            detail[name] = "rotated_at 缺失或不可解析（无法证明在轮换周期内）"
            continue
        max_age = int(entry.get("max_age_days") or DEFAULT_MAX_AGE_DAYS)
        grace = int(entry.get("grace_days") or DEFAULT_GRACE_DAYS)
        age_days = (now - rotated_at).total_seconds() / 86400
        if age_days < 0:
            error.append(name)
            detail[name] = f"rotated_at 在未来（时钟异常或录入错误）：{rotated_at.isoformat()}"
        elif age_days > max_age + grace:
            error.append(name)
            detail[name] = f"年龄 {age_days:.1f} 天，已超 {max_age}+{grace} 天宽限"
        elif age_days > max_age:
            warn.append(name)
            detail[name] = f"年龄 {age_days:.1f} 天，超 {max_age} 天周期（宽限期内，尽快轮换）"
        else:
            ok.append(name)
            detail[name] = f"年龄 {age_days:.1f} 天（周期 {max_age} 天内）"
    exit_code = 1 if error else 0
    return {"ok": ok, "warn": warn, "error": error, "detail": detail, "exit_code": exit_code}


def main() -> None:
    parser = argparse.ArgumentParser(description="按密钥台账校验轮换到期情况")
    parser.add_argument("--manifest", required=True, help="台账清单 JSON 路径（不含密钥明文）")
    parser.add_argument(
        "--strict", action="store_true", help="WARN 也计入失败（巡检严格模式）"
    )
    args = parser.parse_args()

    manifest_path = Path(args.manifest)
    with open(manifest_path, encoding="utf-8") as handle:
        entries = json.load(handle)
    if not isinstance(entries, list):
        raise SystemExit(f"manifest 顶层必须是数组：{manifest_path}")

    now = dt.datetime.now(dt.timezone.utc)
    report = evaluate_secret_ages(entries, now)
    for name in report["ok"]:
        print(f"[ok]   {name}: {report['detail'][name]}")
    for name in report["warn"]:
        print(f"[warn] {name}: {report['detail'][name]}")
    for name in report["error"]:
        print(f"[error] {name}: {report['detail'][name]}")
    summary = f"ok={len(report['ok'])} warn={len(report['warn'])} error={len(report['error'])}"
    print(f"summary: {summary}")
    failed = bool(report["error"]) or (args.strict and bool(report["warn"]))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
