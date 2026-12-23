# AI 使用紀錄

## 使用的工具與範圍

| 工具 | 用途 |
|---|---|
| Claude Code | 需求整理、架構討論、文件、模擬金流服務，以及 `docs/PLAN.md` 第 1～10 項的程式碼、測試與壓測腳本，以及前端的操作介面與測試。前端的設計稿 |
| Claude Code 的 sub-agent | 由未參與撰寫的 agent 獨立檢查授權規則、對照規格與 review 程式碼；逐一拿掉訂票核心的保護並檢查測試是否失敗；撰寫 `kill -9` 與經由 Gateway 的測試。以瀏覽器操作前端，並獨立審查前端的程式碼與測試；獨立審查即時推送；在獨立的 worktree 實作第 8 項的後端，以及活動管理、座位匯入與訂單管理的畫面；實作報表的畫面；繪製設計稿。結果由主要的 agent 讀過並重跑後才採用 |

## AI 產生的程式碼錯誤

發現時立即記錄，至少 3 處。

| # | 位置 | 錯誤內容 | 如何發現 | 如何修正 | Commit |
|---|---|---|---|---|---|
| 1 | `backend/tests/concurrency/test_events.py` 的 `test_simultaneous_publishing_takes_effect_once` | 以 `asyncio.gather` 同時送出多個請求，看似併發，實際上卻是依序執行：連線池剛啟動時只有一條連線，第一個請求在其他請求連上資料庫之前就已完成。測試因此永遠通過，無法證明保護有效 | 逐一移除保護機制後重跑測試，移除活動的鎖之後，此測試仍然通過 | 新增 `warm_up()`，送出請求前先建立連線池的所有連線。修正後再移除鎖，測試即失敗。同時註冊的測試也一併加上 | 提交前修正，`9f49a85`、`d604c2b` |
| 2 | `backend/tests/integration/test_request_handling.py` 模擬系統錯誤的路由 | 以 lambda 註冊 async 函式，函式沒有被 await，路由固定以 `TypeError` 失敗。兩個案例的預期結果剛好是 500，因此在沒有測到目標錯誤的情況下通過 | 同一組的另外兩個案例預期為 503，實際得到 500 | 改為一般的註冊方式，並核對日誌的 `error_type`，確認發生的是預期的錯誤 | 提交前修正，`2fb3f7b` |
| 3 | `infra/gateway/nginx.conf` 的錯誤頁面 | 以 named location 產生共同的錯誤格式。網址無法解析時（例如 `GET /%zz`）沒有可用的 URI，Nginx 改為回覆預設的 500 HTML 頁面，不符合共同格式，狀態碼也錯誤 | 對實際執行的 Gateway 送出格式錯誤的請求 | 改用帶有 `internal` 的一般路徑，並加入整合測試 `test_malformed_request_uses_the_common_format` | 提交前修正，`bfeb525` |
| 4 | `backend/app/modules/events/service.py` 的 `lock_event` | 以 `FOR UPDATE` 鎖定活動。新增訂單的外鍵檢查需要 `FOR KEY SHARE`，兩者衝突，會讓發布與修改活動等操作擋住同一活動的所有下單 | 撰寫時重新檢查與第 4 項的互動，之後以兩條連線實際重現：`FOR UPDATE` 會擋住新增子資料列，`FOR NO KEY UPDATE` 不會 | 改用 `FOR NO KEY UPDATE`，彼此仍互斥，但不影響外鍵檢查 | 提交前修正，`58ddccb` |
| 5 | `backend/app/api/middleware.py`、`backend/app/worker/runner.py` 記錄例外的方式 | 直接記錄完整的 traceback。PostgreSQL 違反限制時，錯誤的 `DETAIL` 會列出整列資料，可能把密碼雜湊與 email 寫入日誌；SQLAlchemy 的 `hide_parameters` 只隱藏參數，不包含此內容。第一次修正仍不完整：asyncpg 檢查參數失敗時使用相同的例外類型，訊息包含參數值 | sub-agent 檢查授權時，在測試資料庫加上限制後重現；第一次修正的遺漏由新增的測試發現 | 新增 `format_exception`，只保留 SQLSTATE、伺服器的主要訊息與限制名稱，其餘省略 | `a0fed5d` |
| 6 | `backend/app/api/authorization.py` 的啟動檢查，以及 `test_authorization.py` | 檢查只在建立應用程式時執行一次，且列舉不到 FastAPI 以 `frontend()` 提供的靜態檔案；沒有 HTTP 方法的路由不會產生測試。金流回呼即使完全沒有驗證簽章，授權測試也會通過 | sub-agent 刻意以各種方式註冊不受保護的路由，確認測試仍全部通過 | 啟動時再檢查一次並拒絕靜態檔案；測試遇到沒有方法的路由時直接失敗；文件標示「簽章」的端點必須回覆 `invalid_signature` | `636c78f` |
| 7 | `infra/gateway/nginx.conf` 的存取日誌 | 使用 `$uri` 與 `$request_method`。產生錯誤回應時會在內部轉址，兩者因此改變，413 的 `POST /api/v1/auth/login` 被記錄為 `GET /_gateway_errors/413`，看不出是哪個端點失敗 | sub-agent 對照規格時，比對送出的請求與實際的日誌 | 改由原始的請求取得方法與路徑 | `2ce4fea` |
| 8 | `backend/app/core/config.py` 的允許來源 | `GATEWAY_PORT=80` 時，預設清單為 `http://localhost:80`，但瀏覽器會省略預設的 port，因此所有來自網頁的請求都被拒絕 | sub-agent 以相同設定重現 | 讀取設定時移除 `http` 的 80 與 `https` 的 443 | `0108436` |
| 9 | `backend/app/core/logs.py` 的 `flush` | 沒有考慮同時呼叫。背景工作已取走緩衝、尚未寫入完成時，第二個呼叫者看到空的緩衝便回報完成；兩者都有資料時會共用同一條連線而互相衝突，兩批日誌都遺失。正式執行時只有一個呼叫者，但會造成測試偶爾失敗 | sub-agent 在高負載下重複執行測試，40 次失敗 1 次，再以固定的順序重現 | 以 `asyncio.Lock` 依序執行，並新增固定順序的測試 | `7f88a70` |
| 10 | `backend/app/worker/runner.py` | 只攔截 `Exception`，也沒有觀察各工作的迴圈是否已結束。工作內出現 `CancelledError` 時，該迴圈悄悄停止，程序仍正常執行，Docker 不會重啟，也沒有任何日誌 | sub-agent 讓一種工作等待已取消的 task，確認該工作停止而其他工作繼續 | 任一迴圈意外結束時記錄錯誤並結束程序，由 Docker 重新啟動 | `80a17e4` |
| 11 | `backend/app/api/dependencies.py`、`authorization.py` | 兩個只讀取屬性的 dependency 使用一般函式，FastAPI 會交給 thread pool 執行，每個請求多兩次切換 | sub-agent 比較修改前後的吞吐量，每個請求的 CPU 約減少三成 | 改為 async，並新增測試禁止端點與 dependency 使用一般函式 | `c1604af` |
| 12 | `backend/app/core/database.py` 的 `is_database_unavailable` | 將所有 `TimeoutError` 與 `ConnectionError` 都視為資料庫無法使用。與資料庫無關的錯誤會回覆 503，且日誌沒有 traceback，會誤導排查方向 | sub-agent 在端點內丟出無關的逾時後重現 | 只轉換取得連線時的錯誤。修改後連續強制終止資料庫 3 次，仍只出現 503，沒有未預期的 500 | `bbfecc3` |
| 13 | `backend/app/api/responses.py` 的 `_field_message` | 活動的文字欄位太短或太長時，顯示陣列用的訊息，例如標題空白時為「至少需要 1 項」。長度限制套用在自訂的檢查之後，pydantic 因此回報 `too_short` 而不是 `string_too_short`。原有的測試只檢查訊息不為空，沒有發現 | review PR #2 時對實際執行的服務送出不合法的內容；另一個獨立 review 的 agent 也發現相同問題 | 依輸入是文字或陣列選擇訊息，並在測試核對訊息內容 | `8ccf36c` |
| 14 | `backend/Dockerfile`、`payment-service/Dockerfile` | `COPY` 會保留主機上的檔案權限，之後切換為非 root 的使用者。程式碼以 `umask 077` 取得時，容器內無法讀取，所有服務都無法啟動 | 首次在 Mac 上執行測試時，初始化程序以 `PermissionError` 結束；當時切換分支的 shell 使用 `umask 077`，與 Mac 或 arm64 無關 | 切換使用者之前執行 `chmod -R a+rX`，並以 `umask 077` 重新 clone 後建置確認 | `a42b9c6` |
| 15 | `compose.yaml` 的 `gateway` | port 開放給所有網路介面，而測試帳號使用 repo 內公開的預設密碼，同一個網路的裝置都能以 Admin 登入 | review PR #2 時，以區域網路的位址連線得到 200 | 預設只綁定 `127.0.0.1`，需要時以 `GATEWAY_BIND_ADDRESS` 開放 | `5f7d1e4` |
| 16 | `backend/app/modules/events/router.py` 的 `publish_event` | 重送已發布的活動時，沒有發布任何內容，卻仍記錄 `event_published` | review PR #2 時重送 3 次，查詢日誌得到 3 筆 | `publish_event` 一併回傳這次是否真的發布，只在發布時記錄 | `fb84af2` |
| 17 | `backend/tests/concurrency/test_orders.py`，以及 `DESIGN.md`「下訂單的保護」的說明 | 下單先鎖定活動，說明寫的理由是避免與刪除活動 deadlock，並附上測試。實際上寫入額度時的外鍵檢查已先取得同一把鎖，不會 deadlock，這個測試無法證明鎖有作用 | 拿掉活動的鎖之後，測試仍全部通過 | 找出真正的差別：活動正在刪除時，沒有鎖會得到 500 而不是 `not_found`。補上能證明的測試並修正說明 | 提交前修正，`47f63b3` |
| 18 | `backend/app/modules/orders/expiry.py` 列出逾時訂單的查詢 | 以 `clock_timestamp()` 篩選。它的值在查詢途中會改變，PostgreSQL 無法用它搜尋索引，每秒的輪詢都讀過所有尚未到期的訂單。結果正確，功能測試看不出來 | 撰寫付款查詢時懷疑有相同問題，以 `EXPLAIN` 確認：5,000 筆未到期的訂單全部被讀取 | 改用 `now()`，並加入檢查讀取量的測試 | `c02841c` |
| 19 | `backend/app/modules/orders/seats.py`、`state.py` 的索引 | 只確認索引存在。開賣後統計資料尚未更新時，PostgreSQL 會改用其他索引：整場只有一個區域時，售完後每次配位讀取 7,038 個 block。原本的測試在售完後才更新統計，因此沒有發現 | 獨立 review 的 sub-agent 在統計過舊的情況下重現。它建議的新索引在重現時證實仍不足夠 | 改寫查詢，讓不適合的索引無法使用，讀取量降為 21 個。測試改為先更新統計再寫入資料，並檢查實際的讀取量 | `9ee3b93` |
| 20 | `backend/app/modules/payments/gateway.py` | 以 httpx 的 `timeout=5` 作為呼叫金流服務的上限。它分別套用於等待連線與每次讀取，不是總時間：對方緩慢地持續回應時，上限 1 秒的呼叫花了 7 秒 | 獨立 review 的 sub-agent 以緩慢回應的伺服器重現 | 以 `asyncio.timeout` 限制整個呼叫 | `2f153d9` |
| 21 | 訂票核心的併發測試 | 拿掉部分保護後，測試仍全部通過：領取付款的鎖、冪等的鎖與查詢的順序、鎖定與讀取時間合為同一個敘述、釋放座位的條件，以及逾時釋放前的重新確認。另有一個測試在保護消失時不會失敗，而是永遠停住。原因多為兩個操作沒有真正重疊，或第二層保護讓資料仍然正確，只留下錯誤的日誌 | 逐一拿掉每一項保護後重跑測試 | 補上以鎖與檢查點固定先後順序的測試，加上時間上限，並檢查 worker 沒有失敗的日誌。再次拿掉後都會失敗 | `af58b96`、`ea19021` |
| 22 | `backend/app/core/logs.py` 的 `format_exception` | 訂單查詢以 pydantic 驗證含有 email 的資料，失敗時的訊息包含輸入值，會寫入日誌。`docs/PLAN.md` 已註明須先處理，實作時仍遺漏 | 完成後逐項核對 `docs/PLAN.md` 的清單 | 只保留欄位與錯誤類型 | `61bc2ae` |
| 23 | `backend/app/worker/runner.py` 的 `process_each` | 只將 `Exception` 視為失敗。某一筆等待的 task 被取消時，該筆沒有處理完，卻視為成功且沒有日誌。與第 10 項為同一類錯誤 | 獨立 review 的 sub-agent 重現 | 將 `CancelledError` 也視為失敗並記錄；整批被取消時仍會中斷 | `2f153d9` |
| 24 | `backend/app/tools/consistency.py` 的座位事件檢查 | 對每個座位各查詢一次事件，但 `seat_events` 沒有 `seat_id` 的索引，每次都讀過整張表。測試只有幾個座位，看不出來 | 試跑後檢查 30,000 個座位時，9 項中只有這一項花了 26 秒，其餘都在 0.02 秒內 | 先彙總所有事件再比對，整個指令降為 0.5 秒，並重跑每一種損壞資料的測試 | `b4934d6` |
| 25 | `loadtest/scenario-a.js` | 時間結束的瞬間，迴圈在沒有送出請求的情況下空轉，並記為下單失敗。若未發現，報告會出現不存在的失敗 | 以 50 個使用者試跑時，下單的請求只有 157 次，卻記錄 212 次失敗 | 時間結束後不再送出請求，也不計入結果 | 提交前修正 |
| 26 | `backend/app/tools/loadtest.py` 的輸出 | 顯示的鎖位時間取自工具自己的環境變數，不是 API 實際使用的值 | 將 API 改為 300 秒後，仍顯示 10 秒 | 移除該欄位，改由 k6 從訂單的回應計算 | 提交前修正 |
| 27 | `frontend/vite.config.ts` 的 MSW 套件 | 註解寫著「正式建置不包含 mock 的 worker script」，實際上此套件在建置時也會輸出 `mockServiceWorker.js`。正式環境若提供此檔案，等於公開一個可攔截所有請求的 script | 建置 Gateway 後列出容器內的檔案 | 只在開發伺服器啟用此套件，並測試 Gateway 對此路徑回覆 404 | 提交前修正 |
| 28 | `frontend/src/features/orders/queries.ts` 的查詢間隔 | 訂單倒數歸零後應重新取得訂單，實際上從未送出請求，畫面會一直停在「確認中」。查詢間隔只在執行查詢的元件重新繪製時才會再計算，而每秒重新繪製的只有內層的面板 | 以真正的元件測試倒數歸零的流程，等待「訂單已逾時」時失敗 | 等待付款時，直接將下次查詢安排在期限到達的時間點，不依賴畫面重新繪製 | 提交前修正 |
| 29 | `frontend/src/features/orders/OrderPanel.tsx` 的取消確認 | 按下「取消並退款」後，「確定取消」出現在完全相同的位置。連點兩下就會略過確認，直接取消已付款的訂單。元件測試只依按鈕名稱操作，看不出位置重疊 | sub-agent 以真正的瀏覽器操作時連點兩下，重現 2 次 | 確認按鈕延遲 0.6 秒後才可按下，並新增連點的測試。同時處理快速連點付款會送出兩次請求的問題 | 首次提交於 `f49cf4b`，於 `3bf9fbc` 修正 |
| 30 | `frontend/src/features/events/SeatSection.tsx` 的連線提示 | 提示出現時將座位圖往下推 46px，約兩排座位，使用者可能因此點到別的座位。延遲 0.4 秒才顯示的設計也沒有作用，因為收到 `resync` 後本來就會隨機等待最多 2 秒 | sub-agent 以瀏覽器連續觸發 8 次重新同步，6 次出現位移 | 提示改為覆蓋在標題上，不佔版面；延遲時間改為長於隨機等待的上限 | 首次提交於 `f171e2a`，於 `19df025` 修正 |
| 31 | `frontend/src/app/queryClient.ts` 的 mutation 設定 | 沒有考慮 TanStack Query 的預設行為：離線時會暫停操作，恢復連線後才送出。使用者離線時按下「鎖定」，畫面沒有任何提示；離開頁面後一恢復連線，仍會自動下單 | sub-agent 獨立審查程式碼時重現 | 改為 `networkMode: 'always'`，離線時立即回報無法連線，並新增離線的測試 | 首次提交於 `d469187`，於 `a196920` 修正 |
| 32 | `frontend/src/features/orders/orderPlacer.ts`、`frontend/src/api/errors.ts` | 判斷「前一次下單是否已成功」有三個漏洞：送出前還沒取得自己的訂單時直接略過檢查，會多鎖一筆；發現前一次已成功後，仍被當成結果不明；重送時得到憑證失效，誤以為前一次已有結果而換新的 key | sub-agent 獨立審查時分別重現 | 不知道原有的訂單時改為比對內容；只有明確的系統錯誤才視為結果不明；在檢查 key 之前就被拒絕的錯誤不清除 key | 首次提交於 `f49cf4b`，於 `a196920` 修正 |
| 33 | `frontend/src/features/auth/session.ts` | 只有在同一個分頁登入時才清除快取。在另一個分頁切換帳號後，頁首已是新的使用者，內容仍是前一位使用者的訂單與 email | sub-agent 獨立審查時以兩種順序重現 | 使用者改變時清除其他資料，並重新建立整個頁面 | 首次提交於 `d469187`，於 `a196920` 修正 |
| 34 | `frontend/src/features/events/seatMap.test.tsx`、`auth.test.tsx` | 部分測試永遠會通過。例如「Viewer 不可選取」檢查的文字本來就不會出現；「憑證失效時導向登入頁」由測試自己觸發重新確認，刪除實際的處理後仍然通過 | sub-agent 逐一改壞程式後重跑全部測試 | 改為檢查實際的結果，並補上缺少的測試，再以 18 種改壞的版本確認都會失敗 | 首次提交於 `d469187`、`f171e2a`，於 `a196920` 修正 |
| 35 | `frontend/src/features/auth/session.ts` 的登入狀態 | 查詢登入狀態時接受了取消的訊號，因此切換頁面的瞬間會隨著舊的元件卸載而取消，並還原成較舊的結果。測試在容器內偶爾失敗時，AI 先判斷為等待時間不足，在本機以高負載重跑通過後就放寬時間；實際上是競爭問題，合併後又以相同的方式失敗 | 放寬為 5 秒仍失敗，改在容器內重現並記錄每次請求的時序，發現查詢被取消後沒有送出請求 | 登入狀態的查詢不隨元件卸載而取消，並新增固定順序的測試 | 首次提交於 `d469187`，於 `b6dc1b6` 修正 |
| 36 | `payment-service/app/callbacks.py` 的連線池 | 保留的閒置連線與同時送出的上限都設為 100。httpx 每次開始與結束請求都會掃描所有連線，成本約為閒置連線數的平方。API 短暫停頓後，金流服務的 CPU 耗在掃描，積壓的回呼持續增加，最嚴重時九成以上的付款太晚而退款，錯誤率卻是 0%。原有的測試只檢查同時送出的上限 | 情境 A 試跑時發現回呼延遲。以假的 API 單獨測試金流服務，一次只改變一項設定，並量測掃描所占的 CPU | 保留的閒置連線改為 20 條，並新增測試，確認停頓後多餘的連線會關閉。測試在修正前會失敗 | 首次提交於 `a1e666a`，於 `ea225fc` 修正 |
| 37 | `backend/app/modules/seat_import/jobs.py` 的 `_parse` | 解析失敗時，例外的 traceback 參照函式的區域變數，區域變數又持有該例外，形成循環參照。檔案內容要等到垃圾回收才會釋放，而大型的 bytes 不會觸發回收，因此每個無法解析的檔案都多占用約 20MB | 量測最壞情況時，worker 的記憶體峰值剛好等於 512MB 的上限。單獨執行每個檔案都正常，連續執行後才發現持續增加 | 結束時解除參照，峰值降為 200MB。新增關閉垃圾回收後檢查是否釋放的測試 | 首次提交於 `e4cc08c`，於 `dcf7e2b` 修正 |
| 38 | `backend/app/modules/seat_import/parser.py` 的 CSV 長度上限 | 只限制一行的長度。引號內可以換行，因此一筆資料可跨越整個檔案。20MB 的檔案即可讓 worker 被 OOM 終止，連續 5 次後才放棄 | 獨立 review 的 sub-agent 以刻意設計的檔案重現 | 改為累計目前這一筆的總長度，同一個檔案的峰值為 71MB | 首次提交於 `7332a52`，於 `f5e108c` 修正 |
| 39 | `backend/app/modules/seat_import/uploads.py` | 只控制了單一上傳的記憶體，沒有限制同時上傳的數量。同時上傳 300 個檔案時，API 被 OOM 終止；150 個時，其他請求最慢要 3.3 秒 | 獨立 review 的 sub-agent 以 512MB 上限的容器重現 | 每個程序同時最多處理 8 個，超過時立即拒絕（I21） | 首次提交於 `e4cc08c`，於 `321a1b1` 修正 |
| 40 | `backend/tests/concurrency/test_imports.py` | 兩個測試在保護消失時會一直等待，而不是失敗。進度的測試只檢查第一批寫入前的 0，之後永遠停在 0 也會通過，但題目要求可即時看到進度 | 前者為逐一拿掉保護後重跑；後者由獨立 review 的 sub-agent 以相同方式發現 | 加上時間上限，並檢查每次更新後由外界讀到的進度。再次拿掉後都會失敗 | 首次提交於 `e4cc08c`，於 `45e23fa`、`b91c9e6` 修正 |
| 41 | `backend/app/modules/seat_import/uploads.py` 的檔名檢查 | 以 `isprintable()` 檢查控制字元，但它也拒絕全形空白，中文檔名因此可能無法上傳，且錯誤訊息不正確 | 獨立 review 的 sub-agent 以不同的檔名測試 | 只拒絕控制字元與無法保存的字元 | 首次提交於 `e4cc08c`，於 `321a1b1` 修正 |
| 42 | `backend/app/modules/realtime/channel.py` 的慢速客戶端處理，以及 `test_seat_stream.py` | 緩衝的上限只計算應用程式內的訊息。`send` 在作業系統的傳送緩衝寫滿之前都會立即成功，預設可自動增加到 4MB，因此伺服器以為都已送達。慢速客戶端可落後 20 秒以上，畫面仍顯示「即時更新中」，`DESIGN.md` R3 實際上從不觸發。測試以遠快於真實情況的速度發布訊息，瞬間就塞滿緩衝，因此沒有發現 | 獨立 review 的 sub-agent 以接近真實的速度，經由真正的 Nginx 重現 | 限制作業系統的傳送緩衝；`heartbeat` 帶上送出的時間，由前端發現積壓並重連（R9）。加入以真實速度發布的測試 | 首次提交於 `a3ec289`，於 `c6c75c8`、`0eb128f` 修正 |
| 43 | `backend/app/modules/realtime/shared_reads.py`、`hub.py` 的 `subscribe` | 讓許多人共用同一次讀取或同一條資料庫連線，卻沒有時間上限。資料庫的網路中斷而連線沒有關閉時，之後的所有請求都會一起等待，資料庫恢復後也不會好。沒有共用時只影響一個請求，共用後影響放大為所有人 | 獨立 review 的 sub-agent 以 TCP proxy 讓連線失去回應，26 秒後所有請求仍在等待 | 加上時間上限，並視為資料庫無法使用。以鎖定資料表重現的測試確認之後的請求不受影響 | 首次提交於 `91c3302`、`a3ec289`，於 `c6c75c8` 修正 |
| 44 | `backend/app/api/middleware.py`、`backend/app/modules/realtime/router.py` | 沒有考慮客戶端在握手期間離開。開賣時使用者重新整理很常見，卻會留下含 traceback 的系統錯誤，並誤記為已接受的連線。HTTP 的同類情況先前已處理過 | 獨立 review 的 sub-agent 在授權查詢期間中斷連線 | 視為一般的離開，並在送出成功後才記為已接受 | 首次提交於 `a3ec289`，於 `c6c75c8` 修正 |
| 45 | `backend/tests/integration/test_seat_stream.py` | 讀取期間所有人離開、又有人加入時，不可沿用先前讀到的事件。程式有此檢查，但拿掉後所有測試仍通過 | 逐一拿掉即時推送的 9 項保護並重跑測試，只有這一項沒有被發現 | 加入可控制先後順序的測試 | 提交前修正 |
| 46 | `backend/tests/integration/test_event_list.py` 的 `every_page` | 讀到沒有下一頁才停止，沒有上限。cursor 的精度不足時會一直讀到相同的內容，測試永遠執行而不是失敗，與第 40 項同類 | 將 cursor 改為只到毫秒後重跑，400 秒後逾時 | 限制最多 50 頁。再次破壞後 3 秒內失敗 15 項 | 提交前修正 |
| 47 | `backend/app/modules/reports/jobs.py` 的 `SELECT_ORDERS` | 直接 JOIN 訂單明細與座位。統計資料過舊時，PostgreSQL 會為每筆訂單讀過整張 `seats`，50 萬筆訂單將無法在合理的時間內完成。功能測試只有少量座位，全部通過 | 加入查詢計畫的測試，在統計資料過舊的情況下檢查實際的讀取量，100 筆訂單讀取了 5,504 個 block | 每張票固定以主鍵尋找座位，降為 1,107 個 | 提交前修正 |
| 48 | `backend/tests/concurrency/test_exports.py` 的 event loop 測試 | 以停頓時間的第 95 百分位數判斷產生 Excel 時 event loop 是否停住。改為直接在 event loop 內產生後，測試仍然通過 | 逐一改壞 15 項保護後重跑測試，只有這一項沒有失敗 | 不再依賴時間：讓產生檔案的步驟停住，直到匯入完成才放行。改壞後會失敗 | 提交前修正 |
| 49 | `backend/app/modules/reports/jobs.py` 的 `_work_directory` | 暫存目錄只以 job 編號命名。兩個 worker 共用 `/tmp` 時，失去鎖的 worker 結束時會刪除接手者正在使用的檔案，兩者都失敗。目前每個容器只有一個 batch worker，因此不會發生 | 獨立 review 的 sub-agent 以同一個容器內的兩個 worker 重現 | 每次執行使用不同的目錄，並新增固定順序的測試 | 首次提交於 `e3c4bc8`，於 `09a25a2` 修正 |
| 50 | `backend/tests/concurrency/test_exports.py` 的刪除匯出測試 | 只檢查最後沒有殘留的分段與暫存檔。拿掉「更新進度時」或「寫入結果時」確認 job 仍存在的檢查後，測試仍然通過，但 worker 會讀完所有訂單才停止，或將已刪除的匯出記錄為完成 | 逐一改壞 15 項保護後重跑測試，只有這兩項沒有失敗 | 新增兩個測試，檢查刪除後讀取的批次數與日誌的事件。改壞後都會失敗 | 提交前修正 |
| 51 | `backend/tests/integration/test_metrics_query.py` | 以「幾秒前」相對於當下寫入指標，查詢時再以當下的時間對照。寫入與查詢跨過一秒時，結果會差一秒，測試因此偶爾失敗 | 完成後重跑全部測試時失敗 1 次 | 改為以測試開始時的整秒為基準，同時執行 3 份皆通過 | 提交前修正 |
| 52 | `backend/app/modules/monitoring/rules.py` 的 `FIND_CONTENDED_EVENTS` | 只需找到一個可購買的座位，但沒有指定排序。統計資料過舊時，PostgreSQL 會改為依序讀過其他活動的座位，且每個 API 副本每秒執行一次。與第 47 項同類 | 將新的查詢加入查詢計畫的測試後，檢查實際的執行計畫 | 指定與索引相同的排序。測試改為以其他活動的大量座位檢查，拿掉排序後會失敗 | 提交前修正 |
| 53 | `backend/tests/integration/test_query_plans.py` 的 `blocks_read` | 假設第一次執行會清除索引中失效的項目，因此只量測第二次。API 加入每秒的告警檢查後，正在執行的查詢會阻止清除，沒有問題的查詢偶爾被判為讀取過多。第一次修正只改為在同一個 transaction 內執行多次，沒有先重現就認為已解決，之後又失敗 | 加入告警後，與告警無關的配位查詢測試失敗。重複執行 100 次後，確認約 6% 會失敗且計畫正確 | 每次使用新的 transaction 並取最少的一次，再重複執行 100 次皆通過。計畫錯誤時每一次都會讀過所有資料，因此仍能發現 | 提交前修正 |
| 54 | `backend/tests/integration/test_query_plans.py` 的 `metric_history` | 以為清空資料表後執行 `ANALYZE`，統計資料就是空的。實際上會保留先前的內容，因此結果取決於之前執行過的測試，單獨執行時通過 | 執行全部測試時失敗 | 寫入大部分的歷史資料後才更新統計，再寫入最近的資料，與實際累積的情況相同 | 首次提交於 `b1b75b8`，於加入告警的 commit 修正 |
| 55 | `backend/tests/integration/test_alerts.py` | 「售完後不告警」的測試使用完全沒有座位的活動，因此拿掉座位狀態的條件後仍然通過。「副本的時鐘不準」的測試中，只計算其中一個副本也足以觸發告警 | 逐一改壞 14 項保護後重跑測試，前者沒有失敗，後者由另一個測試發現 | 改為座位都已售出的活動，並讓單一副本的數量不足以觸發 | 提交前修正 |
| 56 | `frontend/src/features/monitoring/monitoring.test.tsx` | 「告警無法更新時標示中斷」的測試以撥動時鐘代替等待，但撥動的瞬間，正常更新的指標也會短暫顯示為中斷。拿掉對告警更新時間的檢查後，測試仍然通過 | 逐一改壞 8 項保護後重跑測試，只有這一項沒有失敗 | 等待所有端點都更新過一次後才檢查。改壞後會失敗 | 提交前修正 |
| 57 | `backend/app/api/app.py` 的監控專用連線 | 這是設計的決定，但沒有任何測試。改為與搶票共用連線池後，相關的 67 項測試全部通過 | 合併前由另一個 Agent 獨立 review，另外改壞 16 項保護，只有這一項沒有失敗 | 新增測試：占用連線池的所有連線時，指標與告警仍須寫入。改壞後會失敗 | 合併前修正 |
| 58 | `backend/app/modules/monitoring/metrics.py` 的說明 | 寫明「滿載時仍可查看」，但登入的檢查仍使用共用的連線池，連線池占滿時兩個端點都回覆 503 | 同一次 review 追蹤端點使用的連線後，以占滿的連線池實測 | 更正說明，並於 `DESIGN.md` 列為已知限制 | 合併前修正 |
| 59 | `backend/app/modules/monitoring/rules.py` 的 `FIND_WAITING` | 將退款的門檻改為另一個參數時，以 `CASE` 選擇兩個參數，只在外層轉換型別。PostgreSQL 因此將參數視為文字，查詢固定失敗，所有「背景工作停滯」的告警都不會觸發 | 修改後執行既有的告警測試，兩項併發測試失敗 | 在 `CASE` 內分別轉換每個參數的型別 | 提交前修正 |
| 60 | `frontend/src/features/events/EventPage.tsx` 與 `events.test.tsx` | 把「提前結束售票」移入「可匯出報表」的區塊後，原有的「只有 Admin 看得到」測試不再有作用：測試的使用者連外層的條件都不符合，拿掉內層的權限判斷仍會通過 | 獨立 review 的 sub-agent 逐一改壞程式後重跑測試，並與修改前的版本比較 | 改以 Viewer 與活動建立者測試，先確認看得到「報表」按鈕。改壞後會失敗 | 提交前修正 |
| 61 | `frontend/src/features/reports/` 的查詢與確認視窗 | 只處理了單一操作，沒有考慮操作重疊或失敗之後的情況：列表更新失敗後不再查詢，一直停在過時的內容；確認能否下載的期間按下其他按鈕，失敗的原因不會顯示；「載入更多」會被開始匯出取消；取消刪除後鍵盤的 focus 遺失 | 獨立 review 的 sub-agent 以延遲與失敗的回應，以及真正的瀏覽器重現 | 失敗後繼續查詢；檢查期間不清除結果；被取消的「載入更多」重新送出；關閉時保留視窗元件。每一項都新增測試，並確認改壞後會失敗 | 提交前修正 |
| 62 | `frontend/src/features/seats/` 的座位配置快取 | 只在自己按下「發布」時讓快取失效。由其他人發布時，先看過草稿的分頁會一直使用當時的內容，活動頁永遠顯示沒有座位 | 兩個獨立 review 的 sub-agent 各自以測試重現 | 快取的 key 加入活動的狀態，與由誰發布無關 | 提交前修正 |
| 63 | `frontend/src/features/events/editor/ZoneInputs.tsx` | 票價輸入無法解析的文字時，元件不會通知改變，因此儲存先前輸入的部分數字，例如 `28o0` 會存成 28 元，沒有提示 | 獨立 review 的 sub-agent 在瀏覽器逐字輸入 | 保留輸入的原文，由欄位驗證提示錯誤 | 提交前修正 |
| 64 | `frontend/src/features/orders/OrderPanel.tsx` | 代為取消的確認視窗開啟期間不更新訂單。購買人在這段時間付款成功時，Admin 依「座位會釋出」的說明按下確定，實際上會全額退款 | 獨立 review 的 sub-agent 追蹤後端的取消規則，並以真正的 API 重現 | 送出前先查詢最新狀態，與確認時不同就不送出，說明原因後重新確認。仍有極小的空窗，列於 `DESIGN.md` U28 | 提交前修正 |
| 65 | `frontend/src/features/events/eventNew.test.tsx` | 「自行輸入的分類不會被選項取代」的測試沒有作用：測試工具送出的按鍵沒有 `keyCode`，選單不會處理。實際上輸入「音樂」後按 Enter 會變成「音樂節」 | 獨立 review 的 sub-agent 在瀏覽器操作，修正時再找出測試無法重現的原因 | 選單開啟時不讓元件處理 Enter 與 Tab；測試改為送出帶有 `keyCode` 的按鍵，改壞後會失敗 | 提交前修正 |
| 66 | `frontend/src/features/admin/EditUserModal.tsx` | 重新啟用已停用的使用者時，仍提醒「此使用者會立即登出」，但該使用者原本就無法登入 | 依現有畫面補繪設計稿時，逐一列出每個狀態而發現 | 只在使用者原本為啟用時提醒，並新增測試 | `6c8bac1` |
| 67 | `frontend/src/features/imports/queries.ts` | 上傳沒有收到回應時，以「較新、檔名與模式相同」推測是自己剛建立的匯入，並顯示匯入成功。其他人剛好匯入同名但內容不同的檔案時，自己的檔案其實沒有上傳，發布後也無法補匯入 | 兩個獨立 review 的 sub-agent 各自重現，其中一個使用真正的 API | 移除推測，保留錯誤與檔案，由使用者重送。後端以內容判斷重複，重送不會重複匯入 | 提交前修正 |
| 68 | `frontend/src/features/imports/ImportSection.tsx` | 上傳完成時一律將 focus 移到結果。大檔案需要數分鐘，使用者此時若正在編輯標題，輸入到一半的文字會遺失 | 獨立 review 的 sub-agent 以真正的 API 延遲上傳，同時輸入 50 個字元，只收到 22 個 | 只在 focus 位於匯入區塊內，或原本的按鈕消失時才移動 | 提交前修正 |
| 69 | `frontend/src/features/imports/ImportSection.tsx` | 活動發布後，先前的上傳錯誤取代「活動已發布，不能再匯入座位」，要求使用者再試，但畫面上已沒有重試的按鈕 | 獨立 review 的 sub-agent 以真正的 API 重現 | 發布後一律說明不能再匯入，只另外顯示因已發布而被拒絕的錯誤 | 提交前修正 |
| 70 | `frontend/src/app/Layout.tsx` | 有未儲存的輸入時按「登出」，先送出登出的請求，之後才由瀏覽器詢問是否離開。選擇留下時憑證已經失效，按下儲存後輸入全部遺失 | 合併後，獨立 review 的 sub-agent 檢查各頁面的互動，並在瀏覽器重現 | 登出之前先以相同的視窗確認，同意後才送出 | `997d4d2` |
| 71 | `frontend/src/features/events/EventManagePage.tsx` | 關閉發布與刪除的確認視窗後，鍵盤的 focus 遺失。與第 61 項是相同的錯誤，但報表修正後沒有檢查其他畫面 | 合併後，獨立 review 的 sub-agent 以鍵盤操作 | 關閉後將 focus 移回原本的按鈕 | `bcbd53f` |
| 72 | `frontend/src/features/events/queries.ts` | 刪除活動後回到列表，仍先顯示已刪除的活動；列表更新失敗時會一直留著，也沒有說明。原有的測試直接開啟管理頁，沒有列表的快取，因此沒有發現 | 合併後，獨立 review 的 sub-agent 延遲並中斷列表的回應 | 刪除後清除列表的快取，更新失敗時顯示原因；測試改為由列表進入 | `b27b66b` |
| 73 | `frontend/src/features/events/editor/EditorNoticeBox.tsx` | 編輯衝突後套用完原本的輸入，提示仍寫「目前顯示的是最新的內容」，但表單其實是尚未儲存的輸入 | 驗收的 sub-agent 以真正的 API 走完流程並檢查截圖 | 有尚未儲存的變更時改用另一段說明 | `8f9e862` |
| 74 | `frontend/src/features/events/PurchasePanel.tsx` | 切換到系統配位後，仍顯示先前自選的座位「剛被其他人鎖定，請重新選擇」，且無法消除 | 驗收的 sub-agent 以兩位買家同時購票 | 只在自己選位時顯示 | `1b64847` |
| 75 | `frontend/src/features/events/eventNew.test.tsx` | 測試逐字輸入整個表單，每個字都重新繪製，單獨執行時正常，但與後端的測試及其他工作同時執行時超過 15 秒而失敗，並影響之後的測試 | 以一行指令執行全部測試時失敗 10 項 | 改為貼上，並放寬時間上限 | `fd44823` |
