"""從環境變數讀取設定，不合法時一次列出所有問題。"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

CALLBACK_URL = "PAYMENT_CALLBACK_URL"
CALLBACK_SECRET = "PAYMENT_CALLBACK_SECRET"
LOG_DATABASE_URL = "PAYMENT_LOG_DATABASE_URL"
FAILURE_RATE = "PAYMENT_FAILURE_RATE"
DELAY_MIN_MS = "PAYMENT_CALLBACK_DELAY_MIN_MS"
DELAY_MAX_MS = "PAYMENT_CALLBACK_DELAY_MAX_MS"
DUPLICATE_RATE = "PAYMENT_DUPLICATE_RATE"
LOSS_RATE = "PAYMENT_CALLBACK_LOSS_RATE"
REFUND_FAILURE_RATE = "PAYMENT_REFUND_FAILURE_RATE"


class ConfigError(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("；".join(problems))
        self.problems = problems


@dataclass(frozen=True, slots=True, kw_only=True)
class Settings:
    callback_url: str
    # repr=False：避免設定物件被印出時洩漏金鑰與連線字串
    callback_secret: str = field(repr=False)
    log_database_url: str | None = field(default=None, repr=False)
    failure_rate: int = 10
    callback_delay_min_ms: int = 500
    callback_delay_max_ms: int = 2000
    duplicate_rate: int = 5
    callback_loss_rate: int = 0
    refund_failure_rate: int = 0


def load_settings(environ: Mapping[str, str]) -> Settings:
    problems: list[str] = []

    def text(name: str) -> str | None:
        # Docker Compose 的 ${NAME:-} 會傳入空字串，視為未設定
        value = environ.get(name, "")
        return value if value.strip() else None

    def integer(name: str, default: int, maximum: int | None = None) -> int:
        raw = text(name)
        if raw is None:
            return default
        digits = raw.strip()
        valid = digits.isascii() and digits.isdigit() and len(digits) <= 9
        if not valid or (maximum is not None and int(digits) > maximum):
            expected = "不小於 0 的整數" if maximum is None else f" 0～{maximum} 的整數"
            problems.append(f"{name} 必須是{expected}，目前為 {raw!r}")
            return default
        return int(digits)

    callback_url = text(CALLBACK_URL)
    if callback_url is None:
        problems.append(f"{CALLBACK_URL} 為必填")
    elif not _is_http_url(callback_url):
        problems.append(f"{CALLBACK_URL} 必須是 http 或 https 的完整網址")

    callback_secret = text(CALLBACK_SECRET)
    if callback_secret is None:
        problems.append(f"{CALLBACK_SECRET} 為必填")

    failure_rate = integer(FAILURE_RATE, 10, maximum=100)
    delay_min_ms = integer(DELAY_MIN_MS, 500)
    delay_max_ms = integer(DELAY_MAX_MS, 2000)
    duplicate_rate = integer(DUPLICATE_RATE, 5, maximum=100)
    loss_rate = integer(LOSS_RATE, 0, maximum=100)
    refund_failure_rate = integer(REFUND_FAILURE_RATE, 0, maximum=100)

    if delay_min_ms > delay_max_ms:
        problems.append(
            f"{DELAY_MIN_MS}（{delay_min_ms}）不可大於 {DELAY_MAX_MS}（{delay_max_ms}）"
        )

    if problems or callback_url is None or callback_secret is None:
        raise ConfigError(problems)

    return Settings(
        callback_url=callback_url.strip(),
        callback_secret=callback_secret,
        log_database_url=text(LOG_DATABASE_URL),
        failure_rate=failure_rate,
        callback_delay_min_ms=delay_min_ms,
        callback_delay_max_ms=delay_max_ms,
        duplicate_rate=duplicate_rate,
        callback_loss_rate=loss_rate,
        refund_failure_rate=refund_failure_rate,
    )


def _is_http_url(value: str) -> bool:
    try:
        parts = urlsplit(value.strip())
        _ = parts.port  # port 不合法時丟出 ValueError
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)
