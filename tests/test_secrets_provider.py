"""P7-02 密钥托管抽象层（SecretsProvider）测试集.

覆盖：
1. settings fail-fast 校验：
   - 默认 env provider（零行为变化）；
   - 非法 provider 名拒绝启动；
   - file provider 缺路径 / 文件不存在 / 非法 JSON / 非对象 / 值非字符串 → 拒绝启动；
   - vault provider 预留未接线 → 拒绝启动（禁静默降级，同国密门禁口径）。
2. provider 运行时：
   - env：os.environ 解析，缺失回 default；
   - file：JSON 键值解析，缺失回 default；
   - 单例缓存与重置。
3. 轮换到期检查（scripts/verify_secrets_age.py 纯函数核心）：
   - 新鲜 OK / 超 90 天 WARN / 超宽限 ERROR / 未知年龄 ERROR / 汇总口径。
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest

from openbase.settings import Settings

# ---------------------------------------------------------------------------
# settings fail-fast 门禁
# ---------------------------------------------------------------------------


def test_secrets_provider_defaults_to_env():
    """默认 env provider：零行为变化（六仓现状即 env 注入）。"""
    s = Settings()
    assert s.secrets_provider == "env"
    assert s.secrets_file_path == ""


def test_unknown_secrets_provider_rejected():
    with pytest.raises(ValueError, match="SECRETS_PROVIDER"):
        Settings(secrets_provider="consul")


def test_file_provider_requires_path():
    with pytest.raises(ValueError, match="SECRETS_FILE_PATH"):
        Settings(secrets_provider="file")

def test_file_provider_missing_file_rejected(tmp_path: Path):
    with pytest.raises(ValueError, match="存在"):
        Settings(
            secrets_provider="file",
            secrets_file_path=str(tmp_path / "missing.json"),
        )


def test_file_provider_invalid_json_rejected(tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON"):
        Settings(secrets_provider="file", secrets_file_path=str(bad))


def test_file_provider_non_object_json_rejected(tmp_path: Path):
    bad = tmp_path / "list.json"
    bad.write_text('["a","b"]', encoding="utf-8")
    with pytest.raises(ValueError, match="对象"):
        Settings(secrets_provider="file", secrets_file_path=str(bad))


def test_file_provider_non_string_value_rejected(tmp_path: Path):
    bad = tmp_path / "types.json"
    bad.write_text(json.dumps({"KEY": 123}), encoding="utf-8")
    with pytest.raises(ValueError, match="字符串"):
        Settings(secrets_provider="file", secrets_file_path=str(bad))


def test_vault_provider_reserved_unwired_rejected():
    """vault 预留未接线：拒绝启动（禁静默降级，同国密门禁口径）。"""
    with pytest.raises(ValueError, match="预留"):
        Settings(secrets_provider="vault")


# ---------------------------------------------------------------------------
# provider 运行时
# ---------------------------------------------------------------------------


@pytest.fixture()
def _reset_provider_cache():
    from openbase.core import secret_provider as secrets_mod

    secrets_mod.reset_secrets_provider_cache()
    yield
    secrets_mod.reset_secrets_provider_cache()


def _patch_settings(monkeypatch, s: Settings) -> None:
    import importlib

    settings_module = importlib.import_module("openbase.settings")
    monkeypatch.setattr(settings_module, "_settings", s)


def _file_provider_settings(tmp_path: Path, payload: dict[str, str]) -> Settings:
    secrets_file = tmp_path / "secrets.json"
    secrets_file.write_text(json.dumps(payload), encoding="utf-8")
    return Settings(secrets_provider="file", secrets_file_path=str(secrets_file))


def test_env_provider_resolves_from_environ(monkeypatch, _reset_provider_cache):
    from openbase.core.secret_provider import resolve_secret

    _patch_settings(monkeypatch, Settings())
    monkeypatch.setenv("OPENBASE_TEST_SECRET", "from-env")
    assert resolve_secret("OPENBASE_TEST_SECRET") == "from-env"
    assert resolve_secret("OPENBASE_TEST_MISSING", default="fallback") == "fallback"


def test_file_provider_resolves_from_file(monkeypatch, tmp_path, _reset_provider_cache):
    from openbase.core.secret_provider import resolve_secret

    _patch_settings(
        monkeypatch,
        _file_provider_settings(tmp_path, {"OPENBASE_TEST_SECRET": "from-file"}),
    )
    assert resolve_secret("OPENBASE_TEST_SECRET") == "from-file"
    assert resolve_secret("OPENBASE_TEST_MISSING", default="fallback") == "fallback"


def test_file_provider_takes_priority_over_environ(monkeypatch, tmp_path, _reset_provider_cache):
    """file provider 命中时不再回落 env（避免双源歧义）。"""
    from openbase.core.secret_provider import resolve_secret

    _patch_settings(
        monkeypatch,
        _file_provider_settings(tmp_path, {"OPENBASE_TEST_SECRET": "from-file"}),
    )
    monkeypatch.setenv("OPENBASE_TEST_SECRET", "from-env")
    assert resolve_secret("OPENBASE_TEST_SECRET") == "from-file"


def test_provider_singleton_cached(monkeypatch, tmp_path, _reset_provider_cache):
    from openbase.core.secret_provider import get_secrets_provider

    s = _file_provider_settings(tmp_path, {"K": "V"})
    _patch_settings(monkeypatch, s)
    assert get_secrets_provider() is get_secrets_provider()


# ---------------------------------------------------------------------------
# 轮换到期检查（scripts/verify_secrets_age.py）
# ---------------------------------------------------------------------------


def _load_age_script():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "verify_secrets_age.py"
    spec = importlib.util.spec_from_file_location("verify_secrets_age", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NOW = dt.datetime(2026, 12, 16, tzinfo=dt.timezone.utc)


def _entry(name: str, rotated_at: dt.datetime, max_age: int = 90, grace: int = 7) -> dict:
    return {
        "name": name,
        "max_age_days": max_age,
        "grace_days": grace,
        "rotated_at": rotated_at.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def test_secret_age_fresh_ok():
    module = _load_age_script()
    report = module.evaluate_secret_ages([_entry("jwt", NOW - dt.timedelta(days=30))], now=NOW)
    assert report["ok"] == ["jwt"] and report["warn"] == [] and report["error"] == []


def test_secret_age_over_limit_warn():
    module = _load_age_script()
    report = module.evaluate_secret_ages(
        [_entry("jwt", NOW - dt.timedelta(days=95))], now=NOW
    )
    assert report["warn"] == ["jwt"] and report["error"] == []


def test_secret_age_over_grace_error():
    module = _load_age_script()
    report = module.evaluate_secret_ages(
        [_entry("jwt", NOW - dt.timedelta(days=120))], now=NOW
    )
    assert report["error"] == ["jwt"] and report["warn"] == []


def test_secret_age_unknown_renders_error():
    module = _load_age_script()
    report = module.evaluate_secret_ages(
        [{"name": "db", "max_age_days": 90, "grace_days": 7, "rotated_at": ""}],
        now=NOW,
    )
    assert report["error"] == ["db"]


def test_secret_age_summary_counts():
    module = _load_age_script()
    entries = [
        _entry("a", NOW - dt.timedelta(days=30)),
        _entry("b", NOW - dt.timedelta(days=95)),
        _entry("c", NOW - dt.timedelta(days=120)),
        {"name": "d", "max_age_days": 90, "grace_days": 7, "rotated_at": ""},
    ]
    report = module.evaluate_secret_ages(entries, now=NOW)
    assert (len(report["ok"]), len(report["warn"]), len(report["error"])) == (1, 1, 2)
    assert report["exit_code"] == 1
