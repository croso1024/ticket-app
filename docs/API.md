# API 文件

啟動服務後，可於 <http://localhost:8080/api/v1/docs> 以 Swagger UI 操作。行為規格與錯誤格式以 [DESIGN.md](../DESIGN.md) 為準，本文件只補上端點、授權與傳遞方式；兩者不一致時，以 `DESIGN.md` 為準。`B1`、`E3` 等編號為 `DESIGN.md` 第一節的規格。

`DESIGN.md` 沒有規定、由本文件決定的內容，集中列於[第六節](#六本文件補充的決定)，curl 範例見[第七節](#七使用範例)。

## 一、通則

### 格式

- 路徑以 `/api/v1` 開頭，下文的表格省略此前綴。
- 所有編號（`id`、`seat_id`、`payment_id` 等）為整數，`request_id` 為字串。
- 列表回傳 `items` 與 `next_cursor`，沒有下一頁時 `next_cursor` 為 `null`。
  - 參數為 `limit`（預設 20，上限 100）與 `cursor`。`cursor` 由後端產生，內容不公開。
  - 換頁時篩選與排序必須與第一頁相同，否則回覆 `validation_failed`。
  - 排序一律以編號作為最後的依據，避免同值的資料重複或遺漏。
- 活動與訂單的回應包含 `server_time`（取自資料庫）；列表放在最外層，與 `items` 並列。
- 除了座位配置，所有回應都帶 `Cache-Control: no-store`。
- 請求內容以 `application/json` 傳送（匯入除外）。含有未定義的欄位時回覆 `validation_failed`，避免拼錯欄位名稱卻以為已生效。
- 文字欄位會移除前後的空白，且不可包含控制字元；只有活動的 `description` 可包含換行與 tab。密碼不做任何處理。
- 傳入的時間為 ISO 8601 格式，必須包含時區，年份介於 2000 與 2100。回傳的時間一律為 UTC。

### 登入憑證

以名為 `session` 的 HttpOnly cookie 傳送。登入時由後端設定，前端不需處理。

### Idempotency key

- 以 `Idempotency-Key` 請求標頭傳遞，內容為 1～64 個可見的 ASCII 字元，建議使用 UUID。
- 只有建立訂單需要，也必須提供。缺少時回覆 `idempotency_key_required`，格式不符時回覆 `validation_failed`。
- 其他操作重送時的結果：

| 操作 | 重送的結果 |
|---|---|
| 付款 | 同時最多一筆處理中的付款，重送會得到 `payment_in_progress`。請求逾時後，前端先重新取得訂單，再決定是否重送 |
| 取消、發布、提前結束售票 | 已完成時回覆 200，不重複處理 |
| 修改活動 | 已完成時回覆 `version_conflict`，重新取得活動即可確認 |
| 刪除活動 | 已完成時回覆 `not_found`，視為已刪除（E17） |
| 匯入 | 以檔案內容判斷，回傳既有的 job |
| 匯出 | 尚未完成時回傳既有的 job，即使已達數量上限；已完成時另外建立一筆（P6、P13） |
| 刪除匯出 | 回覆 `not_found`，前端視為已刪除（P14）。連線中斷時 Nginx 可能重送 `DELETE`，因此第一次操作也可能得到此結果 |
| 建立活動 | 會多建立一筆，不影響正確性 |

### 活動的 version

- 以請求內容的 `version` 欄位傳遞，值為前一次取得活動時的 `version`。缺少時回覆 `validation_failed`，不一致時回覆 `version_conflict`。
- 修改與發布必須提供。發布後價格與時間即固定（E1），因此也要確認操作者看到的是最新內容。
- 刪除與提前結束售票不需要。提前結束售票是緊急操作，不應因為其他人剛修改標題而失敗。
- 修改、發布與提前結束售票成功後，`version` 都會增加。
- 不使用 `If-Match` 標頭：其標準的失敗狀態碼是 412，而 `DESIGN.md` 已定為 409。

### 授權的判斷順序

依下列順序檢查，遇到第一個不符合的條件即回覆：

| 順序 | 檢查 | 不符合時 |
|---|---|---|
| 1 | `Origin` 在允許清單內，或沒有此標頭（A14） | 403 `forbidden` |
| 2 | 已登入且憑證有效 | 401 `unauthenticated` |
| 3 | 角色可使用此端點 | 403 `forbidden` |
| 4 | 欄位格式 | 422 `validation_failed` |
| 5 | 資源存在，且使用者可得知其存在 | 404 `not_found` |
| 6 | 對此資源有操作權限 | 403 `forbidden` |
| 7 | 業務規則與目前狀態 | 見各端點 |

- 第 1～3 項必須在讀取請求內容之前完成，否則未登入的人也能讓後端接收 20MB 的檔案。
- 「可得知其存在」的範圍：
  - **活動**：已發布的活動，所有登入者皆可；草稿只有建立者與 Admin（E5）。匯入與匯出的 job 先套用所屬活動的規則。
  - **訂單**：只有本人與 Admin。
- 「建立者」與「本人」都以目前的角色為前提。建立者被改為 Viewer 後，第 3 項就會被拒絕。

### 共同的錯誤

各端點的表格只列出特有的錯誤，以下不再重複：

- 所有端點：`internal_error`、`service_unavailable`；帶有不允許的 `Origin` 時為 `forbidden`。
- 需要登入的端點：`unauthenticated`。有角色或物件限制時另有 `forbidden`。
- 帶有參數或內容的端點：`validation_failed`。
- 路徑含有編號的端點：`not_found`。

## 二、端點

授權欄位：「✓」可使用，「✗」不可使用，其餘文字為物件層級的條件。未登入一律回覆 401，角色不符回覆 403。

### 帳號

| 方法與路徑 | 用途 | Admin | User | Viewer | 未登入 | 成功 | 主要錯誤 | 規格 |
|---|---|---|---|---|---|---|---|---|
| `POST /auth/register` | 註冊，角色固定為 User，不自動登入 | ✓ | ✓ | ✓ | ✓ | 201 | `email_already_registered` | A1、A13 |
| `POST /auth/login` | 登入，設定 cookie | ✓ | ✓ | ✓ | ✓ | 200 | `invalid_credentials`、`account_disabled` | A13、A14 |
| `POST /auth/logout` | 登出目前裝置 | ✓ | ✓ | ✓ | ✗ | 204 | | A2、A3、A4 |
| `GET /auth/me` | 目前使用者的 `id`、`email`、`role` | ✓ | ✓ | ✓ | ✗ | 200 | | A3 |

- `email` 不分大小寫，一律以小寫保存與回傳，最多 254 個字元，只接受 ASCII。
- `password` 註冊時為 8～128 個字元。
- 註冊與登入都回傳使用者的 `id`、`email`、`role`，與 `GET /auth/me` 相同。

### 活動

| 方法與路徑 | 用途 | Admin | User | Viewer | 未登入 | 成功 | 主要錯誤 | 規格 |
|---|---|---|---|---|---|---|---|---|
| `GET /events` | 活動列表 | ✓ 含所有草稿 | ✓ 含自己的草稿 | ✓ 只含已發布 | ✗ | 200 | | E5、E6、E10 |
| `POST /events` | 建立草稿，至少一個區域 | ✓ | ✓ | ✗ | ✗ | 201 | | |
| `GET /events/{event_id}` | 活動內容 | ✓ | 已發布，或建立者 | 已發布 | ✗ | 200 | | E5、E6、E10 |
| `PATCH /events/{event_id}` | 修改活動，只需提供要修改的欄位與 `version` | ✓ | 建立者 | ✗ | ✗ | 200 | `version_conflict`、`event_already_published`、`zone_has_seats`、`import_in_progress` | E1、I2 |
| `DELETE /events/{event_id}` | 刪除活動，連同座位與匯入紀錄 | ✓ | 建立者 | ✗ | ✗ | 204 | `event_has_orders`、`import_in_progress` | E4、I2 |
| `POST /events/{event_id}/publish` | 發布，內容為 `version` | ✓ | 建立者 | ✗ | ✗ | 200 | `event_has_no_seats`、`sale_period_ended`、`import_in_progress`、`version_conflict` | E2、E8、E11、I1 |
| `POST /admin/events/{event_id}/end-sale` | 提前結束售票 | ✓ | ✗ | ✗ | ✗ | 200 | `sale_not_open`（`not_published`） | E3、E9、E10 |

- **列表參數**
  - 篩選：`status`、`category`（完全相同）、`q`（標題關鍵字，不分大小寫）、`mine`（只列出自己建立的）、`sale_starts_from`、`sale_starts_to`（皆包含該時間）。規則見 E12。
  - 排序：`sort` 為 `created_at` 或 `sale_starts_at`，加上 `-` 代表由新到舊，預設 `-created_at`。
  - 不提供依 `sale_ends_at` 排序：提前結束售票會改變其值，翻頁時可能重複或遺漏。
  - 每一筆與單一活動的格式相同，只少了 `server_time`。翻頁期間有新增或修改時的保證見 E13。
- **修改**
  - 已發布後，內容只要包含 `zones`、`sale_starts_at` 或 `sale_ends_at` 即回覆 `event_already_published`，不比較值是否相同。
  - `zones` 為完整清單，以 `zone_code` 對應既有的區域。移除已有座位的區域時回覆 `zone_has_seats`；變更代碼視為移除後新增。順序見 E14。
  - 除了 `version`，至少需要提供一個欄位（E16）。只提供其中一個售票時間時，與既有的另一個時間比較。
  - 匯入執行中只拒絕修改 `zones`，其餘欄位可照常修改。
  - 同時不符合多項時，依序為 `event_already_published`、`version_conflict`、`validation_failed`（售票時間）、`import_in_progress`、`zone_has_seats`（E15）。
- **刪除**：只要有過訂單，即使已取消或逾時，仍回覆 `event_has_orders`。匯入正在寫入座位時會等待寫入完成，再一併刪除。匯出的 job 與檔案也一併刪除，執行中也不需等待。
- **發布**：先檢查資源與權限，再依序判斷下列條件，遇到第一個符合的即回覆：
  1. 已發布：200 與目前的內容，不比對 `version`。發布成功但回應遺失時，重送使用的仍是舊的 `version`。
  2. `version_conflict`
  3. `import_in_progress`
  4. `sale_period_ended`
  5. `event_has_no_seats`
  - 匯入正在寫入座位時（100,000 列約 0.5 秒）會等待寫入完成，再依上述條件判斷。
- **提前結束售票**：尚未開賣的活動也可使用，此時 `sale_ends_at` 會早於 `sale_starts_at`；資料庫限制與售票狀態的判斷都必須允許。售票已結束時回覆 200，不改變時間。

### 座位

| 方法與路徑 | 用途 | Admin | User | Viewer | 未登入 | 成功 | 主要錯誤 | 規格 |
|---|---|---|---|---|---|---|---|---|
| `GET /events/{event_id}/seats/layout` | 座位配置 | ✓ | 已發布，或建立者 | 已發布 | ✗ | 200 | | E5、E6 |
| `GET /events/{event_id}/seats/status` | 座位狀態與 `seq` | ✓ | 已發布，或建立者 | 已發布 | ✗ | 200 | | E5、R1、R4 |
| `WS /events/{event_id}/seats/stream` | 即時座位事件 | ✓ | 已發布，或建立者 | 已發布 | ✗ | 101 | 見[第四節](#websocket) | A4、A14、R2～R6 |

- **座位配置**：發布後不再改變，帶有 `ETag` 與 `Cache-Control: private, no-cache`。瀏覽器每次以 `If-None-Match` 確認，沒有改變時回覆 304，不重新傳送內容。草稿仍可能匯入新座位，因此為 `no-store`，也沒有 `ETag`。
- **壓縮**：兩者在請求的 `Accept-Encoding` 包含 `gzip` 時都會壓縮。10,000 個座位的狀態由 475KB 縮為約 50KB。

### 座位匯入

| 方法與路徑 | 用途 | Admin | User | Viewer | 未登入 | 成功 | 主要錯誤 | 規格 |
|---|---|---|---|---|---|---|---|---|
| `POST /events/{event_id}/imports` | 上傳檔案並建立 job | ✓ | 建立者 | ✗ | ✗ | 202 新 job；200 既有 job | `file_too_large`、`import_in_progress`、`event_already_published`、`too_many_uploads`（I21） | I3、I4、I6、I7、I13、A5 |
| `GET /events/{event_id}/imports` | 此活動的 job 列表，不含 `errors` | ✓ | 建立者 | ✗ | ✗ | 200 | | |
| `GET /events/{event_id}/imports/{import_id}` | job 狀態、進度與前 100 筆錯誤 | ✓ | 建立者 | ✗ | ✗ | 200 | | I11、I12 |
| `GET /events/{event_id}/imports/{import_id}/errors.csv` | 下載完整錯誤報告 | ✓ | 建立者 | ✗ | ✗ | 200 | `job_not_ready` | I11、I12 |

`import_id` 必須屬於路徑中的活動，否則回覆 `not_found`。只以 `import_id` 查詢，會讓任何人透過自己的活動讀到別人的 job。

### 訂單與付款

| 方法與路徑 | 用途 | Admin | User | Viewer | 未登入 | 成功 | 主要錯誤 | 規格 |
|---|---|---|---|---|---|---|---|---|
| `POST /orders` | 鎖位並建立訂單 | ✓ | ✓ | ✗ | ✗ | 201 | `idempotency_key_required`、`idempotency_in_progress`、`idempotency_key_reused`、`sale_not_open`、`purchase_limit_exceeded`、`seats_unavailable` | B9～B18、B24 |
| `GET /orders` | 自己的訂單 | 僅本人 | 僅本人 | ✗ | ✗ | 200 | | B25、B26、B29、R4 |
| `GET /orders/{order_id}` | 訂單與付款狀態 | ✓ | 僅本人 | ✗ | ✗ | 200 | | B24、B25、B26、A11 |
| `POST /orders/{order_id}/payments` | 開始付款 | 僅本人 | 僅本人 | ✗ | ✗ | 202 | `payment_in_progress`、`order_expired`、`order_state_conflict` | B4、B5、B13 |
| `POST /orders/{order_id}/cancel` | 取消訂單 | ✓ | 僅本人 | ✗ | ✗ | 200 | `payment_in_progress`、`order_expired`、`cancellation_not_allowed` | B3、B6～B8、E9、A11、A12 |
| `GET /admin/orders` | 所有人的訂單 | ✓ | ✗ | ✗ | ✗ | 200 | | A11、B25 |
| `POST /payments/callback` | 金流回呼 | 簽章 | 簽章 | 簽章 | 簽章 | 200 | `invalid_signature`、`not_found`、`payment_amount_mismatch` | B2、A7、M13 |

- `GET /orders` 對 Admin 也只回傳自己的訂單，否則座位圖會把所有人的座位標示為自己的（R4）。
- 兩支訂單列表都由新到舊排序，可用 `event_id` 與 `status` 篩選，`status` 可重複指定。`GET /admin/orders` 另有 `user_id`。
- Admin 為他人的訂單付款時回覆 `forbidden`，不是 `not_found`，因為 Admin 本來就能看到該訂單。
- 付款不需要請求內容，回傳更新後的訂單。金流服務無法連線時仍回覆 202，結果由主動查詢補上（B21）。
- 付款在同一個請求內呼叫金流服務，整個呼叫最多等待 5 秒（可調）。訂單於呼叫結束後才讀取，否則 `server_time` 會是等待之前的時間，造成倒數錯誤（B24）。
- 對已過期限的訂單付款或取消時回覆 `order_expired`（B31）。

### 報表

| 方法與路徑 | 用途 | Admin | User | Viewer | 未登入 | 成功 | 主要錯誤 | 規格 |
|---|---|---|---|---|---|---|---|---|
| `POST /events/{event_id}/exports` | 建立匯出 job | ✓ | 活動建立者 | ✓ 已發布 | ✗ | 202 新 job；200 既有 job | `too_many_exports` | P1、P4～P6、P10、P13 |
| `GET /events/{event_id}/exports` | 自己建立的 job；Admin 可看到全部 | ✓ | 活動建立者 | ✓ 已發布 | ✗ | 200 | | P5 |
| `GET /events/{event_id}/exports/{export_id}` | job 狀態與進度 | ✓ | 活動建立者，且為 job 建立者 | job 建立者 | ✗ | 200 | | P5 |
| `GET /events/{event_id}/exports/{export_id}/file` | 下載 Excel | ✓ | 活動建立者，且為 job 建立者 | job 建立者 | ✗ | 200 | `job_not_ready`、`export_expired` | P1、P5 |
| `DELETE /events/{event_id}/exports/{export_id}` | 刪除匯出，包含執行中的 | ✓ | 活動建立者，且為 job 建立者 | job 建立者 | ✗ | 204 | | P14 |

- 查詢、下載與刪除時重新檢查報表權限，不只比對 job 建立者。例如 Viewer 匯出後被改為 User，就不能再下載或刪除他人活動的報表。
- 不是自己建立的 job 回覆 `not_found`。`export_id` 同樣必須屬於路徑中的活動。

### 監控

| 方法與路徑 | 用途 | Admin | User | Viewer | 未登入 | 成功 | 主要錯誤 | 規格 |
|---|---|---|---|---|---|---|---|---|
| `GET /admin/metrics` | 每秒系統指標，已合併所有副本 | ✓ | ✗ | ✗ | ✗ | 200 | | M1、M2、M7、M9 |
| `GET /admin/alerts` | 告警，進行中與已結束 | ✓ | ✗ | ✗ | ✗ | 200 | | M1、M3、M4、M8 |

- 指標的參數為 `window_seconds`，1～900，預設 300。欄位見[監控指標](#監控指標)。每次都回傳整個區間，不提供「只取新資料」：副本的時鐘可能不一致，較晚寫入的資料會落在已取得的時間點。區間固定，因此 `next_cursor` 一律為 `null`。
- 告警的參數為 `status`（`active` 或 `resolved`，不提供時兩者皆列出）、`limit` 與 `cursor`。欄位見[告警](#告警)。

### 系統管理

| 方法與路徑 | 用途 | Admin | User | Viewer | 未登入 | 成功 | 主要錯誤 | 規格 |
|---|---|---|---|---|---|---|---|---|
| `GET /admin/users` | 使用者列表 | ✓ | ✗ | ✗ | ✗ | 200 | | |
| `PATCH /admin/users/{user_id}` | 修改 `role` 或 `is_active` | ✓ 不可為自己 | ✗ | ✗ | ✗ | 200 | `cannot_modify_self` | A1、A3～A6、A8～A10 |
| `GET /admin/logs` | 以 `request_id` 查詢各服務的日誌 | ✓ | ✗ | ✗ | ✗ | 200 | | M5、M12、M13 |

- 使用者列表由新到舊，可用 `q`（email 關鍵字，不分大小寫）、`role`、`is_active` 篩選。欄位見[使用者與日誌](#使用者與日誌)。
- 修改使用者時傳入 `role`、`is_active` 至少一項，回傳修改後的使用者。有變更時，該使用者的所有憑證從下一個請求起失效（A3）；內容相同時不影響憑證。
- 兩位 Admin 同時停用或降級對方時，後處理的一方已不是 Admin，回覆 `forbidden`（A10）。
- 日誌由舊到新，`limit` 預設 100。`request_id` 為必填，比對 `request_id` 與 `parent_request_id`。查無資料時回傳空的 `items`。日誌為批次寫入，剛結束的請求可能稍後才查得到。

### 不需登入的端點

除了下列端點，其餘一律需要登入。授權測試以此清單為準，任何未列出卻不需登入的端點都視為錯誤。

| 方法與路徑 | 用途 | 成功 | 不需登入的原因 |
|---|---|---|---|
| `POST /auth/register` | 註冊 | 201 | 尚未有帳號 |
| `POST /auth/login` | 登入 | 200 | 尚未有憑證 |
| `POST /payments/callback` | 金流回呼 | 200 | 由金流服務呼叫，以簽章驗證 |
| `GET /health` | 健康檢查，供 Docker 使用。資料庫無法連線時回覆 503 `service_unavailable` | 200 | 只回傳 `{"status": "ok"}`，不透露版本或內部資訊 |
| `GET /docs` | Swagger UI | 200 | 方便查閱；端點的保護不依賴文件是否公開 |
| `GET /openapi.json` | OpenAPI 規格 | 200 | 同上 |

## 三、核心資料

### 活動

```json
{
  "id": 12,
  "title": "冬日星光演唱會",
  "description": "…",
  "category": "演唱會",
  "venue": "範例體育館",
  "status": "published",
  "sale_status": "on_sale",
  "sale_starts_at": "2026-12-24T04:00:00Z",
  "sale_ends_at": "2026-12-31T10:00:00Z",
  "zones": [{ "zone_code": "A", "price": 4800 }],
  "version": 3,
  "created_by": 7,
  "created_at": "2026-12-01T02:00:00Z",
  "server_time": "2026-12-24T03:55:24Z"
}
```

- `status` 為 `draft` 或 `published`。
- `sale_status` 由資料庫時間計算，依序判斷 `not_published`、`ended`、`not_started`、`on_sale`。前三者與 `sale_not_open` 的原因相同。
- 倒數以 `server_time` 校正（E10）。前端收到 `sale_not_open` 後重新取得活動。
- `zones` 依建立時的順序排列。
- 建立時提供下列欄位，其餘由後端產生：

| 欄位 | 限制 |
|---|---|
| `title`、`venue` | 1～200 個字元 |
| `description` | 最多 5000 個字元。可省略，預設為空字串 |
| `category` | 1～50 個字元 |
| `sale_starts_at`、`sale_ends_at` | 結束必須晚於開始，可早於目前時間；發布時才檢查是否已結束（E11） |
| `zones` | 1～100 個，`zone_code` 不可重複 |
| `zones[].zone_code` | 1～20 個字元，區分大小寫 |
| `zones[].price` | 0～10,000,000 的整數，單位為元 |

### 建立訂單

`POST /orders`，標頭包含 `Idempotency-Key`。以下兩種擇一，同時提供或都不提供時回覆 `validation_failed`：

```json
{ "event_id": 12, "seat_ids": [501, 502] }
```

```json
{ "event_id": 12, "zone_code": "A", "quantity": 2 }
```

- 每筆 1～4 張，`seat_ids` 不可重複。超過 4 張為 `validation_failed`；與既有訂單合計超過 4 張才是 `purchase_limit_exceeded`。
- 座位或區域不屬於該活動時回覆 `validation_failed`，不使用 `seats_unavailable`，以免計入購票失敗率（M7）。
- 他人的草稿回覆 `not_found`；建立者或 Admin 對草稿下單則為 `sale_not_open`（`not_published`）。
- 欄位格式之後依序檢查：idempotency key、活動是否可見、售票期間、座位或區域屬於該活動、限購、座位。遇到第一個不符合的條件即回覆。

相同 key 重送時：

| 第一次請求 | 回應 |
|---|---|
| 已成功 | 201 與當時保存的訂單，但 `server_time` 為目前時間 |
| 仍在處理 | 409 `idempotency_in_progress`（B16）。此時無法得知第一次的內容，因此內容不同時也相同 |
| 業務失敗：`sale_not_open`、`purchase_limit_exceeded`、`seats_unavailable` | 相同的狀態碼、`code` 與 `details`（B17） |
| 其他失敗 | 結果不保存，視為新的請求 |
| 內容不同 | 422 `idempotency_key_reused`（B18） |

- `server_time` 不可使用保存的值，否則前端會以為鎖位時間重新開始計算（B24）。
- 重送的回應帶有 `Idempotency-Replayed: true` 標頭。保存的訂單可能已改變狀態，因此前端下單成功後一律重新取得訂單。
- 錯誤回應的 `request_id` 一律為這一次請求的編號。
- 比對內容時，`seat_ids` 先排序再計算雜湊，順序不同視為相同內容。

### 訂單

建立、查詢、付款與取消都回傳相同的格式，列表的每一筆也相同：

```json
{
  "id": 3001,
  "event": { "id": 12, "title": "冬日星光演唱會", "sale_ends_at": "2026-12-31T10:00:00Z" },
  "user": { "id": 42, "email": "user@example.com" },
  "status": "pending_payment",
  "items": [
    { "seat_id": 501, "zone_code": "A", "row_label": "26", "seat_number": 24, "price": 4800 },
    { "seat_id": 502, "zone_code": "A", "row_label": "26", "seat_number": 25, "price": 4800 }
  ],
  "subtotal": 9600,
  "service_fee": 480,
  "total": 10080,
  "hold_expires_at": "2026-12-24T04:05:00Z",
  "payment": null,
  "created_at": "2026-12-24T04:00:00Z",
  "server_time": "2026-12-24T04:00:48Z"
}
```

- `status` 為 `DESIGN.md` 狀態機的五種訂單狀態。已過期限但尚未處理的訂單顯示為 `expired`，篩選 `status` 時也依相同規則（B25）。
- `payment` 為最近一次付款：`{ "id": 9001, "status": "processing" }`，從未付款時為 `null`。同時最多一筆未結束的付款，因此只需要最近一筆。
- 倒數為 `hold_expires_at` 減去以 `server_time` 校正後的目前時間（B24）。歸零後顯示「確認中」並重新取得訂單，不自行判斷逾時。
- 服務費以整數計算：`(subtotal × 5 + 50) // 100`，避免浮點數誤差。

前端的查詢頻率（B26）：

| `status` | `payment.status` | 頻率 |
|---|---|---|
| `payment_processing` | `processing` | 每秒 |
| `expired`、`cancelled` | `processing`、`refund_pending` | 每 5 秒 |
| 其他 | 其他 | 停止 |

已用張數（B29）以下列請求取得，加總各訂單 `items` 的數量。每人最多 4 張，因此最多 4 筆訂單，不需翻頁：

```text
GET /api/v1/orders?event_id=12&status=pending_payment&status=payment_processing&status=paid
```

### 座位配置

```json
{
  "event_id": 12,
  "zones": [
    { "zone_code": "A", "rows": [
      { "row_label": "1", "seats": [{ "seat_id": 501, "seat_number": 1 }] }
    ] }
  ]
}
```

排依自然順序排列（`2` 在 `10` 之前），座位依號碼排列。價格由活動的 `zones` 取得。

### 座位狀態

```json
{
  "event_id": 12,
  "seq": 103,
  "seats": [{ "seat_id": 501, "status": "held", "version": 4 }]
}
```

- `status` 為 `available`、`held` 或 `sold`。列出所有座位，包含可購買的座位。
- `seats` 的元素與即時事件的 `changes` 格式相同，前端可共用處理邏輯。
- `seq` 與座位狀態取自同一個資料庫快照。尚無事件時 `seq` 為 0，第一個事件的序號為 1。

### 匯入 job

以 `multipart/form-data` 上傳：

| 欄位 | 說明 |
|---|---|
| `file` | 副檔名為 `.csv` 或 `.json`，不分大小寫，上限 20MB（20 × 1024 × 1024 bytes） |
| `mode` | `all_or_nothing`（預設）或 `skip_invalid` |

```json
{
  "id": 88,
  "event_id": 12,
  "file_name": "seats.csv",
  "mode": "all_or_nothing",
  "status": "failed",
  "phase": null,
  "total_rows": 100000,
  "processed_rows": 100000,
  "imported_count": 0,
  "error_count": 2,
  "errors": [
    { "row": 17, "reason": "unknown_zone", "message": "區域 Z 不屬於此活動" },
    { "row": 42, "reason": "existing_seat", "message": "座位已存在" }
  ],
  "failure_reason": "invalid_rows",
  "created_at": "2026-12-20T02:00:00Z",
  "started_at": "2026-12-20T02:00:01Z",
  "finished_at": "2026-12-20T02:00:09Z"
}
```

| 欄位 | 值 |
|---|---|
| `status` | `pending`、`running`、`succeeded`、`failed` |
| `phase` | 執行中為 `validating` 或 `writing`，其餘為 `null`。`processed_rows` 在換階段時從 0 重新計算；其他 worker 接手時也會從頭開始 |
| `total_rows` | 解析完成前為 `null`；因 `invalid_file` 或 `too_many_rows` 失敗時也是 |
| `error_count` | 錯誤列的總數，一列只計一次 |
| `errors` | 依列號排序的前 100 筆（I11）；列號規則見 I12 |
| `errors[].reason` | `missing_field`、`invalid_value`、`unknown_zone`、`duplicate_in_file`、`existing_seat`。一列有多種錯誤時依此順序只記錄第一種（I20） |
| `failure_reason` | `invalid_file`（無法解析，或沒有任何資料）、`too_many_rows`、`invalid_rows`（`all_or_nothing` 有錯誤列）、`internal_error`（系統錯誤，可重新上傳相同的檔案，I14、I15）；未失敗時為 `null` |

`skip_invalid` 即使所有列都有錯誤，仍為 `succeeded`，`imported_count` 為 0。

重複上傳時依序判斷（I3、I4、I6、I7）。「相同檔案」指內容與格式都相同（I16），不比較檔名；因 `internal_error` 失敗的 job 不列入（I15）：

1. 有相同檔案、相同模式的 job：回傳該 job，狀態碼 200。
2. 有相同檔案、不同模式的 job，且仍在執行或已寫入座位：回傳該 job，狀態碼 200。
3. 活動已發布：`event_already_published`。
4. 有其他匯入正在執行：`import_in_progress`。
5. 其他情況：建立新 job，狀態碼 202。

- 202 代表接受了新的背景工作，200 代表沒有新的工作。兩者內容格式相同，前端直接顯示回傳的 job。
- 第 2 項回傳的 `mode` 會與請求不同，前端以回傳的值為準。

完整錯誤報告為含 BOM 的 UTF-8 CSV，欄位為 `row,reason,message`。job 成功或失敗後皆可下載；沒有錯誤時只有標題列。

### 匯出 job

`POST /events/{event_id}/exports`，內容可省略：

```json
{ "timezone": "Asia/Taipei" }
```

`timezone` 為 IANA 時區名稱，預設 `Asia/Taipei`（P4），無法辨識時回覆 `validation_failed`。

依序判斷（P6、P13）：

1. 自己對同一活動與時區已有未完成的 job：回覆 200 與該 job，即使已達上限。
2. 自己未完成的 job 已有 3 個，所有活動合計：`too_many_exports`。
3. 其他情況：建立新 job，狀態碼 202。內容格式與 200 相同。

```json
{
  "id": 55,
  "event_id": 12,
  "timezone": "Asia/Taipei",
  "status": "succeeded",
  "total_rows": 500000,
  "processed_rows": 500000,
  "failure_reason": null,
  "created_at": "2026-12-31T12:00:00Z",
  "started_at": "2026-12-31T12:00:01Z",
  "finished_at": "2026-12-31T12:00:40Z",
  "expires_at": "2027-01-01T12:00:40Z"
}
```

- `status` 與匯入 job 相同。`total_rows` 在開始執行前為 `null`；`processed_rows` 為已寫入的訂單數，其他 worker 接手時從頭開始。
- `processed_rows` 等於 `total_rows` 後，仍需數秒壓縮與保存檔案，`status` 為 `succeeded` 才可下載。
- `failure_reason` 為 `internal_error`（系統錯誤，可重新匯出，P7），未失敗時為 `null`。
- `expires_at` 為完成後 24 小時（P5），完成前為 `null`。過期後 job 仍可查詢，下載則回覆 `export_expired`。
- 刪除成功為 204，沒有內容。任何狀態都可刪除，之後無法再查詢與下載，並立即釋出名額（P14）。
- 下載途中 job 被刪除時，連線會中斷，收到的內容少於 `Content-Length`。
- 下載時的 `Content-Type` 為 `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`，並以 `Content-Disposition` 提供檔名。

報表的三個工作表：

| 工作表 | 內容 |
|---|---|
| 摘要 | 活動編號、標題、場地、時區、售票起訖、讀取訂單的期間；已付款訂單的張數、票價小計、服務費與總額；每種狀態的訂單數、張數與總額 |
| 區域彙總 | 區域、票價、座位數、已售張數、票價小計。只計算已付款的訂單，沒有銷售的區域也列出（P3、P11） |
| 訂單明細 | 訂單編號、買家編號、買家 Email、訂單狀態、張數、座位、票價小計、服務費、總額、建立時間、最近一次付款。每筆訂單一列，依訂單編號排列（P2、P3） |

- 金額為數值。時間為指定時區，並於標題註明，例如「建立時間（Asia/Taipei）」。
- 已過期限但尚未處理的訂單顯示為「已逾時」（B25）。
- 三個工作表的數字互相吻合，但不代表單一時間點（P8）。

### 監控指標

`GET /admin/metrics?window_seconds=300`：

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
- 比率為 0～1。`purchase_failure_rate` 為全站合計，告警則依活動判斷（M7）。
- 區間結束於 `server_time` 的 2 秒前，因為各副本尚未全部寫入最近的數據。
- `at` 為各副本的本機時間。副本的時鐘較慢時，最近的幾秒會缺少該副本的數據，之後才補上。
- `latency_ms` 為整數，不含檔案的上傳與下載。取整數之前最多高估 15%，不到 1 毫秒的一律為 1。
- `thresholds` 為告警的門檻，可用環境變數調整，前端不可寫死。

### 告警

`GET /admin/alerts?status=active`，由新到舊：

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

| `rule` | `target` | `value` 與 `threshold` 的單位 | 規格 |
|---|---|---|---|
| `error_rate` | `system` | 0～1 | M2、M3 |
| `latency_p95` | `system` | 毫秒 | M3 |
| `purchase_failure_rate` | `event:<活動編號>` | 0～1 | M7 |
| `late_payment_rate` | `system` | 0～1 | M14 |
| `background_stalled` | 工作名稱 | 已等待的秒數 | M11 |

- 工作名稱為 `release_expired_orders`（釋放逾時的訂單）、`number_seat_events`（座位事件編號）、`query_payment_results`（查詢付款結果）、`refund_payments`（退款）、`import_seats`（匯入）、`export_orders`（匯出）。
- `event` 為觸發當時的活動，之後可能已改名或刪除。只有 `purchase_failure_rate` 有值，其他為 `null`。
- `value` 與 `threshold` 為最近一次觸發時的數值與門檻。
- `resolved_at` 為 `null` 代表進行中。同一 `rule` 與 `target` 最多一筆進行中的告警（M8）。
- 畫面的文字由前端依 `rule` 與 `target` 產生。

### 使用者與日誌

`GET /admin/users` 的 `items`，以及 `PATCH /admin/users/{user_id}` 的回應：

```json
{
  "id": 7,
  "email": "user@example.com",
  "role": "user",
  "is_active": true,
  "created_at": "2026-12-01T02:00:00Z"
}
```

`GET /admin/logs` 的 `items`：

```json
{
  "logged_at": "2026-12-24T04:00:00.123456Z",
  "service": "api",
  "instance_id": "4f0c…",
  "request_id": "9f2c41d87b3e4a5f8c6d1e2f3a4b5c6d",
  "parent_request_id": null,
  "level": "info",
  "event": "http_request",
  "payload": { "method": "POST", "path": "/api/v1/orders", "status_code": 201 }
}
```

- `service` 為 `api`、`worker` 或 `payment`，`level` 為 `debug`、`info`、`warning` 或 `error`。
- `logged_at` 為各服務的本機時間，時鐘不一致時，不同服務之間的先後順序可能有誤差。
- `payload` 的欄位依 `event` 而異，前端以原始內容顯示。

## 四、WebSocket 與金流回呼

### WebSocket

`/api/v1/events/{event_id}/seats/stream`。訊息格式與客戶端規則見 `DESIGN.md`「即時座位圖」。客戶端不需傳送任何訊息，收到的內容一律忽略。

| 情況 | 行為 | 前端 |
|---|---|---|
| `Origin` 不在允許清單 | 以 403 拒絕握手 | 不會發生於正常使用 |
| 未登入，或連線期間憑證失效 | 以 `4401` 關閉 | 導向登入頁 |
| 活動不存在，或無權得知其存在 | 以 `4404` 關閉 | 顯示找不到活動，不重連 |
| 停止服務 | 以 `1012` 關閉 | 自動重連 |
| 即時連線數已達上限（`DESIGN.md` R10） | 以 `1013` 關閉 | 自動重連 |
| 其他 | 其他關閉代碼，例如系統錯誤為 `1011` | 自動重連 |

- `seats` 訊息另有 `oldest_change_at`，為這則訊息中最早一筆變化的時間，只供量測推送的延遲。
- 連線期間活動被刪除時，同樣以 `4404` 關閉。
- `heartbeat` 的 `sent_at` 為送出的時間，由 API 的時鐘取得，只能與同一條連線的其他 `heartbeat` 比較（`DESIGN.md` R9）。
- 訊息不壓縮。客戶端傳送達到 100 則訊息，或單一訊息超過 4KB 時，會中斷連線。
- 只能以 `@requires_login` 宣告授權，沒有定義角色不符時的關閉代碼。

未登入與找不到活動時，必須先接受連線再關閉。瀏覽器無法讀取握手失敗的狀態碼，直接拒絕會讓前端無法分辨原因而不斷重連。

### 金流回呼的簽章

金流服務與平台使用同一份定義：

| 項目 | 定義 |
|---|---|
| 標頭 | `X-Payment-Signature` |
| 格式 | `sha256=` 加上 64 個小寫十六進位字元 |
| 演算法 | HMAC-SHA256 |
| 金鑰 | 兩個服務共用的環境變數 `PAYMENT_CALLBACK_SECRET`，以 UTF-8 編碼 |
| 涵蓋的內容 | 請求內容的原始 bytes。不包含路徑、標頭與時間戳 |

- **傳送端**：先產生要送出的 bytes，再對同一份 bytes 計算簽章，不可在計算後重新序列化。
- **接收端**：在解析 JSON 之前，以收到的原始 bytes 驗證，並使用固定時間的比較（例如 `hmac.compare_digest`）。

測試向量，兩個服務的單元測試都包含同一份。內容為一行、結尾沒有換行，共 103 bytes：

```json
{"payment_id":9001,"status":"succeeded","amount":10080,"request_id":"9f2c41d87b3e4a5f8c6d1e2f3a4b5c6d"}
```

```text
金鑰：test-secret
X-Payment-Signature: sha256=d932ad3d6e418243cf94156a203787cfe8813a8d3f188fe86edf7761c08aa0c6
```

依序檢查：

| 檢查 | 不符合時 |
|---|---|
| 簽章 | 401 `invalid_signature` |
| 欄位格式 | 422 `validation_failed` |
| 付款存在 | 404 `not_found` |
| 金額與付款紀錄相同 | 422 `payment_amount_mismatch`，付款狀態不變，並記錄錯誤日誌 |

通過後回覆 200 與 `{}`，包含重複的回呼，以及訂單已逾時而轉為退款的情況（B2）。金流服務不需依回應做任何處理。

## 五、錯誤 code

既有的 `code` 見 `DESIGN.md`「錯誤格式」，意義不變。

### 新增的 code

| 狀態碼 | `code` | 使用時機 |
|---|---|---|
| 400 | `bad_request` | 無法解析的 HTTP 請求，由 Gateway 或框架產生，例如網址格式錯誤或標頭過大，以及內容不是合法的 UTF-8 或巢狀過深。一般的 JSON 格式錯誤仍為 `validation_failed` |
| 401 | `invalid_signature` | 金流回呼的簽章缺少或錯誤。不使用 `unauthenticated`，避免與登入憑證混淆 |
| 405 | `method_not_allowed` | 路徑存在但不支援此方法。框架預設的錯誤也必須使用共同的格式 |
| 409 | `event_already_published` | 發布後修改區域或售票時間，或匯入座位（E1、E8） |
| 409 | `zone_has_seats` | 移除已有座位的區域 |
| 409 | `sale_period_ended` | 發布售票結束時間已過的草稿（E11）。不使用 `sale_not_open`，因為該 `code` 的提示是給購票者看的 |
| 409 | `job_not_ready` | job 尚未完成就下載錯誤報告；或匯出尚未完成或已失敗時下載報表 |
| 410 | `export_expired` | 報表已超過保留時間（P5） |
| 422 | `payment_amount_mismatch` | 金流回呼的金額與付款紀錄不同 |
| 429 | `too_many_uploads` | 同時上傳的檔案過多，稍後以相同的檔案重試即可（I21） |
| 429 | `too_many_exports` | 自己未完成的匯出已達上限，須等待完成或刪除其中一個（P13） |

使用者會看到的文字由前端依 `code` 產生。共用的文字位於 `frontend/src/shared/errors/messages.ts`，購票與訂單專用的位於 `frontend/src/features/events/PurchaseError.tsx` 與 `frontend/src/features/orders/OrderPanel.tsx`。

### 補充的 details

| `code` | `details` 的內容 |
|---|---|
| `validation_failed` | `{ "fields": [{ "field": "quantity", "message": "…" }] }`。巢狀的欄位為 `zones.0.price` 的格式 |
| `version_conflict` | `{ "current_version": 4 }` |
| `import_in_progress` | `{ "import_id": 88 }`，供前端連結到進度 |
| `file_too_large` | `{ "max_bytes": 20971520 }`；由 Nginx 產生時不提供 |
| `job_not_ready` | `{ "status": "running" }` |
| `too_many_exports` | `{ "limit": 3 }` |
| `seats_unavailable` | `{ "seat_ids": [502] }`；系統配位時不提供 |
| `sale_not_open` | `{ "reason": "ended" }` |
| `purchase_limit_exceeded` | `{ "limit": 4, "remaining": 1 }` |
| `order_state_conflict` | `{ "status": "cancelled" }` |

後四項的內容已定於 `DESIGN.md`，此處只決定欄位名稱。

## 六、本文件補充的決定

| 項目 | 決定 | 理由 |
|---|---|---|
| idempotency key | `Idempotency-Key` 標頭 | 慣用做法，且不屬於訂單的內容，不需從內容雜湊中排除 |
| 活動的 version | 請求內容的 `version` 欄位 | 失敗為 409 而不是 `If-Match` 標準的 412 |
| 重複上傳相同檔案 | 200；新 job 為 202 | 不需另外的欄位即可分辨 |
| 回呼簽章 | `X-Payment-Signature: sha256=<hex>`，涵蓋原始內容 | 不受 JSON 序列化差異影響；前綴保留更換演算法的空間 |
| 不需登入的端點 | 六個，見第二節 | 其餘一律需要登入 |
| Admin 專用的端點 | 一律放在 `/admin` 之下 | 整組套用同一條規則，不易遺漏 |
| 權限不足時的狀態碼 | 可得知其存在為 403，否則為 404 | 與 `DESIGN.md` 的 404 定義一致 |
| 重送成功的訂單 | `server_time` 使用目前時間，並加上 `Idempotency-Replayed` | 保存的時間會讓倒數錯誤 |
| WebSocket 找不到活動 | 先接受再以 `4404` 關閉 | 瀏覽器讀不到握手失敗的原因 |
| 匯出 job 的存取 | job 建立者與 Admin，並重新檢查報表權限 | 角色可能在匯出後改變 |
| 重複建立匯出 | 沿用未完成的 job 時為 200，新 job 為 202 | 與匯入一致 |
| 座位配置的快取 | 以 `ETag` 確認，不設定期限 | 重新建立資料庫後活動編號會由 1 重新開始，設定期限時，瀏覽器會將先前的座位圖用於另一場活動 |
| `seat_number` | 正整數；`row_label` 與 `zone_code` 為文字 | 題目未規定型別；整數才能確定座位的順序，也避免 `1` 與 `01` 被視為不同座位 |
| 檔案上限 | 20MB 以 20 × 1024 × 1024 bytes 計算 | 題目未規定；採較寬的解讀 |

## 七、使用範例

以 curl 走過匯入座位與匯出報表，指令在專案的根目錄執行。範例使用 bash 語法，Windows 請以 Git Bash 或 WSL 執行。操作介面使用相同的端點。

**登入，並建立有四個區域的草稿**

```bash
API=http://localhost:8080/api/v1

curl -s -c /tmp/cookies.txt -H 'Content-Type: application/json' $API/auth/login \
  -d '{"email": "user@example.com", "password": "user-password"}'

curl -s -b /tmp/cookies.txt -H 'Content-Type: application/json' $API/events -d '{
  "title": "匯入測試", "category": "演唱會", "venue": "範例體育館",
  "sale_starts_at": "2026-12-24T00:00:00Z", "sale_ends_at": "2027-12-31T00:00:00Z",
  "zones": [{"zone_code": "A", "price": 4800}, {"zone_code": "B", "price": 3600},
            {"zone_code": "C", "price": 2400}, {"zone_code": "D", "price": 1200}]}'
```

**匯入座位**：以下範例的活動、匯入與匯出的編號，都須換成回傳的值。先上傳第一個檔案，並查詢進度：

```bash
curl -s -b /tmp/cookies.txt $API/events/1/imports -F file=@sample-data/seats.csv
curl -s -b /tmp/cookies.txt $API/events/1/imports/1
```

同一活動一次只能有一個匯入，`status` 為 `succeeded` 後才能上傳下一個檔案，否則會得到 `import_in_progress`：

```bash
curl -s -b /tmp/cookies.txt $API/events/1/imports -F file=@sample-data/seats-with-errors.csv -F mode=skip_invalid
curl -s -b /tmp/cookies.txt $API/events/1/imports/2
```

第二個匯入也完成後，下載錯誤報告：

```bash
curl -s -b /tmp/cookies.txt $API/events/1/imports/2/errors.csv
```

**匯出報表**：在背景產生，`timezone` 可省略，預設為 `Asia/Taipei`。先建立，並查詢進度：

```bash
curl -s -b /tmp/cookies.txt -H 'Content-Type: application/json' $API/events/1/exports -d '{"timezone": "Asia/Taipei"}'
curl -s -b /tmp/cookies.txt $API/events/1/exports/1
```

`status` 為 `succeeded` 後下載，否則會得到 `job_not_ready`，而 `/tmp/report.xlsx` 的內容會是錯誤訊息：

```bash
curl -s -b /tmp/cookies.txt $API/events/1/exports/1/file -o /tmp/report.xlsx
```

不再需要時刪除，執行中也可以：

```bash
curl -s -b /tmp/cookies.txt -X DELETE $API/events/1/exports/1
```
