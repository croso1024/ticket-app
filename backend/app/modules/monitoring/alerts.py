"""告警的紀錄：每個 API 副本每秒檢查所有規則（M10），由資料庫合併為同一筆（M8）。"""

import json
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.pagination import decode_cursor, encode_cursor
from app.core.config import ApiSettings
from app.core.database import Database, query_deadline
from app.core.errors import field_error
from app.modules.monitoring.models import Alert, AlertList, AlertStatus
from app.modules.monitoring.rules import Firing, Rule, create_rules
from app.modules.monitoring.writer import QUERY_TIMEOUT_SECONDS
from app.runtime import Runtime
from app.worker.runner import WorkerTask, process_each

TASK_NAME = "check_alerts"
CHECK_INTERVAL_SECONDS = 1.0

# 依固定的順序寫入，多個副本同時檢查時不會互相等待。xmax 為 0 代表新增，而不是更新既有的一筆
SAVE_FIRINGS = """
    INSERT INTO alerts (rule, target, event_id, event_title, value, threshold,
                        started_at, last_triggered_at)
    SELECT :rule, target, event_id, event_title, value, coalesce(threshold, :threshold),
           now(), now()
    FROM jsonb_to_recordset(CAST(:firings AS jsonb)) AS item (
        target text, event_id bigint, event_title text, value double precision,
        threshold double precision
    )
    ORDER BY target
    ON CONFLICT (rule, target) WHERE resolved_at IS NULL DO UPDATE
    SET last_triggered_at = EXCLUDED.last_triggered_at, value = EXCLUDED.value,
        threshold = EXCLUDED.threshold
    RETURNING id, target, value, threshold, xmax = 0 AS is_new
"""
# 其他副本正在更新的告警代表仍在觸發，略過即可
RESOLVE = """
    WITH stale AS (
        SELECT id FROM alerts
        WHERE rule = :rule AND resolved_at IS NULL
          AND last_triggered_at < now() - make_interval(secs => :resolve_after)
        FOR UPDATE SKIP LOCKED
    )
    UPDATE alerts SET resolved_at = now()
    FROM stale WHERE alerts.id = stale.id
    RETURNING alerts.id, alerts.target
"""


class AlertChecker:
    def __init__(self, db: Database, settings: ApiSettings) -> None:
        """`db` 為監控專用的連線，避免搶票的尖峰時無法檢查。"""
        self._db = db
        self._rules = create_rules(settings)
        self._resolve_after = settings.alert_resolve_after_seconds

    def tasks(self) -> Sequence[WorkerTask]:
        return (WorkerTask(TASK_NAME, CHECK_INTERVAL_SECONDS, self.check),)

    async def check(self, runtime: Runtime) -> bool:
        """檢查所有規則一次。一條規則失敗時，不影響其他規則，也不會結束該規則的告警。"""
        # 只有一條連線，因此逐一執行
        await process_each(runtime, TASK_NAME, self._rules, self._check_rule, concurrency=1)
        return False

    async def _check_rule(self, runtime: Runtime, rule: Rule) -> None:
        async with query_deadline(QUERY_TIMEOUT_SECONDS), self._db.autocommit() as connection:
            firings = await rule.find(connection)
            # 先更新再結束，仍在觸發的告警才不會因為暫時無法檢查而中斷
            if firings:
                await _save(runtime, connection, rule, firings)
            await self._resolve(runtime, connection, rule)

    async def _resolve(self, runtime: Runtime, connection: AsyncConnection, rule: Rule) -> None:
        result = await connection.execute(
            text(RESOLVE), {"rule": rule.name, "resolve_after": self._resolve_after}
        )
        for alert in result:
            runtime.logs.info(
                "alert_resolved", alert_id=alert.id, rule=rule.name, target=alert.target
            )


async def _save(
    runtime: Runtime, connection: AsyncConnection, rule: Rule, firings: Sequence[Firing]
) -> None:
    result = await connection.execute(
        text(SAVE_FIRINGS),
        {
            "rule": rule.name,
            "threshold": rule.threshold,
            "firings": json.dumps([asdict(firing) for firing in firings]),
        },
    )
    for alert in result:
        if alert.is_new:
            runtime.logs.warning(
                "alert_started",
                alert_id=alert.id,
                rule=rule.name,
                target=alert.target,
                value=alert.value,
                threshold=alert.threshold,
            )


async def list_alerts(
    db: Database, *, status: AlertStatus | None, limit: int, cursor: str | None
) -> AlertList:
    """由新到舊。"""
    filters = {"status": status}
    query, parameters = build_list_query(
        status=status,
        # 多讀一筆，用來判斷是否還有下一頁
        limit=limit + 1,
        before_id=_last_id(decode_cursor(cursor, filters)) if cursor is not None else None,
    )
    async with query_deadline(QUERY_TIMEOUT_SECONDS), db.autocommit() as connection:
        result = await connection.execute(text(query), parameters)
        alerts = [Alert.model_validate(dict(row)) for row in result.mappings()]
    has_more = len(alerts) > limit
    alerts = alerts[:limit]
    return AlertList(
        items=alerts,
        next_cursor=encode_cursor([alerts[-1].id], filters) if has_more else None,
    )


def build_list_query(
    *, status: AlertStatus | None, limit: int, before_id: int | None
) -> tuple[str, dict[str, Any]]:
    conditions: list[str] = []
    parameters: dict[str, Any] = {"limit": limit}
    match status:
        case "active":
            conditions.append("resolved_at IS NULL")
        case "resolved":
            conditions.append("resolved_at IS NOT NULL")
    if before_id is not None:
        conditions.append("id < :before_id")
        parameters["before_id"] = before_id
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    query = f"""
        SELECT id, rule, target, value, threshold, started_at, last_triggered_at, resolved_at,
               CASE WHEN event_id IS NOT NULL
                   THEN json_build_object('id', event_id, 'title', event_title)
               END AS event
        FROM alerts {where} ORDER BY id DESC LIMIT :limit
    """
    return query, parameters


def _last_id(position: list[Any]) -> int:
    match position:
        case [int(alert_id)] if 0 < alert_id < 2**63:
            return alert_id
    raise field_error("cursor", "不是有效的 cursor")
