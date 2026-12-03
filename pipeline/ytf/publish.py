"""Write the static JSON the site reads, and optionally push it to S3 + invalidate CloudFront.

Layout (under out_dir, mirrored to s3://bucket/data/):
  latest.json                     index: accounts ranked, global leaderboard of 80+ replies
  accounts/<username>.json        full per-account detail
  archive/<YYYY-MM-DD>/...        the same files, kept per run
"""

from __future__ import annotations

import json
import logging
import os
from collections import Counter

log = logging.getLogger(__name__)


def build_index(records: list[dict], meta: dict) -> dict:
    accounts, leaderboard = [], []
    for r in records:
        a = r["account"]
        hits = [h for t in r["tweets"] for h in t["hits"]]
        cats = Counter(t["intent_category"] for t in r["tweets"] if t.get("intent"))
        accounts.append({
            "rank": a.get("rank"), "username": a["username"], "name": a["name"],
            "followers": a["followers"], "profile_image_url": a["profile_image_url"],
            "popularity_score": a["popularity_score"], "tweets_in_window": a["tweets_in_window"],
            "tweets_analyzed": len(r["tweets"]), "status": r["status"], "summary": r["summary"],
            "top_intent": cats.most_common(1)[0][0] if cats else None,
            "hits": len(hits), "best_score": max((h["score"] for h in hits), default=None),
        })
        for t in r["tweets"]:
            for h in t["hits"]:
                leaderboard.append({
                    "username": a["username"], "name": a["name"], "tweet_id": t["id"],
                    "tweet_url": t["url"], "tweet_text": t["text"], "intent": t["intent"],
                    "reply_id": h["id"], "reply_author": h["author_username"],
                    "reply_text": h["text"], "reply_likes": h["likes"],
                    "score": h["score"], "reason": h["reason"],
                    "reply_url": f"https://x.com/{h['author_username']}/status/{h['id']}",
                })
    leaderboard.sort(key=lambda h: (h["score"], h["reply_likes"]), reverse=True)
    for i, h in enumerate(leaderboard, 1):
        h["rank"] = i
    return {**meta, "accounts": accounts, "leaderboard": leaderboard}


def _write(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def publish(records: list[dict], meta: dict, cfg) -> dict:
    index = build_index(records, meta)
    day = meta["generated_at"][:10]
    files: dict[str, object] = {"latest.json": index}
    for r in records:
        files[f"accounts/{r['account']['username'].lower()}.json"] = {**r, "meta": meta}
    for rel, obj in list(files.items()):
        files[f"archive/{day}/{rel}"] = obj
    for rel, obj in files.items():
        _write(os.path.join(cfg.out_dir, rel), obj)
    log.info("wrote %d files to %s", len(files), cfg.out_dir)

    if cfg.s3_bucket:
        _upload(files, cfg)
    return index


def _upload(files: dict, cfg) -> None:
    import time

    import boto3

    s3 = boto3.client("s3")
    for rel, obj in files.items():
        cache = "public, max-age=31536000, immutable" if rel.startswith("archive/") else "public, max-age=300"
        s3.put_object(
            Bucket=cfg.s3_bucket, Key=f"data/{rel}",
            Body=json.dumps(obj, ensure_ascii=False).encode(),
            ContentType="application/json", CacheControl=cache,
        )
    log.info("uploaded %d objects to s3://%s/data/", len(files), cfg.s3_bucket)
    if cfg.cloudfront_distribution_id:
        boto3.client("cloudfront").create_invalidation(
            DistributionId=cfg.cloudfront_distribution_id,
            InvalidationBatch={"Paths": {"Quantity": 1, "Items": ["/data/*"]},
                               "CallerReference": str(time.time())},
        )
