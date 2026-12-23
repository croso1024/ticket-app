"""組合 API 與 worker 共用的元件。"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from app.core import checkpoints
from app.core.config import Settings
from app.core.database import Database
from app.core.logs import PostgresLogWriter, ServiceLogger, ServiceLogHandler, ServiceName
from app.modules.monitoring.collector import MetricsCollector
from app.modules.payments.gateway import (
    HttpPaymentGateway,
    PaymentGateway,
    create_payment_http_client,
)


@dataclass(frozen=True, slots=True)
class Runtime:
    settings: Settings
    db: Database
    logs: ServiceLogger
    payments: PaymentGateway
    # 只由 API 寫入資料庫
    metrics: MetricsCollector


@asynccontextmanager
async def create_runtime(settings: Settings, service: ServiceName) -> AsyncIterator[Runtime]:
    checkpoints.kill_at(settings.checkpoint_kill_at)
    database_url = settings.database_url.get_secret_value()
    logs = ServiceLogger(service, PostgresLogWriter(database_url))
    db = Database(
        database_url,
        application_name=service,
        pool_size=settings.db_pool_size,
        pool_timeout=settings.db_pool_timeout_seconds,
    )
    client = create_payment_http_client(
        settings.payment_service_url, timeout_seconds=settings.payment_service_timeout_seconds
    )
    logs.start()
    logs.info("service_started")
    try:
        payments = HttpPaymentGateway(
            client, logs, timeout_seconds=settings.payment_service_timeout_seconds
        )
        yield Runtime(settings, db, logs, payments, MetricsCollector())
    finally:
        await client.aclose()
        await db.close()
        logs.info("service_stopped")
        await logs.close()


def capture_library_logs(logs: ServiceLogger) -> None:
    """套件的警告與錯誤也輸出為相同格式。每個程序啟動時呼叫一次。"""
    logging.basicConfig(level=logging.WARNING, handlers=[ServiceLogHandler(logs)], force=True)
