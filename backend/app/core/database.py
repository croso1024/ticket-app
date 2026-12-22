"""資料庫連線池與 transaction。"""

import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
from sqlalchemy import event, exc, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

# 連線類的 SQLSTATE：連線中斷、連線數已滿、資料庫正在關閉或啟動
_UNAVAILABLE_SQLSTATES = ("08", "53300", "57P01", "57P02", "57P03")


class Database:
    def __init__(
        self,
        database_url: str,
        *,
        application_name: str,
        pool_size: int = 20,
        pool_timeout: float = 5.0,
    ) -> None:
        self._engine = create_async_engine(
            database_url.replace("postgresql://", "postgresql+asyncpg://", 1),
            pool_size=pool_size,
            # 連線數固定，避免尖峰時超過 PostgreSQL 的 max_connections
            max_overflow=0,
            pool_timeout=pool_timeout,
            connect_args={
                "server_settings": {"application_name": application_name, "timezone": "UTC"},
                "timeout": 5,
            },
            hide_parameters=True,
        )
        event.listen(self._engine.sync_engine, "checkout", _discard_closed_connection)
        # 與上方共用連線池
        self._autocommit_engine = self._engine.execution_options(isolation_level="AUTOCOMMIT")

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        """正常離開區塊時提交，發生例外時全部撤銷。

        隔離層級為 READ COMMITTED。回應必須在離開區塊之後才送出，否則可能回報尚未提交的結果。
        """
        async with self._engine.begin() as connection:
            yield connection

    @asynccontextmanager
    async def autocommit(self) -> AsyncIterator[AsyncConnection]:
        """供單一查詢使用，省去 BEGIN 與 ROLLBACK 的兩次往返。多個敘述之間沒有一致的快照。"""
        async with self._autocommit_engine.connect() as connection:
            yield connection

    async def ping(self) -> None:
        async with self.autocommit() as connection:
            await connection.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self._engine.dispose()


def _discard_closed_connection(dbapi_connection, _record, _proxy) -> None:
    # 資料庫重啟後，連線池內的連線都已關閉。asyncpg 收到 TCP 關閉就會得知，不需每次多送一個查詢確認
    if dbapi_connection.driver_connection.is_closed():
        raise exc.DisconnectionError


def is_database_unavailable(error: BaseException) -> bool:
    """是否為無法連線或連線數不足，而不是 SQL 本身的錯誤。"""
    if isinstance(error, exc.TimeoutError):  # 等不到連線池的連線
        return True
    if isinstance(error, exc.DBAPIError):
        if error.connection_invalidated:
            return True
        return _has_unavailable_sqlstate(getattr(error.orig, "sqlstate", None))
    if isinstance(error, asyncpg.PostgresError):
        return _has_unavailable_sqlstate(error.sqlstate)
    # 建立連線時的錯誤不會被 SQLAlchemy 包裝
    return isinstance(error, (ConnectionError, socket.gaierror, TimeoutError))


def _has_unavailable_sqlstate(sqlstate: str | None) -> bool:
    return sqlstate is not None and sqlstate.startswith(_UNAVAILABLE_SQLSTATES)
