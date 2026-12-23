# 壓測

使用獨立的 Compose 專案 `ticket-app-loadtest`，有自己的資料庫與 volume，不影響開發環境，也不占用主機的 port。鎖位時間固定為 10 秒（`DESIGN.md` T2），其餘與正式的設定相同。

## 一次執行全部

`run.sh` 依序執行所有情境。每一輪都重新準備資料、檢查一致性，並保存 k6 的結果、各容器的 CPU 與記憶體、付款太晚的比率、告警與錯誤日誌。需要 Docker 與 bash，macOS 內建的版本即可。

1. 接上電源，停止其他專案的容器，再檢查環境。有需要注意的項目時會列出：

   ```bash
   loadtest/run.sh check
   ```

2. 以很小的規模走完所有步驟，確認這台電腦可以執行，約 4 分鐘。數據沒有意義，也不會提交：

   ```bash
   loadtest/run.sh smoke
   ```

3. 清除資料庫，包含上一步產生的資料。這會刪除 `ticket-app-loadtest` 的 volume，不影響開發環境：

   ```bash
   docker compose -f compose.loadtest.yaml down -v
   ```

4. 正式壓測，約 11 分鐘。依序為情境 A 三次、情境 B 兩次、兩者同時執行一次，以及 2 個 API 副本的情境 A 一次。有需要注意的項目時（例如資料庫不是空的）會先要求確認，沒有回答 `y` 就不執行：

   ```bash
   loadtest/run.sh all
   ```

- 結果存於 `loadtest/reports/<開始時間>/`，`overview.md` 為彙整的表格。內容不含登入憑證，可提交至 repo。
- 任何一輪的一致性檢查不通過時立即停止，並保留現場。
- 只重跑部分步驟：`loadtest/run.sh a b`，步驟的名稱見 `loadtest/run.sh --help`。

| 檔案 | 內容 |
|---|---|
| `environment.txt` | commit、機器規格與各軟體的版本 |
| `*.txt`、`*.json` | k6 的摘要與完整的數據 |
| `*.consistency.json` | 一致性檢查的結果 |
| `*.database.txt` | 訂單、座位、付款太晚的比率、告警、錯誤日誌，以及 API 記錄的 RPS，查詢見 `metrics.sql` |
| `*.resources.txt` | 各容器的 CPU 與記憶體、資料庫連線的使用情況，以及是否重啟或 OOM |
| `*.samples.csv` | 執行期間每次取樣的 CPU、記憶體與資料庫連線，`*.resources.txt` 由此彙整 |

### 注意事項

- **執行期間不要使用電腦**，也不要開啟其他程式。k6、資料庫與 API 共用同一台主機，瀏覽器或 IDE 的負載會直接影響數據。`run.sh` 會避免 macOS 進入睡眠，但不可闔上螢幕或拔除電源。
- **不可在途中修改程式或切換分支**。所有輪次必須來自同一個 commit，才能放在同一張表比較。
- **RPS 約為 1,450 時，代表受限於使用者的思考時間**，不是系統的上限（`LOADTEST.md`「瓶頸分析」）。系統的能力以 CPU、延遲，以及 2 個與 4 個副本的差異判斷。
- **先看 k6 的 CPU**。k6 用滿 CPU 時，延遲包含 k6 自己的等待，不能算在系統上。
- **付款太晚的比率**超過 10% 時會告警（M14）。正式壓測時 4 個副本為 0.32～0.36%。明顯偏高時，先看 API 的 CPU 是否已滿，不要直接修改參數。
- **2 個副本的對照組可能觸發告警**：正式壓測時觸發了 p95 延遲與系統錯誤率。這是預期的結果，用來說明瓶頸，不是失敗。
- **`run.sh` 只在 k6 無法執行、一致性檢查不通過或 API 副本數不符時停止**。請求失敗或觸發告警時會繼續執行，因此要查看 `overview.md` 的錯誤率與告警。錯誤的種類見該輪的 `*.txt` 與 `*.database.txt`。要重跑時保留原本的結果，並在報告說明原因。

以下說明各情境的內容，以及如何單獨執行。

## 情境 A

單一活動 10,000 個座位，3,000 個虛擬使用者持續搶購 60 秒。

```bash
docker compose -f compose.loadtest.yaml up -d --build --wait
docker compose -f compose.loadtest.yaml run --rm --build prepare
docker compose -f compose.loadtest.yaml run --rm k6
docker compose -f compose.loadtest.yaml exec api python -m app.tools.consistency --wait 60
```

1. 啟動服務。
2. 建立新的活動、3,000 個使用者與登入憑證。**每次壓測前都要執行**，否則會沿用上一次的座位與額度。
3. 執行壓測並顯示摘要，完整的數據存於 `loadtest/results/scenario-a-summary.json`。
4. 等待進行中的訂單、付款與退款結束後檢查一致性。不通過時結束代碼為 1。

`loadtest/results/` 不提交至 repo，其中的 `scenario-a-input.json` 包含有效的登入憑證。

### 參數

以 `run --rm -e 名稱=值 k6` 設定：

