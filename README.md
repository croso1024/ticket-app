# 高併發活動搶票與即時監控平台

讓大量使用者同時搶購有限座位的活動搶票平台，並附有供營運人員與管理者使用的即時流量監控後台。

> 開發中。目前可啟動所有後端服務，並以 API 完成註冊、建立活動、下單、付款、取消與退款；還沒有操作介面。進度見 [docs/PLAN.md](docs/PLAN.md)。

## 啟動

需要 Docker Desktop，或 Docker Engine 搭配 Compose 2.24.4 以上。不需安裝 Python，也不需建立 `.env`。

```bash
docker compose up -d --build
```

服務網址為 <http://localhost:8080>。第一次啟動時，初始化程序會先建立資料表與測試帳號，完成後才啟動其他服務。

| 服務 | 用途 |
|---|---|
| `gateway` | Nginx，唯一對外開放的服務，使用主機的 port 8080，預設只接受這台電腦的連線 |
| `api` | FastAPI，預設 2 個副本 |
| `worker-short`、`worker-batch` | 背景工作。前者負責逾時釋放、付款結果查詢與退款，後者目前沒有工作 |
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

## 執行測試

一行指令執行全部測試，包含 `payment-service`：

```bash
docker compose -f compose.test.yaml run --build --rm tests
```

- 使用獨立的 Compose 專案與資料庫，不影響開發用的資料，也不占用主機的 port。
- 除了單元、整合與併發測試，也會啟動一整組服務，驗證 Gateway、兩個 API 副本與金流服務。
- 只執行部分測試時，在指令後加上 `python scripts/run_tests.py tests/unit`，路徑以 `backend` 為起點。
- 測試結束後服務仍會保留，方便下次執行。清除方式為 `docker compose -f compose.test.yaml down`。

## 壓測

步驟、參數與解讀方式見 [loadtest/README.md](loadtest/README.md)，結果記錄於 [LOADTEST.md](LOADTEST.md)。

隨時可檢查座位、訂單、額度、付款與座位事件是否一致，不通過時結束代碼為 1：

```bash
docker compose exec api python -m app.tools.consistency
```

## API 文件

啟動後開啟 <http://localhost:8080/api/v1/docs>（Swagger UI）。先執行 `POST /auth/login`，之後的請求會自動帶上登入憑證。

端點、授權與錯誤代碼的完整定義見 [docs/API.md](docs/API.md)。

## 技術棧

後端為 Python 3.13、FastAPI、SQLAlchemy Core 與 PostgreSQL 18，以 Nginx 作為 Gateway，並以 Docker Compose 部署。選型與取捨見 [DESIGN.md](DESIGN.md) 第二節。

## 已知問題與未完成項目

- 尚未實作：座位匯入、即時座位圖、活動列表與修改、監控與告警、Excel 報表、操作介面。
- 目前沒有查詢座位編號的 API，指定座位下單時須由資料庫取得編號；指定區域與張數則不需要。
- 下單使用的 idempotency key 不會自動清除（`DESIGN.md` B32）。
- Swagger UI 的網頁資源由 CDN 載入，無法連上網路時看不到畫面，但不影響 API。
- 沒有限制登入的嘗試次數。

## 相關文件

| 文件 | 內容 |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 系統架構圖、元件職責、資料夾說明 |
| [DESIGN.md](DESIGN.md) | 設計假設、取捨與設計問答 |
| [LOADTEST.md](LOADTEST.md) | 壓測結果與瓶頸分析 |
| [AI_USAGE.md](AI_USAGE.md) | AI 工具使用紀錄 |
| [PROBLEM.md](PROBLEM.md) | 題目原文 |
