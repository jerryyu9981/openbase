"""数据库会话管理：异步 session 工厂 + get_db 依赖."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def init_db(
    url: str,
    echo: bool = False,
    schema: str | None = "openbase",
    lock_timeout_ms: int = 3000,
    statement_timeout_ms: int = 30000,
) -> AsyncEngine:
    """初始化全局异步引擎与 session 工厂.

    连接建立时自动设置 search_path 指向 openbase schema，
    保证共享库（public 为其他系统使用）内表隔离。

    Args:
        url: 数据库连接串（asyncpg 驱动）。
        echo: 是否打印 SQL 日志。
        schema: 目标 schema（默认 openbase）；传 None 表示不绑定 schema
            （SQLite 等无 schema 概念的场景）。
        lock_timeout_ms: 等锁上限（毫秒）；超时抛 55P03，避免无限期占锁放大为死锁。
        statement_timeout_ms: 单条语句上限（毫秒）；防止长事务拖住跨仓共享库。

    Returns:
        全局 AsyncEngine 实例。
    """
    global _engine, _session_factory
    # 模型元数据绑定 schema：所有 SQL 显式带 "{schema}." 前缀，
    # 不依赖连接级 search_path，保证共享库内表隔离（最可靠方案）
    if schema is not None:
        from openbase.core.models import Base

        Base.metadata.schema = schema
        for table in Base.metadata.tables.values():
            if table.schema is None:
                table.schema = schema

    # 连接池加固（v1.4.11 排查 8s 级请求耗时）：显式 pool 参数 + pre_ping/recycle，
    # 避免长时间运行后持有失效连接（死 socket / 网络抖动）导致的请求级等待。
    connect_args: dict[str, object] = {"timeout": 5}
    # 死锁/长事务防护下发到连接级（asyncpg server_settings 仅 PG 支持）
    if url.startswith("postgresql"):
        connect_args["server_settings"] = {
            "lock_timeout": str(lock_timeout_ms),
            "statement_timeout": str(statement_timeout_ms),
        }
    engine_kwargs: dict[str, object] = {"connect_args": connect_args}
    if url.startswith("postgresql"):
        engine_kwargs.update(
            {
                "pool_size": 10,
                "max_overflow": 20,
                "pool_timeout": 10,
                "pool_recycle": 1800,
                "pool_pre_ping": True,
            }
        )
    _engine = create_async_engine(url, echo=echo, **engine_kwargs)

    # PG 专用：连接时设置 search_path 隔离 schema；SQLite 无 schema 概念，跳过
    if not url.startswith("sqlite"):
        from sqlalchemy import event

        @event.listens_for(_engine.sync_engine, "connect")
        def _set_search_path(dbapi_conn, _record) -> None:
            # 隐式事务中的 SET 会在连接回收时回滚，必须显式 commit 持久到连接
            cursor = dbapi_conn.cursor()
            cursor.execute(f'SET search_path TO "{schema}"')
            cursor.close()
            dbapi_conn.commit()

    _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """获取全局 session 工厂（未初始化时按默认配置懒初始化）. """
    global _session_factory
    if _session_factory is None:
        from openbase.settings import get_settings

        settings = get_settings()
        # SQLite 无 schema 概念：表平铺建库文件内，不绑定 metadata.schema
        # （否则全部 SQL 带 "openbase." 前缀，SQLite 报 unknown database）。
        effective_schema = (
            None if settings.db_url.startswith("sqlite") else settings.db_schema
        )
        init_db(
            settings.db_url,
            settings.db_echo,
            effective_schema,
            settings.db_lock_timeout_ms,
            settings.db_statement_timeout_ms,
        )
    assert _session_factory is not None
    return _session_factory


def get_engine() -> AsyncEngine:
    """获取全局异步引擎（未初始化时按默认配置懒初始化）.

    Returns:
        全局 AsyncEngine 实例。
    """
    global _engine
    if _engine is None:
        get_session_factory()
    assert _engine is not None
    return _engine


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖：请求级数据库会话.

    Yields:
        AsyncSession: 会话；请求结束后自动关闭。
    """
    factory = get_session_factory()
    async with factory() as session:
        yield session
