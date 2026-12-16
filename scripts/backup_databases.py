"""P7-04 D1 数据库逻辑备份脚本（灾备重建演练）.

职责：对 OpenBase 主库执行 ``pg_dump`` 逻辑备份（plain SQL 口径）+
sha256 校验和 + manifest 登记（schema 版本化），并提供 ``psql`` 恢复
路径（``ON_ERROR_STOP=1``，失败即停）。备份/恢复命令均以纯函数组装、
外部命令经 ``runner`` 注入执行，单测不触真库；真机演练登记待环境
（与 run_perf_p7 的 pending_environment 口径一致）。

安全口径：口令只经 ``PGPASSWORD`` 环境变量传递，不落 argv、不落日志、
不落 manifest（见 AGENTS.md 日志与敏感数据规范）。

用法::

    python scripts/backup_databases.py backup \
        --out-dir doc/test/evidence/p7-drill/backup-20261216
    python scripts/backup_databases.py restore \
        --backup-dir doc/test/evidence/p7-drill/backup-20261216

退出码：0＝执行成功；1＝参数/执行失败。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPORT_SCHEMA = "openbase-db-backup-v1"
DEFAULT_TIMEOUT_SECONDS = 300
RESTORE_TIMEOUT_SECONDS = 600


class BackupError(RuntimeError):
    """备份/恢复外部命令执行失败。"""


# ---------------------------------------------------------------------------
# 纯函数：DSN 解析与命令组装
# ---------------------------------------------------------------------------


def split_db_url(db_url: str) -> dict[str, str]:
    """解析 PostgreSQL DSN（兼容 postgresql:// 与 postgresql+asyncpg://）."""
    parsed = urllib.parse.urlparse(db_url)
    scheme = parsed.scheme.split("+", 1)[0]
    if scheme != "postgresql":
        raise ValueError(f"not a postgres connection url: scheme={scheme!r}")
    return {
        "host": parsed.hostname or "localhost",
        "port": str(parsed.port or 5432),
        "user": parsed.username or "postgres",
        "password": urllib.parse.unquote(parsed.password or ""),
        "dbname": (parsed.path or "/").lstrip("/") or "openbase",
    }


def _connection_args(params: dict[str, str]) -> list[str]:
    """psql 系工具通用连接参数（口令不落 argv）。"""
    return [
        "--host", params["host"],
        "--port", params["port"],
        "--username", params["user"],
    ]


def build_pg_dump_command(params: dict[str, str], out_path: Path) -> list[str]:
    """pg_dump plain SQL 备份命令（--no-owner 便于异机恢复）。"""
    return [
        "pg_dump",
        *_connection_args(params),
        "--dbname", params["dbname"],
        "--file", str(out_path),
        "--format=plain",
        "--no-owner",
        "--no-privileges",
    ]


def build_restore_command(params: dict[str, str], sql_path: Path) -> list[str]:
    """psql 恢复命令（ON_ERROR_STOP=1，任一语句失败即停）。"""
    return [
        "psql",
        *_connection_args(params),
        "--dbname", params["dbname"],
        "--set", "ON_ERROR_STOP=1",
        "--file", str(sql_path),
    ]


# ---------------------------------------------------------------------------
# 校验和与 manifest
# ---------------------------------------------------------------------------


