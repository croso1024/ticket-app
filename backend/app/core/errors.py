"""錯誤 code 與共同的錯誤格式（DESIGN.md「錯誤格式」、docs/API.md 第五節）。"""

from collections.abc import Mapping
from enum import Enum
from typing import Any, Self


class ErrorCode(Enum):
    """每個 code 固定對應一個狀態碼與預設訊息。前端只依 code 判斷，既有的 code 不可改變意義。"""

    BAD_REQUEST = ("bad_request", 400, "無法解析請求")
    IDEMPOTENCY_KEY_REQUIRED = (
        "idempotency_key_required",
        400,
        "缺少 Idempotency-Key 標頭",
    )
    UNAUTHENTICATED = ("unauthenticated", 401, "請先登入")
    INVALID_CREDENTIALS = ("invalid_credentials", 401, "帳號或密碼錯誤")
    INVALID_SIGNATURE = ("invalid_signature", 401, "簽章錯誤")
    FORBIDDEN = ("forbidden", 403, "沒有權限執行此操作")
    ACCOUNT_DISABLED = ("account_disabled", 403, "帳號已停用")
    CANNOT_MODIFY_SELF = ("cannot_modify_self", 403, "不可修改自己的角色或狀態")
    NOT_FOUND = ("not_found", 404, "找不到指定的資源")
    METHOD_NOT_ALLOWED = ("method_not_allowed", 405, "此路徑不支援這個方法")
    EMAIL_ALREADY_REGISTERED = ("email_already_registered", 409, "此 email 已註冊")
    VERSION_CONFLICT = ("version_conflict", 409, "活動已被其他人修改，請重新取得後再試")
    EVENT_ALREADY_PUBLISHED = ("event_already_published", 409, "活動已發布，無法執行此操作")
    IMPORT_IN_PROGRESS = ("import_in_progress", 409, "座位匯入進行中，請等待完成")
    EVENT_HAS_NO_SEATS = ("event_has_no_seats", 409, "活動還沒有座位，無法發布")
    EVENT_HAS_ORDERS = ("event_has_orders", 409, "活動已有訂單，無法刪除")
    ZONE_HAS_SEATS = ("zone_has_seats", 409, "區域已有座位，無法移除")
    SALE_PERIOD_ENDED = ("sale_period_ended", 409, "售票結束時間已過，請先修改售票時間")
    SALE_NOT_OPEN = ("sale_not_open", 409, "目前不在售票期間")
    PURCHASE_LIMIT_EXCEEDED = ("purchase_limit_exceeded", 409, "每人每場活動最多購買 4 張")
    SEATS_UNAVAILABLE = ("seats_unavailable", 409, "座位已被選走，請重新選擇")
    ORDER_EXPIRED = ("order_expired", 409, "訂單已逾時，請重新選擇座位")
    PAYMENT_IN_PROGRESS = ("payment_in_progress", 409, "付款處理中，請等待結果")
    ORDER_STATE_CONFLICT = ("order_state_conflict", 409, "訂單目前的狀態無法執行此操作")
    CANCELLATION_NOT_ALLOWED = (
        "cancellation_not_allowed",
        409,
        "售票已結束，無法自行取消已付款的訂單",
    )
    IDEMPOTENCY_IN_PROGRESS = ("idempotency_in_progress", 409, "相同的請求仍在處理中，請稍後再試")
    IDEMPOTENCY_KEY_REUSED = (
        "idempotency_key_reused",
        422,
        "此 Idempotency-Key 已用於內容不同的請求",
    )
    JOB_NOT_READY = ("job_not_ready", 409, "工作尚未完成，請稍後再試")
    EXPORT_EXPIRED = ("export_expired", 410, "報表已超過保留時間，請重新匯出")
    FILE_TOO_LARGE = ("file_too_large", 413, "檔案過大")
    PAYMENT_AMOUNT_MISMATCH = ("payment_amount_mismatch", 422, "金額與付款紀錄不同")
    VALIDATION_FAILED = ("validation_failed", 422, "欄位格式錯誤")
    TOO_MANY_UPLOADS = ("too_many_uploads", 429, "目前上傳的檔案較多，請稍後再試")
    TOO_MANY_EXPORTS = (
        "too_many_exports",
        429,
        "未完成的匯出已達 3 個，請等待完成或刪除後再試",
    )
    INTERNAL_ERROR = ("internal_error", 500, "系統發生錯誤，請稍後再試")
    SERVICE_UNAVAILABLE = ("service_unavailable", 503, "服務暫時無法使用，請稍後再試")

    def __init__(self, code: str, status: int, message: str) -> None:
        self.code = code
        self.status = status
        self.message = message

    @classmethod
    def from_code(cls, code: str) -> Self:
        """由保存的 code 還原，例如重送的請求須回覆與第一次相同的失敗結果（B17）。"""
        for member in cls:
            if member.code == code:
                return member
        raise ValueError(f"沒有這個錯誤 code：{code}")


class AppError(Exception):
    """業務規則或授權拒絕請求時丟出，由 API 轉為共同的錯誤格式。"""

    def __init__(
        self,
        code: ErrorCode,
        *,
        message: str | None = None,
        details: dict[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(code.code)
        self.code = code
        self.message = message if message is not None else code.message
        self.details = details if details is not None else {}
        # 附加於錯誤回應的標頭
        self.headers = headers


def field_error(field: str, message: str) -> AppError:
    """需要查詢資料庫才能判斷的欄位錯誤，格式與 schema 驗證失敗相同。"""
    return AppError(
        ErrorCode.VALIDATION_FAILED, details={"fields": [{"field": field, "message": message}]}
    )
