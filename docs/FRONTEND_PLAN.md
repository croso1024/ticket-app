# 前端開發計畫

前端畫面的工作計畫。第一輪於 `feat/frontend-ticketing` 進行，已合併到 `main`；第二輪於 `feat/management-ui` 進行。整體進度與期限見 [PLAN.md](PLAN.md)，**2026-12-24 上午 10:00 前交付**。

## 目前狀態

- **已完成**：第一輪的所有項目，皆以真正的 API 經由 Gateway 驗收。
- **第二輪**：所有畫面皆已完成，見[第二輪](#第二輪)。

## 範圍

「暫不進行」的項目中，除了行動裝置版面與多語系，都已完成：監控、使用者管理與日誌查詢於 `PLAN.md` 第 9 項，其餘於[第二輪](#第二輪)。

| 第一輪 | 暫不進行 |
|---|---|
| 註冊、登入、登出 | 監控與告警：API 的回傳欄位尚未定案 |
| 活動列表 | 使用者管理、日誌查詢：API 的回傳欄位尚未寫明 |
| 座位圖購票，包含即時更新 | 建立與修改活動、座位匯入、報表：API 已定案，待第一輪完成後再討論 |
| 訂單付款、我的訂單 | Admin 的訂單管理 |
| 提前結束售票的確認視窗（Admin） | 行動裝置版面、多語系 |
| 每個 `error.code` 的提示 | |

## 依據的文件

- API 與行為規格以目前分支的 `docs/API.md` 與 `DESIGN.md` 為準。規格不足或不合理時告知使用者，不要自行修改 `docs/API.md`。
- 設計稿的讀取方式與優先順序見 `CLAUDE.md`「前端設計稿」。

## 工作項目

### 第一輪的項目

依下列順序進行。後端第 7、8 項由負責後端的 Agent 實作，不在此分支的範圍。

| 項目 | 這一輪的驗證 | 之後還要做 |
|---|---|---|
| [x] **F1. 專案骨架** | 型別檢查、lint 與測試，已納入一行測試指令 | |
| [x] **F2. 由 Gateway 提供前端檔案** | 對真正的 Gateway 執行自動化測試 | |
| [x] **F3. 註冊、登入、登出** | 自動化測試，並以真正的 API 操作 | |
| [x] **F7. 下單與付款**：系統配位、付款、取消、退款、我的訂單 | 自動化測試，並在核心合併後經由 Gateway 以瀏覽器操作 | |
| [x] **F6. 即時座位的同步邏輯**：與畫面分開 | 自動化測試涵蓋漏事件、重複與較舊的訊息、較舊的座位 `version`、`heartbeat`、`resync`、斷線重連。並連線到真正的 Gateway，在持續搶票時反覆斷線（`src/test/seatStream.test.ts`） | |
| [x] **F5. 座位圖**：含自己選位 | 以 mock 驗證每排座位數不同、號碼不連續的情況；以真正的 API 在瀏覽器操作 10,000 個座位 | |
| [x] **F4. 活動列表** | 自動化測試，並以真正的 API 在瀏覽器操作搜尋、分類與翻頁 | |
| [x] **F8. 提前結束售票的確認視窗** | 自動化測試，並以真正的 API 在瀏覽器操作 | |
| [x] **F9. 錯誤提示** | 第一輪會遇到的 `code` 已逐一核對，未知的 `code` 視為系統錯誤 | 匯入、報表、管理頁的 `code` 隨該頁面加入 |

### 第二輪

於 `feat/management-ui` 進行，以 `main` 的 `7438694` 為基礎。決定見 `DESIGN.md` 的 U18～U30。

依下列階段順序進行，每個階段完成測試與獨立 review 後 commit 並 push，因此可由任一階段接手：

| 階段 | 內容 | 狀態 |
|---|---|---|
| 0. 基礎 | 本次的決定、退款的告警門檻（M11）、`request` 支援 `DELETE` 與上傳、`canManageEvent` 與 `canExportReports`、錯誤提示 | 已完成 |
| 1. 設計稿 | 活動管理、座位匯入、報表、Admin 訂單、入口、缺少的錯誤提示 | 已完成，使用者已確認 |
| 2. 報表 | `/events/:eventId/reports`：選擇時區、進度、下載、刪除 | 已完成，並以真正的 API 在瀏覽器操作 |
| 3. 活動管理 | `/events/new`、`/events/:eventId/manage`：建立、修改、發布、刪除，以及列表的「我的活動」 | 已完成，並以真正的 API 在瀏覽器操作，包含兩人同時編輯 |
| 4. 座位匯入 | 位於管理頁：上傳、結果、錯誤報告、匯入紀錄。完成後以真正的 API 驗收「建立 → 匯入 → 發布 → 購票 → 報表」 | 已完成，並以真正的 API 在瀏覽器操作，包含 100,000 列的檔案 |
| 5. Admin 訂單 | `/admin/orders`，以及 Admin 查看他人訂單時的文字 | 已完成，並以真正的 API 在瀏覽器操作 |
| 6. 收尾 | 補繪登入、註冊、活動列表、我的訂單、使用者、日誌的設計稿（依現有畫面），更新 `README.md` | 已完成 |

**交接：獨立審查與待決定的事項**

所有畫面都已經由 PR #9 合併到 `main`。2026-12-23 由 4 個獨立的 agent 審查 `7438694..6567cad` 的全部改動，沒有找到嚴重的問題。12 個小問題已逐一重現並修正，改壞後測試仍會通過的保護也已補上測試，見 `docs/AI_ERROR_LOG.md` 第 76～87 項。

審查與修正只以 mock 驗證。修正之後的完整測試已全部通過（見 [PLAN.md](PLAN.md)「目前狀態」），並已以真正的 API 在瀏覽器操作建立、匯入、發布與購票的流程；監控、管理與報表的畫面尚未再次操作，進度見 [PLAN.md](PLAN.md#人工驗證)。

以下由使用者決定，不影響目前的功能：

- **上傳座位檔案期間仍可發布**：發布成功後檔案會被拒絕，座位無法再匯入（E8）。視窗只提醒完全沒有座位的區域。建議在確認視窗加上「檔案仍在上傳，發布後不會匯入」的提醒；另一個做法是上傳期間停用「發布活動」，但會擴大 U20 的例外。
- **買家在另一個分頁完成付款後，由原本的分頁取消**：確認的內容仍是「座位會立即釋出」，實際上會取消並退款。U28 只要求代為取消時先查詢最新狀態。
- **取消訂單的 API 是否接受預期的狀態**：可完全避免 U28 的已知限制，須修改後端。
- **檔名含有雙引號時顯示為 `%22`**：瀏覽器會將其編碼，後端沒有還原。只影響匯入紀錄顯示的檔名。
- **外觀**：登入與註冊的錯誤文字太靠近下一個欄位；部分說明文字的顏色偏淡；日誌的「服務」欄太窄，「金流服務」會折成兩行。
- **訂單管理的列表**：不會自動更新，也沒有重新整理的按鈕。

尚未驗證：Chromium 以外的瀏覽器、1440px 以外的寬度；真正的環境中的 `too_many_uploads` 與 `internal_error`，只有 mock 的測試。

**實作時必須處理**

- 座位配置的快取以活動的狀態區分，因此不論由誰發布都會重新取得。匯入成功後仍必須讓 `layoutKey(活動編號)` 失效，否則已開啟的畫面不會更新。
- 修改活動時只送出有變更的欄位。匯入中或發布後，只要內容包含 `zones` 就會被拒絕，即使沒有改變。
- `validation_failed` 的欄位為 `zones.0.price` 的格式；整體的錯誤為 `zones` 或 `body`，沒有對應的輸入框。
- 發布時對方已修改為 `version_conflict`；修改區域或時間時對方已發布，則為 `event_already_published`（E15）。
- 匯入的驗證階段沒有 `total_rows`，不可顯示百分比。上傳前先檢查檔案大小。
- 相同檔案會得到先前的 job，以狀態碼分辨：202 為新的 job，200 為既有的 job，可能仍在執行。

**可沿用的部分**

- **權限**：`canManageEvent` 與 `canExportReports`，位於 `features/auth/session.ts`。
- **Admin 的頁面**：放在 `routes.tsx` 的 `RequireAdmin` 之下，並以 `isAdmin` 決定是否顯示導覽連結。`nginx.conf` 已包含 `/admin`；新增其他第一層路徑時必須同步修改，由 `routes.test.ts` 檢查。
- **元件**：狀態標籤使用 `shared/StatusTag.tsx`，錯誤使用 `ErrorNotice`，無法復原的操作使用 `shared/ConfirmModal.tsx`。
- **`request`**：內容為 `FormData` 時以 multipart 傳送，並以 `timeoutMs` 放寬時間。需要以 200 與 202 分辨既有與新的 job 時，使用 `requestWithStatus`。
- **以 `cursor` 分頁的列表**：操作後以 `shared/cursorList.ts` 更新快取，不會取消進行中的「載入更多」。
- **下載**：`shared/download.ts` 的 `startDownload`，可在非同步的檢查之後呼叫（U24）。
- **mock**：`VITE_MOCK` 新增 `monitoring`、`admin`、`reports` 與 `imports`（須同時指定 `events`）。在 console 以 `mockMonitoring.scene = 'stale'` 切換監控頁的狀態，以 `mockReports.jobs` 修改匯出的內容，以 `mockImports.addJob` 加入匯入。

只以 mock 驗證的項目一律標示「已實作，未串接」，不可寫成完成。

### 開發與測試

```bash
cd frontend && npm ci

npm run dev                              # http://127.0.0.1:5173，API 轉送到 8081
VITE_MOCK=<領域> npm run dev             # 以逗號分隔，指定的領域使用 mock，其餘使用真正的 API
API_TARGET=http://127.0.0.1:8082 npm run dev   # 轉送到其他後端
npm run check                            # 型別檢查、lint、測試
```

- 使用開發伺服器前，在此 worktree 建立不提交的 `.env`，內容為 `GATEWAY_PORT=8081` 與包含 `http://127.0.0.1:5173` 的 `ALLOWED_ORIGINS`。

### 執行環境

同一台電腦同時進行多項工作時，每次都要指定專案名稱與 port，否則會重建其他工作正在使用的容器，測試也會刪除對方的測試資料庫：

```bash
# 啟動整組服務，網址為 http://127.0.0.1:8081
GATEWAY_PORT=8081 docker compose -p ticket-app-frontend up -d --build

# 執行全部測試
docker compose -p ticket-app-frontend-test -f compose.test.yaml run --build --rm tests
```

- 不要在 `.env` 設定 `COMPOSE_PROJECT_NAME`，開發與測試會因此共用同一個專案。
- cookie 不區分 port。同時開啟兩組服務時，分別使用 `localhost` 與 `127.0.0.1`，否則兩邊的登入會互相覆蓋。
- 前端的測試與後端的併發測試同時執行，CPU 滿載時可能慢數倍。填寫整個表單時以貼上代替逐字輸入，避免超過時間上限；檢查輸入行為的測試仍須逐字輸入。

## 需要注意的事項

### Gateway 與部署

- **未知路徑的測試**：`test_stack.py` 要求 `GET /no-such-page` 回覆 JSON 格式的 404。前端路由若使用一般網址，未知路徑會改為回傳 `index.html`，此測試因此失敗。這是規格的改變，須先與使用者確認，不可直接放寬測試。`/api/v1` 與 `/api/v1/` 之下的 404 必須維持不變。
- **MIME 類型**：`nginx.conf` 的 `default_type` 為 `application/json`，且沒有載入 `mime.types`。直接提供檔案時，瀏覽器會拒絕執行 JavaScript。
- **回應標頭**：在 `location` 內使用 `add_header`，會取代外層所有的 `add_header`，包含 `X-Request-ID`。
- **快取**：Gateway 目前對所有非 API 的回應加上 `no-store`。檔名含雜湊的資源可以長期快取，`index.html` 不可以。
- **檔案權限**：這台電腦的 shell 使用 `umask 077`，複製到映像檔的檔案可能無法由 Nginx 讀取。`backend/Dockerfile` 曾因此無法啟動，解法見 `docs/AI_ERROR_LOG.md` 第 14 項。
- **建置範圍**：`gateway` 目前以 `./infra/gateway` 建置，讀取不到 `frontend/`。改以 repo 根目錄建置時需要對應的 dockerignore。測試映像檔的 `infra/tests/Dockerfile.dockerignore` 只允許列出的路徑，同樣不包含 `frontend/`。
- **對外的 port**：只有 Gateway 可以對外開放，`test_deployment.py` 會檢查。

### 本機開發

- 後端會以 403 拒絕不在允許清單的 `Origin`（A14）。Vite 開發伺服器的網址不在預設清單中，須以 `ALLOWED_ORIGINS` 加入，不要修改後端的檢查。設定後會取代整份預設清單，因此也要包含 Gateway 的網址（8081）。
- 登入憑證是 HttpOnly cookie，JavaScript 讀不到。以 `GET /auth/me` 判斷是否已登入。

### 容易做錯的規格

細節以 `DESIGN.md` 與 `docs/API.md` 為準：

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

登入、註冊、我的訂單、使用者與日誌的設計稿是依已實作的畫面補繪，因此按鈕高度、表格樣式與較早的設計稿略有不同。

### API 尚未寫明的內容

需要時由使用者確認，不要自行假設：

- 活動可依 `category` 篩選，但沒有列出所有分類的端點。

## 開發方式的決定

| 項目 | 決定 |
|---|---|
| 前端路由 | 一般網址。Gateway 只對既有的第一層路徑回傳 `index.html`，其餘維持 JSON 格式的 404。新增第一層路徑時須同步修改 `nginx.conf`，由 `routes.test.ts` 檢查 |
| mock | MSW，在網路層攔截 HTTP 與 WebSocket。以 `VITE_MOCK` 指定領域，正式建置不包含 |
| 測試 | 前端的型別檢查、lint 與 Vitest 由 `scripts/run_tests.py` 一併執行 |
| 建置 | 在 Gateway 的映像檔內以多階段建置，主機不需安裝 Node |
| 版本 | React Router 使用 7，因為 8 需要 Node 22.22 以上；TypeScript 使用 6.0，因為 `typescript-eslint` 尚未支援 7 |
| 規格未寫明的行為 | 記錄在 `DESIGN.md` 第一節「前端畫面」，編號為 `U` |
| 訂單紀錄的時間軸 | 不做。API 沒有各步驟的時間，題目也沒有要求 |
| commit | 每項測試通過後自行 commit。push 與合併須經使用者同意 |
