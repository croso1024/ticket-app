"""啟動點：python -m app"""

import logging
import os
import sys

import uvicorn

from app.config import ConfigError, load_settings
from app.logs import PostgresLogWriter, ServiceLogger, ServiceLogHandler
from app.main import create_app

HOST = "0.0.0.0"
PORT = 8000


def main() -> int:
    try:
        settings = load_settings(os.environ)
    except ConfigError as error:
        print("環境變數設定錯誤，拒絕啟動：", file=sys.stderr)
        for problem in error.problems:
            print(f"- {problem}", file=sys.stderr)
        return 1

    writer = PostgresLogWriter(settings.log_database_url) if settings.log_database_url else None
    logs = ServiceLogger(writer)
    logging.basicConfig(level=logging.WARNING, handlers=[ServiceLogHandler(logs)])

    uvicorn.run(
        create_app(settings, logs),
        host=HOST,
        port=PORT,
        # 使用上方的 JSON 格式；存取日誌由 AccessLogMiddleware 輸出
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=5,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
