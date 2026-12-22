"""帳號與登入憑證

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE users (
            id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            -- 一律以小寫保存，讓唯一限制不受大小寫影響
            email         text NOT NULL
                CONSTRAINT users_email_key UNIQUE
                CONSTRAINT users_email_lowercase_check CHECK (email = lower(email)),
            password_hash text NOT NULL,
            role          text NOT NULL
                CONSTRAINT users_role_check CHECK (role IN ('admin', 'user', 'viewer')),
            is_active     boolean NOT NULL DEFAULT true,
            created_at    timestamptz NOT NULL DEFAULT now()
        )
    """)
    # 主鍵即為每個請求查詢憑證時使用的索引
    op.execute("""
        CREATE TABLE sessions (
            token_hash bytea PRIMARY KEY
                CONSTRAINT sessions_token_hash_check CHECK (octet_length(token_hash) = 32),
            user_id    bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL
        )
    """)
    # 停用或修改角色時，刪除該使用者的所有憑證
    op.execute("CREATE INDEX sessions_user_id_idx ON sessions (user_id)")


def downgrade() -> None:
    op.execute("DROP TABLE sessions")
    op.execute("DROP TABLE users")
