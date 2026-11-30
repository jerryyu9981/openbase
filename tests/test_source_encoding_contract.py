"""跨仓源码编码契约（UTF-8 BOM）回归。

判据单一事实源 = `scripts/scan_source_encoding.py`（跨仓扫描器，零第三方依赖）。

契约（policy 见扫描器模块常量）：
- `required_no_bom`（默认 `.py`）：**不得**带 UTF-8 BOM —— 违规即 FAIL（BOM 会使 `ast.parse(文本)`
  等源码扫描工具报 `SyntaxError: invalid non-printable character`）；
- `required_bom_if_non_ascii`（默认 `.ps1`）：含非 ASCII 且**在本机 ANSI 代码页下实际解析失败**
  才必须带 BOM（违规即 FAIL）；可正常解析的非 ASCII 脚本不判违规（避免「含中文即违规」误报）；
  本机无 PowerShell 时降级为 WARN，不产生 FAIL；
- 其余文本扩展名：仅统计上报（WARN，不计失败）。

本文件含**正控/负控**（反例自证）：注入带 BOM 的 `.py` 必须被判违规；带 BOM 的 `.ps1` 必须被
豁免；ANSI 下确会解析失败的无 BOM `.ps1` 必须判违规；可正常解析的无 BOM `.ps1` 必须放行 ——
以证明契约具备真实判别力，而非空跑通过。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCANNER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "scan_source_encoding.py"


def _load_scanner():
    spec = importlib.util.spec_from_file_location("scan_source_encoding", SCANNER_PATH)
    assert spec and spec.loader, f"扫描器不可加载: {SCANNER_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _require_powershell(module) -> None:
    if module.find_powershell() is None:
        pytest.skip("本机无 PowerShell，PS5.1 ANSI 解析判据不适用")


def test_scanner_exists_and_is_stdlib_only():
    """契约工具必须存在且可加载（零第三方依赖：仅 stdlib）"""
    assert SCANNER_PATH.exists(), f"缺少跨仓扫描器: {SCANNER_PATH}"
    module = _load_scanner()
    assert hasattr(module, "scan") and hasattr(module, "iter_files")


def test_no_python_source_has_utf8_bom_across_repos():
    """契约主体：参与扫描的**全部仓**的 `.py` 源码均不得带 UTF-8 BOM"""
    report = _load_scanner().scan()
    assert report["scanned_files"] > 0, "未扫描到文件（仓路径推断有误）"
    assert report["violations"] == [], (
        "以下 Python 源码带 UTF-8 BOM，违反跨仓源码编码契约:\n"
        + "\n".join(
            f"  {item['repo']}/{item['path']}" for item in report["violations"]
        )
    )


def test_scanner_flags_bom_python_source(tmp_path):
    """正控（反例自证）：注入带 BOM 的 `.py` 必须被判为违规"""
    target = tmp_path / "bom_probe.py"
    target.write_bytes(b"\xef\xbb\xbfprint('probe')\n")

    report = _load_scanner().scan(roots=[tmp_path])

    assert [item["path"] for item in report["violations"]] == ["bom_probe.py"], report


def test_scanner_exempts_powershell_bom(tmp_path):
    """负控：`.ps1` 带 BOM 属**期望**行为 → 不得判违规（PowerShell 5.1 兼容）"""
    (tmp_path / "bom_probe.ps1").write_bytes(
        b"\xef\xbb\xbf" + "Write-Host '探针'\n".encode()
    )

    report = _load_scanner().scan(roots=[tmp_path])

    assert report["violations"] == [], report
    assert report["bom_hits_by_kind"].get("ps1", 0) == 1, report


def test_scanner_flags_non_ascii_powershell_without_bom(tmp_path):
    """正控（反例自证）：ANSI 解码后**实际解析失败**的 `.ps1` 无 BOM 必须判违规

    PowerShell 5.1 对无 BOM 的 UTF-8 源文件按 ANSI/GBK 解码；单个汉字（3 字节，奇数）
    会使后续引号被吞并，导致解析错误。
    """
    scanner = _load_scanner()
    _require_powershell(scanner)
    (tmp_path / "no_bom.ps1").write_text("Write-Host '探'\n", encoding="utf-8")

    report = scanner.scan(roots=[tmp_path])

    assert [item["kind"] for item in report["violations"]] == [
        "ps1_bom_required_parse_error"
    ], report
    assert report["violations"][0]["parse_errors"] >= 1, report
    assert report["pass"] is False, report


def test_scanner_allows_parseable_non_ascii_powershell_without_bom(tmp_path):
    """负控（误报回归）：含非 ASCII 但 ANSI 解码后**可正常解析**的 `.ps1` 不得判违规.

    ``'探针'`` 为偶数个汉字（6 字节），按 GBK 恰好对齐，PowerShell 5.1 可解析；
    旧规则按「含非 ASCII」一刀切会误报，本用例锁定修复。
    """
    scanner = _load_scanner()
    _require_powershell(scanner)
    (tmp_path / "parseable.ps1").write_text("Write-Host '探针'\n", encoding="utf-8")

    report = scanner.scan(roots=[tmp_path])

    assert report["violations"] == [], report
    assert report["warnings"] == [], report
    assert report["pass"] is True, report


def test_scanner_warns_when_powershell_unavailable(tmp_path, monkeypatch):
    """无 PowerShell 时不误判为违规，降级为 warnings（跨平台 CI 安全）."""
    scanner = _load_scanner()
    (tmp_path / "no_bom.ps1").write_text("Write-Host '探'\n", encoding="utf-8")
    monkeypatch.setattr(scanner, "find_powershell", lambda: None)

    report = scanner.scan(roots=[tmp_path])

    assert report["violations"] == [], report
    assert [item["kind"] for item in report["warnings"]] == [
        "ps1_bom_parse_unverified"
    ], report
    assert report["pass"] is True, report
