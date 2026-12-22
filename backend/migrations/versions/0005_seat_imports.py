"""座位匯入：job、檔案內容與錯誤列

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 三張表都隨活動一起刪除（docs/API.md「活動」）
    op.execute("""
        CREATE TABLE import_jobs (
            id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id       bigint NOT NULL REFERENCES events (id) ON DELETE CASCADE,
            file_name      text NOT NULL,
            file_format    text NOT NULL
                CONSTRAINT import_jobs_file_format_check CHECK (file_format IN ('csv', 'json')),
            content_hash   bytea NOT NULL
                CONSTRAINT import_jobs_content_hash_check CHECK (octet_length(content_hash) = 32),
            mode           text NOT NULL
                CONSTRAINT import_jobs_mode_check
                CHECK (mode IN ('all_or_nothing', 'skip_invalid')),
            status         text NOT NULL DEFAULT 'pending'
                CONSTRAINT import_jobs_status_check
                CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
            phase          text
                CONSTRAINT import_jobs_phase_check CHECK (phase IN ('validating', 'writing')),
            total_rows     integer,
            processed_rows integer NOT NULL DEFAULT 0,
            imported_count integer NOT NULL DEFAULT 0,
            error_count    integer NOT NULL DEFAULT 0,
            failure_reason text
                CONSTRAINT import_jobs_failure_reason_check CHECK (
                    failure_reason IN
                        ('invalid_file', 'too_many_rows', 'invalid_rows', 'internal_error')
                ),
            -- 開始執行的次數，包含中途被終止的
            attempts       integer NOT NULL DEFAULT 0,
            -- 上傳檔案的請求，背景工作沿用（M13）
            request_id     text NOT NULL,
            created_at     timestamptz NOT NULL DEFAULT now(),
            started_at     timestamptz,
            finished_at    timestamptz,
            CONSTRAINT import_jobs_running_check
                CHECK ((status = 'running') = (phase IS NOT NULL)),
            CONSTRAINT import_jobs_failed_check
                CHECK ((status = 'failed') = (failure_reason IS NOT NULL)),
            CONSTRAINT import_jobs_finished_check
                CHECK ((status IN ('succeeded', 'failed')) = (finished_at IS NOT NULL))
        )
    """)
    # 同一活動一次只能有一個匯入（I6）。發布前也以此確認（I1）
    op.execute("""
        CREATE UNIQUE INDEX import_jobs_active_key ON import_jobs (event_id)
        WHERE status IN ('pending', 'running')
    """)
    # 相同的檔案不重複匯入（I3、I4）。因系統錯誤而失敗的除外，否則相同的檔案無法再匯入（I15）
    op.execute("""
        CREATE UNIQUE INDEX import_jobs_content_key
        ON import_jobs (event_id, content_hash, file_format, mode)
        WHERE failure_reason IS DISTINCT FROM 'internal_error'
    """)
    op.execute("CREATE INDEX import_jobs_event_id_idx ON import_jobs (event_id, id)")
    # 背景工作的輪詢
    op.execute("""
        CREATE INDEX import_jobs_unfinished_idx ON import_jobs (id)
        WHERE status IN ('pending', 'running')
    """)

    # 分段保存，上傳時不需將整個檔案載入記憶體。job 結束後刪除
    op.execute("""
        CREATE TABLE import_chunks (
            job_id bigint NOT NULL REFERENCES import_jobs (id) ON DELETE CASCADE,
            seq    integer NOT NULL,
            data   bytea NOT NULL,
            PRIMARY KEY (job_id, seq)
        )
    """)
    # 內容很快就會刪除，不值得花時間壓縮
    op.execute("ALTER TABLE import_chunks ALTER COLUMN data SET STORAGE EXTERNAL")

    op.execute("""
        CREATE TABLE import_errors (
            job_id     bigint NOT NULL REFERENCES import_jobs (id) ON DELETE CASCADE,
            row_number integer NOT NULL,
            reason     text NOT NULL,
            message    text NOT NULL,
            -- 一列只記錄一個錯誤
            PRIMARY KEY (job_id, row_number)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE import_errors")
    op.execute("DROP TABLE import_chunks")
    op.execute("DROP TABLE import_jobs")
