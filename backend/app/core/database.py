"""資料庫連線池與 transaction。"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager

import asyncpg
from sqlalchemy import event, exc, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

# 連線類的 SQLSTATE：連線中斷、連線數已滿、資料庫正在關閉或啟動
_UNAVAILABLE_SQLSTATES = ("08", "53300", "57P01", "57P02", "57P03")


class DatabaseUnavailableError(Exception):
    """無法取得資料庫連線：無法連上、逾時，或連線池已滿。原因見 `__cause__`。"""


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
        async with AsyncExitStack() as stack:
            with _translate_connection_errors():
                connection = await stack.enter_async_context(self._engine.begin())
            yield connection

    @asynccontextmanager
    async def autocommit(self) -> AsyncIterator[AsyncConnection]:
        """供單一查詢使用，省去 BEGIN 與 ROLLBACK 的兩次往返。多個敘述之間沒有一致的快照。"""
        async with AsyncExitStack() as stack:
            with _translate_connection_errors():
                connection = await stack.enter_async_context(self._autocommit_engine.connect())
            yield connection

    @asynccontextmanager
    async def session_lock(self, name: str) -> AsyncIterator[AsyncConnection | None]:
        """以專用連線持有名為 `name` 的鎖，直到離開區塊。已被其他連線持有時得到 None，不等待。

        程序被終止時連線隨之中斷，鎖自動釋放。以回傳的連線寫入資料，可保證寫入時仍持有鎖：
        連線中斷會同時失去鎖與尚未提交的 transaction。
        """
        async with AsyncExitStack() as stack:
            with _translate_connection_errors():
                connection = await stack.enter_async_context(self._engine.connect())
            try:
                acquired = await connection.scalar(
                    text("SELECT pg_try_advisory_lock(hashtextextended(:name, 0))"), {"name": name}
                )
                # 鎖屬於連線而不是 transaction，提交後仍持有
                await connection.commit()
                yield connection if acquired else None
            finally:
                # 歸還連線池時只會撤銷 transaction，不會釋放鎖，因此關閉連線
                await connection.invalidate()

    async def ping(self) -> None:
        async with self.autocommit() as connection:
            await connection.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self._engine.dispose()


@asynccontextmanager
async def query_deadline(seconds: float) -> AsyncIterator[None]:
    """超過時間仍未完成時，視為資料庫無法使用。

    網路中斷而連線沒有關閉時，查詢會一直等待。其他人也在等待同一個結果或同一條連線的查詢必須使用，
    否則一次中斷會讓所有人停住，資料庫恢復後也不會好。
    """
    try:
        async with asyncio.timeout(seconds):
            yield
    except TimeoutError as error:
        raise DatabaseUnavailableError(type(error).__name__) from error


def _discard_closed_connection(dbapi_connection, _record, _proxy) -> None:
    # 資料庫重啟後，連線池內的連線都已關閉。asyncpg 收到 TCP 關閉就會得知，不需每次多送一個查詢確認
    if dbapi_connection.driver_connection.is_closed():
        raise exc.DisconnectionError


@contextmanager
def _translate_connection_errors() -> Iterator[None]:
    # 只在取得連線時轉換。其他地方的 TimeoutError 與 OSError 不一定與資料庫有關，
    # 若一律視為資料庫無法使用，會掩蓋真正的錯誤
    try:
        yield
    except (OSError, exc.TimeoutError) as error:
        raise DatabaseUnavailableError(type(error).__name__) from error


def is_database_unavailable(error: BaseException) -> bool:
    """是否為無法連線或連線數不足，而不是 SQL 本身的錯誤。"""
    if isinstance(error, DatabaseUnavailableError):
        return True
    if isinstance(error, exc.DBAPIError):
        if error.connection_invalidated:
            return True
        return _has_unavailable_sqlstate(getattr(error.orig, "sqlstate", None))
    # 建立連線時的錯誤不會被 SQLAlchemy 包裝
    return isinstance(error, asyncpg.PostgresError) and _has_unavailable_sqlstate(error.sqlstate)


def describe_unavailable(error: BaseException) -> str:
    """供日誌使用的錯誤類型。"""
    if isinstance(error, DatabaseUnavailableError) and error.__cause__ is not None:
        return type(error.__cause__).__name__
    return type(error).__name__


def _has_unavailable_sqlstate(sqlstate: str | None) -> bool:
    return sqlstate is not None and sqlstate.startswith(_UNAVAILABLE_SQLSTATES)
