# 建置範圍為 repo 根目錄，包含 frontend 的程式碼。可使用的檔案見 Dockerfile.dockerignore
FROM node:22-slim AS frontend

WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
RUN npm run build

FROM nginx:1.29-alpine

COPY infra/gateway/nginx.conf /etc/nginx/nginx.conf
COPY --from=frontend /frontend/dist /usr/share/nginx/html

# COPY 會保留原本的權限，檔案若以 umask 077 產生，Nginx 的 worker 就無法讀取
RUN chmod -R a+rX /usr/share/nginx/html

HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=5 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8081/health"]
