"""Key/value JSON storage on local disk or S3, plus a run lock.

Two stores are used:
  - the *state* store (private): the pipeline's memory between runs
  - the *results* store (private bucket, read by the web server): what the website shows
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

log = logging.getLogger(__name__)

LOCK_KEY = "run.lock"


class LocalStore:
    def __init__(self, root: str):
        self.root = root

    def _p(self, key: str) -> str:
        return os.path.join(self.root, key)

    def read_json(self, key: str) -> Any | None:
        try:
            with open(self._p(key), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def write_json(self, key: str, obj: Any, cache_control: str = "") -> None:
        path = self._p(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    def list(self, prefix: str) -> list[str]:
        base = self._p(prefix)
        if not os.path.isdir(base):
            return []
        return [os.path.join(prefix, n) for n in os.listdir(base) if not n.endswith(".tmp")]

    def delete(self, key: str) -> None:
        try:
            os.remove(self._p(key))
        except FileNotFoundError:
            pass

    def try_lock(self, stale_after: int) -> bool:
        os.makedirs(self.root, exist_ok=True)
        path = self._p(LOCK_KEY)
        try:
            if time.time() - os.path.getmtime(path) > stale_after:
                log.warning("removing stale lock %s", path)
                os.remove(path)
        except FileNotFoundError:
            pass
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        os.write(fd, str(time.time()).encode())
        os.close(fd)
        return True

    def unlock(self) -> None:
        self.delete(LOCK_KEY)


class S3Store:
    def __init__(self, bucket: str, prefix: str = ""):
        import boto3

        self.s3 = boto3.client("s3")
        self.bucket = bucket
        self.prefix = prefix

    def _k(self, key: str) -> str:
        return self.prefix + key

    def read_json(self, key: str) -> Any | None:
        try:
            body = self.s3.get_object(Bucket=self.bucket, Key=self._k(key))["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None
        return json.loads(body)

    def write_json(self, key: str, obj: Any, cache_control: str = "") -> None:
        extra = {"CacheControl": cache_control} if cache_control else {}
        self.s3.put_object(Bucket=self.bucket, Key=self._k(key), ContentType="application/json",
                           Body=json.dumps(obj, ensure_ascii=False).encode(), **extra)

    def list(self, prefix: str) -> list[str]:
        keys: list[str] = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self._k(prefix)):
            keys += [o["Key"][len(self.prefix):] for o in page.get("Contents", [])]
        return keys

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=self._k(key))

    def try_lock(self, stale_after: int) -> bool:
        from botocore.exceptions import ClientError

        key = self._k(LOCK_KEY)
        try:
            head = self.s3.head_object(Bucket=self.bucket, Key=key)
            if time.time() - head["LastModified"].timestamp() > stale_after:
                log.warning("removing stale lock s3://%s/%s", self.bucket, key)
                self.s3.delete_object(Bucket=self.bucket, Key=key)
        except ClientError:
            pass
        try:
            # Conditional create: fails with 412 if another run holds the lock.
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=str(time.time()).encode(), IfNoneMatch="*")
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("PreconditionFailed", "ConditionalRequestConflict"):
                return False
            raise

    def unlock(self) -> None:
        self.delete(LOCK_KEY)
