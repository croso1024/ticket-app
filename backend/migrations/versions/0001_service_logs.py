"""跨服務日誌

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE service_logs (
            id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            logged_at         timestamptz NOT NULL,
            service           text NOT NULL,
            instance_id       text NOT NULL,
            request_id        text,
            parent_request_id text,
            level             text NOT NULL
                CONSTRAINT service_logs_level_check
                CHECK (level IN ('debug', 'info', 'warning', 'error')),
            event             text NOT NULL,
            payload           jsonb NOT NULL DEFAULT '{}'
        )
    """)
    # 依 request_id 查詢一個請求經過的所有服務（M13）
    op.execute("CREATE INDEX service_logs_request_id_idx ON service_logs (request_id)")
    op.execute("""
        CREATE INDEX service_logs_parent_request_id_idx ON service_logs (parent_request_id)
        WHERE parent_request_id IS NOT NULL
    """)


def downgrade() -> None:
    op.execute("DROP TABLE service_logs")
