"""一次性的初始化程序：python -m app.setup

建立資料表、金流服務的資料庫帳號與三種角色的測試帳號。可重複執行，每次啟動服務時都會執行一次。
"""

import asyncio
import sys
from typing import Annotated

from pydantic import Field, SecretStr
from pydantic_settings import SettingsConfigDict

from app.core.config import ConfigError, Settings
from app.core.database import Database, is_database_unavailable
from app.modules.auth.roles import Role
from app.setup.migrations import upgrade_schema
from app.setup.payment_log_role import provision_payment_log_role
from app.setup.seed_accounts import ensure_test_accounts

CONNECT_ATTEMPTS = 30

TestAccountPassword = Annotated[SecretStr, Field(min_length=8, max_length=128)]


class SetupSettings(Settings):
    model_config = SettingsConfigDict(env_ignore_empty=True, hide_input_in_errors=True, frozen=True)

    payment_log_db_password: Annotated[SecretStr, Field(min_length=1)]
    test_admin_password: TestAccountPassword
    test_user_password: TestAccountPassword
    test_viewer_password: TestAccountPassword


async def run(settings: SetupSettings) -> None:
    db = Database(settings.database_url.get_secret_value(), application_name="setup", pool_size=1)
    try:
        await _wait_until_ready(db)
        # 全部在同一個 transaction，中途失敗時不留下只完成一半的結果
        async with db.transaction() as connection:
            await upgrade_schema(connection)
            await provision_payment_log_role(
                connection, settings.payment_log_db_password.get_secret_value()
            )
            await ensure_test_accounts(
                connection,
                {
                    Role.ADMIN: settings.test_admin_password.get_secret_value(),
                    Role.USER: settings.test_user_password.get_secret_value(),
                    Role.VIEWER: settings.test_viewer_password.get_secret_value(),
                },
            )
    finally:
        await db.close()


async def _wait_until_ready(db: Database) -> None:
    for attempt in range(1, CONNECT_ATTEMPTS + 1):
        try:
            await db.ping()
            return
        except Exception as error:
            if not is_database_unavailable(error) or attempt == CONNECT_ATTEMPTS:
                raise
            await asyncio.sleep(1)


def main() -> int:
    try:
        settings = SetupSettings.load()
    except ConfigError as error:
        print("環境變數設定錯誤，拒絕執行：", file=sys.stderr)
        for problem in error.problems:
            print(f"- {problem}", file=sys.stderr)
        return 1
    asyncio.run(run(settings))
    print("初始化完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
