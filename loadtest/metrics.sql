-- 一輪壓測結束後，由資料庫取得 k6 看不到的結果。由 run.sh 執行，也可單獨使用：
--
--   docker compose -f compose.loadtest.yaml exec -T postgres \
--     psql -U ticket_app -d ticket_app -v event_id=1 -v since='2026-12-23 22:00+08' < loadtest/metrics.sql
--
-- event_id 為 prepare 輸出的活動編號，since 為這一輪開始的時間。
\set ON_ERROR_STOP on
\pset footer off

\echo '== 訂單的狀態'
SELECT status, count(*) FROM orders WHERE event_id = :event_id GROUP BY status ORDER BY status;

\echo '== 座位的狀態'
SELECT status, count(*) FROM seats WHERE event_id = :event_id GROUP BY status ORDER BY status;

\echo '== 付款太晚的比率（M14），以及由送出付款到得知成功的秒數（設定的延遲為 0.5～2 秒）'
SELECT count(*) AS succeeded,
       count(*) FILTER (WHERE orders.status = 'expired') AS late,
       round(100.0 * count(*) FILTER (WHERE orders.status = 'expired') / nullif(count(*), 0), 2)
           AS late_percent,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY seconds)::numeric, 2) AS p50,
       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY seconds)::numeric, 2) AS p95,
       round(max(seconds)::numeric, 2) AS max
FROM payments
JOIN orders ON orders.id = payments.order_id
CROSS JOIN LATERAL (SELECT extract(epoch FROM succeeded_at - payments.created_at) AS seconds) AS spent
WHERE orders.event_id = :event_id AND succeeded_at IS NOT NULL;

\echo '== 告警。預設的 4 個 API 副本不應出現（M3）'
SELECT rule, target, round(value::numeric, 4) AS value, threshold,
       started_at::timestamptz(0), resolved_at::timestamptz(0)
FROM alerts WHERE last_triggered_at >= :'since' ORDER BY id;

\echo '== 警告與錯誤的日誌'
SELECT service, level, event, count(*) FROM service_logs
WHERE logged_at >= :'since' AND level IN ('warning', 'error')
GROUP BY service, level, event ORDER BY count(*) DESC;

\echo '== API 記錄的請求，每 10 秒。包含付款回呼與重新送出的請求，因此多於 k6 的數字'
SELECT to_timestamp(floor(extract(epoch FROM second) / 10) * 10)::time AS started,
       round(sum(request_count) / 10.0) AS rps, sum(error_count) AS errors,
       count(DISTINCT instance_id) AS replicas
FROM metric_seconds WHERE second >= :'since'
GROUP BY started HAVING sum(request_count) > 0 ORDER BY min(second);
