"""註冊、登入、登出與目前的使用者。"""

from typing import Annotated

from fastapi import Request, Response
from pydantic import BaseModel, StringConstraints

from app.api.authorization import (
    SESSION_COOKIE,
    CurrentUserDep,
    create_router,
    public,
    requires_login,
)
from app.api.dependencies import RuntimeDep
from app.api.responses import documented_errors
from app.api.schemas import RequestBody
from app.core.errors import ErrorCode
from app.modules.auth import service
from app.modules.auth.roles import Role
from app.modules.auth.service import User

router = create_router(prefix="/auth", tags=["帳號"])

# 規則與瀏覽器的 <input type="email"> 相近，並要求網域至少有一個點。只接受 ASCII，
# 因此轉為小寫的結果與資料庫的 lower() 一致
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=254,
        pattern=r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$",
    ),
]


class RegisterRequest(RequestBody):
    email: Email
    password: Annotated[str, StringConstraints(min_length=8, max_length=128)]


class LoginRequest(RequestBody):
    email: Email
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class UserResponse(BaseModel):
    id: int
    email: str
    role: Role

    @classmethod
    def of(cls, user: User) -> "UserResponse":
        return cls(id=user.id, email=user.email, role=user.role)


@router.post(
    "/register",
    summary="註冊",
    status_code=201,
    responses=documented_errors(ErrorCode.EMAIL_ALREADY_REGISTERED),
)
@public("尚未有帳號")
async def register(body: RegisterRequest, runtime: RuntimeDep) -> UserResponse:
    """角色固定為 User。註冊後不會自動登入。"""
    user = await service.register(runtime.db, email=body.email, password=body.password)
    runtime.logs.info("user_registered", registered_user_id=user.id)
    return UserResponse.of(user)


@router.post(
    "/login",
    summary="登入",
    responses=documented_errors(ErrorCode.INVALID_CREDENTIALS, ErrorCode.ACCOUNT_DISABLED),
)
@public("尚未有憑證")
async def login(body: LoginRequest, response: Response, runtime: RuntimeDep) -> UserResponse:
    """成功後以 HttpOnly cookie 設定登入憑證。"""
    settings = runtime.settings
    user, token = await service.log_in(
        runtime.db, email=body.email, password=body.password, ttl_hours=settings.session_ttl_hours
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
    )
    return UserResponse.of(user)


@router.post("/logout", summary="登出目前裝置", status_code=204)
@requires_login
async def logout(request: Request, runtime: RuntimeDep) -> Response:
    """只有這個裝置的憑證失效，從下一個請求起生效。"""
    await service.log_out(runtime.db, request.cookies[SESSION_COOKIE])
    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        samesite="lax",
        secure=runtime.settings.session_cookie_secure,
    )
    return response


@router.get("/me", summary="目前的使用者")
@requires_login
async def get_me(user: CurrentUserDep) -> UserResponse:
    return UserResponse.of(user)
