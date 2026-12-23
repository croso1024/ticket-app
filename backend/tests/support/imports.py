"""上傳匯入檔案並執行背景工作。"""

import json
from collections.abc import Iterable
from typing import Any

import httpx

from app.modules.seat_import.jobs import TASK_NAME
from tests.support.accounts import Account
from tests.support.worker import run_task

HEADER = "zone_code,row_label,seat_number\n"


def csv_file(*rows: str) -> bytes:
    """每個參數為一列，例如 "A,R1,1"。"""
    return (HEADER + "".join(f"{row}\n" for row in rows)).encode()


def json_file(*rows: tuple[Any, Any, Any]) -> bytes:
    keys = ("zone_code", "row_label", "seat_number")
    return json.dumps([dict(zip(keys, row, strict=True)) for row in rows]).encode()


def seat_rows(count: int, *, zone: str = "A", seats_per_row: int = 100) -> Iterable[str]:
    return (f"{zone},R{n // seats_per_row + 1},{n % seats_per_row + 1}" for n in range(count))


async def request_import(
    account: Account,
    event: dict[str, Any],
    content: bytes,
    *,
    name: str = "seats.csv",
    mode: str | None = None,
) -> httpx.Response:
    return await account.client.post(
        f"/events/{event['id']}/imports",
        files={"file": (name, content)},
        data={"mode": mode} if mode is not None else {},
    )


async def create_import(
    account: Account, event: dict[str, Any], content: bytes, **options: Any
) -> dict[str, Any]:
    response = await request_import(account, event, content, **options)
    assert response.status_code == 202, response.text
    return response.json()


async def get_import(account: Account, job: dict[str, Any]) -> dict[str, Any]:
    response = await account.client.get(f"/events/{job['event_id']}/imports/{job['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def import_file(
    worker, account: Account, event: dict[str, Any], content: bytes, **options: Any
) -> dict[str, Any]:
    """上傳、執行並回傳結束後的 job。"""
    job = await create_import(account, event, content, **options)
    assert await run_task(worker, TASK_NAME)
    return await get_import(account, job)
