"""驗證金流回呼的簽章（docs/API.md 第四節「金流回呼的簽章」）。"""

import hashlib
import hmac

SIGNATURE_HEADER = "X-Payment-Signature"


def is_valid_signature(body: bytes, signature: str | None, secret: str) -> bool:
    """`body` 必須是收到的原始內容，不可解析後重新產生。"""
    if signature is None:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    # 以 bytes 比較：compare_digest 不接受含有非 ASCII 字元的文字
    return hmac.compare_digest(expected.encode(), signature.encode())
