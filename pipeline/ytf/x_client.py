"""Thin client for the official X API v2 (needs a bearer token with read access).

Endpoints used:
  GET /2/users/by                      - resolve handles, follower counts
  GET /2/users/:id/tweets              - an account's original posts in the window
  GET /2/tweets/search/recent          - replies via conversation_id (last 7 days)
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta, timezone

import requests

from .models import Account, Reply, Tweet

log = logging.getLogger(__name__)
API = "https://api.x.com/2"


class XClient:
    def __init__(self, bearer_token: str, session: requests.Session | None = None):
        if not bearer_token:
            raise SystemExit("X_BEARER_TOKEN is not set.")
        self.s = session or requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {bearer_token}", "User-Agent": "ytf-pipeline"})

    def _get(self, path: str, params: dict) -> dict:
        for attempt in range(6):
            r = self.s.get(f"{API}{path}", params=params, timeout=30)
            if r.status_code == 429:
                reset = int(r.headers.get("x-rate-limit-reset", time.time() + 60))
                wait = max(5, min(reset - int(time.time()) + 1, 900))
                log.warning("X rate limit on %s, sleeping %ss", path, wait)
                time.sleep(wait)
                continue
            if r.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"X API kept failing for {path}")

    # ---- accounts -------------------------------------------------------
    def lookup_users(self, handles: list[str]) -> list[Account]:
        out: list[Account] = []
        for i in range(0, len(handles), 100):
            data = self._get("/users/by", {
                "usernames": ",".join(handles[i:i + 100]),
                "user.fields": "public_metrics,description,profile_image_url,verified,name",
            })
            for u in data.get("data", []):
                out.append(Account(
                    id=u["id"], username=u["username"], name=u.get("name", u["username"]),
                    followers=u.get("public_metrics", {}).get("followers_count", 0),
                    description=u.get("description", ""),
                    profile_image_url=u.get("profile_image_url", ""),
                    verified=bool(u.get("verified")),
                ))
        return out

    # ---- tweets ---------------------------------------------------------
    def recent_tweets(self, user_id: str, since: datetime) -> list[Tweet]:
        tweets: list[Tweet] = []
        params = {
            "start_time": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "max_results": 100,
            "exclude": "retweets,replies",
            "tweet.fields": "created_at,public_metrics,conversation_id,note_tweet",
        }
        while True:
            data = self._get(f"/users/{user_id}/tweets", params)
            for t in data.get("data", []):
                m = t.get("public_metrics", {})
                text = (t.get("note_tweet") or {}).get("text") or t.get("text", "")
                tweets.append(Tweet(
                    id=t["id"], text=text, created_at=t.get("created_at", ""),
                    likes=m.get("like_count", 0), retweets=m.get("retweet_count", 0),
                    replies_count=m.get("reply_count", 0), quotes=m.get("quote_count", 0),
                    impressions=m.get("impression_count", 0),
                ))
            token = data.get("meta", {}).get("next_token")
            if not token or len(tweets) >= 300:
                return tweets
            params["pagination_token"] = token

    def replies(self, tweet_id: str, author_username: str, limit: int) -> list[Reply]:
        """Replies to a tweet, most-liked first. Recent search covers the last 7 days."""
        data = self._get("/tweets/search/recent", {
            "query": f"conversation_id:{tweet_id} is:reply -from:{author_username}",
            "max_results": 100,
            "tweet.fields": "author_id,public_metrics,created_at,in_reply_to_user_id",
            "expansions": "author_id",
            "user.fields": "username",
        })
        users = {u["id"]: u["username"] for u in data.get("includes", {}).get("users", [])}
        out = [
            Reply(
                id=t["id"], author_username=users.get(t.get("author_id", ""), "unknown"),
                text=t.get("text", ""), likes=t.get("public_metrics", {}).get("like_count", 0),
                created_at=t.get("created_at", ""),
            )
            for t in data.get("data", [])
        ]
        out.sort(key=lambda r: r.likes, reverse=True)
        return out[:limit]


def popularity(account: Account) -> float:
    """Reach x activity: log-followers, boosted by how much they posted and the engagement it got."""
    reach = math.log10(max(account.followers, 10))
    activity = math.log1p(account.tweets_in_window)
    engagement = math.log10(max(account.engagement_in_window, 1) + 1)
    return round(reach * 2 + activity * 1.5 + engagement, 3)


def window_start(days: int) -> datetime:
    # Stay a few minutes inside the 7-day recent-search limit.
    return datetime.now(timezone.utc) - timedelta(days=days) + timedelta(minutes=5)
