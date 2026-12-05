# Build from the repository root:  docker build -f pipeline/Dockerfile -t ytf-pipeline .
FROM python:3.13-slim
WORKDIR /app
COPY pipeline/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pipeline/ytf ./ytf
COPY config/ytf.yaml ./config/ytf.yaml
RUN useradd -m ytf && chown -R ytf /app
USER ytf
ENV PYTHONUNBUFFERED=1 YTF_OUT_DIR=/tmp/out YTF_CONFIG=/app/config/ytf.yaml
ENTRYPOINT ["python", "-m", "ytf.run"]
