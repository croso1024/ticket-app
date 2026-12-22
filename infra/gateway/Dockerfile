FROM nginx:1.29-alpine

COPY nginx.conf /etc/nginx/nginx.conf

HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=5 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8081/health"]
