"""以 50 萬筆訂單驗證匯出（PROBLEM.md「5. 報表」）。約需 1 分鐘，因此不隨一般的測試執行。

對 compose.test.yaml 啟動的整組服務執行，worker-batch 與 API 的記憶體上限都是 512MB：

    docker compose -f compose.test.yaml run --build --rm tests \
        sh -c "cd backend && python -m tests.large.verify_export"

匯出途中另外匯入 100,000 個座位，兩者共用同一個 worker。下載後逐列與資料庫比對，任何不符都會失敗。
結束時刪除自己建立的資料。結果以 JSON 輸出；記憶體由主機讀取容器的 cgroup，做法見 docs/MEASUREMENTS.md。
"""

import argparse
import asyncio
import json
import os
import tempfile
import time
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import openpyxl

from tests.support.events import event_request

SAMPLE = Path(__file__).parents[3] / "sample-data" / "seats-100000.csv"
ZONE_COUNT = 10
BUYER_COUNT = 100_000
STATUS_LABELS = {"paid": "已付款", "cancelled": "已取消", "expired": "已逾時"}

# 每筆 1～4 張。每 5 筆有 2 筆已付款，其座位不重複；其他訂單的座位可以重複
SEED = """
CREATE TEMP TABLE planned AS
SELECT number, 1 + number % 4 AS quantity,
       CASE number % 5 WHEN 0 THEN 'paid' WHEN 1 THEN 'paid' WHEN 2 THEN 'expired'
                       ELSE 'cancelled' END AS status,
       sum(CASE WHEN number % 5 < 2 THEN 1 + number % 4 ELSE 0 END) OVER (ORDER BY number)
           AS paid_seats
FROM generate_series(1, {orders}) AS number;

INSERT INTO users (email, password_hash, role)
SELECT '{prefix}-' || number || '@example.com', 'unused', 'user'
FROM generate_series(1, {buyers}) AS number;

INSERT INTO seats (event_id, zone_id, row_label, seat_number)
SELECT {event_id}, zones.id, (number / 100 + 1)::text, number % 100 + 1
FROM (
    SELECT id, count(*) OVER () AS total FROM event_zones WHERE event_id = {event_id}
) AS zones, generate_series(0, (SELECT max(paid_seats) FROM planned) / zones.total) AS number;

CREATE TEMP TABLE numbered_seats AS
SELECT row_number() OVER (ORDER BY seats.id) AS number, seats.id, price
FROM seats JOIN event_zones ON event_zones.id = zone_id WHERE seats.event_id = {event_id};
CREATE TEMP TABLE items AS
SELECT planned.number, numbered_seats.id AS seat_id, price
FROM planned
CROSS JOIN LATERAL generate_series(0, quantity - 1) AS position
JOIN numbered_seats ON numbered_seats.number =
    CASE WHEN paid_seats >= quantity THEN paid_seats - position ELSE position + 1 END;

INSERT INTO orders (event_id, user_id, status, subtotal, service_fee, total, hold_expires_at,
                    request_id, created_at)
SELECT {event_id}, buyers.first_id + number % {buyers}, status, subtotal,
       (subtotal * 5 + 50) / 100, subtotal + (subtotal * 5 + 50) / 100, now(), number::text,
       now() - number * interval '1 second'
FROM planned
JOIN (SELECT number, sum(price)::int AS subtotal FROM items GROUP BY number) AS priced
    USING (number)
CROSS JOIN (
    SELECT min(id) AS first_id FROM users WHERE email LIKE '{prefix}-%'
) AS buyers
ORDER BY number;

CREATE TEMP TABLE created AS
SELECT id, request_id::int AS number, status, total FROM orders WHERE event_id = {event_id};
INSERT INTO order_items (order_id, seat_id, price)
SELECT created.id, seat_id, price FROM items JOIN created USING (number);
INSERT INTO payments (order_id, amount, status, request_id, refund_requested_at)
SELECT id, total, CASE status WHEN 'paid' THEN 'succeeded' ELSE 'refunded' END, 'req',
       CASE status WHEN 'cancelled' THEN now() END
FROM created WHERE status <> 'expired';
ANALYZE users, seats, orders, order_items, payments;
"""

# 刪除時不檢查外鍵：orders 被 seats 參照，但沒有索引，逐筆檢查會讀過所有座位
CLEAN_UP = """
SET session_replication_role = replica;
DELETE FROM payments USING orders WHERE order_id = orders.id AND event_id = {event_id};
DELETE FROM order_items USING orders WHERE order_id = orders.id AND event_id = {event_id};
DELETE FROM orders WHERE event_id = {event_id};
DELETE FROM users WHERE email LIKE '{prefix}-%';
SET session_replication_role = DEFAULT;
DELETE FROM events WHERE id = {event_id};
"""


