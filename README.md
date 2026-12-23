# 高併發活動搶票與即時監控平台

讓數千名使用者在同一秒搶購有限座位的活動搶票平台，並附有供營運人員與管理者使用的即時監控後台。

- **搶票**：即時座位圖，可自己選位或由系統配位。同一個座位不重複售出，每人每場活動最多 4 張，逾時未付款自動釋放座位。
- **付款**：獨立的模擬金流服務以回呼通知結果，可模擬延遲、重複、遺失與失敗。
- **活動管理**：建立、修改、發布與刪除活動，以 CSV 或 JSON 批量匯入座位，匯出 Excel 銷售報表。
- **監控與管理**：每秒更新的系統指標、告警、訂單與使用者管理，並可用 `request_id` 查詢一個請求經過的各服務的日誌。

正式壓測中，3,000 個虛擬使用者搶購 10,000 個座位時約為 1,440 RPS、p95 低於 0.2 秒、系統錯誤率 0%，2,000 條即時連線沒有漏掉任何事件，每一輪結束後的一致性檢查全部通過。測試條件與限制見 [LOADTEST.md](LOADTEST.md)。

## 快速開始

本地運行與部署使用相同的指令。需要 Docker Desktop，或 Docker Engine 搭配 Compose 2.24.4 以上。不需安裝 Python 與 Node，也不需建立 `.env`。

```bash
docker compose up -d --build
```

第一次啟動時會自動建立資料表與測試帳號。啟動後：

1. 建立並發布一個立即開賣的活動，有 4 個區域、共 10,000 個座位：

   ```bash
   docker compose exec api python -m app.tools.seats scenario-a
   ```

2. 開啟 <http://localhost:8080>，以下方的測試帳號登入。

### 測試帳號

啟動時自動建立。密碼可在 `.env` 修改，但只在帳號尚未建立時生效。

| 角色 | Email | 密碼 | 可使用的功能 |
|---|---|---|---|
| Admin | `admin@example.com` | `admin-password` | 管理所有活動與訂單、監控、使用者管理、日誌查詢 |
| User | `user@example.com` | `user-password` | 建立活動、匯入座位、購票，以及自己活動的報表 |
| Viewer | `viewer@example.com` | `viewer-password` | 瀏覽活動與座位，以及所有活動的報表 |

自行註冊的帳號一律為 User。

### 操作介面

| 功能 | 位置 | 可使用的角色 |
|---|---|---|
| 瀏覽活動、即時座位圖 | 活動列表與活動頁 | 全部 |
| 選位或配位、付款、取消訂單 | 活動頁、「我的訂單」 | Admin、User |
| 建立活動 | 活動列表的「建立活動」 | Admin、User |
| 修改、發布、刪除活動，匯入座位 | 活動頁的「管理活動」；由列表點選草稿時直接進入 | Admin、活動建立者 |
| 匯出報表 | 活動頁或管理頁的「報表」 | Admin、活動建立者、Viewer |
| 提前結束售票 | 活動頁 | Admin |
| 監控與告警、訂單、使用者、日誌查詢 | 上方的導覽列 | Admin |

## 系統架構

瀏覽器的請求都經由 Nginx 分流到多個 API 副本。訂單與座位的狀態只以 PostgreSQL 為準，背景工作由獨立的 worker 執行。架構圖、資料流向與元件職責見 **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**。

| 服務 | 用途 |
|---|---|
| `gateway` | Nginx，提供操作介面並轉送 API，是唯一對外開放的服務，使用主機的 port 8080，預設只接受這台電腦的連線 |
| `api` | FastAPI，預設 4 個副本 |
| `worker-short`、`worker-batch` | 背景工作。前者負責逾時釋放、付款結果查詢、退款與座位事件編號，後者負責座位匯入與報表匯出 |
| `payment-service` | 模擬金流 |
| `postgres` | 資料庫，資料保存在 volume `ticket-app_postgres-data` |
| `init` | 一次性的初始化程序，完成後狀態為 `Exited (0)` |

