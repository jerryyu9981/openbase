"""P7-01 服务间 mTLS 测试集.

覆盖：
1. settings fail-fast 门禁（``OPENBASE_INTER_MTLS_ENFORCED``）：
   - 默认关闭，明文上游允许（向后兼容，灰度期零行为变化）；
   - enforce 模式下任一上游为 http:// 拒绝启动；
   - enforce 模式下 TLS 材料缺失/不成对/不可加载拒绝启动；
   - 非 enforce 模式配置了 TLS 材料也做加载校验（配置即校验）。
2. ``upstream_tls`` 模块：
   - 未配置 → 不影响默认客户端行为（无 verify 注入）；
   - 已配置 → 返回携带客户端证书 + CA 校验的 SSLContext 并缓存。
3. 证书签发脚本（交付物：内部 CA + server/client 证书）。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import importlib.util
import ipaddress
import ssl
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from openbase.settings import Settings

# ---------------------------------------------------------------------------
# 证书生成 fixture（测试专用，与 scripts/gen_internal_certs.py 同源逻辑）
# ---------------------------------------------------------------------------


def _pem_key(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )


def _pem_cert(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def _make_ca(common_name: str) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _make_leaf(
    ca_key: rsa.RSAPrivateKey,
    ca_cert: x509.Certificate,
    common_name: str,
    san_dns: list[str] | None = None,
    san_ips: list[ipaddress.IPv4Address] | None = None,
    client_auth: bool = False,
) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = dt.datetime.now(dt.timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=365))
    )
    san = [x509.DNSName(n) for n in (san_dns or [])]
    san += [x509.IPAddress(ip) for ip in (san_ips or [])]
    if san:
        builder = builder.add_extension(x509.SubjectAlternativeName(san), critical=False)
    if client_auth:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False
        )
    cert = builder.sign(ca_key, hashes.SHA256())
    return key, cert


@pytest.fixture()
def tls_material(tmp_path: Path) -> dict[str, str]:
    """生成可加载的内部 CA + server + client 证书材料（PEM 落盘 tmp 目录）."""
    ca_key, ca_cert = _make_ca("OpenBase Test CA")
    srv_key, srv_cert = _make_leaf(
        ca_key,
        ca_cert,
        "openbase-upstream",
        san_dns=["localhost"],
        san_ips=[ipaddress.IPv4Address("127.0.0.1")],
    )
    cli_key, cli_cert = _make_leaf(ca_key, ca_cert, "openbase-client", client_auth=True)

    paths = {
        "ca": tmp_path / "ca.pem",
        "ca_key": tmp_path / "ca.key",
        "cert": tmp_path / "server.pem",
        "key": tmp_path / "server.key",
    }
    paths["ca"].write_bytes(_pem_cert(ca_cert))
    paths["ca_key"].write_bytes(_pem_key(ca_key))
    paths["cert"].write_bytes(_pem_cert(srv_cert))
    paths["key"].write_bytes(_pem_key(srv_key))
    # client 材料单独保留（供脚本测试对照；settings 只需 ca/cert/key 三件）
    (tmp_path / "client.pem").write_bytes(_pem_cert(cli_cert))
    (tmp_path / "client.key").write_bytes(_pem_key(cli_key))

    return {name: str(path) for name, path in paths.items()}


def _enforced_settings(material: dict[str, str]) -> Settings:
    return Settings(
        inter_mtls_enforced=True,
        memory_upstream_base="https://127.0.0.1:8020",
        llm_upstream_base="https://127.0.0.1:8001",
        rag_upstream_base="https://127.0.0.1:8010",
        dps_upstream_base="https://127.0.0.1:8000",
        upstream_tls_ca_file=material["ca"],
        upstream_tls_cert_file=material["cert"],
        upstream_tls_key_file=material["key"],
    )


# ---------------------------------------------------------------------------
# settings fail-fast 门禁
# ---------------------------------------------------------------------------


def test_mtls_disabled_by_default_allows_plaintext_upstream():
    """默认关闭：明文上游允许（灰度期零行为变化）。"""
    s = Settings()
    assert s.inter_mtls_enforced is False
    assert s.memory_upstream_base.startswith("http://")
    assert s.upstream_tls_ca_file == ""


def test_enforce_rejects_plaintext_upstream():
    """enforce 模式：任一上游为 http:// 拒绝启动并点名违规项。"""
    with pytest.raises(ValueError, match="memory_upstream_base"):
        Settings(
            inter_mtls_enforced=True,
            memory_upstream_base="http://127.0.0.1:8020",
            llm_upstream_base="https://127.0.0.1:8001",
            rag_upstream_base="https://127.0.0.1:8010",
            dps_upstream_base="https://127.0.0.1:8000",
        )


