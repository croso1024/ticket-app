"""活動、區域與座位

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 不限制 sale_starts_at < sale_ends_at：尚未開賣的活動也可提前結束售票（E3），此時結束早於開始
    op.execute("""
        CREATE TABLE events (
            id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            created_by     bigint NOT NULL REFERENCES users (id),
            title          text NOT NULL,
            description    text NOT NULL,
            category       text NOT NULL,
            venue          text NOT NULL,
            status         text NOT NULL DEFAULT 'draft'
                CONSTRAINT events_status_check CHECK (status IN ('draft', 'published')),
            sale_starts_at timestamptz NOT NULL,
            sale_ends_at   timestamptz NOT NULL,
            version        integer NOT NULL DEFAULT 1,
            created_at     timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE event_zones (
            id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id  bigint NOT NULL REFERENCES events (id) ON DELETE CASCADE,
            zone_code text NOT NULL,
            price     integer NOT NULL
                CONSTRAINT event_zones_price_check CHECK (price >= 0),
            CONSTRAINT event_zones_event_id_zone_code_key UNIQUE (event_id, zone_code),
            -- 供 seats 的複合外鍵參照
            CONSTRAINT event_zones_id_event_id_key UNIQUE (id, event_id)
        )
    """)
    # order_id 的外鍵須等第 4 項建立 orders 後補上（docs/PLAN.md）
    op.execute("""
        CREATE TABLE seats (
            id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id    bigint NOT NULL,
            zone_id     bigint NOT NULL,
            row_label   text NOT NULL,
            seat_number integer NOT NULL
                CONSTRAINT seats_seat_number_check CHECK (seat_number > 0),
            status      text NOT NULL DEFAULT 'available'
                CONSTRAINT seats_status_check CHECK (status IN ('available', 'held', 'sold')),
            order_id    bigint,
            version     integer NOT NULL DEFAULT 1,
            CONSTRAINT seats_position_key UNIQUE (zone_id, row_label, seat_number),
            -- 可購買的座位沒有訂單，鎖定或售出的座位一定有訂單
            CONSTRAINT seats_order_check CHECK ((status = 'available') = (order_id IS NULL)),
            -- 座位的活動必須與其區域的活動相同
            CONSTRAINT seats_zone_fkey FOREIGN KEY (zone_id, event_id)
                REFERENCES event_zones (id, event_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX seats_event_id_idx ON seats (event_id)")


def downgrade() -> None:
    op.execute("DROP TABLE seats")
    op.execute("DROP TABLE event_zones")
    op.execute("DROP TABLE events")