def compute_file_checksum(path: Path) -> str:
    """文件 sha256（分块读取，避免大文件整载内存）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(
    entries: list[dict[str, Any]],
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """组装备份 manifest（schema 版本化；不含连接口令等敏感信息）."""
    return {
        "schema": REPORT_SCHEMA,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "meta": dict(meta or {}),
        "total_databases": len(entries),
        "databases": entries,
    }


def verify_backup(
    backup_dir: Path,
    entries: list[dict[str, Any]],
) -> list[str]:
    """校验备份完整性：文件存在 + sha256 匹配；返回问题清单（空＝通过）。"""
    problems: list[str] = []
    for entry in entries:
        backup_file = backup_dir / entry["file"]
        if not backup_file.exists():
            problems.append(f"missing backup file: {entry['file']}")
            continue
        actual = compute_file_checksum(backup_file)
        if actual != entry["sha256"]:
            problems.append(
                f"checksum mismatch: {entry['file']} "
                f"expect={entry['sha256']} actual={actual}"
            )
    return problems


# ---------------------------------------------------------------------------
# I/O：备份与恢复（runner 注入，单测不触真库）
# ---------------------------------------------------------------------------


def backup_database(
    db_url: str,
    out_dir: Path,
    *,
    runner: Callable[..., Any] = subprocess.run,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """执行单库 pg_dump 备份并登记产物（bytes/sha256）.

    Returns:
        manifest 备份条目 ``{database, file, bytes, sha256}``。

    Raises:
        BackupError: pg_dump 非零退出（stderr 摘要随异常携带）。
    """
    params = split_db_url(db_url)
    stamp = timestamp or dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{params['dbname']}-{stamp}.sql"
    command = build_pg_dump_command(params, out_path)
    env = {**os.environ, "PGPASSWORD": params["password"]}
    completed = runner(
        command,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
    )
    if completed.returncode != 0:
        raise BackupError(
            f"pg_dump failed (exit={completed.returncode}): "
            f"{(completed.stderr or '').strip()[:200]}"
        )
    return {
        "database": params["dbname"],
        "file": out_path.name,
        "bytes": out_path.stat().st_size,
        "sha256": compute_file_checksum(out_path),
    }


def restore_database(
    db_url: str,
    sql_path: Path,
    *,
    runner: Callable[..., Any] = subprocess.run,
    timeout_seconds: int = RESTORE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """从 plain SQL 备份恢复单库（psql ON_ERROR_STOP=1）.

    Raises:
        BackupError: psql 非零退出。
    """
    params = split_db_url(db_url)
    command = build_restore_command(params, sql_path)
    env = {**os.environ, "PGPASSWORD": params["password"]}
    completed = runner(
        command,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
    )
    if completed.returncode != 0:
        raise BackupError(
            f"psql restore failed (exit={completed.returncode}): "
            f"{(completed.stderr or '').strip()[:200]}"
        )
    return {"database": params["dbname"], "restored": True}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _resolve_db_url(cli_url: str) -> str:
    """CLI 显式 --db-url 优先，缺省回退 Settings（OPENBASE_DB_URL > POSTGRES_URL）。"""
    if cli_url:
        return cli_url
    from openbase.settings import get_settings

    return get_settings().db_url


def main(argv: list[str] | None = None, runner: Callable[..., Any] = subprocess.run) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    backup_parser = subparsers.add_parser("backup", help="pg_dump 逻辑备份")
    backup_parser.add_argument("--db-url", default="")
    backup_parser.add_argument(
        "--out-dir", default="doc/test/evidence/p7-drill/backup"
    )

    restore_parser = subparsers.add_parser("restore", help="从备份恢复")
    restore_parser.add_argument("--db-url", default="")
    restore_parser.add_argument("--backup-dir", required=True)
    restore_parser.add_argument("--database", default="", help="仅恢复指定库")

    args = parser.parse_args(argv)

    try:
        if args.command == "backup":
            out_dir = Path(args.out_dir)
            entry = backup_database(_resolve_db_url(args.db_url), out_dir, runner=runner)
            manifest = build_manifest(
                [entry],
                meta={"command": "backup", "timeout_seconds": DEFAULT_TIMEOUT_SECONDS},
            )
            manifest["verify"] = {"problems": verify_backup(out_dir, [entry])}
            manifest_path = out_dir / "manifest.json"
            with open(manifest_path, "w", encoding="utf-8") as handle:
                json.dump(manifest, handle, ensure_ascii=False, indent=2)
            print(f"[OK] 备份完成: {entry['file']} bytes={entry['bytes']} "
                  f"manifest={manifest_path}")
            return 0

        backup_dir = Path(args.backup_dir)
        manifest_path = backup_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = [
            item for item in manifest["databases"]
            if not args.database or item["database"] == args.database
        ]
        problems = verify_backup(backup_dir, entries)
        if problems:
            print(f"[FAIL] 备份完整性校验未通过: {problems}", file=sys.stderr)
            return 1
        for entry in entries:
            restore_database(
                _resolve_db_url(args.db_url),
                backup_dir / entry["file"],
                runner=runner,
            )
            print(f"[OK] 已恢复: {entry['database']} <- {entry['file']}")
        return 0
    except (BackupError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"[FAIL] 备份/恢复未完成：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
