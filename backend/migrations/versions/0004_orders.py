"""訂單、限購、付款、冪等與座位事件

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # events 的外鍵不使用 ON DELETE CASCADE，才能阻止刪除有訂單的活動（E4）
    op.execute("""
        CREATE TABLE orders (
            id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id        bigint NOT NULL REFERENCES events (id),
            user_id         bigint NOT NULL REFERENCES users (id),
            status          text NOT NULL DEFAULT 'pending_payment'
                CONSTRAINT orders_status_check CHECK (
                    status IN
                        ('pending_payment', 'payment_processing', 'paid', 'cancelled', 'expired')
                ),
            subtotal        integer NOT NULL
                CONSTRAINT orders_subtotal_check CHECK (subtotal >= 0),
            service_fee     integer NOT NULL
                CONSTRAINT orders_service_fee_check CHECK (service_fee >= 0),
            total           integer NOT NULL
                CONSTRAINT orders_total_check CHECK (total = subtotal + service_fee),
            hold_expires_at timestamptz NOT NULL,
            -- 建立訂單的請求，背景工作處理此訂單時沿用（M13）
            request_id      text NOT NULL,
            created_at      timestamptz NOT NULL
        )
    """)
    # 自己的訂單，以及下單時尋找同一位使用者的逾時訂單
    op.execute("CREATE INDEX orders_user_id_idx ON orders (user_id, id)")
    op.execute("CREATE INDEX orders_event_id_idx ON orders (event_id, id)")
    op.execute("""
        CREATE INDEX orders_hold_expires_at_idx ON orders (hold_expires_at)
        WHERE status IN ('pending_payment', 'payment_processing')
    """)

    op.execute("""
        CREATE TABLE order_items (
            order_id bigint NOT NULL REFERENCES orders (id),
            seat_id  bigint NOT NULL REFERENCES seats (id),
            -- 下單當時的票價。取消或逾時後仍保留明細
            price    integer NOT NULL
                CONSTRAINT order_items_price_check CHECK (price >= 0),
            PRIMARY KEY (order_id, seat_id)
        )
    """)
    # 刪除活動時會逐一檢查每個座位是否被參照，沒有索引就必須每次讀完整張表
    op.execute("CREATE INDEX order_items_seat_id_idx ON order_items (seat_id)")

    op.execute("""
        ALTER TABLE seats ADD CONSTRAINT seats_order_id_fkey
            FOREIGN KEY (order_id) REFERENCES orders (id)
    """)
    # 配位只讀取可購買的座位，售完後不需讀過已售出的座位。使用 id + 0 而不是 id 的理由見
    # app/modules/orders/seats.py 的 PICK_IN_ZONE
    op.execute("""
        CREATE INDEX seats_available_idx ON seats (zone_id, (id + 0)) WHERE status = 'available'
    """)

    op.execute("""
        CREATE TABLE purchase_quotas (
            user_id    bigint NOT NULL REFERENCES users (id),
            event_id   bigint NOT NULL REFERENCES events (id),
            seat_count integer NOT NULL
                CONSTRAINT purchase_quotas_seat_count_check CHECK (seat_count BETWEEN 0 AND 4),
            PRIMARY KEY (user_id, event_id)
        )
    """)

    op.execute("""
        CREATE TABLE payments (
            id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            order_id            bigint NOT NULL REFERENCES orders (id),
            amount              integer NOT NULL
                CONSTRAINT payments_amount_check CHECK (amount >= 0),
            status              text NOT NULL DEFAULT 'processing'
                CONSTRAINT payments_status_check CHECK (
                    status IN ('processing', 'succeeded', 'failed', 'refund_pending', 'refunded')
                ),
            -- 付款請求的編號，金流服務與背景工作都沿用（M13）
            request_id          text NOT NULL,
            created_at          timestamptz NOT NULL DEFAULT now(),
            -- 背景工作下次查詢或退款的時間
            next_attempt_at     timestamptz,
            refund_requested_at timestamptz,
            refund_attempts     integer NOT NULL DEFAULT 0,
            CONSTRAINT payments_next_attempt_check CHECK (
                (status IN ('processing', 'refund_pending')) = (next_attempt_at IS NOT NULL)
            ),
            CONSTRAINT payments_refund_check CHECK (
                (status IN ('refund_pending', 'refunded')) = (refund_requested_at IS NOT NULL)
            )
        )
    """)
    # 一筆訂單同時最多一筆處理中或成功的付款
    op.execute("""
        CREATE UNIQUE INDEX payments_active_key ON payments (order_id)
        WHERE status IN ('processing', 'succeeded')
    """)
    op.execute("CREATE INDEX payments_order_id_idx ON payments (order_id, id)")
    op.execute("""
        CREATE INDEX payments_next_attempt_at_idx ON payments (status, next_attempt_at)
        WHERE next_attempt_at IS NOT NULL
    """)

    op.execute("""
        CREATE TABLE idempotency_keys (
            user_id      bigint NOT NULL REFERENCES users (id),
            key          text NOT NULL,
            content_hash bytea NOT NULL
                CONSTRAINT idempotency_keys_content_hash_check
                CHECK (octet_length(content_hash) = 32),
            order_id     bigint REFERENCES orders (id)
                CONSTRAINT idempotency_keys_order_id_key UNIQUE,
            error_code   text,
            -- 成功時為訂單，失敗時為錯誤的 details（B17）
            response     jsonb NOT NULL,
            created_at   timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, key),
            CONSTRAINT idempotency_keys_result_check
                CHECK ((order_id IS NULL) <> (error_code IS NULL))
        )
    """)

    # 沒有外鍵：內容只由座位的變更產生（app/modules/orders/seats.py），且有訂單的活動不可刪除。
    # 外鍵會讓每次釋放座位都鎖定同一列活動
    op.execute("""
        CREATE TABLE seat_events (
            id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id     bigint NOT NULL,
            -- 同一活動內連續的序號，由背景工作於提交後補上
            seq          bigint,
            seat_id      bigint NOT NULL,
            status       text NOT NULL,
            seat_version integer NOT NULL,
            created_at   timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT seat_events_event_id_seq_key UNIQUE (event_id, seq)
        )
    """)
    op.execute("""
        CREATE INDEX seat_events_unnumbered_idx ON seat_events (event_id, id) WHERE seq IS NULL
    """)


def downgrade() -> None:
    op.execute("DROP TABLE seat_events")
    op.execute("DROP TABLE idempotency_keys")
    op.execute("DROP TABLE payments")
    op.execute("DROP TABLE purchase_quotas")
    op.execute("DROP INDEX seats_available_idx")
    op.execute("ALTER TABLE seats DROP CONSTRAINT seats_order_id_fkey")
    op.execute("DROP TABLE order_items")
    op.execute("DROP TABLE orders")
