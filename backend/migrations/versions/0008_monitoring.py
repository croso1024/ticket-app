"""每秒指標、告警與付款成功的時間

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 每個 API 程序每秒一列，沒有請求時也寫入，才能分辨「沒有流量」與「沒有資料」
    op.execute("""
        CREATE TABLE metric_seconds (
            -- API 副本的本機時間，供圖表使用
            second           timestamptz NOT NULL,
            instance_id      text NOT NULL,
            request_count    integer NOT NULL,
            error_count      integer NOT NULL,
            -- 各延遲區間的請求數，區間見 app/modules/monitoring/latency.py
            latency_buckets  integer[] NOT NULL,
            connection_count integer NOT NULL,
            -- 寫入時的資料庫時間，供告警使用，不受副本的時鐘影響
            recorded_at      timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (second, instance_id)
        )
    """)
    op.execute("CREATE INDEX metric_seconds_recorded_at_idx ON metric_seconds (recorded_at)")

    # 只在該秒有下單時寫入。沒有外鍵，不阻止刪除活動（E4）
    op.execute("""
        CREATE TABLE order_metric_seconds (
            second            timestamptz NOT NULL,
            instance_id       text NOT NULL,
            event_id          bigint NOT NULL,
            created_count     integer NOT NULL,
            unavailable_count integer NOT NULL,
            recorded_at       timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (second, instance_id, event_id)
        )
    """)
    op.execute("""
        CREATE INDEX order_metric_seconds_recorded_at_idx ON order_metric_seconds (recorded_at)
    """)

    op.execute("""
        CREATE TABLE alerts (
            id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            rule              text NOT NULL
                CONSTRAINT alerts_rule_check CHECK (
                    rule IN ('error_rate', 'latency_p95', 'purchase_failure_rate',
                             'late_payment_rate', 'background_stalled')
                ),
            target            text NOT NULL,
            -- 觸發當時的活動。沒有外鍵，活動刪除後仍保留紀錄
            event_id          bigint,
            event_title       text,
            -- 最近一次觸發的數值與當時的門檻
            value             double precision NOT NULL,
            threshold         double precision NOT NULL,
            started_at        timestamptz NOT NULL,
            last_triggered_at timestamptz NOT NULL,
            resolved_at       timestamptz,
            CONSTRAINT alerts_event_check CHECK ((event_id IS NULL) = (event_title IS NULL))
        )
    """)
    # 同一規則與對象最多一筆進行中的告警（M8）
    op.execute("""
        CREATE UNIQUE INDEX alerts_active_key ON alerts (rule, target) WHERE resolved_at IS NULL
    """)

    # 付款成功的時間，無論是否需要退款（M14）。既有的付款沒有紀錄，因此可為空
    op.execute("""
        ALTER TABLE payments
            ADD COLUMN succeeded_at timestamptz,
            ADD CONSTRAINT payments_succeeded_check CHECK (
                succeeded_at IS NULL OR status IN ('succeeded', 'refund_pending', 'refunded')
            )
    """)
    op.execute("""
        CREATE INDEX payments_succeeded_at_idx ON payments (succeeded_at)
        WHERE succeeded_at IS NOT NULL
    """)


def downgrade() -> None:
    op.execute("DROP INDEX payments_succeeded_at_idx")
    op.execute("ALTER TABLE payments DROP COLUMN succeeded_at")
    op.execute("DROP TABLE alerts")
    op.execute("DROP TABLE order_metric_seconds")
    op.execute("DROP TABLE metric_seconds")
