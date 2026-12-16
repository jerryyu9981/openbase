"""P7-02 密钥托管抽象层（SecretsProvider）.

统一密钥解析入口：上游来源由 ``OPENBASE_SECRETS_PROVIDER`` 选择——

- ``env``（默认）：``os.environ`` 按键名直读（六仓现状，零行为变化）；
- ``file``：JSON 文件源（``OPENBASE_SECRETS_FILE_PATH``，键→值映射，
  便于部署面注入挂载文件而不进入进程参数/环境变量）；
- ``vault``：**预留未接线**——配置即拒绝启动（禁静默降级，同国密门禁口径），
  待部署 Vault/KMS 实例后在此层接线（台账见
  ``doc/operation/OpenBase-全系统密钥台账-v1.0.0.md``）。

调用方统一写法：``resolve_secret("OPENBASE_XXX")``；本批次仅建立抽象与
fail-fast 门禁，既有 settings 字段读取路径不变（消费接线随台账按密钥分级推进）。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Protocol

from openbase.settings import get_settings

logger = logging.getLogger("openbase.secrets")

SUPPORTED_PROVIDERS: tuple[str, ...] = ("env", "file", "vault")

__all__ = [
    "SUPPORTED_PROVIDERS",
    "SecretsProvider",
    "resolve_secret",
    "get_secrets_provider",
    "reset_secrets_provider_cache",
]


class SecretsProvider(Protocol):
    """密钥提供方最小协议：按键解析，缺失回 default."""

    def resolve(self, key: str, default: str = "") -> str:
        """解析密钥值；未命中返回 default（调用方自行 fail-closed）."""
        ...


class EnvSecretsProvider:
    """env 注入（默认）：``os.environ`` 直读."""

    def resolve(self, key: str, default: str = "") -> str:
        return os.environ.get(key, default)


class FileSecretsProvider:
    """JSON 文件源：启动时加载一次（键→字符串值映射）."""

    def __init__(self, file_path: str):
        with open(file_path, encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            raise ValueError(f"密钥文件顶层必须是对象：{file_path}")
        bad = [name for name, value in payload.items() if not isinstance(value, str)]
        if bad:
            raise ValueError(f"密钥文件值必须全部为字符串：{', '.join(bad[:3])}")
        self._values: dict[str, str] = payload
        self.file_path = file_path

    def resolve(self, key: str, default: str = "") -> str:
        return self._values.get(key, default)


class VaultSecretsProvider:
    """Vault/KMS 提供方：**预留占位**，未接线前禁止实例化."""

    def __init__(self, *_args, **_kwargs):
        raise NotImplementedError(
            "vault provider 预留未接线：需部署 Vault/KMS 实例并实现令牌/AppRole "
            "认证后在此层接线；当前请使用 env 或 file provider"
        )

    def resolve(self, key: str, default: str = "") -> str:
        raise NotImplementedError("vault provider 预留未接线")


_provider_cache: SecretsProvider | None = None
_provider_cache_key: tuple[str, str] | None = None


def reset_secrets_provider_cache() -> None:
    """清空 provider 单例（测试隔离 / 配置热变更后调用）."""
    global _provider_cache, _provider_cache_key
    _provider_cache = None
    _provider_cache_key = None


def get_secrets_provider() -> SecretsProvider:
    """按当前 settings 返回（缓存）provider 实例."""
    global _provider_cache, _provider_cache_key
    settings = get_settings()
    provider_name = settings.secrets_provider
    cache_key = (provider_name, settings.secrets_file_path)
    if _provider_cache is not None and _provider_cache_key == cache_key:
        return _provider_cache
    if provider_name == "env":
        provider: SecretsProvider = EnvSecretsProvider()
    elif provider_name == "file":
        provider = FileSecretsProvider(settings.secrets_file_path)
    else:  # vault：settings 校验已拦截；此处防御性兜底
        raise ValueError("vault provider 预留未接线：请使用 env 或 file provider")
    _provider_cache = provider
    _provider_cache_key = cache_key
    logger.info("secrets provider ready", extra={"provider": provider_name})
    return provider


def resolve_secret(key: str, default: str = "") -> str:
    """按键解析密钥值（统一入口；未命中回 default）.

    Args:
        key: 密钥键名（env 口径即环境变量名；file 口径为 JSON 键）。
        default: 未命中时的回落值（敏感消费方应传空串并自行 fail-closed）。
    """
    return get_secrets_provider().resolve(key, default)
