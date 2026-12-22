"""OpenBase 配置驱动设置.

提供 Settings 类：模块启停（enable_module/disable_module）、
全局配置（数据库/Redis/鉴权/可观测）与 init_app 装配入口。

数据库配置读取优先级：
1. OPENBASE_DB_URL 环境变量（openbase 自有配置）
2. POSTGRES_URL 环境变量（共享基础设施 .env.shared-infra）
3. 默认值（本地开发）
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("openbase.settings")

# 已知弱 JWT 密钥（占位/演示值；生产模式一律拒绝）
WEAK_JWT_SECRETS = frozenset({"", "change-me-in-production", "test-jwt-secret-for-v680"})

# 静态 MCP Key 摘要格式（SHA-256 十六进制、小写、64 位）
_MCP_KEY_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def parse_mcp_api_key_tools(raw: str | None) -> dict[str, tuple[str, ...]]:
    """解析 ``OPENBASE_MCP_API_KEY_TOOLS``（静态 Key → 工具白名单，JSON）.

    映射键为静态 Key 的**摘要**（64 位小写十六进制，按 sha256 命中）或**明文 Key
    文本**（开发/联调场景），值为非空工具名数组（``*`` 表示该 Key 仍不限工具）。

    Args:
        raw: JSON 字符串；空/None → 返回空映射（缺省「不限工具」，零行为变化）。

    Returns:
        {标识: (工具名, ...)}。

    Raises:
        ValueError: JSON 非法、结构不符或值为空/含非字符串项（fail-fast）。
    """
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"OPENBASE_MCP_API_KEY_TOOLS 不是合法 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("OPENBASE_MCP_API_KEY_TOOLS 顶层必须是对象")
    result: dict[str, tuple[str, ...]] = {}
    for identifier, tools in parsed.items():
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValueError("OPENBASE_MCP_API_KEY_TOOLS 的键必须是非空字符串")
        if not isinstance(tools, list) or not tools:
            raise ValueError(
                f"OPENBASE_MCP_API_KEY_TOOLS[{identifier}] 必须是非空字符串数组"
            )
        if not all(isinstance(item, str) and item.strip() for item in tools):
            raise ValueError(
                f"OPENBASE_MCP_API_KEY_TOOLS[{identifier}] 必须是非空字符串数组"
            )
        result[identifier.strip()] = tuple(item.strip() for item in tools)
    return result


def parse_mcp_api_key_hashes(raw: str | None) -> tuple[str, ...]:
    """解析 ``OPENBASE_MCP_API_KEY_HASHES``（逗号分隔的 SHA-256 摘要）.

    Args:
        raw: 原始配置串（逗号分隔，允许空白与空项）。

    Returns:
        配置顺序的摘要元组（空配置返回空元组）。

    Raises:
        ValueError: 存在非 64 位小写十六进制的项（fail-fast，避免运行期静默失效）。
    """
    items = tuple(item.strip() for item in (raw or "").split(",") if item.strip())
    for index, item in enumerate(items):
        if not _MCP_KEY_HASH_PATTERN.match(item):
            raise ValueError(
                f"OPENBASE_MCP_API_KEY_HASHES 第 {index + 1} 项必须为 "
                "64 位小写十六进制 SHA-256 摘要"
            )
    return items


# 各下游目标的**保留租户码**集合（R-387 统一码空间收口：按目标登记，单一事实源）。
# 只有声明了「保留码」语义的下游才非空；未声明者为空集（该目标接受任何非空码）。
# - rag：OpenRAG 受信入站对保留码返回 400 `BIZ_RESERVED_TENANT_CODE_COLLISION`
#   （出处：doc/test/evidence/v147/def005-multiprobe-20260920.json 的 detail.reserved_codes）。
# - memory：OpenMemory 按**组织策略** fail-closed，仅接受其**已登记组织码**。
#   实测（2026-10-08 修复前）：仅登记 `default`，`tenant-1`/`tenant-2` → 403
#   「组织不存在或未配置策略」。**已由 C1-a 跨仓修复**（编排器显式登记
#   `OPENMEMORY_RBAC__ORG_POLICIES`），故兜底码已切换为 `tenant-1`（统一空间终态）。
#   依据：doc/test/evidence/manual/r387-memory-org-policy-20261008.json（修复前证据）。
# - llm / dps：未声明保留码语义；DPS 另有登记式映射 `dps_code_map`（目标空间码值）。
OUTBOUND_RESERVED_TENANT_CODES_BY_TARGET: dict[str, frozenset[str]] = {
    "rag": frozenset({"default", "openrag-local"}),
    "memory": frozenset(),
    "llm": frozenset(),
    "dps": frozenset(),
}

# RAG 保留码别名（既有引用点兼容；指向登记表，避免两处漂移）
RAG_RESERVED_TENANT_CODES: frozenset[str] = OUTBOUND_RESERVED_TENANT_CODES_BY_TARGET["rag"]

# 各目标出站租户码的**内置登记基线**（A 批 A1/A2：码空间登记的唯一入口）。
# 语义：键存在 = 该目标有兜底码（须非空且非保留码）；键缺席 = 该目标不进兜底
# （主体无租户声明时省略 X-Tenant-ID，保持既有语义，如 llm/dps）。
# 覆盖方式：`OPENBASE_PROXY_CODE_MAP`（JSON，见 parse_proxy_code_map）。
BUILTIN_DEFAULT_TENANT_CODE_BY_TARGET: dict[str, str] = {
    "rag": "tenant-1",
    "memory": "tenant-1",
}


def parse_proxy_code_map(raw: str | None) -> dict[str, dict[str, object]]:
    """解析 `OPENBASE_PROXY_CODE_MAP` 覆盖表（纯函数，供校验与运行期共用）.

    Schema:
        {"schema_version": 1,
         "source_of_truth": "openbase.tenants.code",
         "targets": {"<target>": {"reserved_codes": [...], "default_tenant_code": "..."}}}

    语义：`targets.<t>` 的字段**按字段覆盖**内置登记基线；`default_tenant_code` 显式出现
    即表示该目标进兜底（须非空且非保留码）；显式 ``null`` 表示**清除**该目标内置兜底
    （生产门禁要求出清兜底时使用）。

    Args:
        raw: JSON 字符串；空/非法 → 返回空覆盖表（由调用方按 fail-closed 决定是否报错）。

    Returns:
        {target: {"reserved_codes"?: frozenset[str], "default_tenant_code"?: str | None}}

    Raises:
        ValueError: JSON 非法、结构不符或字段类型错误（fail-fast，禁静默降级）。
    """
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"OPENBASE_PROXY_CODE_MAP 不是合法 JSON：{exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("OPENBASE_PROXY_CODE_MAP 顶层必须是对象")
    targets = parsed.get("targets", {})
    if not isinstance(targets, dict):
        raise ValueError("OPENBASE_PROXY_CODE_MAP.targets 必须是对象")
    result: dict[str, dict[str, object]] = {}
    for target, entry in targets.items():
        if not isinstance(entry, dict):
            raise ValueError(f"OPENBASE_PROXY_CODE_MAP.targets.{target} 必须是对象")
        normalized: dict[str, object] = {}
        if "reserved_codes" in entry:
            reserved = entry["reserved_codes"]
            if not isinstance(reserved, list) or not all(isinstance(c, str) for c in reserved):
                raise ValueError(
                    f"OPENBASE_PROXY_CODE_MAP.targets.{target}.reserved_codes 必须是字符串数组"
                )
            normalized["reserved_codes"] = frozenset(reserved)
        if "default_tenant_code" in entry:
            code = entry["default_tenant_code"]
            if code is not None and not isinstance(code, str):
                raise ValueError(
                    f"OPENBASE_PROXY_CODE_MAP.targets.{target}.default_tenant_code "
                    "必须是字符串或 null"
                )
            normalized["default_tenant_code"] = code
        result[str(target)] = normalized
    return result


def parse_llm_api_keys_by_tenant(raw: str | None) -> dict[str, str]:
    """解析 `OPENBASE_LLM_API_KEYS_BY_TENANT` 租户级 OpenLLM API Key 映射（纯函数）.

    Schema:
        {"<tenant_code>": "<sk-openllm-...>"}

    背景（G7 方案 ①，2026-10-19）：OpenLLM D20 要求「API Key 归属租户 == 入站
    X-Tenant-ID」；单一全局 Key 无法承载多租户 B 通道。空串 = 未配置（全部回落
    `llm_api_key`，行为零变化）。

    Args:
        raw: JSON 字符串；空 → 返回空映射。

    Returns:
        {tenant_code: api_key}

    Raises:
        ValueError: JSON 非法、结构不符、租户码/密钥为空或密钥含空白/控制字符
            （fail-fast，禁静默降级）。
    """
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"OPENBASE_LLM_API_KEYS_BY_TENANT 不是合法 JSON：{exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise ValueError("OPENBASE_LLM_API_KEYS_BY_TENANT 顶层必须是对象")
    result: dict[str, str] = {}
    for tenant, key in parsed.items():
        if not isinstance(tenant, str) or not tenant.strip():
            raise ValueError("OPENBASE_LLM_API_KEYS_BY_TENANT 租户码必须是非空字符串")
        if not isinstance(key, str) or not key.strip():
            raise ValueError(
                f"OPENBASE_LLM_API_KEYS_BY_TENANT.{tenant} 密钥必须是非空字符串"
            )
        value = key.strip()
        if any(char in value for char in ("\r", "\n", "\t", " ", "\x00")):
            raise ValueError(
                f"OPENBASE_LLM_API_KEYS_BY_TENANT.{tenant} 密钥含非法字符"
            )
        result[tenant.strip()] = value
    return result


def resolve_target_code_space(raw: str | None) -> dict[str, dict[str, object]]:
    """按内置基线 + 覆盖表解析各目标码空间（纯函数）.

    Returns:
        {target: {"reserved_codes": frozenset[str], "default_tenant_code": str | None}}
    """
    overrides = parse_proxy_code_map(raw)
    resolved: dict[str, dict[str, object]] = {}
    for target, reserved in OUTBOUND_RESERVED_TENANT_CODES_BY_TARGET.items():
        resolved[target] = {
            "reserved_codes": reserved,
            "default_tenant_code": BUILTIN_DEFAULT_TENANT_CODE_BY_TARGET.get(target),
        }
    for target, override in overrides.items():
        entry = resolved.setdefault(
            target, {"reserved_codes": frozenset(), "default_tenant_code": None}
        )
        entry.update(override)
    return resolved


def validate_target_code_space(resolved: dict[str, dict[str, object]]) -> None:
    """校验解析后的码空间登记（fail-fast）；供 Settings 校验与运行期二次防线共用.

    Raises:
        ValueError: 兜底码出现但为空，或命中该目标保留码。
    """
    for target, entry in resolved.items():
        code = entry.get("default_tenant_code")
        if code is None:
            continue  # 该目标不设兜底（既有语义）
        text = str(code).strip()
        if not text:
            raise ValueError(
                f"目标 {target} 的 default_tenant_code 不得为空（出现即表示进兜底）"
            )
        reserved = entry.get("reserved_codes") or frozenset()
        if text in reserved:
            raise ValueError(
                f"目标 {target} 的 default_tenant_code {text!r} 命中其保留码 "
                f"{sorted(reserved)}；请改用该目标可接受的码值"
            )


ENTRY_TENANT_ENFORCE_MODES: frozenset[str] = frozenset({"off", "shadow", "enforce"})
ENTRY_TENANT_ENFORCE_AUTO = "auto"


def resolve_entry_tenant_enforce_mode(raw: str | None, env: str | None) -> str:
    """解析入口租户守卫模式（纯函数，R5 §7.7）.

    Args:
        raw: 配置原值（空 → ``auto``）。
        env: 运行环境；``production`` 时 ``auto`` 推导为 ``enforce``。

    Returns:
        ``off`` / ``shadow`` / ``enforce``。

    Raises:
        ValueError: 取值不在 ``auto/off/shadow/enforce`` 内（fail-fast）。
    """
    mode = (raw or "").strip().lower() or ENTRY_TENANT_ENFORCE_AUTO
    if mode == ENTRY_TENANT_ENFORCE_AUTO:
        return "enforce" if str(env or "").strip().lower() == "production" else "off"
    if mode not in ENTRY_TENANT_ENFORCE_MODES:
        raise ValueError(
            "OPENBASE_ENTRY_TENANT_ENFORCE 取值非法（支持 auto/off/shadow/enforce）："
            f"{raw!r}"
        )
    return mode


# 已注册的可用模块（模块包目录中存在即注册）
AVAILABLE_MODULES: tuple[str, ...] = (
    "auth",
    "tenant",
    "audit",
    "observability",
    "config",
    "mcp",
    "org",
    "dict",
    "scheduler",
    "storage",
    "notify",
    # v1.2.0 统一前端增量
    "ai_apps",
    "proxy",
    "frontend",
    # v1.4.0 统一网关增强（服务发现 + 聚合编排）
    "gateway",
    # v1.4.2 四维身份管理（R-375 用户管理 CRUD）
    "users",
    # v1.4.3 OpenLLM 对接（R-379：认证注入 + llm-proxy 转发）
    "llm_proxy",
    # v1.4.4 OpenRAG 对接（R-380：JWT 门禁 + rag-proxy 转发，无上游认证注入）
    "rag_proxy",
    # v1.4.5 DPS 对接（R-381：JWT 门禁 + dps-proxy 转发 + 身份头注入）
    "dps_proxy",
    # U1 统一身份收口（RA-01/OB-1）：Principal 主体面 + agent 密钥面（identity 路由）
    "identity",
    # 批 2 C-10：人工测试结论记录（受权 API test:record）
    "testing",
    # v1.4.6：日志中心（四源统一检索，受权 log:read）
    "logs",
)


def _resolve_db_url() -> str:
    """解析数据库连接串：OPENBASE_DB_URL > POSTGRES_URL > 默认.

    基于 .env.shared-infra 共享基础设施约定（POSTGRES_URL），
    兼容 asyncpg 驱动（自动将 postgresql:// 规范为 postgresql+asyncpg://）。
    """
    url = os.environ.get("OPENBASE_DB_URL") or os.environ.get("POSTGRES_URL", "")
    if not url:
        return "postgresql+asyncpg://postgres:postgres@localhost:5432/openbase"
    if url.startswith("postgresql://") and "+asyncpg" not in url:
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


# OIDC ID Token 验签可用算法（python-jose 已接线；SM2 未接线不可用，
# 配置为不可用算法时启动门禁直接拒绝，避免"以为已启用国密"）
OIDC_ID_TOKEN_ALGORITHMS: tuple[str, ...] = (
    "RS256",
    "RS384",
    "RS512",
    "ES256",
    "ES384",
    "ES512",
)

# token 端点客户端认证方式（RFC 6749 §2.3.1 / RFC 8705 / RFC 7523）：
# client_secret_post（表单凭据，默认）| client_secret_basic（HTTP Basic）
# | mtls（自签证书双向 TLS）| tls_client_auth（PKI 证书 + subject 绑定）
# | private_key_jwt（JWT 客户端断言）
OIDC_TOKEN_AUTH_METHODS: tuple[str, ...] = (
    "client_secret_post",
    "client_secret_basic",
    "mtls",
    "tls_client_auth",
    "private_key_jwt",
)

# 需要客户端证书的 token 端点认证方式（RFC 8705 mutual TLS 族）
OIDC_CERTIFICATE_TOKEN_AUTH_METHODS: tuple[str, ...] = (
    "mtls",
    "tls_client_auth",
)

# private_key_jwt 客户端断言可用签名算法（C-02，RFC 7523）：RS256 默认，
# ES256/ES384 需 EC 私钥且曲线匹配（P-256 / P-384）；与 ID Token 算法白名单解耦
OIDC_CLIENT_ASSERTION_ALGORITHMS: tuple[str, ...] = ("RS256", "ES256", "ES384")


def _normalize_distinguished_name(value: str) -> str:
    """归一 RFC 4514 DN 字符串：去除分隔符两侧空白并统一大写（宽松比对）."""
    return re.sub(r"\s*([,=])\s*", r"\1", (value or "").strip()).upper()


def _load_client_certificate(cert_path: str):
    """读取 PEM 客户端证书并返回解析后的证书对象.

    Raises:
        ValueError: 文件不是可解析的 PEM 证书。
    """
    from cryptography import x509

    with open(cert_path, "rb") as handle:
        content = handle.read()
    try:
        return x509.load_pem_x509_certificate(content)
    except ValueError as error:
        raise ValueError(f"客户端证书无法解析（需 PEM 格式）：{cert_path}") from error


def _certificate_san_values(certificate) -> dict[str, list[str]]:
    """提取证书 SAN（DNS/URI/IP/EMAIL）；无 SAN 扩展时返回空列表."""
    from cryptography import x509

    try:
        san = certificate.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        ).value
    except x509.ExtensionNotFound:
        return {"dns": [], "uri": [], "ip": [], "email": []}
    return {
        "dns": [str(item) for item in san.get_values_for_type(x509.DNSName)],
        "uri": [
            str(item)
            for item in san.get_values_for_type(x509.UniformResourceIdentifier)
        ],
        "ip": [str(item) for item in san.get_values_for_type(x509.IPAddress)],
        "email": [str(item) for item in san.get_values_for_type(x509.RFC822Name)],
    }


def _san_value_matches(kind: str, expected: str, actual: str) -> bool:
    """SAN 单项比对：DNS/EMAIL 大小写不敏感，IP 归一化，URI 精确比对."""
    expected_text = (expected or "").strip()
    actual_text = (actual or "").strip()
    if kind in ("dns", "email"):
        return expected_text.casefold() == actual_text.casefold()
    if kind == "ip":
        try:
            return ipaddress.ip_address(expected_text) == ipaddress.ip_address(
                actual_text
            )
        except ValueError:
            return False
    return expected_text == actual_text


def _assert_private_key_matches_algorithm(private_key_path: str, algorithm: str) -> None:
    """校验断言私钥类型与算法匹配（RSA ↔ RS*，EC ↔ ES*，曲线对齐）.

    Raises:
        ValueError: 私钥不可解析或类型/曲线与算法不匹配。
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa

    with open(private_key_path, "rb") as handle:
        content = handle.read()
    try:
        private_key = serialization.load_pem_private_key(content, password=None)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "OPENBASE_OIDC_CLIENT_PRIVATE_KEY_PATH 无法解析为 PEM 私钥："
            f"{private_key_path}"
        ) from error
    if algorithm.startswith("ES"):
        if not isinstance(private_key, ec.EllipticCurvePrivateKey):
            raise ValueError(f"断言算法 {algorithm} 需要 EC 私钥，当前私钥类型不匹配")
        expected_curve = ec.SECP256R1 if algorithm == "ES256" else ec.SECP384R1
        if not isinstance(private_key.curve, expected_curve):
            raise ValueError(
                f"断言算法 {algorithm} 需要 {expected_curve.name.upper()} 曲线私钥"
            )
        return
    if not isinstance(private_key, rsa.RSAPrivateKey):
        raise ValueError(f"断言算法 {algorithm} 需要 RSA 私钥，当前私钥类型不匹配")


