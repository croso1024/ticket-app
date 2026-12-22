"""Alembic 的執行環境。連線由 app.setup.migrations 提供，不從 alembic.ini 讀取。"""

from alembic import context

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("請使用 python -m app.setup 執行 migration")

context.configure(connection=connection, target_metadata=None)
with context.begin_transaction():
    context.run_migrations()
