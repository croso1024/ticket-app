"""報表匯出：job 與檔案內容

Revision ID: 0007
Revises: 0005
"""

from alembic import op

revision = "0007"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 兩張表都隨活動一起刪除。只有沒有訂單的活動可以刪除（E4）
    op.execute("""
        CREATE TABLE export_jobs (
            id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id       bigint NOT NULL REFERENCES events (id) ON DELETE CASCADE,
            created_by     bigint NOT NULL REFERENCES users (id),
            timezone       text NOT NULL,
            status         text NOT NULL DEFAULT 'pending'
                CONSTRAINT export_jobs_status_check
                CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
            total_rows     integer,
            processed_rows integer NOT NULL DEFAULT 0,
            failure_reason text
                CONSTRAINT export_jobs_failure_reason_check
                CHECK (failure_reason IN ('internal_error')),
            -- 開始執行的次數，包含中途被終止的
            attempts       integer NOT NULL DEFAULT 0,
            -- 單位為 byte。檔案清除後為空
            file_size      bigint,
            -- 建立匯出的請求，背景工作沿用（M13）
            request_id     text NOT NULL,
            created_at     timestamptz NOT NULL DEFAULT now(),
            started_at     timestamptz,
            finished_at    timestamptz,
            expires_at     timestamptz,
            CONSTRAINT export_jobs_failed_check
                CHECK ((status = 'failed') = (failure_reason IS NOT NULL)),
            CONSTRAINT export_jobs_finished_check
                CHECK ((status IN ('succeeded', 'failed')) = (finished_at IS NOT NULL)),
            CONSTRAINT export_jobs_expires_check
                CHECK ((status = 'succeeded') = (expires_at IS NOT NULL)),
            CONSTRAINT export_jobs_file_check
                CHECK (file_size IS NULL OR status = 'succeeded')
        )
    """)
    # 同一人重複建立時沿用未完成的 job（P6）
    op.execute("""
        CREATE UNIQUE INDEX export_jobs_active_key ON export_jobs (event_id, created_by, timezone)
        WHERE status IN ('pending', 'running')
    """)
    op.execute("CREATE INDEX export_jobs_event_id_idx ON export_jobs (event_id, id)")
    # 背景工作的輪詢
    op.execute("""
        CREATE INDEX export_jobs_unfinished_idx ON export_jobs (id)
        WHERE status IN ('pending', 'running')
    """)
    # 清除過期的檔案
    op.execute("""
        CREATE INDEX export_jobs_expires_at_idx ON export_jobs (expires_at)
        WHERE file_size IS NOT NULL
    """)

    # 分段保存，產生與下載時都不需將整個檔案載入記憶體
    op.execute("""
        CREATE TABLE export_chunks (
            job_id bigint NOT NULL REFERENCES export_jobs (id) ON DELETE CASCADE,
            seq    integer NOT NULL,
            data   bytea NOT NULL,
            PRIMARY KEY (job_id, seq)
        )
    """)
    # xlsx 已經壓縮過
    op.execute("ALTER TABLE export_chunks ALTER COLUMN data SET STORAGE EXTERNAL")


def downgrade() -> None:
    op.execute("DROP TABLE export_chunks")
    op.execute("DROP TABLE export_jobs")
