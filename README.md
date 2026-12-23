# 高併發活動搶票與即時監控平台

讓大量使用者同時搶購有限座位的活動搶票平台，並附有供營運人員與管理者使用的即時流量監控後台。

> 功能已全部完成，正式壓測尚未進行。進度見 [docs/PLAN.md](docs/PLAN.md)。

## 本地運行與 Docker 部署

本地運行與部署使用相同的指令。需要 Docker Desktop，或 Docker Engine 搭配 Compose 2.24.4 以上。不需安裝 Python 與 Node，也不需建立 `.env`。

```bash
docker compose up -d --build
```

服務網址為 <http://localhost:8080>。第一次啟動時，初始化程序會先建立資料表與測試帳號，完成後才啟動其他服務。

| 服務 | 用途 |
|---|---|
| `gateway` | Nginx，提供操作介面並轉送 API，是唯一對外開放的服務，使用主機的 port 8080，預設只接受這台電腦的連線 |
| `api` | FastAPI，預設 4 個副本。主機的 CPU 或記憶體不足時，可設定 `API_REPLICAS` 減少 |
| `worker-short`、`worker-batch` | 背景工作。前者負責逾時釋放、付款結果查詢、退款與座位事件編號，後者負責座位匯入與報表匯出 |
| `payment-service` | 模擬金流 |
| `postgres` | 資料庫，資料保存在 volume `ticket-app_postgres-data` |
| `init` | 一次性的初始化程序，完成後狀態為 `Exited (0)` |

- **調整參數**：將 `.env.example` 複製為 `.env` 後修改，再執行一次啟動指令。每個參數的用途、單位與預設值都寫在檔案內。
- **port 8080 已被使用**：設定 `GATEWAY_PORT`。
- **讓其他裝置連線**：設定 `GATEWAY_BIND_ADDRESS`，並先更換預設的密碼與金鑰，說明見 `.env.example`。
- **查看日誌**：`docker compose logs -f api`，每行為一筆 JSON。
- **停止**：`docker compose down`。加上 `-v` 會一併刪除資料庫內容。

## 測試帳號

啟動時自動建立。密碼可在 `.env` 修改，但只在帳號尚未建立時生效。

| 角色 | Email | 密碼 |
|---|---|---|
| Admin | `admin@example.com` | `admin-password` |
| User | `user@example.com` | `user-password` |
| Viewer | `viewer@example.com` | `viewer-password` |

## 測試資料

建立並發布一個 10,000 個座位的活動（4 個區域，各 50 排 × 50 個座位），立即開賣，並輸出活動編號：

```bash
docker compose exec api python -m app.tools.seats scenario-a
```

替既有的草稿產生座位：

```bash
docker compose exec api python -m app.tools.seats generate --event-id 1 --zone A --rows 50 --seats-per-row 50
```

## 匯入座位

在活動的管理頁上傳 CSV 或 JSON，可看到進度、結果與錯誤列。只有草稿可以匯入，匯入完成並發布後才能購票。`sample-data` 內有以下範例檔，活動需有 A、B、C、D 四個區域：

| 檔案 | 內容 |
|---|---|
| `seats.csv`、`seats.json` | 各 200 個座位，可先後匯入同一個活動 |
| `seats-with-errors.csv` | 10 列，包含各種錯誤。先匯入 `seats.csv` 時有 7 列錯誤，其中 1 列為座位已存在 |
| `seats-100000.csv` | 100,000 個座位，約 2 秒匯入完成。與 `seats.csv` 有相同的座位，請匯入另一個活動 |

也可以使用 API：

