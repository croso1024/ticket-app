"""回呼簽章（docs/API.md 第四節「金流回呼的簽章」）。"""

import hashlib
import hmac

SIGNATURE_HEADER = "X-Payment-Signature"


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
