"""API 文件。自行註冊而不使用 FastAPI 內建的路由，才能與其他端點一樣宣告授權規則。"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse

from app.api.authorization import SESSION_COOKIE, create_router, public, registered_routes
from app.api.responses import ErrorResponse
from app.core.errors import ErrorCode
from app.modules.auth.roles import Role

router = create_router(include_in_schema=False)

_ROLE_NAMES = {Role.ADMIN: "Admin", Role.USER: "User", Role.VIEWER: "Viewer"}


@router.get("/docs")
@public("方便查閱；端點的保護不依賴文件是否公開")
async def get_docs(request: Request) -> HTMLResponse:
    return get_swagger_ui_html(
        openapi_url=str(request.app.url_path_for("get_openapi_document")),
        title=request.app.title,
    )


@router.get("/openapi.json")
@public("方便查閱；端點的保護不依賴文件是否公開")
async def get_openapi_document(request: Request) -> dict[str, Any]:
    return request.app.openapi()


def install_openapi(app: FastAPI) -> None:
    """依授權的宣告，在文件中標示每個端點可使用的角色。"""

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = _build(app)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


def _build(app: FastAPI) -> dict[str, Any]:
    schema = get_openapi(
        title=app.title, version=app.version, description=app.description, routes=app.routes
    )
    schema.setdefault("components", {})["securitySchemes"] = {
        "session": {"type": "apiKey", "in": "cookie", "name": SESSION_COOKIE}
    }
    for registered in registered_routes(app):
        for method in registered.methods:
            operation = schema["paths"].get(registered.path, {}).get(method.lower())
            if operation is None or registered.access is None:
                continue
            roles = registered.access.roles
            if roles is None:
                access = f"不需登入（{registered.access.public_reason}）"
            else:
                access = "、".join(name for role, name in _ROLE_NAMES.items() if role in roles)
                operation["security"] = [{"session": []}]
                _add_error(operation, ErrorCode.UNAUTHENTICATED)
                if roles != frozenset(Role):
                    _add_error(operation, ErrorCode.FORBIDDEN)
            if "422" in operation["responses"]:
                # 取代 FastAPI 預設的格式
                _add_error(operation, ErrorCode.VALIDATION_FAILED)
            description = operation.get("description", "")
            operation["description"] = f"**授權**：{access}\n\n{description}".strip()
    for unused in ("HTTPValidationError", "ValidationError"):
        schema["components"]["schemas"].pop(unused, None)
    return schema


def _add_error(operation: dict[str, Any], code: ErrorCode) -> None:
    operation["responses"][str(code.status)] = {
        "description": f"`{code.code}`：{code.message}",
        "content": {
            "application/json": {
                "schema": {"$ref": f"#/components/schemas/{ErrorResponse.__name__}"}
            }
        },
    }
