"""背景工作停滯的告警使用的索引

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

# 每個 API 副本每秒查詢一次，不可讀過已結束的付款或 job（M11）
INDEXES = {
    "payments_processing_idx": "payments (created_at) WHERE status = 'processing'",
    "payments_refund_pending_idx": (
        "payments (refund_requested_at) WHERE status = 'refund_pending'"
    ),
    "import_jobs_finished_at_idx": "import_jobs (finished_at) WHERE finished_at IS NOT NULL",
    "export_jobs_finished_at_idx": "export_jobs (finished_at) WHERE finished_at IS NOT NULL",
}


def upgrade() -> None:
    for name, definition in INDEXES.items():
        op.execute(f"CREATE INDEX {name} ON {definition}")


def downgrade() -> None:
    for name in reversed(INDEXES):
        op.execute(f"DROP INDEX {name}")
