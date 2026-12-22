"""付款與金流回呼的端點。"""

from typing import Annotated, Any

from fastapi import Request
from pydantic import BaseModel, Field

from app.api.authorization import CurrentUserDep, create_router, public, requires
from app.api.dependencies import RuntimeDep
from app.api.responses import documented_errors, parse_body
from app.api.schemas import BIGINT_MAX, Line, RequestBody, ResourceId, StrictInteger
from app.core.config import ApiSettings
from app.core.context import current_context
from app.core.errors import AppError, ErrorCode
from app.modules.auth.roles import Role
from app.modules.orders.models import Order
from app.modules.payments import service
from app.modules.payments.gateway import PaymentResult
from app.modules.payments.signature import SIGNATURE_HEADER, is_valid_signature

router = create_router(tags=["訂單與付款"])


class PaymentCallback(RequestBody):
    payment_id: Annotated[StrictInteger, Field(ge=1, le=BIGINT_MAX)]
    status: PaymentResult
    amount: Annotated[StrictInteger, Field(ge=0, le=BIGINT_MAX)]
    # 付款請求的編號（M13）
    request_id: Annotated[Line, Field(min_length=1, max_length=200)]


class CallbackAccepted(BaseModel):
    pass


@router.post(
    "/orders/{order_id}/payments",
    summary="開始付款",
    status_code=202,
    responses=documented_errors(
        ErrorCode.NOT_FOUND,
        ErrorCode.ORDER_EXPIRED,
        ErrorCode.PAYMENT_IN_PROGRESS,
        ErrorCode.ORDER_STATE_CONFLICT,
    ),
)
@requires(Role.ADMIN, Role.USER)
async def start_payment(order_id: ResourceId, user: CurrentUserDep, runtime: RuntimeDep) -> Order:
    """只限本人。結果由金流服務以回呼通知，請重新取得訂單以得知是否成功。"""
    return await service.start_payment(runtime, user, order_id)


_CALLBACK_DOCUMENTATION: dict[str, Any] = {
    "parameters": [
        {
            "name": SIGNATURE_HEADER,
            "in": "header",
            "required": True,
            "schema": {"type": "string"},
            "description": "`sha256=` 加上對原始內容計算的 HMAC-SHA256",
        }
    ],
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": PaymentCallback.model_json_schema()}},
    },
}


@router.post(
    "/payments/callback",
    summary="金流服務通知付款結果",
    responses=documented_errors(
        ErrorCode.INVALID_SIGNATURE, ErrorCode.NOT_FOUND, ErrorCode.PAYMENT_AMOUNT_MISMATCH
    ),
    openapi_extra=_CALLBACK_DOCUMENTATION,
)
@public("由金流服務呼叫，以簽章驗證")
async def receive_callback(request: Request, runtime: RuntimeDep) -> CallbackAccepted:
    """只供金流服務使用。重複的回呼同樣回覆 200，不重複處理。"""
    raw = await request.body()
    settings = runtime.settings
    assert isinstance(settings, ApiSettings)
    # 必須在解析之前，以收到的原始內容驗證
    if not is_valid_signature(
        raw,
        request.headers.get(SIGNATURE_HEADER),
        settings.payment_callback_secret.get_secret_value(),
    ):
        raise AppError(ErrorCode.INVALID_SIGNATURE)
    callback = parse_body(PaymentCallback, raw)
    context = current_context()
    if context is not None:
        context.parent_request_id = callback.request_id
    await service.receive_callback(
        runtime, payment_id=callback.payment_id, result=callback.status, amount=callback.amount
    )
    return CallbackAccepted()
