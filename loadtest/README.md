# 壓測

使用獨立的 Compose 專案 `ticket-app-loadtest`，有自己的資料庫與 volume，不影響開發環境，也不占用主機的 port。鎖位時間固定為 10 秒（`DESIGN.md` T2），其餘與正式的設定相同。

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

- **整場只有一個區域**：以 `run --rm --build prepare python -m app.tools.loadtest --single-zone --output /results/scenario-a-input.json` 取代第 2 步。
- **改變 API 副本數**：啟動時設定 `API_REPLICAS`，並調整 `DB_POOL_SIZE`，讓所有程序的連線總數小於 100。

### 解讀結果

- 409 是搶票時的正常結果，不計入錯誤率；其他 4xx、5xx 與沒有回應都計入。
- 使用者收到回應後才進行下一步，因此系統變慢時送出的請求也會變少。平均思考時間為 2 秒，RPS 的上限約為 1,500～1,800；接近此數字時，代表受限於使用者數，而不是系統。
- **必須查看「訂單的結局」**。`expired` 偏高通常代表付款結果來不及在鎖位期限內送達（也包含付款失敗後沒有及時再次付款的訂單），此時延遲與錯誤率可能都正常。
- 壓測期間以 `docker stats` 觀察 CPU。k6 與受測的服務共用主機。