async def wait_until_finished(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    while True:
        job = (await client.get(path)).json()
        if job["finished_at"] is not None:
            assert job["status"] == "succeeded", job
            return job
        await asyncio.sleep(0.2)


def seconds(job: dict[str, Any]) -> float:
    started, finished = (datetime.fromisoformat(job[key]) for key in ("started_at", "finished_at"))
    return round((finished - started).total_seconds(), 1)


async def import_seats(client: httpx.AsyncClient) -> float:
    """匯入 100,000 個座位到新的活動，回傳由上傳到完成的秒數。"""
    zones = [{"zone_code": code, "price": 1000} for code in "ABCD"]
    event = (await client.post("/events", json=event_request(zones=zones))).json()
    started = time.perf_counter()
    response = await client.post(
        f"/events/{event['id']}/imports", files={"file": ("seats.csv", SAMPLE.read_bytes())}
    )
    assert response.status_code == 202, response.text
    job = await wait_until_finished(
        client, f"/events/{event['id']}/imports/{response.json()['id']}"
    )
    assert job["imported_count"] == 100_000
    return round(time.perf_counter() - started, 1)


async def export(client: httpx.AsyncClient, path: str, order_count: int) -> dict[str, Any]:
    response = await client.post(path)
    assert response.status_code == 202, response.text
    job_path = f"{path}/{response.json()['id']}"
    while (await client.get(job_path)).json()["processed_rows"] == 0:  # noqa: ASYNC110
        await asyncio.sleep(0.1)
    import_seconds = await import_seats(client)
    still_running = (await client.get(job_path)).json()["finished_at"] is None
    job = await wait_until_finished(client, job_path)
    assert (job["total_rows"], job["processed_rows"]) == (order_count, order_count)
    return {
        "path": job_path,
        "export_seconds": seconds(job),
        "import_seconds_during_export": import_seconds,
        "import_finished_before_export": still_running,
    }


async def download(client: httpx.AsyncClient, path: str, target: Path) -> float:
    started = time.perf_counter()
    received = 0
    async with client.stream("GET", path) as response:
        assert response.status_code == 200
        with target.open("wb") as file:
            async for chunk in response.aiter_bytes():
                received += file.write(chunk)
    assert received == int(response.headers["Content-Length"])
    return round(time.perf_counter() - started, 1)


async def expected_rows(sql: asyncpg.Connection, event_id: int) -> list[asyncpg.Record]:
    """以另一種寫法取得預期的內容，不使用匯出的查詢。"""
    return await sql.fetch(
        """
        SELECT orders.id, user_id, email, orders.status, count(*) AS seats, subtotal, service_fee,
               total,
               string_agg(zone_code || ' 區 ' || row_label || ' 排 ' || seat_number || ' 號', '、'
                          ORDER BY seats.id) AS labels,
               date_trunc('second', orders.created_at AT TIME ZONE 'Asia/Taipei') AS created_at
        FROM orders
        JOIN users ON users.id = user_id
        JOIN order_items ON order_id = orders.id
        JOIN seats ON seats.id = seat_id
        JOIN event_zones ON event_zones.id = zone_id
        WHERE orders.event_id = $1
        GROUP BY orders.id, email ORDER BY orders.id
        """,
        event_id,
    )


def compare(path: Path, expected: list[asyncpg.Record]) -> dict[str, int]:
    """逐列比對，回傳報表的合計。"""
    book = openpyxl.load_workbook(path, read_only=True)
    rows = book["訂單明細"].iter_rows(min_row=2, values_only=True)
    paid: Counter[str] = Counter()
    count = 0
    for row, order in zip(rows, expected, strict=True):
        count += 1
        assert row[:9] == (
            order["id"], order["user_id"], order["email"], STATUS_LABELS[order["status"]],
            order["seats"], order["labels"], order["subtotal"], order["service_fee"],
            order["total"],
        ), (row, order)  # fmt: skip
        assert abs((row[9] - order["created_at"]).total_seconds()) < 1, (row, order)
        if order["status"] == "paid":
            paid.update(seats=order["seats"], subtotal=order["subtotal"], total=order["total"])
    summary = {row[0]: row[1] for row in book["摘要"].iter_rows(values_only=True)}
    assert (summary["已售張數"], summary["票價小計"], summary["銷售總額"]) == (
        paid["seats"], paid["subtotal"], paid["total"],
    )  # fmt: skip
    zones = list(book["區域彙總"].iter_rows(min_row=2, values_only=True))
    assert len(zones) == ZONE_COUNT
    assert (sum(zone[3] for zone in zones), sum(zone[4] for zone in zones)) == (
        paid["seats"], paid["subtotal"],
    )  # fmt: skip
    return {"orders": count, **paid}


async def main(order_count: int) -> None:
    prefix = f"large-{uuid.uuid4().hex[:8]}"
    credentials = {"email": "admin@example.com", "password": os.environ["TEST_ADMIN_PASSWORD"]}
    sql = await asyncpg.connect(os.environ["STACK_DATABASE_URL"])
    async with httpx.AsyncClient(
        base_url=f"{os.environ['STACK_GATEWAY_URL']}/api/v1", trust_env=False, timeout=60
    ) as client:
        assert (await client.post("/auth/login", json=credentials)).status_code == 200
        zones = [{"zone_code": f"Z{n}", "price": 1000 + 333 * n} for n in range(ZONE_COUNT)]
        event = (await client.post("/events", json=event_request(zones=zones))).json()
        names = {"event_id": event["id"], "prefix": prefix}
        try:
            started = time.perf_counter()
            await sql.execute(SEED.format(orders=order_count, buyers=BUYER_COUNT, **names))
            result: dict[str, Any] = {"seed_seconds": round(time.perf_counter() - started, 1)}
            result["import_seconds_alone"] = await import_seats(client)
            result |= await export(client, f"/events/{event['id']}/exports", order_count)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "report.xlsx"
                result["download_seconds"] = await download(
                    client, f"{result.pop('path')}/file", path
                )
                result["file_bytes"] = path.stat().st_size
                started = time.perf_counter()
                result["verified"] = compare(path, await expected_rows(sql, event["id"]))
                result["verify_seconds"] = round(time.perf_counter() - started, 1)
        finally:
            await sql.execute(CLEAN_UP.format(**names))
            await sql.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m tests.large.verify_export")
    parser.add_argument("--orders", type=int, default=500_000)
    asyncio.run(main(parser.parse_args().orders))