## 技術棧

| 類別 | 技術 |
|---|---|
| 後端 | Python 3.13、FastAPI、SQLAlchemy 2（Core）、asyncpg、Alembic、XlsxWriter |
| 資料庫 | PostgreSQL 18 |
| 前端 | React 19、TypeScript 6、Vite 8、Ant Design 6、TanStack Query 5、ECharts 6，座位圖以 Canvas 繪製 |
| 即時推送 | WebSocket |
| 部署 | Docker Compose、Nginx 1.29 |
| 測試 | pytest、Vitest、Testing Library |
| 壓測 | k6 |

選型的替代方案與取捨見 [DESIGN.md](DESIGN.md) 第二節。

## 部署與設定

- **調整參數**：將 `.env.example` 複製為 `.env` 後修改，再執行一次啟動指令。每個參數的用途、單位與預設值都寫在檔案內。
- **主機的 CPU 或記憶體不足**：設定 `API_REPLICAS` 減少 API 副本。
- **port 8080 已被使用**：設定 `GATEWAY_PORT`。
- **讓其他裝置連線**：設定 `GATEWAY_BIND_ADDRESS`，並先更換預設的密碼與金鑰，說明見 `.env.example`。
- **查看日誌**：`docker compose logs -f --no-log-prefix api`，每行為一筆 JSON。
- **停止**：`docker compose down`。加上 `-v` 會一併刪除資料庫內容。

## API 文件

啟動後開啟 <http://localhost:8080/api/v1/docs>（Swagger UI）。先執行 `POST /auth/login`，之後的請求會自動帶上登入憑證。

端點、授權規則、錯誤代碼與 curl 範例見 [docs/API.md](docs/API.md)。

## 測試資料

座位匯入用的範例檔位於 `sample-data`，欄位為 `zone_code,row_label,seat_number`，活動需有 A、B、C、D 四個區域：

| 檔案 | 內容 |
|---|---|
| `seats.csv`、`seats.json` | 各 200 個座位，可先後匯入同一個活動 |
| `seats-with-errors.csv` | 10 列，包含各種錯誤。先匯入 `seats.csv` 時有 7 列錯誤，其中 1 列為座位已存在 |
| `seats-100000.csv` | 100,000 個座位，約 2 秒匯入完成。包含上述兩個檔案的所有座位，請匯入另一個活動 |

- 只有草稿可以匯入，匯入完成並發布後才能購票。
- `all_or_nothing`（預設）有任何錯誤就不寫入，`skip_invalid` 只略過錯誤的列。

也可以不使用檔案，直接替既有的草稿產生座位，`--event-id` 須換成草稿的編號，且該區域不可已有相同位置的座位（例如已匯入 `seats.csv`）：

```bash
docker compose exec api python -m app.tools.seats generate --event-id 1 --zone A --rows 50 --seats-per-row 50
```

## 執行測試

一行指令執行全部測試，包含單元、整合與併發測試，以及 `payment-service` 與前端的測試：

```bash
docker compose -f compose.test.yaml run --build --rm tests
```

- 所需時間：12 CPU 的 Mac 約 4 分鐘，4 CPU 的 Linux 約 6～8 分鐘。
- 整合測試使用與正式環境相同的 PostgreSQL 18，並啟動一整組服務，驗證 Gateway、兩個 API 副本與金流服務。
- 使用獨立的 Compose 專案與資料庫，不影響開發用的資料，也不占用主機的 port。
- 測試結束後服務仍會保留，方便下次執行。清除方式為 `docker compose -f compose.test.yaml down`。
- 50 萬筆訂單的匯出需要較長的時間，因此不包含在內，執行方式見 [docs/MEASUREMENTS.md](docs/MEASUREMENTS.md#報表匯出)。

只執行部分測試與前端的開發方式見 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)。

## 壓測

