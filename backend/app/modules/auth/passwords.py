"""密碼雜湊（Argon2id）。

使用 OWASP 建議的最低參數（19 MiB、2 次）。每次計算都會占用這麼多記憶體，因此以固定數量的
thread 執行：同時登入的人再多，也不會超過 API 的 512MB 記憶體上限，也不會占滿 event loop。
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

MAX_CONCURRENT_HASHES = 4

_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)
_executor = ThreadPoolExecutor(MAX_CONCURRENT_HASHES, thread_name_prefix="password")

# 沒有任何密碼符合。帳號不存在時仍以此驗證一次，讓回應時間與密碼錯誤時相近（A13）
_UNUSABLE_HASH = _hasher.hash("帳號不存在")


async def hash_password(password: str) -> str:
    return await asyncio.get_running_loop().run_in_executor(_executor, _hasher.hash, password)


async def verify_password(password_hash: str | None, password: str) -> bool:
    """`password_hash` 為 None 代表帳號不存在，一律回傳 False。"""
    matches = await asyncio.get_running_loop().run_in_executor(
        _executor, _matches, password_hash or _UNUSABLE_HASH, password
    )
    return matches and password_hash is not None


def _matches(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError:
        return False
