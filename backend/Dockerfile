# API、兩種 worker 與初始化程序共用同一個映像檔，以不同的啟動指令執行
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /service

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY migrations ./migrations
COPY app ./app

RUN useradd --system --no-create-home ticket
USER ticket

EXPOSE 8000

CMD ["python", "-m", "app.api"]