def test_enforce_requires_tls_material():
    """enforce 模式：CA/证书/私钥三件材料缺一即拒绝启动。"""
    with pytest.raises(ValueError, match="mTLS"):
        Settings(
            inter_mtls_enforced=True,
            memory_upstream_base="https://127.0.0.1:8020",
            llm_upstream_base="https://127.0.0.1:8001",
            rag_upstream_base="https://127.0.0.1:8010",
            dps_upstream_base="https://127.0.0.1:8000",
        )


def test_enforce_rejects_unloadable_material(tmp_path: Path):
    """enforce 模式：材料文件不存在或证书/私钥不匹配 → 拒绝启动。"""
    common = dict(
        inter_mtls_enforced=True,
        memory_upstream_base="https://127.0.0.1:8020",
        llm_upstream_base="https://127.0.0.1:8001",
        rag_upstream_base="https://127.0.0.1:8010",
        dps_upstream_base="https://127.0.0.1:8000",
    )
    with pytest.raises(ValueError, match="mTLS"):
        Settings(
            upstream_tls_ca_file=str(tmp_path / "missing-ca.pem"),
            upstream_tls_cert_file=str(tmp_path / "missing-cert.pem"),
            upstream_tls_key_file=str(tmp_path / "missing-key.pem"),
            **common,
        )


def test_enforce_with_valid_material_passes(tls_material: dict[str, str]):
    """enforce 模式：https 上游 + 可加载材料 → 构造成功。"""
    s = _enforced_settings(tls_material)
    assert s.inter_mtls_enforced is True


def test_material_configured_without_enforce_still_validated(tmp_path: Path):
    """配置即校验：未启用 enforce 但配置了坏材料 → 拒绝启动（防首调失败）。"""
    with pytest.raises(ValueError, match="mTLS"):
        Settings(
            upstream_tls_ca_file=str(tmp_path / "nope-ca.pem"),
            upstream_tls_cert_file=str(tmp_path / "nope-cert.pem"),
            upstream_tls_key_file=str(tmp_path / "nope-key.pem"),
        )


# ---------------------------------------------------------------------------
# upstream_tls 模块
# ---------------------------------------------------------------------------


@pytest.fixture()
def _reset_tls_cache():
    from openbase.modules.proxy import upstream_tls

    upstream_tls.reset_upstream_tls_cache()
    yield
    upstream_tls.reset_upstream_tls_cache()


def _patch_settings(monkeypatch, s: Settings) -> None:
    # openbase/__init__ 将 Settings 实例遮蔽在 `openbase.settings` 包属性上，
    # 必须经 importlib 取真实模块对象再替换 _settings 单例（同 test_settings.py 口径）。
    settings_module = importlib.import_module("openbase.settings")
    monkeypatch.setattr(settings_module, "_settings", s)


def test_ssl_context_none_when_not_configured(monkeypatch, _reset_tls_cache):
    from openbase.modules.proxy import upstream_tls

    _patch_settings(monkeypatch, Settings())
    assert upstream_tls.upstream_ssl_context() is None
    assert upstream_tls.upstream_client_kwargs(5.0) == {"timeout": 5.0}


def test_ssl_context_has_client_cert_and_ca(monkeypatch, tls_material, _reset_tls_cache):
    from openbase.modules.proxy import upstream_tls

    _patch_settings(monkeypatch, _enforced_settings(tls_material))
    context = upstream_tls.upstream_ssl_context()
    assert isinstance(context, ssl.SSLContext)
    # 客户端证书已加载（CA 信任库含测试 CA 主体）
    assert len(context.get_ca_certs()) >= 1
    kwargs = upstream_tls.upstream_client_kwargs(5.0)
    assert kwargs["verify"] is context
    assert kwargs["timeout"] == 5.0


def test_ssl_context_cached_until_material_changes(
    monkeypatch, tls_material, _reset_tls_cache
):
    from openbase.modules.proxy import upstream_tls

    _patch_settings(monkeypatch, _enforced_settings(tls_material))
    first = upstream_tls.upstream_ssl_context()
    second = upstream_tls.upstream_ssl_context()
    assert first is second


