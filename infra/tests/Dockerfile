# 測試專用的映像檔，建置範圍為 repo 根目錄，包含 backend 與 payment-service 的程式碼與測試
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /repo

COPY backend/requirements.txt backend/requirements-dev.txt backend/
COPY payment-service/requirements.txt payment-service/requirements-dev.txt payment-service/
RUN pip install --no-cache-dir -r backend/requirements-dev.txt -r payment-service/requirements-dev.txt

COPY . .

CMD ["python", "scripts/run_tests.py"]
