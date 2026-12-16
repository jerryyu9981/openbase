"""P7-01 服务间 mTLS：内部 CA 与证书签发脚本（交付物：证书与策略）.

生成本次联调/生产灰度所需的最小证书集（PEM，落盘单一目录）：

- ``ca.pem`` / ``ca.key``      内部自签 CA（RSA 2048，BasicConstraints CA）
- ``server.pem`` / ``server.key``  下游服务端证书（SAN：localhost + 127.0.0.1，
  可用 ``--server-dns`` 扩展容器名等内部域名）
- ``client.pem`` / ``client.key``  OpenBase 等调用方客户端证书（EKU clientAuth，
  RFC 8705 mTLS 双向认证客户端侧）

幂等：目标目录已有六件材料且未指定 ``--force`` 时跳过重签。
生产部署建议：CA 私钥离线保管，本脚本仅用于内部联调与首次签发；
轮换按《OpenBase-密钥轮换Runbook》扩展流程执行。

用法::

    python scripts/gen_internal_certs.py --out ./certs/internal [--force]
    python scripts/gen_internal_certs.py --out ./certs/internal --server-dns openmemory,openrag
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_COMMON_NAME = "OpenBase Internal CA"
SERVER_COMMON_NAME = "openbase-upstream"
CLIENT_COMMON_NAME = "openbase-client"
CERT_DAYS = 365
KEY_SIZE = 2048

REQUIRED_FILES = (
    "ca.pem",
    "ca.key",
    "server.pem",
    "server.key",
    "client.pem",
    "client.key",
)


def _generate_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE)


def _pem_key(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )


def _pem_cert(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def generate_ca() -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    """自签内部 CA（CA=TRUE，path_length=0，仅用于内部服务签发）."""
    key = _generate_key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CA_COMMON_NAME)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(hours=1))
        .not_valid_after(now + dt.timedelta(days=CERT_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    return key, cert


def generate_leaf(
    ca_key: rsa.RSAPrivateKey,
    ca_cert: x509.Certificate,
    common_name: str,
    san_dns: list[str],
    san_ips: list[ipaddress.IPv4Address],
    client_auth: bool = False,
) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    """CA 签发叶子证书：server 带 SAN（localhost/127.0.0.1/内部域名），client 带 clientAuth EKU."""
    key = _generate_key()
    now = dt.datetime.now(dt.timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(hours=1))
        .not_valid_after(now + dt.timedelta(days=CERT_DAYS))
    )
    san: list[x509.GeneralName] = [x509.DNSName(name) for name in san_dns]
    san += [x509.IPAddress(ip) for ip in san_ips]
    if san:
        builder = builder.add_extension(x509.SubjectAlternativeName(san), critical=False)
    if client_auth:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False
        )
    cert = builder.sign(ca_key, hashes.SHA256())
    return key, cert


def generate_internal_certs(
    output_dir: str,
    force: bool = False,
    server_dns: list[str] | None = None,
) -> dict[str, str]:
    """签发并落盘六件材料；已有材料且未 force 时跳过（幂等）.

    Args:
        output_dir: 输出目录（不存在则创建）。
        force: True 时重签覆盖；False 且材料齐备时跳过。
        server_dns: 追加的 server 证书 SAN 域名（默认已含 localhost）。

    Returns:
        {材料名: 绝对路径}；跳过时返回既有文件路径。
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    file_paths = {name: str(out / name) for name in REQUIRED_FILES}
    if not force and all(Path(path).exists() for path in file_paths.values()):
        return _material_map(file_paths)

    ca_key, ca_cert = generate_ca()
    srv_key, srv_cert = generate_leaf(
        ca_key,
        ca_cert,
        SERVER_COMMON_NAME,
        san_dns=["localhost", *(server_dns or [])],
        san_ips=[ipaddress.IPv4Address("127.0.0.1")],
    )
    cli_key, cli_cert = generate_leaf(
        ca_key, ca_cert, CLIENT_COMMON_NAME, san_dns=[], san_ips=[], client_auth=True
    )

    materials = {
        "ca.pem": _pem_cert(ca_cert),
        "ca.key": _pem_key(ca_key),
        "server.pem": _pem_cert(srv_cert),
        "server.key": _pem_key(srv_key),
        "client.pem": _pem_cert(cli_cert),
        "client.key": _pem_key(cli_key),
    }
    for name, payload in materials.items():
        (out / name).write_bytes(payload)
        file_paths[name] = str(out / name)
    return _material_map(file_paths)


def _material_map(file_paths: dict[str, str]) -> dict[str, str]:
    """文件名 → 逻辑材料名（调用方/测试按 ca_cert/server_cert 等语义键取用）."""
    return {
        "ca_cert": file_paths["ca.pem"],
        "ca_key": file_paths["ca.key"],
        "server_cert": file_paths["server.pem"],
        "server_key": file_paths["server.key"],
        "client_cert": file_paths["client.pem"],
        "client_key": file_paths["client.key"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="生成 OpenBase 内部 mTLS CA 与证书")
    parser.add_argument("--out", default="./certs/internal", help="输出目录（默认 ./certs/internal）")
    parser.add_argument("--force", action="store_true", help="覆盖已有材料重签")
    parser.add_argument(
        "--server-dns",
        default="",
        help="追加的 server SAN 域名，逗号分隔（如 openmemory,openrag）",
    )
    args = parser.parse_args()
    extra_dns = [name.strip() for name in args.server_dns.split(",") if name.strip()]
    written = generate_internal_certs(args.out, force=args.force, server_dns=extra_dns)
    for name, path in written.items():
        print(f"[ok] {name}: {path}")


if __name__ == "__main__":
    main()
