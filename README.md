# 高併發活動搶票與即時監控平台

讓大量使用者同時搶購有限座位的活動搶票平台，並附有供營運人員與管理者使用的即時流量監控後台。

> 開發中。目前只有專案框架，尚無法啟動。進度見 [docs/PLAN.md](docs/PLAN.md)。

## 技術棧

後端使用 FastAPI，以 Docker Compose 部署。其餘選型與取捨見 [DESIGN.md](DESIGN.md) 第二節。

## 本地運行

待補。

## Docker 部署

待補。目標指令為 `docker compose up -d --build`。

## 執行測試

待補。

## API 文件

待補。

## 測試帳號

待補。Admin、User、Viewer 各至少一組，由系統自動建立。

## 已知問題與未完成項目

待補。

## 相關文件

| 文件 | 內容 |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 系統架構圖、元件職責、資料夾說明 |
| [DESIGN.md](DESIGN.md) | 設計假設、取捨與設計問答 |
| [LOADTEST.md](LOADTEST.md) | 壓測結果與瓶頸分析 |
| [AI_USAGE.md](AI_USAGE.md) | AI 工具使用紀錄 |
| [PROBLEM.md](PROBLEM.md) | 題目原文 |
