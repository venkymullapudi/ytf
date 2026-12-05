# Build from the repository root:  docker build -f server/Dockerfile -t ytf-web .
FROM python:3.13-slim
WORKDIR /app
COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server/app.py ./server/app.py
COPY web/index.html web/account.html web/app.js web/styles.css ./web/
RUN useradd -m ytf && chown -R ytf /app
USER ytf
ENV PYTHONUNBUFFERED=1 YTF_WEB_DIR=/app/web
WORKDIR /app/server
EXPOSE 8080
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
