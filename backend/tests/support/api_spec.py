"""從 docs/API.md 的表格取得每個端點的授權規則，作為授權測試的預期值。"""

import re
from dataclasses import dataclass
from pathlib import Path

from app.modules.auth.roles import Role

API_DOCUMENT = Path(__file__).parents[3] / "docs" / "API.md"

_ENDPOINT = re.compile(r"`(GET|POST|PATCH|PUT|DELETE|WS) (/\S+)`")
_ROLE_COLUMNS = {"Admin": Role.ADMIN, "User": Role.USER, "Viewer": Role.VIEWER}


@dataclass(frozen=True)
class DocumentedEndpoint:
    method: str
    path: str
    # 可通過角色檢查的角色。物件層級的條件（例如「建立者」）不在此列
    roles: frozenset[Role]
    is_public: bool
    # 不需登入，但必須以簽章驗證（金流回呼）
    requires_signature: bool


def documented_endpoints() -> dict[tuple[str, str], DocumentedEndpoint]:
    """第二節中有角色欄位的表格。"""
    endpoints = {}
    for row in _rows("Admin"):
        method, path = _parse_endpoint(row["方法與路徑"])
        endpoints[method, path] = DocumentedEndpoint(
            method=method,
            path=path,
            roles=frozenset(
                role for column, role in _ROLE_COLUMNS.items() if not row[column].startswith("✗")
            ),
            is_public=not row["未登入"].startswith("✗"),
            requires_signature=row["未登入"] == "簽章",
        )
    return endpoints


def documented_public_endpoints() -> set[tuple[str, str]]:
    """「不需登入的端點」的清單。"""
    return {_parse_endpoint(row["方法與路徑"]) for row in _rows("不需登入的原因")}


def _parse_endpoint(cell: str) -> tuple[str, str]:
    matched = _ENDPOINT.fullmatch(cell)
    assert matched, f"無法解析 docs/API.md 的端點：{cell}"
    return matched[1], matched[2]


def _rows(required_column: str) -> list[dict[str, str]]:
    """所有第一欄為「方法與路徑」且包含指定欄位的表格內容。"""
    rows = []
    header: list[str] | None = None
    for line in API_DOCUMENT.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            header = None
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if header is None:
            header = cells
        elif header[0] == "方法與路徑" and required_column in header and "---" not in cells[0]:
            rows.append(dict(zip(header, cells, strict=True)))
    return rows