以 `loadtest/run.sh` 依序執行所有情境並保存結果，步驟與參數見 [loadtest/README.md](loadtest/README.md)，結果與瓶頸分析見 [LOADTEST.md](LOADTEST.md)。

隨時可檢查座位、訂單、額度、付款與座位事件是否一致，不通過時結束代碼為 1：

```bash
docker compose exec api python -m app.tools.consistency
```

## 已知問題與未完成項目

括號內為 [DESIGN.md](DESIGN.md) 第一節的規格編號。

**購票**

- Admin 代為取消未付款的訂單時，購買人若在同一瞬間付款成功，會直接退款（U28）。購買人自己在兩個視窗分別付款與取消時也相同。
- 結果不明的下單（例如逾時）只在同一個頁面內沿用 idempotency key，離開後不保留（U5）。
- 下單使用的 idempotency key 不會自動清除（B32）。
- 座位圖延遲或重新同步期間，畫面提示「你仍可下單」，但若畫面上沒有可購買的座位，下單的表單仍會隱藏，須等畫面更新後才能下單（B28）。
- 即時座位圖的訊息不壓縮，觀看人數很多時流量較大，2,000 條連線約為每秒 32MB。

**座位匯入與報表**

- 座位檔案上傳期間仍可發布活動。發布成功後，上傳中的檔案會被拒絕，且不能再匯入座位（E8）。
- 匯入失敗的原因不在檔案內時（例如事後才補上缺少的區域），相同的檔案無法以相同模式重新匯入，須改用另一種模式或修改檔案（I4）。
- 批次 worker 被暫停而非終止時，進行中的匯入與匯出會停住，活動也無法發布或刪除，直到 worker 恢復或重新啟動。此時不會觸發告警（M11）。
- 已完成的報表沒有次數上限，每個檔案在資料庫保留約 25 小時，除非自行刪除（P6）。
- 失去某活動的報表權限後，無法刪除自己在該活動未完成的匯出，須等它結束才會釋出名額（P14）。

**監控與日誌**

- 告警只顯示在監控頁，每秒更新。Admin 停在其他頁面時沒有提示，也沒有外部通知（M4）。
- Gateway 的日誌只輸出到標準輸出，因此日誌查詢看不到（M12）；它自行產生的 502 與 504 也不計入錯誤率（M9）。
- 日誌與指標不會自動清除（M6）。

**安全與部署**

- 沒有限制登入的嘗試次數，也沒有限制單一使用者的即時連線數（R10）。
- 資料庫的網路中斷卻沒有關閉連線時，進行中的一般請求沒有查詢的時間上限，會一直等待並占用連線。
- Swagger UI 的網頁資源由 CDN 載入，無法連上網路時看不到畫面，但不影響 API。

**沒有實作**

- 行動裝置版面與多語系，操作介面只有桌面版的繁體中文。
- 連號座位的配位（B14）、Email 驗證與忘記密碼。
- 監控的歷史區間查詢。

## 相關文件

| 文件 | 內容 |
|---|---|
| [DESIGN.md](DESIGN.md) | 設計假設、選型與取捨、設計問答 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 系統架構圖、元件職責、資料夾說明 |
| [docs/API.md](docs/API.md) | 端點、授權規則、資料格式與錯誤代碼 |
| [LOADTEST.md](LOADTEST.md) | 正式壓測的結果與瓶頸分析 |
| [docs/MEASUREMENTS.md](docs/MEASUREMENTS.md) | 開發期間的量測，設計決定的依據 |
| [AI_USAGE.md](AI_USAGE.md) | AI 工具的使用方式與代表性的錯誤，完整清單見 [docs/AI_ERROR_LOG.md](docs/AI_ERROR_LOG.md) |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | 開發方式與慣例 |
| [docs/PLAN.md](docs/PLAN.md) | 開發計畫與進度 |
| [PROBLEM.md](PROBLEM.md) | 題目原文 |
