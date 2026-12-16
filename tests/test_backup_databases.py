"""P7-04 D1：数据库备份脚本单测（pg_dump 逻辑备份 + manifest + 校验和 + 恢复）.

覆盖：
1. 纯函数：DSN 解析 / pg_dump、psql 命令组装（口令只走 PGPASSWORD 环境变量，
   不落 argv）/ 文件校验和 / manifest 组装与完整性校验；
2. I/O：backup_database 经注入 runner 驱动外部命令（单测不触真库），
   备份产物登记 sha256；restore_database 走 psql ON_ERROR_STOP；
3. CLI：backup 子命令落盘 manifest（JSON 结构化、schema 版本化）。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.backup_databases import (
    BackupError,
    backup_database,
    build_manifest,
    build_pg_dump_command,
    build_restore_command,
    compute_file_checksum,
    main,
    restore_database,
    split_db_url,
    verify_backup,
)

DSN = "postgresql+asyncpg://ob_user:secret-pw@db.internal:5433/openbase"


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------


def test_split_db_url_parses_asyncpg_dsn():
    params = split_db_url(DSN)

    assert params["host"] == "db.internal"
    assert params["port"] == "5433"
    assert params["user"] == "ob_user"
    assert params["password"] == "secret-pw"
    assert params["dbname"] == "openbase"


def test_split_db_url_accepts_plain_postgres_scheme():
    params = split_db_url("postgresql://u:p@localhost:5432/openbase")

    assert params["dbname"] == "openbase"
    assert params["host"] == "localhost"


def test_split_db_url_rejects_non_postgres():
    with pytest.raises(ValueError, match="not a postgres"):
        split_db_url("mysql://u:p@localhost/db")


def test_build_pg_dump_command_keeps_password_out_of_argv():
    params = split_db_url(DSN)
    command = build_pg_dump_command(params, Path("out/openbase.sql"))

    joined = " ".join(command)
    assert command[0] == "pg_dump"
    assert "--dbname" in command and "openbase" in command
    assert "--file" in command
    assert "secret-pw" not in joined


def test_build_restore_command_enables_on_error_stop():
    params = split_db_url(DSN)
    command = build_restore_command(params, Path("out/openbase.sql"))

    assert command[0] == "psql"
    assert "ON_ERROR_STOP=1" in command
    assert "--file" in command


def test_compute_file_checksum(tmp_path: Path):
    target = tmp_path / "dump.sql"
    target.write_bytes(b"-- openbase dump")

    assert compute_file_checksum(target) == compute_file_checksum(target)
    different = tmp_path / "other.sql"
    different.write_bytes(b"-- different")
    assert compute_file_checksum(target) != compute_file_checksum(different)


def test_build_manifest_fields(tmp_path: Path):
    entry = {
        "database": "openbase",
        "file": "openbase-20261216.sql",
        "bytes": 128,
        "sha256": "a" * 64,
    }
    manifest = build_manifest([entry])

    assert manifest["schema"] == "openbase-db-backup-v1"
    assert manifest["databases"] == [entry]
    assert manifest["total_databases"] == 1
    assert manifest["generated_at"]


# ---------------------------------------------------------------------------
# I/O（runner 注入，单测不触真库）
# ---------------------------------------------------------------------------


def _fake_runner(returncode: int = 0, content: bytes = b"-- dump"):
    """注入替身：记录调用并生成备份产物文件。"""

    def runner(command, **kwargs):
        file_index = command.index("--file")
        Path(command[file_index + 1]).write_bytes(content)
        return SimpleNamespace(returncode=returncode, stdout="", stderr="")

    class Recorder:
        def __init__(self):
            self.calls: list[dict] = []

        def __call__(self, command, **kwargs):
            self.calls.append({"command": command, **kwargs})
            return runner(command, **kwargs)

    return Recorder()


def test_backup_database_runs_pg_dump_and_registers_entry(tmp_path: Path):
    runner = _fake_runner()

    entry = backup_database(DSN, tmp_path, runner=runner)

    assert entry["database"] == "openbase"
    assert entry["bytes"] > 0
    assert len(entry["sha256"]) == 64
    assert Path(entry["file"]).exists() or (tmp_path / entry["file"]).exists()

    call = runner.calls[0]
    assert call["command"][0] == "pg_dump"
    # 口令只经 PGPASSWORD 环境变量传递，不落 argv
    assert call["env"]["PGPASSWORD"] == "secret-pw"
    assert "secret-pw" not in " ".join(call["command"])


def test_backup_database_raises_on_nonzero_exit(tmp_path: Path):
    def failing_runner(command, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="connection refused")

    with pytest.raises(BackupError, match="connection refused"):
        backup_database(DSN, tmp_path, runner=failing_runner)


def test_restore_database_runs_psql_with_backup_file(tmp_path: Path):
    runner = _fake_runner()
    sql_path = tmp_path / "openbase-20261216.sql"
    sql_path.write_bytes(b"-- dump")

    result = restore_database(DSN, sql_path, runner=runner)

    assert result["database"] == "openbase"
    assert result["restored"] is True
    call = runner.calls[0]
    assert call["command"][0] == "psql"
    assert call["command"][-1] == str(sql_path)


def test_verify_backup_detects_missing_and_tampered_files(tmp_path: Path):
    good = tmp_path / "good.sql"
    good.write_bytes(b"-- ok")
    bad = tmp_path / "bad.sql"
    bad.write_bytes(b"-- original")
    entries = [
        {"database": "ok", "file": "good.sql", "bytes": 6,
         "sha256": compute_file_checksum(good)},
        {"database": "bad", "file": "bad.sql", "bytes": 10,
         "sha256": "b" * 64},
        {"database": "gone", "file": "missing.sql", "bytes": 0,
         "sha256": "c" * 64},
    ]

    problems = verify_backup(tmp_path, entries)

    assert len(problems) == 2
    assert any("bad.sql" in problem for problem in problems)
    assert any("missing.sql" in problem for problem in problems)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_backup_writes_manifest(tmp_path: Path):
    runner = _fake_runner()
    out_dir = tmp_path / "backup-20261216"

    exit_code = main(
        ["backup", "--db-url", DSN, "--out-dir", str(out_dir)],
        runner=runner,
    )

    assert exit_code == 0
    manifest_path = out_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema"] == "openbase-db-backup-v1"
    assert manifest["databases"][0]["database"] == "openbase"
    assert manifest["verify"]["problems"] == []
