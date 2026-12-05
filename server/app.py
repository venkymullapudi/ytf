"""YTF web server: serves the front end (web/) and the latest results from AWS.

The pipeline (scheduled ECS Fargate task) writes its results as JSON to a private S3 bucket.
This server is the only thing that reads that bucket; browsers never touch S3.

  GET /                          the site (web/index.html, account.html, app.js, styles.css)
  GET /data/latest.json          ranked accounts + "nailed it" leaderboard
  GET /data/accounts/<user>.json one account's posts, analysis and ranked replies
  GET /healthz                   load-balancer health check

Settings (environment):
  YTF_RESULTS_BUCKET  S3 bucket the pipeline writes to (objects under data/). Unset = read local files.
  YTF_RESULTS_DIR     local results folder when no bucket is set (default ../web/data)
  YTF_WEB_DIR         folder with the static site (default ../web)
  YTF_CACHE_SECONDS   how long a result is kept in memory (default 30)
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response

HERE = Path(__file__).resolve().parent
WEB_DIR = Path(os.environ.get("YTF_WEB_DIR", HERE.parent / "web")).resolve()
RESULTS_DIR = Path(os.environ.get("YTF_RESULTS_DIR", WEB_DIR / "data")).resolve()
BUCKET = os.environ.get("YTF_RESULTS_BUCKET") or None
CACHE_SECONDS = int(os.environ.get("YTF_CACHE_SECONDS", "30"))

STATIC = {"index.html", "account.html", "app.js", "styles.css"}
USERNAME = re.compile(r"^[A-Za-z0-9_]{1,15}$")
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; "
                               "script-src 'self'; frame-ancestors 'none'",
}


class Results:
    """Reads result JSON (as raw bytes) from S3 or a local folder, with a short in-memory cache."""

    def __init__(self, bucket: str | None, folder: Path, ttl: int):
        self.bucket, self.folder, self.ttl = bucket, folder, ttl
        self._cache: dict[str, tuple[float, bytes | None]] = {}
        self._lock = threading.Lock()
        self._s3 = None
        if bucket:
            import boto3

            self._s3 = boto3.client("s3")

    def _fetch(self, key: str) -> bytes | None:
        if self._s3:
            try:
                return self._s3.get_object(Bucket=self.bucket, Key=f"data/{key}")["Body"].read()
            except self._s3.exceptions.NoSuchKey:
                return None
        path = (self.folder / key).resolve()
        if self.folder not in path.parents or not path.is_file():
            return None
        return path.read_bytes()

    def get(self, key: str) -> bytes | None:
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < self.ttl:
                return hit[1]
        body = self._fetch(key)
        with self._lock:
            self._cache[key] = (now, body)
            if len(self._cache) > 1000:  # bounded: drop the oldest entries
                for k, _ in sorted(self._cache.items(), key=lambda kv: kv[1][0])[:500]:
                    self._cache.pop(k, None)
        return body


def create_app(results: Results | None = None, web_dir: Path = WEB_DIR) -> FastAPI:
    results = results or Results(BUCKET, RESULTS_DIR, CACHE_SECONDS)
    app = FastAPI(title="YTF", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def headers(request, call_next):
        resp = await call_next(request)
        resp.headers.update(SECURITY_HEADERS)
        return resp

    def json_response(key: str) -> Response:
        body = results.get(key)
        if body is None:
            raise HTTPException(404, "not found")
        return Response(body, media_type="application/json",
                        headers={"Cache-Control": f"public, max-age={CACHE_SECONDS}"})

    @app.api_route("/healthz", methods=["GET", "HEAD"])
    def healthz():
        return {"ok": True}

    @app.get("/data/latest.json")
    def latest():
        return json_response("latest.json")

    @app.get("/data/accounts/{username}.json")
    def account(username: str):
        if not USERNAME.match(username):
            raise HTTPException(404, "not found")
        return json_response(f"accounts/{username.lower()}.json")

    @app.api_route("/", methods=["GET", "HEAD"])
    def home():
        return FileResponse(web_dir / "index.html", headers={"Cache-Control": "public, max-age=300"})

    @app.api_route("/{name}", methods=["GET", "HEAD"])
    def static(name: str):
        if name not in STATIC:
            raise HTTPException(404, "not found")
        return FileResponse(web_dir / name, headers={"Cache-Control": "public, max-age=300"})

    return app


app = create_app()
