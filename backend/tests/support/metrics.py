"""讀取已寫入的每秒指標。"""

from dataclasses import dataclass

import asyncpg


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
