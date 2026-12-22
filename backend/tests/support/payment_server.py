"""獨立執行的金流服務替身，供子程序內的 API 與 worker 連線。

介面見 app/modules/payments/gateway.py。在測試程序內執行的 API 改用 support/payments.py 的替身。
"""

import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NamedTuple

from app.modules.payments.gateway import PaymentResult


class PaymentCall(NamedTuple):
    # 與 PaymentGateway 的方法同名
    operation: str
    payment_id: int
    request_id: str


class PaymentServer:
    """依序記錄收到的所有呼叫。"""

    def __init__(self, url: str) -> None:
        self.url = url
        self.calls: list[PaymentCall] = []
        self.result: PaymentResult = "succeeded"

    def respond(
        self, method: str, path: str, body: bytes, request_id: str
    ) -> tuple[int, dict[str, object]]:
        if (method, path) == ("POST", "/payments"):
            payment_id = json.loads(body)["payment_id"]
            self.calls.append(PaymentCall("create_payment", payment_id, request_id))
            return 202, {"payment_id": payment_id}
        matched = re.fullmatch(r"/payments/(\d+)(/refund)?", path)
        if matched is None or method != ("POST" if matched[2] else "GET"):
            return 404, {}
        payment_id = int(matched[1])
        operation = "refund" if matched[2] else "get_result"
        self.calls.append(PaymentCall(operation, payment_id, request_id))
        return 200, {
            "payment_id": payment_id,
            "status": "refunded" if matched[2] else self.result,
        }


@contextmanager
def payment_server() -> Iterator[PaymentServer]:
    class Handler(BaseHTTPRequestHandler):
        def _handle(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            status, content = server.respond(
                self.command, self.path, body, self.headers.get("X-Request-ID", "")
            )
            payload = json.dumps(content).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = _handle

        def log_message(self, *_: object) -> None:
            pass

    # 使用獨立的 thread：等待子程序結束時會停住 event loop，在其中執行就無法回應子程序
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http_server:
        server = PaymentServer(f"http://127.0.0.1:{http_server.server_port}")
        # 縮短檢查停止的間隔，否則每個測試結束時最多多等 0.5 秒
        thread = threading.Thread(target=http_server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield server
        finally:
            http_server.shutdown()
            thread.join()