def _resolve_redis_url() -> str:
    """解析 Redis 连接串：OPENBASE_REDIS_URL > REDIS_URL > 默认."""
    url = os.environ.get("OPENBASE_REDIS_URL") or os.environ.get("REDIS_URL", "")
    if url:
        return url
    return "redis://localhost:6379/0"


class Settings(BaseSettings):
    """OpenBase 全局配置.

    配置来源优先级：环境变量 > .env 文件 > 默认值。
    """

    model_config = SettingsConfigDict(
        env_prefix="OPENBASE_", env_file=".env", extra="ignore"
    )

    # ---- 基础 ----
    app_name: str = "OpenBase"
    debug: bool = False
    # 运行环境：development | production（production 强制强 JWT 密钥，弱值启动即拒绝）
    env: str = "development"

    # ---- 登录主体租户策略（R1，2026-10-17；Q5 裁定 2026-10-17） ----
    # 背景：users.tenant_id 为空时 JWT 不带 org_id → llm-proxy 出站缺 X-Tenant-ID
    # → 下游按保留码 default 处理 → 跨域 404/403。
    # default_tenant_code：未绑定租户时的显式兜底（空 = 不兜底），命中即留痕 WARN。
    # require_tenant_on_login：生产（env=production）下未绑定租户一律拒签（fail-closed）；
    #   非生产仅留痕，保证联调可用。
    # **Q5 裁定（方案：生产强制）**：生产必须 require=true 且 default_tenant_code 为空，
    #   由 `validate_production_login_tenant_policy` 在应用装配期做启动门禁。
    default_tenant_code: str = ""
    require_tenant_on_login: bool = False
    # AUTH-MAP-01（ENV-380-02）：username↔agent_id 授权映射（JSON 字符串）。
    # 命中的用户在登录/刷新签发时向 access+refresh claims 注入 agent_id，
    # 供 OpenBase proxy 出站装配 X-Agent-Id（OpenMemory agent principal 事实源）。
    auth_username_agent_map: str = ""

    # ---- 入口租户守卫（R5 §7.7，2026-11-12） ----
    # off：不校验；shadow：缺失计数 + WARN 放行；enforce：缺失 → 403 AUTH_FORBIDDEN
    # （detail.reason=tenant_unbound）；auto：production → enforce，其余 → off。
    # 生产启动门禁（validate_production_login_tenant_policy）强制解析结果必须为 enforce。
    entry_tenant_enforce: str = "auto"

    # ---- 政务多租户 P1 上下文令牌（GOV-MT ctx-jwt-v1；P0 契约冻结包） ----
    # context_token_required：/proxy 转发是否强制校验 OpenBase 签发的上下文令牌
    #   （false=兼容期；true=fail-closed，缺失/无效一律 401 契约错误码）。
    # allow_legacy_headers：无上下文令牌时是否信任既有身份头路径（true=兼容期现状；
    #   false=收口态，出站剥除身份头仅保留来源标注）。
    # context_token_tenant_registry：租户注册表清单（逗号分隔 tenant_code；
    #   空=不做注册表校验；配置后未登记租户 403 PERM_TENANT_UNKNOWN）。
    # context_token_jti_cache_ttl_seconds：jti 重放缓存 TTL 下限校验值
    #   （契约 ≥ 令牌 TTL=300s；低于下限拒绝启动）。
    context_token_required: bool = False
    allow_legacy_headers: bool = True
    context_token_tenant_registry: str = ""
    context_token_jti_cache_ttl_seconds: int = 300

    # ---- 数据库 ----
    db_url: str = _resolve_db_url()
    db_echo: bool = False
    # openbase schema 名（共享库内隔离）
    db_schema: str = "openbase"
    # 数据库死锁/长事务防护（2026-11-04，对齐生产窗口执行单 §13 风险处置）：
    # lock_timeout 让等锁请求在 3s 内失败（55P03），避免单个长事务无限期占锁；
    # statement_timeout 限制单条语句 30s，防止跨仓共享库被一条慢 SQL 拖住。
    db_lock_timeout_ms: int = 3000
    db_statement_timeout_ms: int = 30000

    # ---- Redis ----
    redis_url: str = _resolve_redis_url()

    # ---- 鉴权 ----
    # 无内置弱默认（v1.7.0）：本地由 .env 提供随机密钥；production 强制强密钥否则启动失败。
    # 轮换宽限：jwt_secret_previous 仅参与验签（旧 token 过渡期有效），签发始终用 jwt_secret。
    jwt_secret: str = ""
    jwt_secret_previous: str = ""
    jwt_algorithm: str = "HS256"
    jwt_expire_seconds: int = 7200
    refresh_expire_seconds: int = 604800

    # ---- E1-5A 非对称签名（RS256 + JWKS 发布 / 内省 / 吊销增量） ----
    # 配置 `jwt_rsa_private_key_path` 即启用 RS256 签发（PEM 文件只读挂载，禁止内联私钥）。
    # 未配置时维持既有 HS256（存量兼容：E1-5A 控制面先行，下游逐仓灰度见 E1-5B）。
    jwt_rsa_private_key_path: str = ""
    # 新签发 token 的 kid（启用 RS256 时必填；JWKS 以该 kid 发布派生公钥）
    jwt_signing_kid: str = ""
    jwt_issuer: str = "openbase"
    jwt_audience: str = "openbase-api"
    # JWKS 额外公钥登记（JSON：{"<kid>": "<PEM 文本>" 或 "@<公钥文件路径>"}）：
    # 用于双验签过渡期声明历史/对端 kid；配置私钥时其派生公钥总以 jwt_signing_kid 发布。
    jwt_jwks_public_keys: str = ""
    # 生产门禁（两段式发布第二段）：True 时缺 RS256 私钥/签名 kid 一律拒绝启动。
    jwt_require_rs256: bool = False
    # GET /api/v1/auth/revocations 单页上限（下游增量拉取吊销快照）
    jwt_revocations_page_limit: int = 500

    # ---- E3 政务暂缓项的可软件部分 ----
    # 三权分立 + ABAC：策略 JSON 数组（空 = 无属性策略，判定回落 RBAC）；
    # 规则形如 {"effect":"allow|deny","permission":"user:list","roles":[...],
    # "tenant":"acme","cross_tenant":false}。非法 JSON 在**所有环境**拒绝启动。
    abac_policies: str = ""
    # G-03 规模/命中性能基线（WARN 阈值可配；不改变判定结果）：
    # 规则数达到软上限时提示「需索引/缓存」，判定耗时达阈值时输出慢判定 WARN。
    abac_rule_soft_limit: int = 1000
    abac_evaluation_warn_ms: int = 50
    # 集中审计留存：保留天数（0 = 不清理；非 0 必须 ≥30，避免误删责任期数据）
    audit_retention_days: int = 0
    # 审计导出单次上限（NDJSON 流式导出，防止一次拉全表）
    audit_export_max_rows: int = 10000
    # 统一 IdP Provider 登记（JSON 数组；空 = 仅既有单 IdP 的 oidc_* 配置）
    idp_providers: str = ""
    # U1 T3（K04，方案 a token 版本号）：token 版本强校验开关（两段式发布第二段，
    # 设计草案 §5.1/§12.1 风险 1/§6.2）。默认 False：版本强校验关闭，存量 v0 / 落后
    # tvn 过渡窗口不误杀；每请求主体状态校验不依赖本开关（默认即生效）。第二段置 True。
    #
    # B4 安全收紧（2026-10-08，人工裁定选项 A：fail-closed + 显式白名单）：
    # **production 环境必须为 True**，否则拒绝启动（照弱 JWT 密钥启动拒绝风格，
    # 见 `_validate_production_token_version_enforcement`）；非生产可配置，默认维持 False。
    enforce_token_version: bool = False
    # B4 主体验证 DB 降级**显式白名单**（默认空 = 不放行任何主体）。
    # 语义：DB 不可达（无法证明主体状态）时默认**拒绝**（503 SYS_SOURCE_UNAVAILABLE）；
    # 仅本名单内**显式列名**的本地主体（users.id 的十进制字符串，逗号分隔）可在此情形
    # 放行（窄口径应急通道）；命中必留痕（结构化日志 + 审计标注）。
    # 取值约束（fail-closed）：仅接受十进制主体 id；含通配/前缀/非数字项一律**不作为命中**
    # （视同未列名 → 拒绝），并在解析时 WARN 提示。
    principal_db_degraded_allowlist: str = ""
    # B4 环境门控（2026-10-09 修复）：主体验证「DB 不可达」降级策略**显式覆盖**。
    # 取值：""（默认 = 按环境推导）| "reject"（fail-closed 拒绝 503）| "allow"（兼容放行）。
    # 推导规则（本字段为空时）：env == "production" → reject（安全口径不变）；
    # 其余（development/test 等）→ allow（兼容沙箱，**必 WARN + 留痕**，不得静默）。
    # 约束（fail-fast）：production 下**不得**为 "allow"（避免误配回退 fail-open），
    # 否则拒绝启动（见 `_validate_principal_db_degraded_policy`）。
    principal_db_degraded_policy: str = ""
    # B4 遗留收紧（2026-10-12）：主体验证「主体行缺失（无墓碑）」**显式白名单**（默认空 =
    # 不放行任何主体）。语义：token 引用十进制主体 id 但 users 表无对应行且无 purge 墓碑
    # （OIDC 直签/降级内存用户形态）时，无法证明主体存在；默认按环境裁定——
    # 生产 fail-closed 拒绝（401 AUTH_PRINCIPAL_DISABLED），非生产兼容放行（必 WARN + 留痕）。
    # 仅本名单内**显式列名**的本地主体（users.id 的十进制字符串，逗号分隔）可在此情形放行
    # （窄口径应急通道）；命中必留痕。取值约束（fail-closed）：仅接受十进制主体 id；
    # 含通配/前缀/非数字项一律**不作为命中**（视同未列名 → 拒绝），解析时 WARN 提示。
    principal_row_missing_allowlist: str = ""
    # B4 遗留收紧（2026-10-12）：主体验证「行缺失」降级策略**显式覆盖**（对齐
    # `principal_db_degraded_policy` 口径）。取值：""（默认 = 按环境推导）| "reject" |
    # "allow"。推导规则（本字段为空时）：env == "production" → reject（安全口径不变）；
    # 其余（development/test 等）→ allow（兼容沙箱，**必 WARN + 留痕**，不得静默）。
    # 约束（fail-fast）：production 下**不得**为 "allow"（避免误配回退 fail-open），
    # 否则拒绝启动（见 `_validate_principal_row_missing_policy`）。
    principal_row_missing_policy: str = ""
    # E0-6（边缘离线宽限，AI 边缘终端场景）：本地主体快照缓存 TTL（秒，默认 900 =
    # 15 分钟），减少终端每请求回源控制面；Redis 不可用视为未命中直读 DB（不变）。
    principal_cache_ttl_seconds: int = 900
    # E0-6：离线最长宽限（小时，默认 72）。DB 不可达时的裁定顺序（兼容既有策略）：
    # 委托 → 显式白名单 → reject 策略（仍 fail-closed）→ 宽限判定 → 环境/策略 allow。
    # 宽限判定基于「最近一次成功校验」时间标记：宽限期内放行（留痕 offline_grace）；
    # 超期后**写操作 fail-closed**（503），只读请求降级放行（留痕 offline_grace_readonly）。
    principal_offline_grace_hours: int = 72
    # bcrypt 成本因子（默认 12 ≈ 400-600ms；并发敏感场景可调低至 10 ≈ 200ms）
    bcrypt_rounds: int = 12
    # E1-1（R9/P1-1）：服务 Key（ob_k_）默认有效期（天，默认 90；0 = 不过期，仅过渡期可配）
    service_key_ttl_days: int = 90
    # E1-1：轮换时旧 Key 宽限期（小时，默认 24；期间新旧并存，到期旧 Key 自动失效）
    service_key_rotate_grace_hours: int = 24

    # ---- 密钥托管（P7-02：Vault/KMS 抽象层） ----
    # env（默认）= os.environ 直读（六仓现状，零行为变化）；
    # file = JSON 文件源（OPENBASE_SECRETS_FILE_PATH，键→字符串值映射）；
    # vault = 预留未接线（配置即拒绝启动，禁静默降级；接线前置见全系统密钥台账）。
    secrets_provider: str = "env"
    secrets_file_path: str = ""
    # MCP 服务级 API Key（逗号分隔；**仅开发/联调**，生产禁止明文，见下方门禁）
    mcp_api_keys: str = "dev-mcp-key"
    # R16/R20：静态 MCP Key 的 SHA-256 摘要列表（逗号分隔，64 位小写十六进制）。
    # 生产推荐只存摘要：配置泄漏不等于凭证泄漏（摘要由明文 Key 做 sha256 得到）。
    mcp_api_key_hashes: str = ""
    # R16/R20：宿主注入的明文 Key 文件路径（每行一个 Key，忽略空行与 `#` 注释；建议 0600）。
    # 用于避免明文 Key 进入环境变量/进程参数；生产与摘要列表至少配置其一。
    mcp_api_keys_file: str = ""
    # C-06（P2）：静态 Key → 工具白名单映射（JSON；键为摘要或明文 Key，值为工具名数组）。
    # 缺省空 = 保持「不限工具」语义（零行为变化）；显式 ``*`` 表示该 Key 仍全量可用。
    mcp_api_key_tools: str = ""

    # ---- E1-7（§10.3-4）服务 Key 异常检测与告警（进程内窗口，不依赖 Redis/后台线程） ----
    key_anomaly_enabled: bool = True
    # IP 观察窗口（秒）：窗口内不同 IP 数超阈值 → multi_ip
    key_anomaly_window_seconds: int = 900
    # 同一 Key 窗口内允许的不同 IP 数（0 = 关闭该判定）
    key_anomaly_max_ips: int = 3
    # 单分钟内调用量上限（0 = 关闭 rate_spike 判定）
    key_anomaly_rate_per_minute: int = 600
    # 同类告警冷却（秒），避免日志/审计洪泛
    key_anomaly_alert_cooldown_seconds: int = 300
    # 是否采信 X-Forwarded-For（默认不采信：客户端可伪造，误告警；反代部署再显式开启）
    key_anomaly_trust_forwarded_for: bool = False

    # ---- OIDC 统一认证（OB-AUTH-OIDC，默认关闭，不影响现有本地认证） ----
    oidc_enabled: bool = False
    oidc_discovery_url: str = ""  # IdP discovery 端点（.well-known/openid-configuration）
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""  # 如 http://<host>:8000/api/v1/auth/oidc/callback
    oidc_scopes: str = "openid profile email"  # 空格分隔
    oidc_claim_role: str = "roles"  # IdP ID Token 中角色 claim 名
    # C1-a 终态（2026-10-08）：未映射租户的默认码统一为 **非保留码** `tenant-1`
    # （与 `BUILTIN_DEFAULT_TENANT_CODE_BY_TARGET` 及各目标可接受码空间一致）。
    # 原为保留码 `default`：对 OpenRAG 是禁用保留码（受信入站 400），且与 memory 目标的
    # 已登记组织码不一致，导致身份空间与目标空间口径分裂。切换前提（OpenMemory 已登记
    # `tenant-1`）已由 C1-a 跨仓修复满足。
    oidc_default_tenant: str = "tenant-1"  # 未映射租户时的默认值
    oidc_profile: str = "generic"  # claims 适配 profile：generic（平铺 roles）| keycloak（realm_access/resource_access 嵌套聚合）
    oidc_keycloak_client_roles: bool = True  # keycloak：聚合 resource_access.<client_id>.roles（False 仅 realm 角色）
    oidc_frontend_redirect: str = "/auth/oidc/callback"  # 浏览器授权成功后 302 前端回调路由（同源，fragment 携带令牌）
    # P1 安全硬化（v1.14.0）：state 一次性消费 TTL（多实例经 Redis 共享）
    oidc_state_ttl_seconds: int = 600
    # PKCE（RFC 7636 S256）：授权码流公开客户端必备，默认开启；不支持的 IdP 可显式关闭
    oidc_pkce_enabled: bool = True
    # ID Token 验签算法白名单（逗号分隔，须与 IdP discovery 声明取交集）
    oidc_signing_algorithms: str = "RS256"
    # token 端点认证方式（v1.17.0）：client_secret_post | client_secret_basic | mtls
    # v1.18.0 追加 private_key_jwt（RFC 7523 JWT 客户端断言）
    # v1.19.0 追加 tls_client_auth（RFC 8705 PKI 证书 + subject/SAN 绑定）
    oidc_token_auth_method: str = "client_secret_post"
    # mTLS（RFC 8705）：客户端证书/私钥（PEM，证书也可与私钥合并为一个文件）；CA 可选
    oidc_client_cert_path: str = ""
    oidc_client_key_path: str = ""
    oidc_client_ca_path: str = ""
    # tls_client_auth：期望的客户端证书 subject DN（RFC 4514 字符串，如
    # "CN=openbase-gateway,O=Example"）；配置后启动期比对，不匹配即拒启
    oidc_client_cert_subject: str = ""
    # C-01（RFC 8705 §2.1）SAN 型绑定预检：逗号分隔的期望值，配置后启动期
    # 解析客户端证书 SAN 并比对，不匹配即拒启；留空跳过（IdP 侧仍为准）
    oidc_client_cert_san_dns: str = ""
    oidc_client_cert_san_uri: str = ""
    oidc_client_cert_san_ip: str = ""
    oidc_client_cert_san_email: str = ""
    # private_key_jwt（RFC 7523）：断言签名私钥（PEM）与可选 JWT header kid
    oidc_client_private_key_path: str = ""
    oidc_client_assertion_kid: str = ""
    # C-02：断言签名算法（与 ID Token 算法白名单解耦）；门禁校验私钥类型匹配
    oidc_client_assertion_algorithm: str = "RS256"

    # ---- 多租户 ----
    tenant_mode: str = "schema"  # schema | row

    # ---- 可观测 ----
    otel_enabled: bool = False
    otlp_endpoint: str = "http://localhost:4318"
    langfuse_enabled: bool = False
    sample_rate: float = 0.1

    # ---- 响应级观测三开关（批 4 C-19；方案 §11.2 红线 / §11.3）----
    # 默认全关：未设置或为 0 时**零采集、零落盘**（响应摘要字段不出现）；
    # 仅联调/人工测试窗口显式开启，且开启后摘要必经 core/mask.mask_sensitive 脱敏；
    # **生产永久关闭**（env=production 时开关不生效，见 capture_response_enabled）。
    capture_response: bool = False
    capture_upstream: bool = False
    # 允许清单（逗号分隔字段路径，如 "error.code,error.message"）：命中路径保留原值；
    # 默认空 = 全脱敏（默认只留结构化键名与 digest，隐私域整体遮蔽）。
    capture_field_allowlist: str = ""

    # ---- 文件存储 ----
    storage_backend: str = "local"  # local | minio | s3
    storage_local_path: str = "./storage"

    # ---- OpenMemory 对接（v1.4.2 R-378，双层认证转发） ----
    memory_api_key: str = "openbase-gw-key-20260830"
    memory_upstream_base: str = "http://127.0.0.1:8020"
    memory_upstream_timeout: float = 20.0
    # ---- OpenMemory 留存执行（v3.2.0 AC-320-002-05 / AC-320-010-02） ----
    # 显式清理任务（POST /memory-proxy/retention/run）的权威留存策略：
    # 未显式声明 expires_at 的记忆按 created_at + memory_retention_days 判定；
    # 显式 expires_at 始终优先。0 = 不启用默认策略兜底。
    memory_retention_days: int = 90
    # 单次任务最多扫描的记忆条数，防止全量扫描拖垮上游。
    memory_retention_max_items: int = 500

    # ---- OpenLLM 对接（v1.4.3 R-379，API Key Bearer 注入转发） ----
    llm_api_key: str = "sk-openllm-openbase-gateway-key"
    # G7 方案 ①（2026-10-19）：租户级 OpenLLM API Key 映射
    #   JSON: {"<tenant_code>": "<sk-openllm-...>"}
    # OpenLLM D20 要求「API Key 归属租户 == 入站 X-Tenant-ID」，单一全局 Key 无法
    # 承载多租户 B 通道写入。空串 = 未配置（全部回落 llm_api_key，行为零变化）。
    # 值为密钥，禁止落日志/文档；生产经密钥管理系统注入。
    llm_api_keys_by_tenant: str = ""
    llm_upstream_base: str = "http://127.0.0.1:8001"
    # 本轮迭代（智能体对话全链路）修正：非流式上游预算 20.0s → 120.0s。
    # 依据：OpenLLM 在 mode=auto 下按真实契约**同步**完成「画像拉取 + 记忆检索 +
    # 知识库检索 + 上下文装配 + LLM 推理 + 三路回执」，实测端到端 19~27s
    # （单「LLM 推理」步骤即约 25.7s；时间线证据见 doc/test/evidence/agent-e2e/）。
    # 20.0s 预算下 OpenBase 先于上游返回 → 抛 SYS_502「upstream unreachable」，
    # 即把**上游正常但较慢**的响应误判为不可达（实测 23740ms 触发）。
    # 非流式与流式共用同一「一次会话总预算」（120.0s）；代理自身开销目标
    # （P95 ≤ 500ms，不含上游处理）不变，本项仅放宽容忍窗口。
    llm_upstream_timeout: float = 120.0
    llm_stream_timeout: float = 120.0
    # 委托身份透传（RB-DESIGN-IDENTITY-DELEGATION；P1 影子模式）
    #   off    = 接受已签名委托令牌，但不派生委托身份头（仅审计日志）
    #   shadow = 计算并记录「若生效会改写的身份头」，实际转发仍用服务主体身份（默认）
    #   on     = 按委托 claims 派生上游身份头（P2 RingBot 切换后启用）
    # 仅对携带 act/scope 的短时效委托 JWT 生效；普通用户 JWT 行为完全不变。
    llm_delegation_mode: str = "shadow"
    # 出站鉴权通道（GOV-MT P2 收口：OpenLLM 静态 Key → OpenBase 签发上下文令牌）
    #   api_key = 既有 ``Bearer <llm_api_key>`` 通道（默认，行为零变化）
    #   shadow  = 出站仍 API Key；旁路签发+本地验签 ctx-jwt-v1（aud=openllm）观测健康度
    #   jwt     = 出站 Authorization 切换为 ``Bearer <ctx-jwt-v1>``（OpenLLM 侧
    #             ctx-jwt 验签就绪后启用；身份缺失/签发失败 fail-closed）
    llm_upstream_auth: str = "api_key"

    # ---- OpenRAG 对接（v1.4.4 R-380，JWT 门禁 + 上游认证转发） ----
    rag_upstream_base: str = "http://127.0.0.1:8010"
    rag_upstream_timeout: float = 20.0
    rag_stream_timeout: float = 120.0
    # 任务书 M1：OpenRAG 服务级 API Key（X-API-Key，与 OPENRAG_API_SERVICE_API_KEY 同密钥），
    # rag-proxy 转发时注入；空则不注入（向后兼容）
    rag_api_key: str = "openbase-rag-gw-key-20260901"
    # DEF-BE-147-005（v1.4.7）引入的 rag-proxy 身份头注入策略开关。
    #   True （默认）＝维持 P2-1 四维身份透传（注入四头 + 来源 + 请求 id）；
    #   False       ＝**不注入身份头**，仅 `X-API-Key` + `X-Proxy-Source` + `X-Request-Id`。
    # R-387 收口（2026-10-08）后本开关**仅为应急回滚杠杆**，默认 True 不再被联调环境关闭：
    # 出站头矩阵实测证明根因是**租户码落在 OpenRAG 保留码上或缺省**（而非「注入」本身）——
    # 受信入站 + 非保留码时读、写同时 200（见下方 `proxy_code_map` 登记入口）。
    rag_inject_identity_headers: bool = True

    # FUNC-380-11 根治（2026-12-22，RAG-4 写凭据通道）：rag 通道执行 agent 维度。
    # OpenRAG agent_scope_required=True（RAG-4 强制段）下写路径缺 X-Agent-Id →
    # 401 AUTH_AGENT_ID_MISSING；协议头规范 §3.6 出站契约本就要求携带该头。
    # 空（默认）＝不注入（向后兼容）；非空＝rag-proxy 出站补注 X-Agent-Id。
    rag_agent_id: str = ""

    # ---- A 批 A1/A2：出站租户码空间**统一登记入口**（替代原散落的 rag_/memory_ 兜底码字段） ----
    # 内置登记基线见模块常量 `OUTBOUND_RESERVED_TENANT_CODES_BY_TARGET` 与
    # `BUILTIN_DEFAULT_TENANT_CODE_BY_TARGET`（rag=tenant-1、memory=default）；
    # 本字段用于**覆盖**：
    #   {"schema_version": 1, "source_of_truth": "openbase.tenants.code",
    #    "targets": {"<target>": {"reserved_codes": [...], "default_tenant_code": "..."}}}
    # 约束（启动即校验，fail-fast）：非合法 JSON/结构不符 → 拒绝启动；`default_tenant_code`
    # 出现即须非空且**不得命中该目标保留码**。
    # 背景见《OpenBase-R387-跨域租户码对齐设计与收口实施记录》§11 与
    # 《OpenBase-自研系统多租户与授权集成总体完善方案》§4.2 L3 码空间登记层。
    proxy_code_map: str = ""

    # ---- DPS 对接（v1.4.5 R-381，JWT 门禁 + 身份头注入转发） ----
    # P0-3 端口对齐（评审 Q5）：默认对齐 DPS 源码 api_port=8000（DPS src/config.py
    # API_PORT 默认 8000，main.py REST 入口；rest_api.app/MCP 部署入口为 8013）。
    # 真实部署（如本地编排将 DPS 置于 8030 / 容器 8013）须经
    # OPENBASE_DPS_UPSTREAM_BASE 环境变量显式覆盖，避免端口错配。
    dps_upstream_base: str = "http://127.0.0.1:8000"
    dps_upstream_timeout: float = 20.0
    # R3 短期（§R3）：画像计算为长耗时聚合，门户单列超时（默认 30s），
    # 避免与普通 DPS 转发共用 10s 导致 504。
    dps_calc_timeout: float = 30.0
    # R3 长期：门户画像计算默认以异步任务提交（POST query 注入 async=true），
    # 前端通过 /portraits/tasks/{task_id} 轮询；False 时保持同步调用。
    dps_calc_async_default: bool = True
    # 上游健康探活（P0-3）：首次 dps-proxy 请求前及此后每 dps_health_interval 秒
    # 对 {dps_upstream_base}/health 探活一次；失败仅 WARN 降级提示不阻断转发。
    # 关闭（False）仅用于测试隔离或上游无 /health 的场景。
    dps_health_check_enabled: bool = True
    dps_health_interval: float = 30.0
    # P6（DPS 对接任务书）：连续转发失败达到该次数后返回 503 显式降级提示
    # （fail-open 保持：阈值内仍按既有 SYS_502 语义转发尝试；探活恢复自动归零）。
    dps_degrade_threshold: int = 3
    dps_default_org_id: str = ""
    dps_default_tenant_id: str = ""
    # 组织/租户映射表（JSON：OpenBase 值 → DPS 值），命中则转换
    dps_org_map: str = ""
    dps_tenant_map: str = ""

    # ---- 服务间 mTLS（P7-01：明文内部调用归零） ----
    # enforce=True 时：四个上游代理地址必须全部为 https://，且 TLS 材料三件
    # （CA / 客户端证书 / 私钥）齐备并可加载，否则拒绝启动（fail-fast）。
    # 默认 False 灰度：明文上游允许，行为零变化；生产装配必须置 True。
    inter_mtls_enforced: bool = False
    # 上游 mTLS 材料（PEM）：CA 用于校验上游服务端证书（默认要求），
    # cert/key 为 OpenBase 作为 TLS 客户端的证书与私钥（mTLS 双向认证）。
    upstream_tls_ca_file: str = ""
    upstream_tls_cert_file: str = ""
    upstream_tls_key_file: str = ""

    # ---- P2-1 协议头与信任链（K02/K03；设计草案 §3.3/§5.4/§11.1）----
    # 受信来源白名单（逗号分隔，如 "openbase-dps-proxy,openbase-llm-proxy,..."）；
    # 默认空 = 不信任任何外部携带的身份头（OpenBase 自身出口不在其列）。
    trusted_proxy_sources: str = ""
    # 入站头收口分段开关（§5.4 两段式）：过渡期仅审计标注不采信（默认）；
    # 剥离期物理剥除非受信来源身份头；强校验期非受信带头 → 403。
    strip_inbound_identity_headers: bool = False
    enforce_inbound_identity_headers: bool = False
    # 出站严格模式（出站头与规范不符 → 502/审计；默认 false，常规补头始终开启）
    enforce_proxy_identity_headers: bool = False
    # X-Org-ID 别名强模式（org ≠ tenant → 403；批次 2/T7 接线）
    enforce_org_alias: bool = False
    # K03 过渡豁免白名单清单（JSON 数组：{id, system, method, path_pattern, reason,
    # owner, audit, expires_at}）；白名单外匿名业务写一律拒绝（D-V6）。
    k03_bypass_whitelist: str = ""
    # OB-12 角色互译表 JSON（schema_version/anchors/systems；批次 2/T6 消费）
    role_intertranslate: str = ""
    # 通用 proxy ob_k_ 服务 Key「服务账号主体映射」JSON 数组（P2-1 §3.7 例 3/§5.2 D-V6）：
    # 每条 {name 或 name_prefix, subject_id, tenant_code, role}；ob_k_ 凭据命中映射 →
    # 出站以服务账号主体上下文补头（X-User-ID=subject_id 等）；未绑定 → 维持仅来源标注
    # （不构造伪主体身份头）。业务写仍受 k03_bypass_whitelist fail-closed 约束（D-V6）。
    service_account_subject_map: str = ""
    # dps org/tenant code→UUID 登记式基线 JSON（批次 2/T7 消费）
    dps_code_map: str = ""

    # ---- 模块启停（内部状态） ----
    _enabled_modules: set[str] = set()

    @model_validator(mode="after")
    def _validate_jwt_secret(self) -> Settings:
        """JWT 密钥安全校验（v1.7.0）.

        production：必须为强随机密钥（≥32 字符且非已知弱值），否则启动失败（fail-fast）；
        development：弱值仅 WARN（便于本地演示，.env 仍建议随机密钥）。
        """
        secret = self.jwt_secret or ""
        is_weak = len(secret) < 32 or secret in WEAK_JWT_SECRETS
        if self.env == "production":
            if is_weak:
                raise ValueError(
                    "OPENBASE_JWT_SECRET 必须为强随机密钥（≥32 字符，禁止占位/演示值）；"
                    "可用 python scripts/gen_jwt_secret.py 生成"
                )
        elif is_weak and secret:
            logger.warning(
                "development 模式使用弱/演示 JWT 密钥，仅限本地联调（生产将拒绝启动）"
            )
        elif not secret:
            logger.warning(
                "OPENBASE_JWT_SECRET 未配置：签发将失败（fail-closed）；请配置随机密钥"
            )
        return self

    @model_validator(mode="after")
    def _validate_rs256_configuration(self) -> Settings:
        """E1-5A 非对称签名配置门禁（fail-fast，禁静默降级）.

        语义：
        - ``jwt_require_rs256=True``（生产第二段门禁）时，缺私钥路径或签名 kid 即拒绝启动；
        - 配置私钥路径时必须同时配置 kid，且文件可读、为合法 RSA PEM 私钥；
        - ``jwt_jwks_public_keys`` 必须为合法 JSON 且每个公钥可解析；
        - 吊销增量单页上限必须为正整数。

        Raises:
            ValueError: 上述任一约束不满足（含 JwtKeyConfigError 子类）。
        """
        from openbase.core.security.jwt_keys import (
            load_key_material,
            parse_public_keys_map,
        )

        key_path = (self.jwt_rsa_private_key_path or "").strip()
        signing_kid = (self.jwt_signing_kid or "").strip()
        if self.jwt_require_rs256 and (not key_path or not signing_kid):
            raise ValueError(
                "生产/门禁要求 RS256：必须同时配置 OPENBASE_JWT_RSA_PRIVATE_KEY_PATH "
                "与 OPENBASE_JWT_SIGNING_KID，否则拒绝启动（fail-closed）"
            )
        if key_path:
            if not signing_kid:
                raise ValueError(
                    "配置 OPENBASE_JWT_RSA_PRIVATE_KEY_PATH 时必须配置 "
                    "OPENBASE_JWT_SIGNING_KID（JWKS/验签以 kid 选择公钥）"
                )
            load_key_material(key_path)
        parse_public_keys_map(self.jwt_jwks_public_keys)
        if int(self.jwt_revocations_page_limit) <= 0:
            raise ValueError("OPENBASE_JWT_REVOCATIONS_PAGE_LIMIT 必须为正整数")
        return self

    @model_validator(mode="after")
    def _validate_upstream_tls(self) -> Settings:
        """P7-01 服务间 mTLS 门禁（fail-fast，禁静默降级）.

        语义：
        - 配置即校验：任一 TLS 材料字段非空时，cert/key 必须成对且三件文件
          （cert/key + 可选 CA）均可加载（证书/私钥不匹配立即拒绝启动）；
        - ``inter_mtls_enforced=True`` 时：四个上游代理地址必须全部为 https://
          （违规项逐一点名），且 CA/cert/key 三件材料齐备可加载。

        Raises:
            ValueError: 上述任一约束不满足。
        """
        import ssl as _ssl

        ca_path = (self.upstream_tls_ca_file or "").strip()
        cert_path = (self.upstream_tls_cert_file or "").strip()
        key_path = (self.upstream_tls_key_file or "").strip()

        material_configured = bool(ca_path or cert_path or key_path)
        if material_configured:
            if not cert_path or not key_path:
                raise ValueError(
                    "OPENBASE_UPSTREAM_TLS_CERT_FILE 与 OPENBASE_UPSTREAM_TLS_KEY_FILE "
                    "必须成对配置（OpenBase 作为 TLS 客户端的证书与私钥）"
                )
            for label, path in (
                ("OPENBASE_UPSTREAM_TLS_CA_FILE", ca_path),
                ("OPENBASE_UPSTREAM_TLS_CERT_FILE", cert_path),
                ("OPENBASE_UPSTREAM_TLS_KEY_FILE", key_path),
            ):
                if path and not os.path.isfile(path):
                    raise ValueError(f"上游 mTLS 材料文件不存在：{label}={path}")
            try:
                context = _ssl.create_default_context(cafile=ca_path or None)
                context.load_cert_chain(cert_path, key_path)
            except (OSError, _ssl.SSLError) as error:
                raise ValueError(f"上游 mTLS 材料无法加载：{error}") from error

        if self.inter_mtls_enforced:
            plaintext_upstreams = [
                field
                for field in (
                    "memory_upstream_base",
                    "llm_upstream_base",
                    "rag_upstream_base",
                    "dps_upstream_base",
                )
                if not str(getattr(self, field)).startswith("https://")
            ]
            if plaintext_upstreams:
                raise ValueError(
                    "OPENBASE_INTER_MTLS_ENFORCED=true 要求上游代理地址全部为 https://，"
                    f"以下配置仍为明文：{', '.join(plaintext_upstreams)}（明文内部调用归零）"
                )
            if not (ca_path and cert_path and key_path):
                raise ValueError(
                    "OPENBASE_INTER_MTLS_ENFORCED=true 必须配置上游 mTLS 材料："
                    "OPENBASE_UPSTREAM_TLS_CA_FILE / _CERT_FILE / _KEY_FILE 三件齐备"
                )
        return self

    @model_validator(mode="after")
    def _validate_secrets_provider(self) -> Settings:
        """P7-02 密钥托管 provider 门禁（fail-fast，禁静默降级）.

        语义：
        - provider 只允许 env / file / vault；
        - file 必须配置 OPENBASE_SECRETS_FILE_PATH 且文件存在、为「对象→字符串值」
          JSON（非法即拒绝启动）；
        - vault 为预留未接线 provider：配置即拒绝启动（避免误以为已启用托管）。

        Raises:
            ValueError: 上述任一约束不满足。
        """
        provider = (self.secrets_provider or "").strip()
        if provider not in ("env", "file", "vault"):
            raise ValueError(
                f"OPENBASE_SECRETS_PROVIDER 仅支持 env/file/vault，当前为：{provider}"
            )
        if provider == "vault":
            raise ValueError(
                "OPENBASE_SECRETS_PROVIDER=vault 为预留未接线 provider（需部署 "
                "Vault/KMS 实例后接线）；当前请使用 env 或 file"
            )
        if provider == "file":
            path = (self.secrets_file_path or "").strip()
            if not path:
                raise ValueError(
                    "OPENBASE_SECRETS_PROVIDER=file 必须配置 OPENBASE_SECRETS_FILE_PATH"
                )
            if not os.path.isfile(path):
                raise ValueError(f"密钥文件不存在：OPENBASE_SECRETS_FILE_PATH={path}")
            try:
                with open(path, encoding="utf-8") as handle:
                    payload = json.load(handle)
            except (OSError, json.JSONDecodeError) as error:
                raise ValueError(f"密钥文件不是合法 JSON：{path}（{error}）") from error
            if not isinstance(payload, dict):
                raise ValueError(f"密钥文件顶层必须是对象：{path}")
            bad = [name for name, value in payload.items() if not isinstance(value, str)]
            if bad:
                raise ValueError(
                    f"密钥文件值必须全部为字符串：{path}（违规键：{', '.join(bad[:3])}）"
                )
        return self

    @model_validator(mode="after")
    def _validate_signature_algorithm(self) -> Settings:
        """E3-3 签名算法门禁：未知或未接线算法一律拒绝启动（禁静默降级）.

        ``jwt_algorithm`` 必须在注册表内且当前可用；``SM2`` 为预留位
        （需 gmssl/密码机接线），配置即拒绝启动，避免以为已启用国密。
        """
        from openbase.core.security.signature_algorithms import (
            assert_signature_algorithm_usable,
        )

        assert_signature_algorithm_usable(self.jwt_algorithm)
        return self

    @model_validator(mode="after")
    def _validate_e3_governance_configuration(self) -> Settings:
        """E3 治理配置门禁：ABAC 策略 / 留存天数 / 导出上限 / IdP Provider.

        全部在**任何环境**按 fail-fast 校验（配置错误不带病启动）：

        - ``abac_policies`` 必须是合法 JSON 数组且规则字段合法；
        - ``abac_rule_soft_limit`` / ``abac_evaluation_warn_ms`` 必须为正整数（G-03）；
        - ``audit_retention_days`` 为 0（不清理）或 ≥30（责任期下限）；
        - ``audit_export_max_rows`` 必须为正整数；
        - ``idp_providers`` 必须是合法 JSON 数组、名称唯一、必填项齐全。
        """
        from openbase.modules.auth.access_control import parse_abac_rules
        from openbase.modules.auth.idp_registry import parse_idp_providers

        parse_abac_rules(self.abac_policies)
        if int(self.abac_rule_soft_limit) <= 0:
            raise ValueError("OPENBASE_ABAC_RULE_SOFT_LIMIT 必须为正整数")
        if int(self.abac_evaluation_warn_ms) <= 0:
            raise ValueError("OPENBASE_ABAC_EVALUATION_WARN_MS 必须为正整数")
        retention_days = int(self.audit_retention_days)
        if retention_days != 0 and retention_days < 30:
            raise ValueError(
                "OPENBASE_AUDIT_RETENTION_DAYS 必须为 0（不清理）或 ≥30 天，"
                f"当前为 {retention_days}（低于责任期下限，拒绝启动）"
            )
        if int(self.audit_export_max_rows) <= 0:
            raise ValueError("OPENBASE_AUDIT_EXPORT_MAX_ROWS 必须为正整数")
        parse_idp_providers(self.idp_providers)
        return self

    @model_validator(mode="after")
    def _validate_oidc_hardening_configuration(self) -> Settings:
        """OIDC P1 安全硬化配置门禁（任何环境 fail-fast）.

        - ``oidc_state_ttl_seconds`` 必须为正整数（state 一次性消费的有效期）；
        - ``oidc_signing_algorithms`` 至少一项，且必须全部在
          :data:`OIDC_ID_TOKEN_ALGORITHMS` 内（未接线算法拒绝启动）。
        """
        if int(self.oidc_state_ttl_seconds) <= 0:
            raise ValueError("OPENBASE_OIDC_STATE_TTL_SECONDS 必须为正整数")
        algorithms = [
            item.strip().upper()
            for item in (self.oidc_signing_algorithms or "").split(",")
            if item.strip()
        ]
        if not algorithms:
            raise ValueError("OPENBASE_OIDC_SIGNING_ALGORITHMS 不能为空")
        unsupported = sorted(set(algorithms) - set(OIDC_ID_TOKEN_ALGORITHMS))
        if unsupported:
            raise ValueError(
                "OPENBASE_OIDC_SIGNING_ALGORITHMS 含未接线算法："
                f"{','.join(unsupported)}；可用值：{','.join(OIDC_ID_TOKEN_ALGORITHMS)}"
            )
        return self

    @model_validator(mode="after")
    def _validate_oidc_token_auth_configuration(self) -> Settings:
        """token 端点客户端认证配置门禁（任何环境 fail-fast）.

        - ``oidc_token_auth_method`` 必须为 :data:`OIDC_TOKEN_AUTH_METHODS` 之一，
          统一归一为小写；
        - ``mtls`` / ``tls_client_auth`` 必须配置客户端证书与私钥路径，且文件存在
          （缺配或路径错误即拒启，避免运行期才发现 token 端点无法认证）；
        - ``tls_client_auth`` 配置了 ``oidc_client_cert_subject`` 时，启动期加载
          客户端证书并比对 subject DN（RFC 8705 §2.1 PKI 绑定），不匹配即拒启；
        - 配置了 ``oidc_client_cert_san_*`` 时，启动期解析证书 SAN（DNS/URI/IP/EMAIL）
          并逐项比对，不匹配即拒启（C-01；留空跳过，IdP 侧仍为准）；
        - ``private_key_jwt`` 必须配置断言签名私钥路径，且文件存在；
          断言算法（``oidc_client_assertion_algorithm``）须已接线且私钥类型/曲线匹配
          （C-02，RSA ↔ RS*，EC ↔ ES*）；
        - ``oidc_client_ca_path`` 可选，配置后文件必须存在。
        """
        method = (self.oidc_token_auth_method or "").strip().lower()
        if method not in OIDC_TOKEN_AUTH_METHODS:
            raise ValueError(
                "OPENBASE_OIDC_TOKEN_AUTH_METHOD 取值非法："
                f"{self.oidc_token_auth_method}；"
                f"可用值：{','.join(OIDC_TOKEN_AUTH_METHODS)}"
            )
        self.oidc_token_auth_method = method
        assertion_algorithm = (
            self.oidc_client_assertion_algorithm or ""
        ).strip().upper()
        if assertion_algorithm not in OIDC_CLIENT_ASSERTION_ALGORITHMS:
            raise ValueError(
                "OPENBASE_OIDC_CLIENT_ASSERTION_ALGORITHM 取值非法："
                f"{self.oidc_client_assertion_algorithm}；"
                f"可用值：{','.join(OIDC_CLIENT_ASSERTION_ALGORITHMS)}"
            )
        self.oidc_client_assertion_algorithm = assertion_algorithm
        if method == "private_key_jwt":
            private_key_path = (self.oidc_client_private_key_path or "").strip()
            if not private_key_path:
                raise ValueError(
                    "OIDC token 端点选择 private_key_jwt 时必须配置 "
                    "OPENBASE_OIDC_CLIENT_PRIVATE_KEY_PATH"
                )
            if not os.path.exists(private_key_path):
                raise ValueError(
                    "OPENBASE_OIDC_CLIENT_PRIVATE_KEY_PATH 指向的文件不存在："
                    f"{private_key_path}"
                )
            _assert_private_key_matches_algorithm(
                private_key_path, assertion_algorithm
            )
            return self
        if method not in OIDC_CERTIFICATE_TOKEN_AUTH_METHODS:
            return self
        cert_path = (self.oidc_client_cert_path or "").strip()
        key_path = (self.oidc_client_key_path or "").strip()
        if not cert_path or not key_path:
            method_label = "mTLS" if method == "mtls" else "tls_client_auth"
            raise ValueError(
                f"OIDC token 端点选择 {method_label} 时必须配置 "
                "OPENBASE_OIDC_CLIENT_CERT_PATH 与 OPENBASE_OIDC_CLIENT_KEY_PATH"
            )
        required_paths = [
            ("OPENBASE_OIDC_CLIENT_CERT_PATH", cert_path),
            ("OPENBASE_OIDC_CLIENT_KEY_PATH", key_path),
        ]
        ca_path = (self.oidc_client_ca_path or "").strip()
        if ca_path:
            required_paths.append(("OPENBASE_OIDC_CLIENT_CA_PATH", ca_path))
        for env_name, path in required_paths:
            if not os.path.exists(path):
                raise ValueError(f"{env_name} 指向的文件不存在：{path}")
        expected_subject = (self.oidc_client_cert_subject or "").strip()
        san_expectations = (
            ("OPENBASE_OIDC_CLIENT_CERT_SAN_DNS", "dns", self.oidc_client_cert_san_dns),
            ("OPENBASE_OIDC_CLIENT_CERT_SAN_URI", "uri", self.oidc_client_cert_san_uri),
            ("OPENBASE_OIDC_CLIENT_CERT_SAN_IP", "ip", self.oidc_client_cert_san_ip),
            (
                "OPENBASE_OIDC_CLIENT_CERT_SAN_EMAIL",
                "email",
                self.oidc_client_cert_san_email,
            ),
        )
        if expected_subject or any((raw or "").strip() for _, _, raw in san_expectations):
            certificate = _load_client_certificate(cert_path)
            if expected_subject:
                actual_subject = certificate.subject.rfc4514_string()
                if _normalize_distinguished_name(actual_subject) != (
                    _normalize_distinguished_name(expected_subject)
                ):
                    raise ValueError(
                        "OPENBASE_OIDC_CLIENT_CERT_SUBJECT 与客户端证书 subject 不匹配："
                        f"期望 {expected_subject}，实际 {actual_subject}"
                    )
            actual_sans = _certificate_san_values(certificate)
            for env_name, san_kind, raw in san_expectations:
                expected_values = [
                    item.strip() for item in (raw or "").split(",") if item.strip()
                ]
                if not expected_values:
                    continue
                actual_values = actual_sans.get(san_kind, [])
                mismatched = [
                    value
                    for value in expected_values
                    if not any(
                        _san_value_matches(san_kind, value, actual)
                        for actual in actual_values
                    )
                ]
                if mismatched:
                    raise ValueError(
                        f"{env_name} 与客户端证书 SAN 不匹配："
                        f"期望 {','.join(mismatched)}，"
                        f"实际 {','.join(actual_values) or '(无)'}"
                    )
        return self

    @model_validator(mode="after")
    def _validate_production_token_version_enforcement(self) -> Settings:
        """生产门禁（B4 安全收紧）：production 下强制启用 token 吊销强校验.

        语义（人工裁定选项 A）：生产环境 `enforce_token_version` 必须为 True，
        否则**拒绝启动**（照 `_validate_jwt_secret` 弱密钥启动拒绝风格，fail-fast）。
        理由：token 版本（`users.token_version` 递增）是撤销存量令牌的即时手段；
        生产若处于默认关，吊销将静默不生效 —— 属必须前置于启动的门禁缺陷。

        Raises:
            ValueError: env == "production" 且未启用 enforce_token_version。
        """
        if self.env == "production" and not self.enforce_token_version:
            raise ValueError(
                "生产环境必须启用 OPENBASE_ENFORCE_TOKEN_VERSION=true（token 吊销强校验），"
                "否则拒绝启动（fail-closed）；非生产环境可维持默认关闭"
            )
        return self

    @model_validator(mode="after")
    def _validate_principal_db_degraded_policy(self) -> Settings:
        """主体验证 DB 降级策略校验（B4 环境门控，2026-10-09 修复）.

        语义：`principal_db_degraded_policy` 取值仅支持 ""（按环境推导）/ "reject" / "allow"；
        非法取值 → 拒绝启动（fail-fast，禁静默降级）。生产环境**不得**设为 "allow"——该配置会
        使 DB 不可达时回退 fail-open，属必须前置于启动的安全门禁缺陷（照
        `_validate_production_token_version_enforcement` 风格）。

        Raises:
            ValueError: 取值非法，或 env == "production" 且 policy == "allow"。
        """
        policy = (self.principal_db_degraded_policy or "").strip().lower()
        if policy not in ("", "reject", "allow"):
            raise ValueError(
                "OPENBASE_PRINCIPAL_DB_DEGRADED_POLICY 取值非法（仅支持 reject/allow/留空）："
                f"{self.principal_db_degraded_policy!r}"
            )
        if self.env == "production" and policy == "allow":
            raise ValueError(
                "生产环境不得将 OPENBASE_PRINCIPAL_DB_DEGRADED_POLICY 设为 allow"
                "（会使 DB 不可达时回退 fail-open）；生产须为 reject 或留空（按环境推导为 reject）"
            )
        return self

    @model_validator(mode="after")
    def _validate_principal_row_missing_policy(self) -> Settings:
        """主体验证「行缺失」降级策略校验（B4 遗留收紧，2026-10-12）.

        语义：`principal_row_missing_policy` 取值仅支持 ""（按环境推导）/ "reject" / "allow"；
        非法取值 → 拒绝启动（fail-fast，禁静默降级）。生产环境**不得**设为 "allow"——该配置
        会使行缺失 token 回退 fail-open，属必须前置于启动的安全门禁缺陷（照
        `_validate_principal_db_degraded_policy` 风格）。

        Raises:
            ValueError: 取值非法，或 env == "production" 且 policy == "allow"。
        """
        policy = (self.principal_row_missing_policy or "").strip().lower()
        if policy not in ("", "reject", "allow"):
            raise ValueError(
                "OPENBASE_PRINCIPAL_ROW_MISSING_POLICY 取值非法（仅支持 reject/allow/留空）："
                f"{self.principal_row_missing_policy!r}"
            )
        if self.env == "production" and policy == "allow":
            raise ValueError(
                "生产环境不得将 OPENBASE_PRINCIPAL_ROW_MISSING_POLICY 设为 allow"
                "（会使行缺失 token 回退 fail-open）；生产须为 reject 或留空（按环境推导为 reject）"
            )
        return self

    @model_validator(mode="after")
    def _validate_outbound_tenant_alignment(self) -> Settings:
        """出站租户码空间登记校验（fail-fast，A 批 A1/A2）.

        校验 `proxy_code_map` 覆盖表（结构 + 兜底码合法性），并把内置登记基线一并纳入
        校验；任一目标的兜底码为空或命中**该目标**保留码 → 拒绝启动，避免退化为
        「调用期才 400/403」的隐性故障。

        Raises:
            ValueError: 覆盖表非法，或某目标兜底码为空/命中该目标保留码。
        """
        resolved = resolve_target_code_space(self.proxy_code_map)
        validate_target_code_space(resolved)
        return self

    @model_validator(mode="after")
    def _validate_entry_tenant_enforce(self) -> Settings:
        """入口租户守卫模式校验（fail-fast，R5 §7.7）.

        Raises:
            ValueError: 取值非法（仅支持 auto/off/shadow/enforce）。
        """
        resolve_entry_tenant_enforce_mode(self.entry_tenant_enforce, self.env)
        return self

    @model_validator(mode="after")
    def _validate_context_token_policy(self) -> Settings:
        """上下文令牌策略校验（GOV-MT P1，fail-fast）.

        - jti 重放缓存 TTL 不得低于契约下限 300s（= 令牌 TTL，防窗口外重放）；
        - production 下 ``context_token_required=true`` 时不得同时
          ``allow_legacy_headers=true``（既强制令牌又信任旧头 = 双通道放行）。

        Raises:
            ValueError: TTL 低于契约下限，或生产组合非法。
        """
        if self.context_token_jti_cache_ttl_seconds < 300:
            raise ValueError(
                "OPENBASE_CONTEXT_TOKEN_JTI_CACHE_TTL_SECONDS 不得低于契约下限 300"
                "（= 上下文令牌 TTL，防止缓存窗口外 jti 重放）"
            )
        if (
            self.env == "production"
            and self.context_token_required
            and self.allow_legacy_headers
        ):
            raise ValueError(
                "生产环境不得同时启用 OPENBASE_CONTEXT_TOKEN_REQUIRED=true 与 "
                "OPENBASE_ALLOW_LEGACY_HEADERS=true（旧头信任通道必须先关闭，"
                "避免双通道放行）"
            )
        return self

    @model_validator(mode="after")
    def _validate_llm_api_keys_by_tenant(self) -> Settings:
        """租户级 OpenLLM API Key 映射校验（G7 方案 ①，fail-fast）.

        Raises:
            ValueError: JSON 非法、结构不符或密钥含空白/控制字符。
        """
        parse_llm_api_keys_by_tenant(self.llm_api_keys_by_tenant)
        return self

    @model_validator(mode="after")
    def _validate_mcp_edge_configuration(self) -> Settings:
        """E1-6/E1-7/R16/R20 门禁：MCP 边缘凭证与异常检测参数（fail-fast）.

        语义：
        - production 下**禁止**沿用内置联调静态 Key ``dev-mcp-key``（生产误用等于
          公开凭证）；
        - production 下**禁止任何明文静态 Key**（``OPENBASE_MCP_API_KEYS`` 视为仅开发）；
          改用 ``OPENBASE_MCP_API_KEY_HASHES``（只存 SHA-256 摘要）或
          ``OPENBASE_MCP_API_KEYS_FILE``（宿主注入密钥文件），使「配置泄漏 ≠ 凭证泄漏」；
        - production 下摘要列表与密钥文件**至少配置其一**，否则拒绝启动；
        - 摘要列表每项必须为 64 位小写十六进制（所有环境 fail-fast，避免运行期静默失效）；
        - 异常检测参数必须为正（窗口/冷却），阈值 0 表示关闭该维度（允许）。

        Raises:
            ValueError: 生产配置明文 Key/缺静态凭证来源，摘要格式非法，或异常检测参数非法。
        """
        hashes = parse_mcp_api_key_hashes(self.mcp_api_key_hashes)
        # C-06（P2）：静态 Key 工具白名单结构门禁（空 = 不限工具，零行为变化）
        parse_mcp_api_key_tools(self.mcp_api_key_tools)
        if self.env == "production":
            keys = [item.strip() for item in (self.mcp_api_keys or "").split(",") if item.strip()]
            if "dev-mcp-key" in keys:
                raise ValueError(
                    "生产环境禁止使用内置默认 MCP 静态 Key（dev-mcp-key）；"
                    "请改用 OPENBASE_MCP_API_KEY_HASHES（摘要）或 "
                    "OPENBASE_MCP_API_KEYS_FILE（宿主注入文件）"
                )
            if keys:
                raise ValueError(
                    "生产环境禁止配置明文 MCP 静态 Key（OPENBASE_MCP_API_KEYS 仅限开发）；"
                    "请改用 OPENBASE_MCP_API_KEY_HASHES（只存 SHA-256 摘要）"
                    "或 OPENBASE_MCP_API_KEYS_FILE（宿主注入密钥文件）"
                )
            if not hashes and not (self.mcp_api_keys_file or "").strip():
                raise ValueError(
                    "生产 MCP 必须至少配置摘要列表或密钥文件之一"
                    "（OPENBASE_MCP_API_KEY_HASHES / OPENBASE_MCP_API_KEYS_FILE），"
                    "或改用 ob_k_ 服务 Key / 短期 JWT"
                )
        if int(self.key_anomaly_window_seconds) <= 0:
            raise ValueError("OPENBASE_KEY_ANOMALY_WINDOW_SECONDS 必须为正整数")
        if int(self.key_anomaly_alert_cooldown_seconds) <= 0:
            raise ValueError("OPENBASE_KEY_ANOMALY_ALERT_COOLDOWN_SECONDS 必须为正整数")
        if int(self.key_anomaly_max_ips) < 0 or int(self.key_anomaly_rate_per_minute) < 0:
            raise ValueError("异常检测阈值不得为负（0 表示关闭该维度）")
        return self

    def enable_module(self, name: str) -> None:
        """启用模块.

        Args:
            name: 模块名（如 "auth"、"tenant"）。

        Raises:
            ValueError: 模块名未注册。
        """
        if name not in AVAILABLE_MODULES:
            raise ValueError(
                f"未知模块: {name}，可用模块: {', '.join(AVAILABLE_MODULES)}"
            )
        self._enabled_modules.add(name)

    def disable_module(self, name: str) -> None:
        """禁用模块.

        Args:
            name: 模块名。
        """
        self._enabled_modules.discard(name)

    def is_enabled(self, name: str) -> bool:
        """检查模块是否已启用."""
        return name in self._enabled_modules

    @property
    def enabled_modules(self) -> list[str]:
        """已启用模块列表（保持注册顺序）. """
        return [m for m in AVAILABLE_MODULES if m in self._enabled_modules]

    # ---- 响应级观测三开关（批 4 C-19）辅助 ----

    @property
    def capture_field_allowlist_list(self) -> list[str]:
        """允许清单解析（逗号分隔 → 去空列表；默认空 = 全脱敏）."""
        return [
            item.strip()
            for item in (self.capture_field_allowlist or "").split(",")
            if item.strip()
        ]

    @property
    def capture_response_enabled(self) -> bool:
        """网关响应体采集是否**实际**生效（红线 4：生产永久关闭）."""
        return self.capture_response and self.env != "production"

    @property
    def capture_upstream_enabled(self) -> bool:
        """上游响应体采集是否**实际**生效（红线 4：生产永久关闭）."""
        return self.capture_upstream and self.env != "production"

    # ---- P2-1 协议头/信任链辅助解析（§3.3/§5.2）----

    @property
    def trusted_proxy_sources_list(self) -> list[str]:
        """受信来源白名单解析（逗号分隔 → 去空列表）."""
        return [item.strip() for item in (self.trusted_proxy_sources or "").split(",") if item.strip()]

    @property
    def principal_db_degraded_allowlist_set(self) -> frozenset[str]:
        """主体验证 DB 降级放行白名单解析（逗号分隔 → 仅十进制主体 id 集合）.

        取值约束（fail-closed，B4 安全收紧）：仅接受十进制主体 id（`users.id` 的字符串
        形态）；**禁止通配/前缀模糊匹配** —— 非数字/超范围项一律**丢弃**（不入集合），
        从而在该情形**不作为命中**（等价于拒绝）。非法项存在时记 WARN（便于运维定位）。
        """
        allowed: set[str] = set()
        rejected: list[str] = []
        for item in (self.principal_db_degraded_allowlist or "").split(","):
            token = item.strip()
            if not token:
                continue
            if token.isdigit():
                allowed.add(token)
            else:
                rejected.append(token)
        if rejected:
            logger.warning(
                "principal_db_degraded_allowlist 含非法项（非十进制主体 id，已忽略=fail-closed）",
                extra={"rejected": rejected},
            )
        return frozenset(allowed)

    @property
    def principal_db_degraded_policy_source(self) -> str:
        """DB 降级策略来源（显式 policy 优先；为空按环境推导）.

        Returns:
            "explicit_reject" | "explicit_allow" | "env_production" | "env_nonproduction"。
        """
        policy = (self.principal_db_degraded_policy or "").strip().lower()
        if policy == "reject":
            return "explicit_reject"
        if policy == "allow":
            return "explicit_allow"
        return "env_production" if self.env == "production" else "env_nonproduction"

    @property
    def principal_db_degraded_reject(self) -> bool:
        """主体验证「DB 不可达」的有效裁定：True = fail-closed 拒绝，False = 兼容放行.

        显式 ``principal_db_degraded_policy`` 优先；为空时按环境推导（production → 拒绝，
        其余 → 放行）。放行路径仍须 WARN + 留痕（由 verification 模块保证，不得静默）。
        """
        return self.principal_db_degraded_policy_source in (
            "explicit_reject",
            "env_production",
        )

    @property
    def principal_row_missing_allowlist_set(self) -> frozenset[str]:
        """主体验证「行缺失」放行白名单解析（逗号分隔 → 仅十进制主体 id 集合）.

        取值约束（fail-closed，B4 遗留收紧）：仅接受十进制主体 id（`users.id` 的字符串
        形态）；**禁止通配/前缀模糊匹配** —— 非数字/超范围项一律**丢弃**（不入集合），
        从而在该情形**不作为命中**（等价于拒绝）。非法项存在时记 WARN（便于运维定位）。
        """
        allowed: set[str] = set()
        rejected: list[str] = []
        for item in (self.principal_row_missing_allowlist or "").split(","):
            token = item.strip()
            if not token:
                continue
            if token.isdigit():
                allowed.add(token)
            else:
                rejected.append(token)
        if rejected:
            logger.warning(
                "principal_row_missing_allowlist 含非法项（非十进制主体 id，已忽略=fail-closed）",
                extra={"rejected": rejected},
            )
        return frozenset(allowed)

    @property
    def principal_row_missing_policy_source(self) -> str:
        """行缺失策略来源（显式 policy 优先；为空按环境推导）.

        Returns:
            "explicit_reject" | "explicit_allow" | "env_production" | "env_nonproduction"。
        """
        policy = (self.principal_row_missing_policy or "").strip().lower()
        if policy == "reject":
            return "explicit_reject"
        if policy == "allow":
            return "explicit_allow"
        return "env_production" if self.env == "production" else "env_nonproduction"

    @property
    def principal_row_missing_reject(self) -> bool:
        """主体验证「行缺失」的有效裁定：True = fail-closed 拒绝，False = 兼容放行.

        显式 ``principal_row_missing_policy`` 优先；为空时按环境推导（production → 拒绝，
        其余 → 放行）。放行路径仍须 WARN + 留痕（由 verification 模块保证，不得静默）。
        """
        return self.principal_row_missing_policy_source in (
            "explicit_reject",
            "env_production",
        )

    def parse_k03_bypass_whitelist(self) -> list[dict]:
        """K03 过渡豁免白名单解析（JSON 数组；非法/空 → 空表）.

        Returns:
            白名单条目 dict 列表。非法 JSON 记 WARN 并按空表处理（fail-closed：
            白名单外匿名业务写一律拒绝，宁可 403 也不放宽）。
        """
        raw = self.k03_bypass_whitelist or ""
        if not raw:
            return []
        try:
            import json

            data = json.loads(raw)
        except (TypeError, ValueError):
            logger.warning(
                "k03_bypass_whitelist invalid JSON; treated as empty (fail-closed)"
            )
            return []
        if not isinstance(data, list):
            logger.warning(
                "k03_bypass_whitelist must be a JSON array; treated as empty (fail-closed)"
            )
            return []
        entries = [item for item in data if isinstance(item, dict)]
        # C3 影子期（R1 过渡段，2026-10-09）：登记缺统一契约必填字段的条目，**不改变放行行为**。
        # 契约见 `config/identity_exemptions.json`（必填 target/ticket/approver/expires_at）；
        # 退出条件：影子期无「缺失 ticket/approver 但实际依赖豁免」的调用方 → 开启强制段（fail-closed）。
        for entry in entries:
            missing = [
                field
                for field in ("ticket", "approver", "expires_at")
                if not str(entry.get(field) or "").strip()
            ]
            if missing:
                logger.warning(
                    "k03 bypass exemption missing unified-contract fields "
                    "(shadow phase, still effective)",
                    extra={"exemption_id": entry.get("id"), "missing_fields": missing},
                )
        return entries

    def parse_service_account_subject_map(self) -> list[dict]:
        """ob_k_ 服务账号主体映射解析（JSON 数组；非法/空 → 空表）.

        条目：{name 或 name_prefix, subject_id, tenant_code, role}。
        非法 JSON/结构记 WARN 并按空表处理——出站回落「仅来源标注」语义，不构造伪主体。
        """
        raw = self.service_account_subject_map or ""
        if not raw:
            return []
        try:
            import json

            data = json.loads(raw)
        except (TypeError, ValueError):
            logger.warning(
                "service_account_subject_map invalid JSON; treated as empty"
            )
            return []
        if not isinstance(data, list):
            logger.warning(
                "service_account_subject_map must be a JSON array; treated as empty"
            )
            return []
        entries = [item for item in data if isinstance(item, dict)]
        # C3 影子期（R1 过渡段，2026-10-09）：登记缺统一契约必填字段的条目，**不改变放行行为**。
        # 契约见 `config/identity_exemptions.json`（必填 target/ticket/approver/expires_at）；
        # 退出条件：影子期无「缺失 ticket/approver 但实际依赖豁免」的调用方 → 开启强制段（fail-closed）。
        for entry in entries:
            missing = [
                field
                for field in ("ticket", "approver", "expires_at")
                if not str(entry.get(field) or "").strip()
            ]
            if missing:
                logger.warning(
                    "k03 bypass exemption missing unified-contract fields "
                    "(shadow phase, still effective)",
                    extra={"exemption_id": entry.get("id"), "missing_fields": missing},
                )
        return entries

    # ---- OB-8 dps code→UUID 登记式基线（§7.2，批次 3/T7）----

    def dps_code_map_entries(self) -> list[dict]:
        """登记式基线 entries（settings.dps_code_map JSON 解析，非法 → 空表）."""
        from openbase.modules.protocol_headers.dps_code_map import parse_dps_code_map

        data = parse_dps_code_map(self.dps_code_map)
        return [entry for entry in data.get("entries", []) if isinstance(entry, dict)]

    def deprecated_dps_defaults(self) -> dict[str, str]:
        """已配置的 deprecated dps_default_*（§7.2：verify-env WARN 数据源）."""
        deprecated: dict[str, str] = {}
        if self.dps_default_org_id:
            deprecated["dps_default_org_id"] = self.dps_default_org_id
        if self.dps_default_tenant_id:
            deprecated["dps_default_tenant_id"] = self.dps_default_tenant_id
        return deprecated

    def dps_defaults_deprecation_warnings(self) -> list[str]:
        """dps_default_* deprecated 提示文本（登记式基线替换，T7-6）."""
        return [
            f"dps_default_* deprecated (OB-8): {name}={value} configured; "
            "register tenant code in dps_code_map instead"
            for name, value in self.deprecated_dps_defaults().items()
        ]