```bash
API=http://localhost:8080/api/v1
# 登入，並建立有四個區域的草稿
curl -s -c /tmp/cookies.txt -H 'Content-Type: application/json' $API/auth/login \
  -d '{"email": "user@example.com", "password": "user-password"}'
curl -s -b /tmp/cookies.txt -H 'Content-Type: application/json' $API/events -d '{
  "title": "匯入測試", "category": "演唱會", "venue": "範例體育館",
  "sale_starts_at": "2026-12-24T00:00:00Z", "sale_ends_at": "2027-12-31T00:00:00Z",
  "zones": [{"zone_code": "A", "price": 4800}, {"zone_code": "B", "price": 3600},
            {"zone_code": "C", "price": 2400}, {"zone_code": "D", "price": 1200}]}'

# 以回傳的活動編號上傳。同一活動一次只能有一個匯入，因此完成後才能上傳下一個檔案
curl -s -b /tmp/cookies.txt $API/events/1/imports -F file=@sample-data/seats.csv
curl -s -b /tmp/cookies.txt $API/events/1/imports -F file=@sample-data/seats-with-errors.csv -F mode=skip_invalid

# 以回傳的 job 編號查詢進度與下載錯誤報告
curl -s -b /tmp/cookies.txt $API/events/1/imports/2
curl -s -b /tmp/cookies.txt $API/events/1/imports/2/errors.csv
```

- **格式**：欄位為 `zone_code,row_label,seat_number`。CSV 第一列必須是標題列，JSON 為物件陣列，皆為 UTF-8。上限 20MB、100,000 列。
- **模式**：`all_or_nothing`（預設）有任何錯誤就不寫入，`skip_invalid` 只略過錯誤的列。
- 匯入進行中時，活動無法發布，也無法上傳其他檔案。相同的檔案不會重複匯入。

## 匯出報表

由活動頁或管理頁的「報表」匯出，選擇時區後在背景產生，完成後即可下載。也可以使用 API，沿用上方登入後的 cookie，`timezone` 可省略，預設為 `Asia/Taipei`：

```bash
curl -s -b /tmp/cookies.txt -H 'Content-Type: application/json' $API/events/1/exports -d '{"timezone": "Asia/Taipei"}'

# 以回傳的 job 編號查詢進度，status 為 succeeded 後下載
curl -s -b /tmp/cookies.txt $API/events/1/exports/1
curl -s -b /tmp/cookies.txt $API/events/1/exports/1/file -o report.xlsx

# 刪除，執行中也可以
curl -s -b /tmp/cookies.txt -X DELETE $API/events/1/exports/1
```

- 包含摘要、區域彙總與訂單明細三個工作表。只有活動的建立者、Admin 與 Viewer 可以匯出，檔案保留 24 小時。
- 每人最多 3 個未完成的匯出，所有活動合計；超過時須等待完成，或刪除其中一個（`DESIGN.md` P13、P14）。
- 三個工作表的數字互相吻合，但匯出途中有訂單改變時，不代表單一時間點（`DESIGN.md` P8）。

## 操作介面

開啟 <http://localhost:8080>，以上方的測試帳號登入，或自行註冊。