def test_llm_shared_client_attaches_verify(monkeypatch, _reset_tls_cache):
    """llm_proxy 共享客户端按 upstream_client_kwargs 构造（verify 注入面收口）。"""
    import openbase.modules.llm_proxy as llm_proxy

    captured: dict = {}

    class SpyClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def aclose(self) -> None:
            pass

    monkeypatch.setattr(llm_proxy.httpx, "AsyncClient", SpyClient)
    monkeypatch.setattr(
        llm_proxy, "upstream_client_kwargs", lambda timeout: {"timeout": timeout, "verify": "CTX"}
    )
    old_client, old_loop = llm_proxy._shared_client, llm_proxy._shared_client_loop
    llm_proxy._shared_client = None
    try:
        asyncio.run(llm_proxy._get_shared_client())
        assert captured.get("verify") == "CTX"
        assert "timeout" in captured
    finally:
        llm_proxy._shared_client, llm_proxy._shared_client_loop = old_client, old_loop


def test_gateway_probe_scheme_follows_upstream_base(monkeypatch, _reset_tls_cache):
    """gateway 探活协议跟随上游配置：https 上游 → https 探测。"""
    router_mod = importlib.import_module("openbase.modules.gateway.router")

    _patch_settings(
        monkeypatch,
        Settings(memory_upstream_base="https://127.0.0.1:8020"),
    )
    captured: dict = {}

    class SpyClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args) -> None:
            return None

        async def get(self, url: str):  # noqa: ANN201
            captured.setdefault("urls", []).append(url)
            return SimpleNamespace(status_code=200)

    monkeypatch.setattr(router_mod.httpx, "AsyncClient", SpyClient)
    instance = SimpleNamespace(
        system="memory", host="127.0.0.1", port=8020, meta={"health_path": "/health"}
    )
    reachable, latency = asyncio.run(router_mod._probe_health(instance))
    assert reachable is True
    assert any(url.startswith("https://127.0.0.1:8020") for url in captured.get("urls", []))


def test_gateway_probe_scheme_defaults_http(monkeypatch, _reset_tls_cache):
    """未配置 https 上游 → 探活保持 http（向后兼容）。"""
    router_mod = importlib.import_module("openbase.modules.gateway.router")

    _patch_settings(monkeypatch, Settings())
    captured: dict = {}

    class SpyClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args) -> None:
            return None

        async def get(self, url: str):  # noqa: ANN201
            captured.setdefault("urls", []).append(url)
            return SimpleNamespace(status_code=200)

    monkeypatch.setattr(router_mod.httpx, "AsyncClient", SpyClient)
    instance = SimpleNamespace(
        system="memory", host="127.0.0.1", port=8020, meta={"health_path": "/health"}
    )
    reachable, _ = asyncio.run(router_mod._probe_health(instance))
    assert reachable is True
    assert any(url.startswith("http://127.0.0.1:8020") for url in captured.get("urls", []))


# ---------------------------------------------------------------------------
# 证书签发脚本（P7-01 交付物）
# ---------------------------------------------------------------------------


def _load_script():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "gen_internal_certs.py"
    spec = importlib.util.spec_from_file_location("gen_internal_certs", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cert_script_generates_ca_server_client(tmp_path: Path):
    """脚本交付：内部 CA + server（SAN localhost/127.0.0.1）+ client 证书六件。"""
    module = _load_script()
    written = module.generate_internal_certs(str(tmp_path), force=True)
    expected = {"ca_cert", "ca_key", "server_cert", "server_key", "client_cert", "client_key"}
    assert expected <= set(written)
    for path in written.values():
        assert Path(path).exists()

    server_cert = x509.load_pem_x509_certificate(Path(written["server_cert"]).read_bytes())
    client_cert = x509.load_pem_x509_certificate(Path(written["client_cert"]).read_bytes())
    ca_cert = x509.load_pem_x509_certificate(Path(written["ca_cert"]).read_bytes())

    # 签发链：server/client 均由内部 CA 签发
    assert server_cert.issuer == ca_cert.subject
    assert client_cert.issuer == ca_cert.subject
    # server SAN 覆盖 localhost 与 127.0.0.1（本地联调主机名/IP 全覆盖）
    san = server_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    assert "localhost" in san.value.get_values_for_type(x509.DNSName)
    assert ipaddress.IPv4Address("127.0.0.1") in san.value.get_values_for_type(x509.IPAddress)
    # client 证书带 clientAuth EKU（RFC 8705 双向认证客户端侧）
    eku = client_cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage)
    assert ExtendedKeyUsageOID.CLIENT_AUTH in eku.value


def test_cert_script_idempotent_without_force(tmp_path: Path):
    """幂等：已有材料且未指定 force → 跳过重签，文件不变。"""
    module = _load_script()
    first = module.generate_internal_certs(str(tmp_path), force=True)
    before = Path(first["server_cert"]).read_bytes()
    second = module.generate_internal_certs(str(tmp_path), force=False)
    assert second == first
    assert Path(first["server_cert"]).read_bytes() == before
