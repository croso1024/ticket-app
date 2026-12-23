"""活動列表的索引

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 依排序值與編號接續下一頁，不需讀過前面的活動，也不需另外排序
    op.execute("CREATE INDEX events_created_at_idx ON events (created_at, id)")
    op.execute("CREATE INDEX events_sale_starts_at_idx ON events (sale_starts_at, id)")
    # 只列出自己建立的活動，不需讀過其他人的
    op.execute("CREATE INDEX events_created_by_idx ON events (created_by, created_at, id)")


def downgrade() -> None:
    op.execute("DROP INDEX events_created_by_idx")
    op.execute("DROP INDEX events_sale_starts_at_idx")
    op.execute("DROP INDEX events_created_at_idx")
