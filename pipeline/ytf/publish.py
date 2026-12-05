"""Write the JSON the site reads, and delete files that should no longer exist.

Layout (local out_dir, or s3://<results bucket>/data/):
  latest.json                     index: accounts ranked, global leaderboard of 80+ replies
  accounts/<username>.json        full per-account detail (posts from the last 48 hours only)

No history is kept: every run overwrites these files, and accounts that leave the
list have their file deleted.
"""

from __future__ import annotations

import logging
from collections import Counter

log = logging.getLogger(__name__)

# The pipeline refreshes on a schedule (config/ytf.yaml); results may be cached for a minute.
CACHE = "public, max-age=60"


def build_index(records: list[dict], meta: dict) -> dict:
    accounts, leaderboard = [], []
    for r in records:
        a = r["account"]
        hits = [h for t in r["tweets"] for h in t["hits"]]
        motives = Counter(t["motive"] for t in r["tweets"] if t.get("motive"))
        emotions = Counter(t["emotion"] for t in r["tweets"] if t.get("emotion"))
        accounts.append({
            "rank": a.get("rank"), "username": a["username"], "name": a["name"],
            "followers": a["followers"], "profile_image_url": a["profile_image_url"],
            "popularity_score": a["popularity_score"], "tweets_in_window": a["tweets_in_window"],
            "tweets_analyzed": len(r["tweets"]), "status": r["status"], "summary": r["summary"],
            "top_motive": motives.most_common(1)[0][0] if motives else None,
            "top_emotion": emotions.most_common(1)[0][0] if emotions else None,
            "hits": len(hits), "best_score": max((h["score"] for h in hits), default=None),
        })
        for t in r["tweets"]:
            for h in t["hits"]:
                leaderboard.append({
                    "username": a["username"], "name": a["name"], "tweet_id": t["id"],
                    "tweet_url": t["url"], "tweet_text": t["text"], "intent": t["intent"],
                    "motive": t["motive"], "emotion": t["emotion"], "benefit": t["benefit"],
                    "reply_id": h["id"], "reply_author": h["author_username"],
                    "reply_text": h["text"], "reply_likes": h["likes"],
                    "score": h["score"], "reason": h["reason"],
                    "reply_url": f"https://x.com/{h['author_username']}/status/{h['id']}",
                })
    leaderboard.sort(key=lambda h: (h["score"], h["reply_likes"]), reverse=True)
    for i, h in enumerate(leaderboard, 1):
        h["rank"] = i
    return {**meta, "accounts": accounts, "leaderboard": leaderboard}


def publish(records: list[dict], meta: dict, store) -> dict:
    index = build_index(records, meta)
    wanted = set()
    for r in records:
        key = f"accounts/{r['account']['username'].lower()}.json"
        wanted.add(key)
        store.write_json(key, {**r, "meta": meta}, cache_control=CACHE)
    store.write_json("latest.json", index, cache_control=CACHE)  # last, so it never points at missing files
    stale = [k for k in store.list("accounts/") if k.endswith(".json") and k not in wanted]
    for k in stale:
        store.delete(k)
    log.info("published %d account files, deleted %d stale", len(wanted), len(stale))
    return index
