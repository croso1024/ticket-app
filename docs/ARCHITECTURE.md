# 系統架構

狀態機、選型、資料模型與共用介面見 [DESIGN.md](../DESIGN.md) 第二節。

## 元件與資料流

```mermaid
flowchart TB
    Browser["Web UI（React）<br/>搶票 / 監控後台"]
    Gateway["Gateway（Nginx）<br/>統一入口、分流"]
    API["API Service x N<br/>FastAPI"]
    Worker["Workers<br/>短週期 / 批次"]
    Payment["Mock Payment<br/>模擬金流"]
    DB[("PostgreSQL<br/>唯一真實來源")]

    Browser -->|HTTP / 即時連線| Gateway
    Gateway --> API
    API -->|交易、定時讀取座位事件、寫入日誌與指標、檢查告警| DB
    API -->|建立付款| Payment
    Payment -->|付款結果回呼| Gateway
    Worker -->|查詢付款結果、退款| Payment
    Worker -->|匯入、匯出、逾時釋放、事件編號、寫入日誌| DB
    Payment -->|寫入日誌| DB
```

## 元件職責

| 元件 | 職責 | 故障時的影響 |
|---|---|---|
| Web UI | 即時座位圖、購票流程、監控與管理頁 | 不影響資料正確性 |
| Gateway | 統一入口、分流到多個 API 副本、產生 `request_id` | 無法使用服務，資料不受影響 |
| API Service | 驗證、授權、業務規則、交易、維持即時連線、讀取並推送座位事件、量測並寫入存取日誌與每秒指標、檢查告警規則 | 其他副本接手 |
| Database | 訂單、座位、額度、job、日誌、指標 | 停止交易 |
| Workers | 兩種，各自獨立執行。**短週期**：逾時釋放、付款結果查詢、退款、座位事件編號。**批次**：匯入、報表匯出 | 短週期停止：工作延後、座位圖暫停更新。批次停止：匯入與匯出延後。兩者重啟後接續，售票不受影響。由 API 發出告警，程序結束時由 Docker 自動重啟 |
| Mock Payment | 獨立服務，以非同步回呼通知結果，並提供查詢與退款端點；可模擬延遲、重複、遺失與失敗；不保存付款紀錄，只將自己的日誌寫入資料庫 | 付款中的訂單最後逾時；恢復後由背景工作查詢結果並補退款 |

另有一次性的初始化程序，負責建立資料表與三種角色的測試帳號。

## 架構原則

1. **正確性只依賴 Database。** API 與 worker 的記憶體內容全部遺失時，系統仍須正確。
2. **API Service 不保存狀態**，任何請求都可由任何副本處理。
3. **背景工作可重複執行**，中途被終止後能由其他 worker 接手。
4. **狀態變更與待發送事件在同一個 transaction 寫入**，避免資料已改但通知遺失。

## 擴充點

以下項目事後補上的成本很高，因此一開始就納入設計：

| 擴充點 | 用途與可擴充的方向 |
|---|---|
| 事件帶有同一活動內遞增的序號 | 漏事件偵測、更細緻的即時座位圖 |
| `request_id` 貫穿 API、worker 與金流服務 | 跨服務日誌查詢、完整的日誌平台 |
| 延遲以可合併的分佈保存，而非只存 p95 | 多副本聚合、不同時間窗口的圖表 |
| 端點以宣告方式標示授權規則 | 自動化授權矩陣測試、新增角色 |
| 告警規則與指標收集分離 | 新增告警規則 |
| 配位邏輯集中在單一位置 | 連號座位等配位策略 |
| 金流透過單一介面呼叫 | 替換為其他金流服務 |
| 座位事件的來源集中於單一介面 | 副本數增加時改用 Redis 等 Broker |

## 資料夾對應

| 資料夾 | 內容 |
|---|---|
| `backend/app/api` | HTTP 與即時連線的入口、共用的 middleware 與錯誤格式 |
| `backend/app/core` | 設定、資料庫連線、日誌等共用基礎 |
| `backend/app/modules` | 依業務領域劃分的模組 |
| `backend/app/worker` | 背景工作的進入點與排程，業務邏輯仍放在各模組 |
| `backend/app/setup` | 一次性的初始化程序：資料表、金流服務的日誌帳號、測試帳號 |
| `backend/app/tools` | 開發與壓測用的指令，例如產生座位 |
| `backend/migrations` | 資料庫 schema 變更 |
| `backend/tests` | `unit`、`integration`、`concurrency` 三類測試，另有需要單獨執行的 `large`（50 萬筆訂單的匯出） |
| `payment-service` | 模擬金流服務，獨立部署 |
| `frontend` | 操作介面 |
| `infra/gateway` | Gateway 設定 |
| `infra/tests` | 執行測試的映像檔 |
| `loadtest` | 壓測腳本、執行方式與正式壓測的結果（`reports`）。準備資料與一致性檢查的指令在 `backend/app/tools` |
| `sample-data` | 座位匯入範例檔 |
| `scripts` | 開發與測試用的輔助腳本 |

API 與兩種 worker 共用 `backend` 的程式碼與映像檔，以不同的啟動指令執行，避免業務規則寫兩份。
