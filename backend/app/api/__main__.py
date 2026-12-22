"""啟動點：python -m app.api"""

import os
import sys

import uvicorn

from app.api.app import create_app
from app.core.config import ApiSettings, ConfigError

HOST = "0.0.0.0"
DEFAULT_PORT = 8000


def main() -> int:
    try:
        settings = ApiSettings.load()
    except ConfigError as error:
        print("環境變數設定錯誤，拒絕啟動：", file=sys.stderr)
        for problem in error.problems:
            print(f"- {problem}", file=sys.stderr)
        return 1

    uvicorn.run(
        create_app(settings, capture_logs=True),
        host=HOST,
        # 只有測試會改變 port，讓多個子程序同時執行
        port=int(os.environ.get("API_PORT", DEFAULT_PORT)),
        # 存取日誌由 RequestContextMiddleware 輸出，套件的日誌由 capture_library_logs 轉換
        log_config=None,
        access_log=False,
        server_header=False,
        # 必須比 Gateway 保留閒置連線的時間（30 秒）長，否則 Nginx 可能重用剛被關閉的連線而回覆 502
        timeout_keep_alive=65,
        timeout_graceful_shutdown=5,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
