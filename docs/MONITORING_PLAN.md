# 監控與管理開發計畫

分支 `feat/monitoring` 專用，對應 [PLAN.md](PLAN.md) 第 9 項。**2026-12-24 上午 10:00 前交付**，之前還需完成第 11 項的正式壓測。

## 目前狀態

- **設計已定案**，使用者已確認[設計的決定](#設計的決定)的全部項目。
- **已完成**：[實作順序](#實作順序)的全部步驟。後端、文件，以及監控、使用者、日誌三個畫面都已實作，全部測試在雲端沙箱（Linux amd64、Docker）與 Mac（arm64）通過。
- **效能**：已在 Mac 以情境 A 比較加入前後，見 [PLAN.md](PLAN.md)「第 9 項的試跑結果」。
- **前端**：之後的畫面由另一個 Agent 依設計稿接續，已完成的部分見 [FRONTEND_PLAN.md](FRONTEND_PLAN.md)「第二輪」。
- 分支以 `main` 的 `afa93a7` 為基礎，已包含第 10 項（報表）的後端。
- 實作時，資料表須寫入 `DESIGN.md`，端點欄位須寫入 `docs/API.md`。

## 範圍

規則以 `DESIGN.md` M1～M14、A9、A10 為準，本文件只補上尚未定案的部分。

| 包含 | 不包含 |
|---|---|
| 每秒指標的收集、保存與查詢 | 歷史區間查詢、依端點檢視 |
| 告警規則、紀錄與查詢 | 告警的外部通知 |
| 使用者管理、日誌查詢的端點 | 日誌的時間軸與更多篩選條件 |
| 監控、使用者、日誌的操作畫面 | Admin 訂單管理、活動與匯入的畫面（時間足夠時另外進行） |

## 設計的決定

| # | 問題 | 決定 | 理由 |
|---|---|---|---|
| 1 | 每秒指標使用哪個時鐘 | 圖表用副本的本機時間，告警用資料庫的寫入時間 | 副本慢 20 秒時，圖表最近 20 秒會缺少該副本的數據，之後才補上；告警不受影響 |
| 2 | 「付款太晚」（M14）如何計算 | `payments` 新增 `succeeded_at`，由資料庫計算 | 付款結果可能來自 API 的回呼，也可能來自 worker 的查詢（B21）。只在 API 內計數會漏掉後者，而回呼異常時正是由 worker 處理 |
| 3 | 流量很低時是否告警 | p95 至少 20 個請求；系統錯誤與付款太晚至少 5 筆 | M3 只有購票失敗率規定了最少次數。沒有下限時，深夜的一次錯誤或一次慢請求就會觸發。錯誤以筆數而非請求數為下限，流量低但全部失敗時仍能告警 |
| 4 | 檔案上傳與下載是否計入延遲 | 不計入延遲，仍計入 RPS 與錯誤率 | 所需時間取決於使用者的網路，與系統是否變慢無關 |
| 5 | 監控使用哪些資料庫連線 | 每個 API 程序一條專用連線 | 與搶票共用連線池時，滿載時會排不到連線，最需要告警時反而無法告警。連線總數由 71 增加為 75，上限為 97 |

## 資料表

migration 為 `0008`，接在 `0007` 之後。`0009` 為 `background_stalled` 使用的索引。

**`metric_seconds`**：每個 API 程序每秒一列，沒有請求時也寫入，才能分辨「沒有流量」與「沒有資料」。

| 欄位 | 型別 | 內容 |
|---|---|---|
| `second` | `timestamptz` | 副本的本機時間，取整秒 |
| `instance_id` | `text` | 與 `service_logs` 相同。主鍵為 `second`＋`instance_id` |
| `request_count` | `integer` | 該秒完成的請求數 |
| `error_count` | `integer` | 5xx，以及回應途中發生的系統錯誤 |
| `latency_buckets` | `integer[]` | 各延遲區間的請求數 |
| `connection_count` | `integer` | 寫入當下的即時連線數 |
| `recorded_at` | `timestamptz` | 寫入時的資料庫時間，建立索引供告警使用 |

**`order_metric_seconds`**：只在該秒有下單時寫入。

| 欄位 | 型別 | 內容 |
|---|---|---|
| `second`、`instance_id`、`event_id` | | 主鍵。`event_id` 不設外鍵，不阻止刪除活動 |
| `created_count` | `integer` | 下單成功的次數 |
| `unavailable_count` | `integer` | `seats_unavailable` 的次數。兩者皆不計重送的請求（M7） |
| `recorded_at` | `timestamptz` | 同上 |

**`alerts`**：`rule`＋`target` 在 `resolved_at` 為空時唯一（M8）。

| 欄位 | 型別 | 內容 |
|---|---|---|
| `id` | `bigint` | |
| `rule` | `text` | 見[告警規則](#告警規則) |
| `target` | `text` | 全站為 `system`，活動為 `event:<編號>`，背景工作為工作名稱 |
| `event_id`、`event_title` | 可為空 | 觸發當時的活動，不設外鍵 |
| `value`、`threshold` | `double precision` | 最近一次觸發的數值與當時的門檻 |
| `started_at`、`last_triggered_at`、`resolved_at` | `timestamptz` | 皆為資料庫時間 |

**`payments`**：新增可為空的 `succeeded_at` 與其索引。付款成功時寫入，無論是否需要退款。已付款的訂單不會變成 `expired`，因此「付款太晚」為 `succeeded_at` 有值且訂單為 `expired`。

## 指標的收集

- **位置**：請求於 `RequestContextMiddleware` 計數，與存取日誌相同，不計 `/health`。下單的結果於 `orders/service.py` 的 transaction 提交後計數，重送的請求在此之前已返回。
- **延遲的區間**：1 毫秒～60 秒，每個區間的上限為前一個的 1.15 倍，約 80 個。各副本的次數相加後再計算百分位數，誤差最多約 15%。不可將各副本的 p95 平均。
- **寫入**：每秒寫入已結束的秒數，以主鍵避免重試時重複計算。資料庫無法使用時保留最近 60 秒，恢復後補上；程序被終止時遺失最後一批（M5）。
- **本機時鐘往回調整時**，沿用最後一個秒數，避免與已寫入的資料衝突。
- **效能**：收集在記憶體內進行，不可讓每個請求多一次資料庫往返。

## API

列表格式與授權依 `docs/API.md`，兩個端點都只開放 Admin。

### `GET /admin/metrics?window_seconds=300`

```json
{
  "items": [
    {
      "at": "2026-12-23T04:00:00Z",
      "rps": 1420,
      "error_rate": 0.0,
      "latency_ms": { "p50": 9, "p95": 446, "p99": 1222 },
      "connections": 2000,
      "purchase_failure_rate": 0.18
    }
  ],
  "next_cursor": null,
  "server_time": "2026-12-23T04:00:02Z",
  "thresholds": { "error_rate": 0.01, "p95_ms": 2000, "purchase_failure_rate": 0.7 }
}
```

- 每秒一筆，由舊到新，固定回傳整個區間。該秒沒有任何副本的資料時，除 `at` 外皆為 `null`。
- 沒有請求時 `rps` 為 0，`error_rate` 與 `latency_ms` 為 `null`；沒有下單時 `purchase_failure_rate` 為 `null`。
- 比率為 0～1。`purchase_failure_rate` 為全站合計，告警則依活動判斷。
- 區間結束於資料庫時間的 2 秒前，因為各副本尚未全部寫入最近的數據。
- 門檻由後端提供，前端不可寫死。
- 同一個副本同時收到的查詢共用一次讀取（`SharedReads`）。

### `GET /admin/alerts?status=active`

```json
{
  "items": [
    {
      "id": 12,
      "rule": "purchase_failure_rate",
      "target": "event:3",
      "event": { "id": 3, "title": "冬日星光演唱會" },
      "value": 0.82,
      "threshold": 0.7,
      "started_at": "2026-12-23T04:06:12Z",
      "last_triggered_at": "2026-12-23T04:06:40Z",
      "resolved_at": null
    }
  ],
  "next_cursor": null
}
```

由新到舊，支援 `status`、`limit` 與 `cursor`。畫面的文字由前端依 `rule` 與 `target` 產生。

### 系統管理

| 端點 | 欄位 |
|---|---|
| `GET /admin/users` | `id`、`email`、`role`、`is_active`、`created_at` |
| `PATCH /admin/users/{user_id}` | 傳入 `role`、`is_active` 至少一項，回傳修改後的使用者 |
| `GET /admin/logs?request_id=` | `logged_at`、`service`、`instance_id`、`request_id`、`parent_request_id`、`level`、`event`、`payload`，由舊到新 |

A10 必須在 transaction 內取得鎖之後，重新確認操作者仍是啟用中的 Admin，不可只依賴 `CurrentUserDep`。

## 告警規則

每個 API 副本每秒檢查，時間窗口為 10 秒。門檻可用環境變數調整。

| `rule` | 對象 | 觸發條件 |
|---|---|---|
| `error_rate` | 全站 | 超過 1%，且至少 5 筆錯誤 |
| `latency_p95` | 全站 | 超過 2 秒，且至少 20 個請求 |
| `purchase_failure_rate` | 活動 | 超過 70%、至少 20 次下單，且活動仍有可購買的座位 |
| `late_payment_rate` | 全站 | 超過 10%，且至少 5 筆太晚 |
| `background_stalled` | 工作 | 等待超過 10 秒，退款為 30 秒 |

`background_stalled` 的等待時間（M11）：

| 工作 | 起算時間 |
|---|---|
| 逾時訂單 | `hold_expires_at` |
| 座位事件編號 | 未編號事件的 `created_at` |
| 付款查詢 | `payments.created_at` 加上 `PAYMENT_QUERY_INTERVAL_SECONDS`。不使用 `next_attempt_at`，因為每次領取都會往後延 |
| 退款 | `refund_requested_at`，理由相同 |
| 匯入、匯出 | job 建立與最近一次批次工作結束，取較晚者。`pg_locks` 顯示 `import:<編號>` 或 `export:<編號>` 的鎖被持有時不計 |

批次工作的已知限制：執行很久的 job 因 worker 被終止或 job 被刪除而中斷時，在下一個 job 開始之前（通常 1 秒內）會短暫告警，之後自動結束。

## 畫面

監控頁的設計稿為 `Monitor`、`MonitorNormal`、`MonitorStale`、`MonitorEmpty`。讀不到設計稿時依下列內容實作：

- **狀態列**：位於最上方，分為正常、告警進行中、監控資料中斷、正在累積資料四種，並顯示最後更新時間。
- **圖表**：購票失敗率、系統錯誤率、回應延遲（p50、p95、p99，佔整列）、RPS、即時連線數。顯示最近 5 分鐘與門檻線，告警時將對應的圖表加上紅框（`DESIGN.md` U16）。
- **告警**：位於右側，先列出進行中，再列出已結束。
- 設計稿的門檻（40%、500 毫秒）為示意，以 API 回傳的為準。

路徑統一放在 `/admin` 之下（`/admin/monitor`、`/admin/users`、`/admin/logs`），`nginx.conf` 因此只需新增一個第一層路徑，並由 `routes.test.ts` 檢查。圖表使用 ECharts，與監控頁一起另外下載，其他使用者不會載入。

## 實作順序

每一步包含對應的測試，通過後各自 commit。API 欄位已定案，前端可以 mock 同時進行。

1. [x] migration、指標的收集與寫入
2. [x] `GET /admin/metrics`
3. [x] 告警規則與 `GET /admin/alerts`
4. [x] 使用者管理與日誌查詢的端點
5. [x] 監控頁。已依設計稿實作，並以真正的 API 在瀏覽器確認告警的開始與結束
6. [x] 使用者與日誌的畫面。當時沒有設計稿，使用 Ant Design 標準元件，之後才依畫面補繪。並以真正的 API 在瀏覽器確認
7. [x] 補上 `DESIGN.md` 的資料表、M3 與 M14 的最少次數、連線總數與 Q6，以及 `docs/API.md`、`.env.example` 與 `PLAN.md`

時間不足時，依序縮減第 6 步與第 3 步的規則數量。

**必要的測試**

- 兩個程序同時寫入同一秒，合併後不重複、不遺漏；重試寫入不會重複計算。
- 某個副本的時鐘慢 20 秒時，告警仍正確，圖表符合上述說明。
- 多個程序同時檢查同一項異常時只有一筆告警，恢復後會結束，再次發生時建立新的一筆。
- 每種背景工作停滯時都會告警，正常等待時不會。
- 兩位 Admin 同時停用對方時，只有一方成功。
- 輪詢的查詢加入 `test_query_plans.py`；新端點納入授權測試。

## 執行環境

| 工作 | 雲端沙箱 | Mac |
|---|---|---|
| 程式碼、文件、前端以 mock 開發 | ✓ | ✓ |
| 整合與併發測試 | 需要 Docker，開工時先執行一次全部測試確認 | ✓ |
| 重跑情境 A，比較加入指標前後的 CPU 與付款太晚的比率 | ✗ | ✓ |
| 正式壓測 | ✗ | ✓ |

- 雲端無法執行測試時，須明確標示未驗證，不可勾選完成。
- 壓測只在 Mac 執行，因為先前的數據都來自 Mac，換機器後無法比較。
- 雲端看不到 Mac 上未 push 的內容。結束工作前更新本文件的進度並 push。
- 需要 `main` 的新內容時，以 `git merge origin/main` 取得，不使用 rebase。
