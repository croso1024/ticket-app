"""寫入與讀取每秒指標。"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from app.modules.monitoring.latency import BUCKET_COUNT, bucket_index


@dataclass(frozen=True)
class Totals:
    requests: int
    errors: int
    with_latency: int


async def read_totals(sql: asyncpg.Connection) -> Totals:
    """所有副本與秒數的合計。"""
    row = await sql.fetchrow("""
        SELECT coalesce(sum(request_count), 0) AS requests,
               coalesce(sum(error_count), 0) AS errors,
               coalesce(sum((SELECT sum(count) FROM unnest(latency_buckets) AS count)), 0)
                   AS with_latency
        FROM metric_seconds
    """)
    return Totals(**row)


async def read_order_counts(sql: asyncpg.Connection) -> dict[int, tuple[int, int]]:
    """各活動的下單成功與座位已被搶走的次數。"""
    rows = await sql.fetch("""
        SELECT event_id, sum(created_count) AS created, sum(unavailable_count) AS unavailable
        FROM order_metric_seconds GROUP BY event_id
    """)
    return {row["event_id"]: (row["created"], row["unavailable"]) for row in rows}


async def add_second(
    sql: asyncpg.Connection,
    second: datetime,
    *,
    instance: str = "a",
    durations: Sequence[float] = (),
    errors: int = 0,
    connections: int = 0,
    recorded_at: datetime | None = None,
) -> None:
    """直接寫入某個副本在 `second` 這一秒的指標，每個 `durations` 為一個請求。

    `recorded_at` 為寫入時的資料庫時間，沒有指定時為現在。
    """
    buckets = [0] * BUCKET_COUNT
    for duration in durations:
        buckets[bucket_index(duration)] += 1
    await sql.execute(
        """
        INSERT INTO metric_seconds (second, instance_id, request_count, error_count,
                                    latency_buckets, connection_count, recorded_at)
        VALUES ($1, $2, $3, $4, $5, $6, coalesce($7, now()))
        """,
        second,
        instance,
        len(durations),
        errors,
        buckets,
        connections,
        recorded_at,
    )


async def add_orders(
    sql: asyncpg.Connection,
    second: datetime,
    *,
    event_id: int = 1,
    instance: str = "a",
    created: int = 0,
    unavailable: int = 0,
    recorded_at: datetime | None = None,
) -> None:
    await sql.execute(
        """
        INSERT INTO order_metric_seconds (second, instance_id, event_id, created_count,
                                          unavailable_count, recorded_at)
        VALUES ($1, $2, $3, $4, $5, coalesce($6, now()))
        """,
        second,
        instance,
        event_id,
        created,
        unavailable,
        recorded_at,
    )