_settings: Settings | None = None


def validate_production_login_tenant_policy(settings: Settings) -> None:
    """Q5（2026-10-17 裁定）：生产强制登录租户绑定（fail-closed 启动门禁）.

    生产环境必须同时满足：

    1. ``require_tenant_on_login=True`` —— 未绑定租户的登录一律拒签；
    2. ``default_tenant_code`` 为空 —— 显式兜底会把未绑定主体静默迁入默认租户，
       使第 1 条失效。

    任一不满足 → 拒绝启动（照 ``_validate_production_token_version_enforcement``
    的 fail-fast 风格）。非生产环境不做限制（联调可用）。

    Raises:
        RuntimeError: production 且未启用强制绑定 / 配置了显式兜底租户。
    """
    if str(settings.env or "").lower() != "production":
        return
    if not settings.require_tenant_on_login:
        raise RuntimeError(
            "生产环境必须启用 OPENBASE_REQUIRE_TENANT_ON_LOGIN=true（登录租户绑定强校验），"
            "否则拒绝启动（fail-closed）；非生产环境可维持默认关闭"
        )
    if (settings.default_tenant_code or "").strip():
        raise RuntimeError(
            "生产环境禁止配置 OPENBASE_DEFAULT_TENANT_CODE（显式兜底会掩盖未绑定主体，"
            "破坏 fail-closed）；请移除该配置并完成用户租户绑定"
        )
    entry_mode = resolve_entry_tenant_enforce_mode(
        settings.entry_tenant_enforce, settings.env
    )
    if entry_mode != "enforce":
        raise RuntimeError(
            "生产环境入口租户守卫必须为 enforce（OPENBASE_ENTRY_TENANT_ENFORCE；"
            "默认 auto 在 production 下即 enforce），否则拒绝启动"
        )
    fallback_targets = sorted(
        target
        for target, entry in resolve_target_code_space(settings.proxy_code_map).items()
        if str(entry.get("default_tenant_code") or "").strip()
    )
    if fallback_targets:
        raise RuntimeError(
            "生产环境禁止 per-target 出站租户兜底码（目标："
            f"{', '.join(fallback_targets)}）；请在 OPENBASE_PROXY_CODE_MAP 中为这些目标"
            '设置 "default_tenant_code": null 以清空内置兜底'
        )


def get_settings() -> Settings:
    """获取全局 Settings 单例."""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