| 名稱 | 預設 | 說明 |
|---|---|---|
| `VUS` | 3000 | 虛擬使用者數，不可超過準備的使用者數 |
| `DURATION_SECONDS` | 60 | 執行時間 |
| `CANCEL_RATIO` | 0.15 | 下單後取消的比率 |
| `ABANDON_RATIO` | 0.15 | 下單後放棄付款、等待逾時的比率。其餘的人付款 |
| `REFUND_RATIO` | 0.3 | 已買滿 4 張的人，每次取消一筆已付款訂單的機率 |
| `SUMMARY_FILE` | `/results/scenario-a-summary.json` | 完整數據的檔案，`/results` 為 `loadtest/results`。**每次執行都會覆蓋**，要保留多次的結果時須指定不同的檔名。情境 B 也適用 |

- **整場只有一個區域**：以 `run --rm --build prepare python -m app.tools.loadtest --single-zone --output /results/scenario-a-input.json` 取代第 2 步。
- **改變 API 副本數**：設定 `API_REPLICAS`，並調整 `DB_POOL_SIZE`，讓所有程序的連線總數小於 97。預設為 4 個副本、每個程序 10 條，共 75 條。必須以 `export` 設定，不可只加在 `up` 之前：之後的 `docker compose run` 會重新套用設定，將副本數與連線數改回預設值，量到的就不是指定的副本數。

  ```bash
  export API_REPLICAS=2 DB_POOL_SIZE=20
  docker compose -f compose.loadtest.yaml up -d --wait
  ```

  在同一個終端機準備資料並執行壓測，全部完成後才還原：

  ```bash
  unset API_REPLICAS DB_POOL_SIZE
  ```

### 解讀情境 A 的結果

- 409 是搶票時的正常結果，不計入錯誤率；其他 4xx、5xx 與沒有回應都計入。
- API 記錄的請求數多於 k6，因為包含金流服務的付款回呼。
- 使用者收到回應後才進行下一步，因此系統變慢時送出的請求也會變少。平均思考時間為 2 秒，RPS 的上限推估約為 1,470～1,490；接近此數字時，代表受限於使用者數，而不是系統。
- **必須查看「訂單的結局」**。`expired` 偏高通常代表付款結果來不及在鎖位期限內送達（也包含付款失敗後沒有及時再次付款的訂單），此時延遲與錯誤率可能都正常。
- 壓測期間以 `docker stats` 觀察 CPU。k6 與受測的服務共用主機。

## 情境 B

2,000 條即時連線同時訂閱同一個活動。只有連線而沒有座位變化時，量不到推送的成本，因此另有 300 個使用者持續下單、付款與取消。

```bash
docker compose -f compose.loadtest.yaml up -d --build --wait
docker compose -f compose.loadtest.yaml run --rm --build prepare
docker compose -f compose.loadtest.yaml run --rm k6 run /scripts/scenario-b.js
docker compose -f compose.loadtest.yaml exec api python -m app.tools.consistency --wait 60
```

- 使用與情境 A 相同的準備資料。**每次壓測前都要重新準備**。
- 每條連線都依前端的規則運作：先連線，再取得座位狀態，之後檢查每一則訊息的序號是否連續。其中 20 條維持完整的座位狀態，結束時與後端逐一比對。
- 完整的數據存於 `loadtest/results/scenario-b-summary.json`。

| 名稱 | 預設 | 說明 |
|---|---|---|
| `CONNECTIONS` | 2000 | 即時連線數 |
| `BUYERS` | 300 | 同時購票的使用者數，設為 0 時只有連線 |
| `CONNECT_SECONDS` | 10 | 在這段時間內陸續連線。設為 0 時所有人同時連線並取得座位狀態，用來模擬服務重啟後的重連 |
| `DURATION_SECONDS` | 60 | 購票的時間 |
| `SETTLE_SECONDS` | 20 | 停止購票後，等待付款與逾時釋放結束再比對 |

**與情境 A 同時執行**：在情境 B 開始後，於另一個終端機執行情境 A，兩者使用同一個活動。情境 B 以 `-e BUYERS=0` 執行，由情境 A 產生座位變化，並加上 `-e DURATION_SECONDS=90`。情境 B 結束時會與後端比對座位，此時座位必須已不再改變。使用預設的 60 秒時，情境 A 只要晚 19 秒以上開始，就會誤報序號與座位不同，但資料其實正確。

### 解讀情境 B 的結果

- **推送的延遲**由座位變更的 transaction 開始計算，到客戶端收到為止，包含等待編號（最多 0.1 秒）與等待推送（最多 0.2 秒）。
- **漏事件必須為 0**。前端發現漏事件時會自行重新取得，因此畫面仍會正確，但代表伺服器有錯。
- **緩衝已滿**代表客戶端來不及接收，伺服器捨棄了積壓的訊息（`DESIGN.md` R3）。k6 本身的 CPU 不足時也會發生。
- `RPS` 與 `全部` 只包含 HTTP 請求，且包含沒有購票的時間，不代表推送的能力。
- 結束時所有連線必須停在同一個序號，且與後端比對沒有不同的座位。
