# 專案協作規則

高併發活動搶票與即時監控平台。需求原文在 `PROBLEM.md`，**不可修改**。

## 開始工作前

1. 讀 `docs/PLAN.md`，確認目前進度與剩餘的工作。
2. 讀 `docs/ARCHITECTURE.md`，確認元件職責與架構原則。
3. 需求不明確時，先查 `DESIGN.md` 的「設計假設」。
4. 修改程式前，讀 `docs/DEVELOPMENT.md` 的慣例。

本專案在 Windows 與 Mac 之間切換開發，對話內容與 Agent 記憶不會跟著同步。**需要延續的資訊一律寫進 repo。**

## 文件的分工

每項資訊只寫在一個地方，其他文件以連結引用。

| 文件 | 只放什麼 |
|---|---|
| `README.md` | 專案介紹、啟動與使用方式、已知問題 |
| `DESIGN.md` | 行為規格、選型與取捨、設計問答 |
| `docs/API.md` | 端點、授權規則、資料格式、錯誤代碼。端點表由授權測試解析，不可改變格式 |
| `docs/ARCHITECTURE.md` | 架構圖、元件職責、資料夾 |
| `docs/DEVELOPMENT.md` | 開發方式與慣例 |
| `LOADTEST.md`、`docs/MEASUREMENTS.md` | 前者為正式壓測，後者為開發期間的量測 |
| `AI_USAGE.md`、`docs/AI_ERROR_LOG.md` | 前者為代表案例，後者為完整紀錄 |
| `docs/PLAN.md` | 進度、剩餘的工作與待決定的事項。**唯一的工作紀錄**，不另外建立計畫或交接文件 |

前端畫面另有公開的[設計稿](https://claude.ai/artifact/6otHeowiSnBEVJyMgnvno4#page-3f93798dabc7)，使用方式見 `docs/DEVELOPMENT.md`「新增功能時」的前端部分。

`PLAN.md` 以外的文件只描述目前的狀態，不寫開發過程、分支名稱與工作項目的編號。

## 決策

- 選型、資料模型、狀態機與跨模組介面：先提出方案，經使用者確認後再實作。
- 題目沒有明確規格的地方：可自行採用合理假設，但必須記錄在 `DESIGN.md`。
- 規格明確的小範圍修改：直接實作。

## 執行權限

| 動作 | 規則 |
|---|---|
| 單元測試、整合測試、併發測試 | 可直接執行 |
| 在本機以 Docker / Docker Compose 建置、啟動本專案的服務 | 可直接執行；啟動前確認設定只指向本機，啟動後回報容器名稱與 port |
| 同時啟動第二組服務 | 必須以 `-p` 與 `GATEWAY_PORT` 區隔，否則會取代既有的容器並共用資料庫，見 `docs/DEVELOPMENT.md` |
| 停止或移除已啟動的服務 | 使用者要求時才執行 |
| 小規模壓測試跑 | 可直接執行 |
| 正式壓測（寫入 `LOADTEST.md` 的數據） | 由使用者執行，或經使用者同意後執行 |
| 刪除開發用的 volume 資料 | 先詢問；測試專用的資料不在此限 |
| 影響其他專案的 Docker 操作（例如 `docker system prune`） | 禁止 |
| commit、push | 經使用者同意後執行 |

## Git

- 主幹為 `main`，以小步 commit 進行，一個 commit 只做一件事。
- 題目要求保留完整歷史：**不 squash、不改寫已 push 的歷史**，合併分支使用 merge commit。
- Commit 訊息使用 `feat` / `fix` / `refactor` / `test` / `docs` / `chore` 前綴。
- 開始工作前 `git pull --ff-only`；換電腦前更新 `docs/PLAN.md` 並 push。
- 不提交 `.env`。新增環境變數時，同步更新 `.env.example` 並附說明。

## 完成的定義

一項功能符合以下條件才算完成：

1. 有對應的自動化測試且通過；沒有執行的測試要明說，不可寫成通過。
2. 涉及座位、訂單或限購的功能，有併發測試。
3. 每個新端點都有授權規則，並納入授權測試。
4. 相關的 `DESIGN.md` 問答已補上程式碼位置與證據。
5. `docs/PLAN.md` 的進度已更新。

## 記錄 AI 的錯誤

發現 AI 產生的程式碼有誤時，**當下**就記錄到 `docs/AI_ERROR_LOG.md` 的表格最後：錯在哪裡、如何發現、如何修正、對應的 commit。只記錄真實發生的案例。編號接續且不重新編號，並同步更新 `AI_USAGE.md` 的總項數。`AI_USAGE.md` 只保留代表案例。
