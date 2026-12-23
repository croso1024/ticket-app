"""啟動點：python -m app.api"""

import os
import socket
import sys
from typing import Any

import uvicorn

from app.api.app import create_app
from app.core.config import ApiSettings, ConfigError

HOST = "0.0.0.0"
DEFAULT_PORT = 8000

# 測試也使用同一份設定
SERVER_OPTIONS: dict[str, Any] = {
    # 存取日誌由 RequestContextMiddleware 輸出，套件的日誌由 capture_library_logs 轉換
    "log_config": None,
    "access_log": False,
    "server_header": False,
    # 必須比 Gateway 保留閒置連線的時間（30 秒）長，否則 Nginx 可能重用剛被關閉的連線而回覆 502
    "timeout_keep_alive": 65,
    "timeout_graceful_shutdown": 5,
    # 明確指定：預設值曾隨版本改變，而慢速客戶端的處理依賴送出時會等待緩衝
    "ws": "websockets-sansio",
    # 壓縮以連線為單位，同一則訊息要對每個客戶端各壓縮一次，會占用 API 的 CPU
    "ws_per_message_deflate": False,
    # 客戶端不需傳送任何內容
    "ws_max_size": 4096,
}


# 每條連線在作業系統內的傳送緩衝。預設會自動增加到 4MB，伺服器因此以為慢速客戶端的訊息都已送達，
# 也占用記憶體。客戶端是同一個內部網路的 Gateway，不影響一般回應的速度
SEND_BUFFER_BYTES = 64 * 1024


def create_listener(host: str, port: int) -> socket.socket:
    """建立接受連線的 socket。之後的每條連線都會沿用此處的緩衝設定。"""
    listener = socket.create_server((host, port), backlog=2048)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER_BYTES)
    return listener


def main() -> int:
    try:
        settings = ApiSettings.load()
    except ConfigError as error:
        print("環境變數設定錯誤，拒絕啟動：", file=sys.stderr)
        for problem in error.problems:
            print(f"- {problem}", file=sys.stderr)
        return 1

    server = uvicorn.Server(
        uvicorn.Config(create_app(settings, capture_logs=True), **SERVER_OPTIONS)
    )
    # 只有測試會改變 port，讓多個子程序同時執行
    server.run(sockets=[create_listener(HOST, int(os.environ.get("API_PORT", DEFAULT_PORT)))])
    # 啟動失敗時不會丟出例外
    return 0 if server.started else 1


if __name__ == "__main__":
    sys.exit(main())
