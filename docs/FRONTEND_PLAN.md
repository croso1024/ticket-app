# 前端開發計畫

分支 `feat/frontend-ticketing` 專用的工作計畫，與訂票核心（`feat/booking-core`）同時進行。整體進度與期限見 [PLAN.md](PLAN.md)，**2026-12-24 上午 10:00 前交付**。

## 目前狀態

- **已完成**：建立分支與本文件。`frontend/` 仍是空的。
- **下一步**：與使用者討論[開工前要決定的事](#開工前要決定的事)，並確認第一輪的項目，之後才開始寫程式。

## 結論

- **開發可以獨立進行**：不需要 migration，程式都在 `frontend/`，與核心幾乎不會改到同一個檔案。
- **驗收不能完全獨立**：多數畫面需要的 API 尚未完成，因此分成兩個階段。
- **核心完成後仍不足以驗收座位圖**：座位配置、座位狀態、WebSocket 與事件編號屬於 `PLAN.md` 第 7 項的後端，不在核心的範圍內，目前沒有人進行。

## 範圍

| 第一輪 | 暫不進行 |
|---|---|
| 註冊、登入、登出 | 監控與告警：API 的回傳欄位尚未定案 |
| 活動列表 | 使用者管理、日誌查詢：API 的回傳欄位尚未寫明 |
| 座位圖購票，包含即時更新 | 建立與修改活動、座位匯入、報表：API 已定案，待第一輪完成後再討論 |
| 訂單付款、我的訂單 | Admin 的訂單管理 |
| 提前結束售票的確認視窗（Admin） | 行動裝置版面、多語系 |
| 每個 `error.code` 的提示 | |

## 依據的文件

**API 與行為規格以核心分支為準**，此分支內的 `docs/API.md` 與 `DESIGN.md` 是較舊的版本：

```bash
git show feat/booking-core:docs/API.md
git show feat/booking-core:DESIGN.md
git show feat/booking-core:docs/PLAN.md   # 核心的進度
```

- 只讀取已提交的內容，不要讀取核心工作區中尚未提交的檔案。
- 每次開始新的工作項目前重新讀取一次。以 `git log feat/booking-core -- docs/API.md DESIGN.md` 查看是否有變更。
- 規格不足或不合理時告知使用者，不要自行修改 `docs/API.md` 或 `DESIGN.md`。
- 設計稿的讀取方式與優先順序見 `CLAUDE.md`「前端設計稿」。

## 工作項目

### 階段一：不需等待其他人

除了註冊與登入直接使用真正的 API，其餘以 mock 開發。mock 必須位於網路層，之後改用真正的 API 時不需修改畫面。

- [ ] **F1. 專案骨架**：React、TypeScript、Vite、Ant Design，以及 API 呼叫、共同錯誤處理、mock 與測試環境
- [ ] **F2. 由 Gateway 提供前端檔案**
  - 標準：`docker compose up -d --build` 後，可由 Gateway 的網址開啟畫面；不存在的 API 路徑仍回覆 JSON 格式的 404
- [ ] **F3. 註冊、登入、登出**：使用真正的 API
  - 標準：三種測試帳號皆可登入；憑證失效時導向登入頁，登入後回到原本的頁面
- [ ] **F4. 活動列表**
- [ ] **F5. 座位圖**：以 Canvas 繪製，包含點選、提示與各種狀態
  - 標準：10,000 個座位可順暢操作；每區、每排的座位數不同時仍正確
- [ ] **F6. 即時座位的同步邏輯**：與畫面分開，可單獨測試
  - 標準：自動化測試涵蓋漏事件、重複與較舊的訊息、較舊的座位 `version`、`heartbeat`、`resync`、斷線重連
- [ ] **F7. 下單與訂單付款**：包含倒數、查詢頻率、取消與退款的各種狀態
  - 標準：自動化測試涵蓋 idempotency key 何時沿用、何時重新產生（B27）
- [ ] **F8. 提前結束售票的確認視窗**
- [ ] **F9. 錯誤提示**：隨 F3～F8 逐步加入，最後逐一核對

### 階段二：後端完成後才能驗收

狀態為 2026-12-22 建立本文件時的情況，最新進度以核心分支的 `docs/PLAN.md` 為準。

| 畫面 | 需要的後端 | 目前狀態 |
|---|---|---|
| 註冊、登入、登出 | 已在 `main` | 階段一即可完整驗收 |
| 下單、我的訂單 | 核心第 3～4 步 | 已提交到核心分支，尚未合併 |
| 付款、取消、退款 | 核心第 5～7 步 | 進行中 |
| 活動列表 | `GET /events`（`PLAN.md` 第 8 項） | 尚無人進行 |
| 座位圖 | 座位配置、座位狀態、WebSocket、事件編號（第 7 項） | 尚無人進行 |
| 提前結束售票 | `POST /admin/events/{event_id}/end-sale`（第 8 項） | 尚無人進行 |

- 階段一完成時，**不可勾選 `PLAN.md` 的第 7 項**。其標準是「斷線重連後畫面正確」，必須以真正的 WebSocket 驗證。
- 以 mock 驗證過的內容要明確標示，不可寫成已完成串接。
- 建議階段一完成後，接著實作第 7 項的後端，這是前端驗收最大的缺口。

## 與核心分工

| 規則 | 說明 |
|---|---|
| 各自的資料夾 | 核心使用原本的工作區，前端只使用自己的 worktree。不要修改核心的檔案，也不要在該資料夾切換分支或執行 Git 指令 |
| 不修改 `backend/` 與 `payment-service/` | 需要後端配合時，先與使用者討論 |
| 取得核心的程式碼 | 核心合併到 `main` 之後，以 `git merge main` 取得。不使用 rebase，也不直接合併尚未完成的核心分支 |
| `docs/PLAN.md` | 核心正在更新，因此前端的進度只記錄在本文件，合併時再一併更新 |
| `AI_USAGE.md` | 依 `CLAUDE.md` 當下記錄。兩個分支都會新增，合併時保留雙方的內容並重新編號 |

### 可能與核心同時修改的檔案

只做必要的修改，並先告知使用者：

| 檔案 | 前端的修改 | 核心的修改 |
|---|---|---|
| `compose.yaml` | `gateway` 的建置方式 | `api` 的環境變數 |
| `infra/gateway/` | 提供前端檔案 | 預期不會修改 |
| `backend/tests/integration/test_stack.py` | 未知路徑的預期結果，見下方 | 第 8 步可能加入完整流程的測試 |
| `compose.test.yaml`、`scripts/run_tests.py`、`infra/tests/` | 加入前端測試 | 預期不會修改 |

### 執行環境

每次都要指定專案名稱，否則會重建核心正在使用的容器，測試也會刪除對方的測試資料庫：

```bash
# 啟動整組服務，網址為 http://127.0.0.1:8081
GATEWAY_PORT=8081 docker compose -p ticket-app-frontend up -d --build

# 執行全部測試
docker compose -p ticket-app-frontend-test -f compose.test.yaml run --build --rm tests
```

- 8080 與名為 `ticket-app`、`ticket-app-test` 的容器屬於核心，不要停止或重建。
- 不要在 `.env` 設定 `COMPOSE_PROJECT_NAME`，開發與測試會因此共用同一個專案。
- cookie 不區分 port。核心的服務使用 `localhost:8080`，因此前端的 Gateway 與開發伺服器都以 `127.0.0.1` 開啟，否則兩邊的登入會互相覆蓋。

## 需要注意的事項

### Gateway 與部署

- **未知路徑的測試**：`test_stack.py` 要求 `GET /no-such-page` 回覆 JSON 格式的 404。前端路由若使用一般網址，未知路徑會改為回傳 `index.html`，此測試因此失敗。這是規格的改變，須先與使用者確認，不可直接放寬測試。`/api/v1` 與 `/api/v1/` 之下的 404 必須維持不變。
- **MIME 類型**：`nginx.conf` 的 `default_type` 為 `application/json`，且沒有載入 `mime.types`。直接提供檔案時，瀏覽器會拒絕執行 JavaScript。
- **回應標頭**：在 `location` 內使用 `add_header`，會取代外層所有的 `add_header`，包含 `X-Request-ID`。
- **快取**：Gateway 目前對所有非 API 的回應加上 `no-store`。檔名含雜湊的資源可以長期快取，`index.html` 不可以。
- **檔案權限**：這台電腦的 shell 使用 `umask 077`，複製到映像檔的檔案可能無法由 Nginx 讀取。`backend/Dockerfile` 曾因此無法啟動，解法見 `AI_USAGE.md` 第 14 項。
- **建置範圍**：`gateway` 目前以 `./infra/gateway` 建置，讀取不到 `frontend/`。改以 repo 根目錄建置時需要對應的 dockerignore。測試映像檔的 `infra/tests/Dockerfile.dockerignore` 只允許列出的路徑，同樣不包含 `frontend/`。
- **對外的 port**：只有 Gateway 可以對外開放，`test_deployment.py` 會檢查。
- **WebSocket**：Gateway 尚未轉送 `Upgrade` 標頭，由第 7 項的後端一併處理。

### 本機開發

- 後端會以 403 拒絕不在允許清單的 `Origin`（A14）。Vite 開發伺服器的網址不在預設清單中，須以 `ALLOWED_ORIGINS` 加入，不要修改後端的檢查。設定後會取代整份預設清單，因此也要包含 Gateway 的網址（8081）。
- 登入憑證是 HttpOnly cookie，JavaScript 讀不到。以 `GET /auth/me` 判斷是否已登入。

### 容易做錯的規格

細節以核心分支的 `DESIGN.md` 與 `docs/API.md` 為準：

| 主題 | 規格 |
|---|---|
| 只依 `error.code` 判斷，不依 `message` 或狀態碼。`invalid_credentials` 也是 401，但必須留在登入頁 | `DESIGN.md`「錯誤格式」 |
| idempotency key 何時沿用；重送的回應帶有 `Idempotency-Replayed` 時，重新取得訂單 | B27、`docs/API.md`「建立訂單」 |
| 倒數以 `server_time` 校正，歸零後顯示「確認中」並重新取得訂單，不自行判斷逾時 | B24 |
| 訂單的查詢頻率，訂單結束後付款仍可能在確認中 | B26 |
| 座位圖不含使用者資訊，以自己的訂單比對出自己的座位 | R4 |
| 先建立連線並暫存事件，再取得座位狀態；收到 `resync` 後隨機等待 0～2 秒 | `DESIGN.md`「即時座位圖」 |
| `4401` 導向登入頁，`4404` 不重連，其餘自動重連；超過 15 秒沒有訊息時主動重連 | R6、`docs/API.md`「WebSocket」 |
| 斷線或重新同步期間仍可下單 | B28 |
| 服務費以整數計算 | `docs/API.md`「訂單」 |

### 設計稿與規格的差異

以下只列出目前已發現的部分，實作各畫面時仍須逐一核對。

| 設計稿 | 實際情況 |
|---|---|
| 排與號皆為從 1 開始的連續數字 | `row_label` 是文字，`seat_number` 可能不連續，每排的座位數也可能不同 |
| 「已售完」是一種售票狀態 | API 沒有此狀態，須由座位狀態判斷；鎖定中的座位仍可能釋出 |
| 按下鎖定前顯示「保留 5 分鐘」 | 保留時間可調整（B1），且下單前沒有 API 提供此數值 |
| 倒數的進度條以 5 分鐘計算 | 應以訂單的 `created_at` 與 `hold_expires_at` 計算 |
| `order_expired` 只有「無法付款」的文字 | 取消已過期限的訂單也會得到此錯誤（B31） |
| `order_state_conflict` 固定顯示「已經取消」 | 依 `details.status` 顯示目前的狀態 |
| 系統錯誤顯示 8 碼的編號 | 日誌以完整的 `request_id` 查詢，必須能取得完整的編號 |
| 由 Google Fonts 載入字型 | 無法連上網路時會使用系統字型，不可影響版面 |

登入、註冊、活動列表與我的訂單沒有設計稿，以 Ant Design 標準元件實作，並沿用相同配色。設計稿沒有的 `error.code` 列於 `docs/API.md` 第五節。

### API 尚未寫明的內容

需要時由使用者確認，不要自行假設：

- 活動列表的每一筆，是否與單一活動的格式完全相同。
- 活動可依 `category` 篩選，但沒有列出所有分類的端點。

## 開工前要決定的事

| 項目 | 說明 |
|---|---|
| 第一輪的項目與順序 | 建議先完成 F1～F3，它們不需等待後端，可以完整驗收；接著 F6、F5、F7 |
| 前端路由與未知路徑 | 使用一般網址並修改測試的預期結果，或採用不影響 Gateway 的方式 |
| mock 的做法 | 包含 WebSocket，以及如何切換到真正的 API |
| 前端測試如何納入一行指令 | 題目要求一行指令執行全部測試，且本專案的測試全部在 Docker 內執行 |
| 前端檔案的建置位置 | 例如在 Gateway 的映像檔內建置 |
| 前端開發伺服器的執行方式 | 直接在本機執行，或在 Docker 內執行 |
| commit 與合併的時機 | commit 與 push 須經使用者同意；階段一可先單獨合併到 `main` |
