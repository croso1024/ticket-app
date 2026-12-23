"""建立匯出、執行背景工作，並以 openpyxl 讀取下載的報表。"""

import io
from dataclasses import dataclass
from typing import Any

import asyncpg
import httpx
import openpyxl

from app.modules.reports.jobs import TASK_NAME
from tests.support.accounts import Account
from tests.support.worker import run_task


@dataclass(frozen=True)
class Report:
    """每個工作表的所有列，包含標題列。"""

    sheets: dict[str, list[tuple]]

    @property
    def summary(self) -> dict[str, Any]:
        return {row[0]: row[1] for row in self.sheets["摘要"] if row[0] is not None}

    @property
    def orders(self) -> dict[int, dict[str, Any]]:
        """以訂單編號對應各欄。"""
        header, *rows = self.sheets["訂單明細"]
        assert len({row[0] for row in rows}) == len(rows), "訂單重複"
        return {row[0]: dict(zip(header, row, strict=True)) for row in rows}

    @property
    def zones(self) -> dict[str, dict[str, Any]]:
        header, *rows = self.sheets["區域彙總"]
        return {row[0]: dict(zip(header, row, strict=True)) for row in rows}

    def check_totals(self) -> None:
        """三個工作表必須互相吻合。"""
        paid = [order for order in self.orders.values() if order["訂單狀態"] == "已付款"]
        summary = self.summary
        for name, column in (
            ("已售張數", "張數"),
            ("票價小計", "票價小計"),
            ("服務費", "服務費"),
            ("銷售總額", "總額"),
        ):
            assert summary[name] == sum(order[column] for order in paid), name
        for name in ("已售張數", "票價小計"):
            assert summary[name] == sum(zone[name] for zone in self.zones.values()), name
        header = self.sheets["摘要"].index(("訂單狀態", "訂單數", "張數", "總額"))
        for status, count, seats, total in self.sheets["摘要"][header + 1 : header + 6]:
            orders = [order for order in self.orders.values() if order["訂單狀態"] == status]
            assert (count, seats, total) == (
                len(orders),
                sum(order["張數"] for order in orders),
                sum(order["總額"] for order in orders),
            ), status


def exports_path(event: dict[str, Any]) -> str:
    return f"/events/{event['id']}/exports"


async def request_export(
    account: Account, event: dict[str, Any], timezone: str | None = None
) -> httpx.Response:
    body = {"timezone": timezone} if timezone is not None else None
    return await account.client.post(exports_path(event), json=body)


async def create_export(
    account: Account, event: dict[str, Any], timezone: str | None = None
) -> dict[str, Any]:
    response = await request_export(account, event, timezone)
    assert response.status_code == 202, response.text
    return response.json()


async def get_export(account: Account, job: dict[str, Any]) -> dict[str, Any]:
    response = await account.client.get(f"/events/{job['event_id']}/exports/{job['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def request_file(account: Account, job: dict[str, Any]) -> httpx.Response:
    return await account.client.get(f"/events/{job['event_id']}/exports/{job['id']}/file")


async def request_deletion(account: Account, job: dict[str, Any]) -> httpx.Response:
    return await account.client.delete(f"/events/{job['event_id']}/exports/{job['id']}")


async def delete_export(account: Account, job: dict[str, Any]) -> None:
    response = await request_deletion(account, job)
    assert (response.status_code, response.content) == (204, b""), response.text


async def download(account: Account, job: dict[str, Any]) -> Report:
    response = await request_file(account, job)
    assert response.status_code == 200, response.text
    assert int(response.headers["Content-Length"]) == len(response.content)
    return read_report(response.content)


def read_report(content: bytes) -> Report:
    book = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
    return Report({sheet.title: list(sheet.iter_rows(values_only=True)) for sheet in book})


async def export_report(
    worker, account: Account, event: dict[str, Any], timezone: str | None = None
) -> Report:
    """建立、執行並下載。"""
    job = await create_export(account, event, timezone)
    assert await run_task(worker, TASK_NAME)
    finished = await get_export(account, job)
    assert finished["status"] == "succeeded", finished
    return await download(account, job)


async def add_orders(sql: asyncpg.Connection, event: dict[str, Any], count: int) -> None:
    """直接以 SQL 寫入訂單，每筆一個新的座位，每 3 筆有 1 筆已取消。買家為活動的建立者。"""
    await sql.execute(
        """
        WITH zone AS (
            SELECT id, event_id, price, (price * 5 + 50) / 100 AS fee
            FROM event_zones WHERE event_id = $1 ORDER BY id LIMIT 1
        ), new_seats AS (
            INSERT INTO seats (event_id, zone_id, row_label, seat_number)
            SELECT event_id, id, 'bulk', number FROM zone, generate_series(1, $2::int) AS number
            RETURNING id, seat_number
        ), new_orders AS (
            INSERT INTO orders (event_id, user_id, status, subtotal, service_fee, total,
                                hold_expires_at, request_id, created_at)
            SELECT event_id, events.created_by,
                   CASE WHEN number % 3 = 0 THEN 'cancelled' ELSE 'paid' END,
                   price, fee, price + fee, now(), number::text, now()
            FROM zone JOIN events ON events.id = event_id, generate_series(1, $2::int) AS number
            RETURNING id, request_id
        )
        INSERT INTO order_items (order_id, seat_id, price)
        SELECT new_orders.id, new_seats.id, price
        FROM zone, new_orders JOIN new_seats ON seat_number = request_id::int
        """,
        event["id"],
        count,
    )
