"""P7-01 服务间 mTLS：上游调用 TLS 上下文装配.

OpenBase 作为四上游（OpenMemory / OpenLLM / OpenRAG / DPS）代理枢纽，
所有上游 HTTP 调用统一经本模块取 SSLContext：

- 未配置 ``OPENBASE_UPSTREAM_TLS_CERT_FILE`` → 返回 None，客户端行为零变化
  （灰度期明文上游保持可用）；
- 已配置 → 构建「CA 校验服务端 + 客户端证书双向认证」的 SSLContext 并按
  材料路径缓存（证书/私钥解析在 settings 校验阶段已 fail-fast，此处仅装配）。

代理调用点统一写法：``httpx.AsyncClient(**upstream_client_kwargs(timeout))``，
替代散落的 ``httpx.AsyncClient(timeout=...)``，使明文面收敛为单点策略。
"""

from __future__ import annotations

import logging
import ssl

from openbase.settings import get_settings

logger = logging.getLogger("openbase.upstream_tls")

# 系统名 → 上游地址字段（gateway 探活协议推导用）
_UPSTREAM_BASE_FIELDS: dict[str, str] = {
    "memory": "memory_upstream_base",
    "llm": "llm_upstream_base",
    "rag": "rag_upstream_base",
    "dps": "dps_upstream_base",
}

# 材料路径 → SSLContext 缓存（同材料重复构建开销为纯浪费；路径变化即重建）
_cache_key: tuple[str, str, str] | None = None
_cache_context: ssl.SSLContext | None = None

__all__ = [
    "upstream_base_for",
    "upstream_client_kwargs",
    "upstream_ssl_context",
    "reset_upstream_tls_cache",
]


def reset_upstream_tls_cache() -> None:
    """清空 SSLContext 缓存（测试隔离 / 材料热更新后调用）."""
    global _cache_key, _cache_context
    _cache_key = None
    _cache_context = None


def upstream_ssl_context() -> ssl.SSLContext | None:
    """构建（或取缓存）上游 mTLS SSLContext；未配置客户端证书时返回 None."""
    global _cache_key, _cache_context
    settings = get_settings()
    key = (
        settings.upstream_tls_ca_file.strip(),
        settings.upstream_tls_cert_file.strip(),
        settings.upstream_tls_key_file.strip(),
    )
    if not key[1]:
        return None
    if _cache_key == key and _cache_context is not None:
        return _cache_context
    context = ssl.create_default_context(cafile=key[0] or None)
    context.load_cert_chain(key[1], key[2])
    _cache_key = key
    _cache_context = context
    logger.info(
        "upstream mtls context ready",
        extra={"ca": key[0], "cert": key[1], "enforced": settings.inter_mtls_enforced},
    )
    return context


def upstream_client_kwargs(timeout: float) -> dict[str, object]:
    """上游 AsyncClient 构造参数：timeout 必带，TLS 上下文按配置注入.

    未配置客户端证书时不传 ``verify``（httpx 默认行为，零变化）；
    已配置时传入 SSLContext（CA 校验 + 客户端证书双向认证）。
    """
    kwargs: dict[str, object] = {"timeout": timeout}
    context = upstream_ssl_context()
    if context is not None:
        kwargs["verify"] = context
    return kwargs


def upstream_base_for(system: str) -> str | None:
    """按系统名取配置的上游地址（未知系统返回 None）."""
    field = _UPSTREAM_BASE_FIELDS.get(str(system))
    if field is None:
        return None
    return str(getattr(get_settings(), field))