| 功能 | 目前是否可用 |
|---|---|
| 註冊、登入、登出、活動列表 | 可用 |
| 即時座位圖與自己選位、系統配位、付款、取消並退款、我的訂單 | 可用 |
| 提前結束售票（Admin） | 可用，按鈕位於活動頁 |
| 座位匯入 | 可用，位於活動的管理頁，見[匯入座位](#匯入座位) |
| 建立、修改、發布與刪除活動 | 可用。由活動列表的「建立活動」建立草稿，以「我的活動」或活動頁的「管理活動」進入管理頁 |
| 報表（活動建立者、Admin 與 Viewer） | 可用，按鈕位於活動頁，見[匯出報表](#匯出報表) |
| 監控與告警、訂單管理、使用者管理、日誌查詢（Admin） | 可用 |

## 執行測試

一行指令執行全部測試，包含 `payment-service` 與前端：

```bash
docker compose -f compose.test.yaml run --build --rm tests
```

- 使用獨立的 Compose 專案與資料庫，不影響開發用的資料，也不占用主機的 port。
- 除了單元、整合與併發測試，也會啟動一整組服務，驗證 Gateway、兩個 API 副本與金流服務。
- 只執行部分測試時，在指令後加上 `python scripts/run_tests.py tests/unit`，路徑以 `backend` 為起點。只執行前端的測試時，在 `frontend` 執行 `npm ci` 與 `npm run check`，需要 Node 22.12 以上。
- 測試結束後服務仍會保留，方便下次執行。清除方式為 `docker compose -f compose.test.yaml down`。

## 壓測

以 `loadtest/run.sh` 依序執行所有情境並保存結果，步驟、參數與解讀方式見 [loadtest/README.md](loadtest/README.md)，結果記錄於 [LOADTEST.md](LOADTEST.md)。

隨時可檢查座位、訂單、額度、付款與座位事件是否一致，不通過時結束代碼為 1：

```bash
docker compose exec api python -m app.tools.consistency
```

## API 文件

啟動後開啟 <http://localhost:8080/api/v1/docs>（Swagger UI）。先執行 `POST /auth/login`，之後的請求會自動帶上登入憑證。

端點、授權與錯誤代碼的完整定義見 [docs/API.md](docs/API.md)。

## 技術棧

後端為 Python 3.13、FastAPI、SQLAlchemy Core 與 PostgreSQL 18，前端為 React、TypeScript、Vite 與 Ant Design，座位圖以 Canvas 繪製，監控圖表使用 ECharts。以 Nginx 作為 Gateway，並以 Docker Compose 部署。選型與取捨見 [DESIGN.md](DESIGN.md) 第二節。

## 已知問題與未完成項目

- 尚未進行正式壓測（[LOADTEST.md](LOADTEST.md)）。
- Admin 代為取消未付款的訂單時，購買人若在同一瞬間付款成功，會直接退款（`DESIGN.md` U28）。
- 即時座位圖的訊息不壓縮，觀看人數很多時流量較大（`DESIGN.md`「即時座位圖」）。
- 下單使用的 idempotency key 不會自動清除（`DESIGN.md` B32）。
- Swagger UI 的網頁資源由 CDN 載入，無法連上網路時看不到畫面，但不影響 API。
- 沒有限制登入的嘗試次數。
- 座位檔案上傳期間仍可發布活動。發布成功後，上傳中的檔案會被拒絕，且發布後不能再匯入座位（`DESIGN.md` E8）。
- 匯入失敗的原因不在檔案內時（例如事後才補上缺少的區域），相同的檔案無法以相同模式重新匯入，須改用另一種模式或修改檔案（`DESIGN.md` I4）。
- 完成後再匯出報表沒有次數上限，每個檔案在資料庫保留約 25 小時，除非自行刪除（`DESIGN.md` P6）。
- 批次 worker 被暫停而非終止時，進行中的匯入會停住，活動也無法發布，直到 worker 恢復或重新啟動。匯出也會停住，刪除只能釋出名額，無法讓 worker 恢復。
- 失去某活動的報表權限後，無法刪除自己在該活動未完成的匯出，須等它結束才會釋出名額（`DESIGN.md` P14）。
- 操作介面只有桌面版。結果不明的下單（例如逾時）只在同一個頁面內沿用 idempotency key，離開後不保留（`DESIGN.md` U5）。

## 相關文件

| 文件 | 內容 |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 系統架構圖、元件職責、資料夾說明 |
| [DESIGN.md](DESIGN.md) | 設計假設、取捨與設計問答 |
| [LOADTEST.md](LOADTEST.md) | 壓測結果與瓶頸分析 |
| [docs/FRONTEND_PLAN.md](docs/FRONTEND_PLAN.md) | 前端的範圍、進度與開發方式 |
| [AI_USAGE.md](AI_USAGE.md) | AI 工具使用紀錄 |
| [PROBLEM.md](PROBLEM.md) | 題目原文 |
