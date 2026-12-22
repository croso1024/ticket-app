# 測試專用的映像檔，建置範圍為 repo 根目錄，包含 backend、payment-service 與 frontend 的程式碼與測試
FROM node:22-slim AS frontend-packages

WORKDIR /repo/frontend

COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci --no-audit --no-fund

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /repo

COPY backend/requirements.txt backend/requirements-dev.txt backend/
COPY payment-service/requirements.txt payment-service/requirements-dev.txt payment-service/
RUN pip install --no-cache-dir -r backend/requirements-dev.txt -r payment-service/requirements-dev.txt

# 前端的測試只需要 Node 本身，不需要 npm
COPY --from=frontend-packages /usr/local/bin/node /usr/local/bin/node
COPY --from=frontend-packages /repo/frontend/node_modules frontend/node_modules

COPY . .

CMD ["python", "scripts/run_tests.py"]
