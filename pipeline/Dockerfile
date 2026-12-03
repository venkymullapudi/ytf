FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ytf ./ytf
RUN useradd -m ytf && chown -R ytf /app
USER ytf
ENV PYTHONUNBUFFERED=1 YTF_OUT_DIR=/tmp/out
ENTRYPOINT ["python", "-m", "ytf.run"]
