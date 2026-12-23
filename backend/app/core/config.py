"""從環境變數讀取設定。必填的項目缺少或格式錯誤時，啟動就會失敗。"""

import re
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.checkpoints import Checkpoint

_ORIGIN = re.compile(r"https?://[^/\s,]+")
_DEFAULT_PORTS = {"http": ":80", "https": ":443"}


class ConfigError(Exception):
    """列出所有不合法的環境變數。訊息不包含設定值，避免洩漏密碼。"""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("；".join(problems))
        self.problems = problems


class Settings(BaseSettings):
    """API、worker、初始化程序與工具共用的設定。欄位名稱的大寫即為環境變數名稱。"""

    model_config = SettingsConfigDict(
        # Docker Compose 的 ${NAME:-} 會傳入空字串，視為未設定
        env_ignore_empty=True,
        # 錯誤訊息不顯示設定值
        hide_input_in_errors=True,
        frozen=True,
    )

    database_url: SecretStr
    db_pool_size: Annotated[int, Field(ge=1, le=200)] = 10
    db_pool_timeout_seconds: Annotated[float, Field(gt=0)] = 5.0

    payment_service_url: str = "http://payment-service:8000"
    payment_service_timeout_seconds: Annotated[float, Field(gt=0)] = 5.0

    # 付款多久仍無結果時主動查詢，以及再次查詢的間隔（B21）
    payment_query_interval_seconds: Annotated[float, Field(gt=0, le=3600)] = 10.0

    # A14：以逗號分隔。NoDecode 讓 pydantic-settings 不把內容當成 JSON 解析
    allowed_origins: Annotated[frozenset[str], NoDecode] = frozenset()

    # 背景工作沒有工作可做時，多久檢查一次
    worker_poll_interval_seconds: Annotated[float, Field(gt=0, le=60)] = 1.0

    # 沒有待編號的座位事件時，多久檢查一次
    seat_event_numbering_interval_seconds: Annotated[float, Field(gt=0, le=10)] = 0.1

    # 鎖位保留的時間（B1）。修改後只影響新的訂單
    order_hold_seconds: Annotated[int, Field(ge=1, le=86_400)] = 300

    session_ttl_hours: Annotated[int, Field(ge=1, le=24 * 365)] = 24 * 7
    # 只在以 https 提供服務時開啟，否則瀏覽器不會送出 cookie
    session_cookie_secure: bool = False

    # 定點故障注入，只供測試使用（見 app/core/checkpoints.py）。名稱不存在時拒絕啟動
    checkpoint_kill_at: Checkpoint | None = None

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr) -> SecretStr:
        parts = urlsplit(value.get_secret_value())
        if parts.scheme != "postgresql" or not parts.hostname or not parts.path.strip("/"):
            raise ValueError("格式必須是 postgresql://帳號:密碼@主機:5432/資料庫")
        return value

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _parse_origins(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        origins = frozenset(item.strip().lower() for item in value.split(",") if item.strip())
        # 瀏覽器送出的 Origin 沒有路徑與結尾的斜線，設定錯誤時會全部被拒絕，因此啟動時就檢查
        if any(_ORIGIN.fullmatch(origin) is None for origin in origins):
            raise ValueError("每一項必須是 http(s)://主機[:port]，不含路徑與結尾的斜線")
        # 瀏覽器會省略預設的 port
        return frozenset(
            origin.removesuffix(_DEFAULT_PORTS[origin.partition("://")[0]]) for origin in origins
        )

    @classmethod
    def load(cls) -> Self:
        try:
            return cls()
        except ValidationError as error:
            raise ConfigError(
                [
                    f"{'.'.join(str(part) for part in item['loc']).upper()}：{item['msg']}"
                    for item in error.errors(include_input=False)
                ]
            ) from None


class ApiSettings(Settings):
    """只有 API 需要的設定。"""

    # 金流回呼的簽章金鑰，必須與金流服務相同
    payment_callback_secret: SecretStr

    # 多久讀取並推送一次新的座位事件
    seat_push_interval_seconds: Annotated[float, Field(gt=0, le=5)] = 0.2
    # 前端超過 15 秒沒有收到訊息就會重連（R6），因此上限為 10 秒
    seat_heartbeat_interval_seconds: Annotated[float, Field(gt=0, le=10)] = 5.0
    # 座位事件等待編號超過多久，視為座位狀態延遲（R5）
    seat_delay_threshold_seconds: Annotated[float, Field(gt=0, le=60)] = 3.0
    # 每場活動保留的訊息數，落後更多的客戶端須重新取得座位狀態（R3）
    seat_backlog_messages: Annotated[int, Field(ge=1, le=1000)] = 25
    # 每個 API 副本的即時連線數上限。每條約 50KB，4,000 條約 200MB，記憶體上限為 512MB
    stream_max_connections: Annotated[int, Field(ge=1, le=100_000)] = 4000
    # 多久確認一次即時連線的憑證（A4）
    session_check_interval_seconds: Annotated[float, Field(gt=0, le=60)] = 3.0

    # 告警的門檻（M3）。比率的單位為 %
    alert_error_rate_percent: Annotated[float, Field(ge=0, le=100)] = 1.0
    alert_latency_ms: Annotated[int, Field(ge=1)] = 2000
    alert_purchase_failure_rate_percent: Annotated[float, Field(ge=0, le=100)] = 70.0
    alert_late_payment_rate_percent: Annotated[float, Field(ge=0, le=100)] = 10.0
    # 背景工作等待多久視為停滯（M11）
    alert_background_delay_seconds: Annotated[float, Field(gt=0, le=3600)] = 10.0
    # 退款失敗後約於第 10 與第 30 秒重試（B20），因此必須更長，失敗一次才不會告警
    alert_refund_delay_seconds: Annotated[float, Field(gt=0, le=3600)] = 30.0
    # 多久未再觸發即結束（M8）
    alert_resolve_after_seconds: Annotated[float, Field(gt=0, le=3600)] = 10.0
