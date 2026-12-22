"""金流服務的資料庫帳號：只能新增 service_logs。"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

ROLE_NAME = "payment_logger"


async def provision_payment_log_role(
    connection: AsyncConnection, password: str, *, role: str = ROLE_NAME
) -> None:
    """建立帳號並重設密碼與權限，可重複執行。`role` 直接寫入 SQL，只能使用程式中的常數。

    帳號屬於整個資料庫伺服器而非單一資料庫，且密碼來自環境變數，因此不放在 migration。
    """
    exists = await connection.scalar(
        text("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname = :role)"), {"role": role}
    )
    if not exists:
        await connection.execute(text(f"CREATE ROLE {role}"))

    # CREATE／ALTER ROLE 不接受參數，由資料庫的 format() 負責跳脫
    statement = await connection.scalar(
        text(
            "SELECT format('ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE"
            " PASSWORD %L', CAST(:role AS text), CAST(:password AS text))"
        ),
        {"role": role, "password": password},
    )
    assert statement is not None
    await connection.exec_driver_sql(statement)

    # 所有帳號預設都能建立暫存表，一併收回
    database = await connection.scalar(text("SELECT quote_ident(current_database())"))
    await connection.exec_driver_sql(f"REVOKE TEMPORARY ON DATABASE {database} FROM PUBLIC")
    await connection.exec_driver_sql(f"GRANT CONNECT ON DATABASE {database} TO {role}")
    await connection.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
    await connection.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}"))
    await connection.execute(text(f"GRANT INSERT ON service_logs TO {role}"))
