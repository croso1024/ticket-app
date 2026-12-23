# 開發指南

修改這個專案時需要的指令與慣例。啟動服務與執行全部測試的方式見 [README.md](../README.md)，元件與資料夾見 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 前端開發伺服器

需要 Node 22.18 以上的 22.x、24.x，或 26 以上，並先啟動後端的服務。修改後立即更新畫面，不必重新建置 Gateway：

```bash
cd frontend
npm ci
API_TARGET=http://127.0.0.1:8080 npm run dev   # 網址為 http://127.0.0.1:5173
```

- **必須允許開發伺服器的來源**：後端會以 403 拒絕不在 `ALLOWED_ORIGINS` 的網頁（`DESIGN.md` A14）。在 `.env` 加入下列設定後重新啟動服務。此設定會取代整份預設清單，因此也要包含 Gateway 的網址：

  ```bash
  ALLOWED_ORIGINS=http://localhost:8080,http://127.0.0.1:8080,http://127.0.0.1:5173
  ```

- **沒有設定 `API_TARGET` 時轉送到 8081**，供另外啟動的一組服務使用，見[同時執行多組服務](#同時執行多組服務)。
- **使用模擬資料**：以 `VITE_MOCK` 指定領域，以逗號分隔，其餘仍使用真正的 API，例如 `VITE_MOCK=events,seats npm run dev`。可用的領域為 `events`、`orders`、`seats`、`imports`（須同時指定 `events`）、`admin`、`monitoring` 與 `reports`。帳號一律使用真正的 API，因此仍需要後端。如何在 console 重現特定的狀態，見 `frontend/src/mocks/browser.ts` 的註解。

型別檢查、lint 與測試，不需要後端的服務。需要 Gateway 的 17 項會略過，由[全部測試](../README.md#執行測試)涵蓋：

```bash
cd frontend
npm run check
```

## 執行部分測試

```bash
# 路徑以 backend 為起點。指定路徑時不執行 payment-service 與前端的測試
docker compose -f compose.test.yaml run --build --rm tests python scripts/run_tests.py tests/unit
```

模擬金流服務的測試不需要資料庫，可單獨執行，見 [payment-service/README.md](../payment-service/README.md)。

## 同時執行多組服務

三個 Compose 檔案的專案名稱都是固定的，因此從不同的資料夾啟動時，仍會取代同一組容器並共用資料庫。要同時執行多組時，每次都指定專案名稱與 port：

```bash
GATEWAY_PORT=8081 docker compose -p ticket-app-second up -d --build
docker compose -p ticket-app-second-test -f compose.test.yaml run --build --rm tests
```

- 不要在 `.env` 設定 `COMPOSE_PROJECT_NAME`，否則開發與測試會使用同一個專案。
- cookie 不區分 port。同時開啟兩組時，分別使用 `localhost` 與 `127.0.0.1`，否則登入會互相覆蓋。

## 新增功能時

| 新增的內容 | 同時要做的事 | 沒有做時由誰發現 |
|---|---|---|
| API 端點 | 標示 `@requires`、`@requires_login` 或 `@public`，並加入 [API.md](API.md) 的端點表 | 啟動時的檢查、`test_authorization.py` |
| 錯誤 `code` | 寫入 `API.md` 或 `DESIGN.md`，並在 `frontend/src/shared/errors/messages.ts` 加入使用者看得懂的文字 | `test_errors.py` 只檢查文件。前端沒有對應的文字時，一律顯示為系統錯誤，須自行加入 `messages.test.ts` |
| 環境變數 | 加入 `compose.yaml` 與 `.env.example`，兩者的預設值必須相同 | `test_config.py` |
| 前端的第一層路徑 | 同步修改 `infra/gateway/nginx.conf`，否則重新整理時得到 404 | `routes.test.ts` |
| 每次請求或輪詢都執行的查詢 | 加入 `test_query_plans.py`。統計資料過舊時 PostgreSQL 可能選錯索引，索引存在不代表會使用 | 沒有自動檢查 |
| 保護資料正確性的鎖或檢查 | 加入併發測試，並實際拿掉保護一次，確認測試會失敗 | 沒有自動檢查 |

**背景工作**

- 在 `backend/app/worker/tasks.py` 的 `get_tasks` 登記。領取一批後以 `process_each` 處理：每筆的日誌帶有各自的請求編號，一筆失敗不影響其他筆。
- 輪詢的查詢不可使用 `clock_timestamp()` 篩選：PostgreSQL 無法用它搜尋索引，每次都要讀過所有資料。單獨執行的查詢使用 `now()`。
- 測試以 `backend/tests/support/worker.py` 的 `run_task` 執行一次指定的工作。

**Gateway**

- 在 `nginx.conf` 的 `location` 內使用 `add_header`，會取代外層所有的 `add_header`，包含 `X-Request-ID`。`proxy_set_header` 也相同。

**前端**

- 版面與配色依[設計稿](https://claude.ai/artifact/6otHeowiSnBEVJyMgnvno4#page-3f93798dabc7)實作，不需登入即可檢視，其中「10 帳號與管理」依已實作的畫面補繪。所有畫面都已完成，設計稿與既有的畫面或 `DESIGN.md` 不同時，以後兩者為準；新的畫面使用 Ant Design 標準元件，並沿用 `app/theme.ts` 的配色。
- 只依 `error.code` 判斷，不依 `message` 或狀態碼（`DESIGN.md`「錯誤格式」）。
- 狀態標籤使用 `shared/StatusTag.tsx`，錯誤使用 `shared/errors`，無法復原的操作使用 `shared/ConfirmModal.tsx`，以 `cursor` 分頁的列表於操作後以 `shared/cursorList.ts` 更新。
- 測試填寫整個表單時以貼上代替逐字輸入。與後端的併發測試同時執行時 CPU 會滿載，逐字輸入可能超過時間上限；檢查輸入行為的測試除外。
- React Router 使用 7，因為 8 需要 Node 22.22 以上；TypeScript 使用 6.0，因為 `typescript-eslint` 尚未支援 7。
