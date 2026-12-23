# 模擬金流服務

接受付款請求，延遲後以簽章回呼通知結果，並提供查詢與退款。不保存付款紀錄。

介面、計算方式與環境變數的定義見 [DESIGN.md](../DESIGN.md)「模擬金流」，簽章見 [docs/API.md](../docs/API.md) 第四節。

## 程式結構

| 檔案 | 內容 |
|---|---|
| `app/__main__.py` | 啟動點，檢查環境變數後在 port 8000 提供服務 |
| `app/config.py` | 讀取與檢查環境變數 |
| `app/main.py` | 四支端點與存取日誌 |
| `app/callbacks.py` | 背景回呼：延遲、重複、遺失、同時送出的上限 |
| `app/outcome.py` | 付款結果的唯一計算函式 |
| `app/signature.py` | 回呼簽章 |
| `app/logs.py` | JSON 日誌與批次寫入 `service_logs` |

## 執行

一般隨整組服務啟動，見根目錄的 [README.md](../README.md)。單獨執行時，以下的指令都在 `payment-service` 資料夾執行。`PAYMENT_CALLBACK_URL` 與 `PAYMENT_CALLBACK_SECRET` 為必填，其餘見根目錄的 `.env.example`。

```bash
docker build -t ticket-payment-service .
docker run --rm -p 8000:8000 \
  -e PAYMENT_CALLBACK_URL=http://host.docker.internal:9000/callback \
  -e PAYMENT_CALLBACK_SECRET=dev-secret \
  ticket-payment-service
```

## 測試

需要 Python 3.13，不需要資料庫。

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

## 日誌

每筆日誌以一行 JSON 輸出，欄位與 `service_logs` 相同。健康檢查不記錄。

| `event` | 時機 |
|---|---|
| `http_request` | 每個請求結束時 |
| `payment_accepted`、`payment_queried`、`refund_completed`、`refund_failed` | 各端點的處理結果 |
| `callback_sent`、`callback_failed`、`callback_lost`、`callback_error` | 回呼已送達、失敗或逾時、模擬遺失、非預期的錯誤 |
| `callbacks_abandoned` | 停止服務時放棄的回呼筆數，由平台主動查詢補上 |
| `log_database_unavailable`、`log_records_dropped`、`log_flush_timed_out` | 日誌無法寫入資料庫，以及捨棄的筆數 |
| `service_started`、`service_stopped`、`library_log` | 啟動、停止，以及套件的警告與錯誤 |

## 固定的上限

不是環境變數，需要時修改程式中的常數。

| 項目 | 值 | 位置 |
|---|---|---|
| 同時送出的回呼 | 100 | `app/callbacks.py` |
| 保留的閒置連線 | 20 | `app/callbacks.py` |
| 回呼逾時 | 5 秒 | `app/callbacks.py` |
| 日誌緩衝 | 10,000 筆，滿了即捨棄新的日誌 | `app/logs.py` |
| 日誌寫入 | 每秒或每滿 500 筆 | `app/logs.py` |
