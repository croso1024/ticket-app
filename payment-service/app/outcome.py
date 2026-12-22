"""付款結果的唯一計算方式，回呼與查詢共用（DESIGN.md B22）。"""

import hashlib
from typing import Literal

PaymentStatus = Literal["succeeded", "failed"]


def payment_remainder(payment_id: int) -> int:
    digest = hashlib.sha256(str(payment_id).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % 100


def payment_status(payment_id: int, failure_rate: int) -> PaymentStatus:
    return "failed" if payment_remainder(payment_id) < failure_rate else "succeeded"
