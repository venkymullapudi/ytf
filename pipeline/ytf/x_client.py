"""Thin client for the official X API v2 (needs a bearer token with read access).

Endpoints used:
  GET /2/users/by                      - resolve handles, follower counts
  GET /2/users/:id/tweets              - an account's original posts (window, or since_id)
  GET /2/tweets                        - refresh metrics of tracked posts and ranked replies
  GET /2/tweets/search/recent          - replies via conversation_id (since_id = only new ones)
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
                "user.fields": "public_metrics,description,profile_image_url,verified,verified_type,name",
            })
            for u in data.get("data", []):
                out.append(Account(
                    id=u["id"], username=u["username"], name=u.get("name", u["username"]),
                    followers=u.get("public_metrics", {}).get("followers_count", 0),
                    description=u.get("description", ""),
                    profile_image_url=u.get("profile_image_url", ""),
                    verified=bool(u.get("verified")),
                    verified_type=u.get("verified_type", "none"),
                ))
        return out

    # ---- tweets ---------------------------------------------------------
    TWEET_FIELDS = "created_at,public_metrics,conversation_id,note_tweet"

    @staticmethod
    def _tweet(t: dict) -> Tweet:
        m = t.get("public_metrics", {})
        return Tweet(
            id=t["id"], text=(t.get("note_tweet") or {}).get("text") or t.get("text", ""),
            created_at=t.get("created_at", ""),
            likes=m.get("like_count", 0), retweets=m.get("retweet_count", 0),
            replies_count=m.get("reply_count", 0), quotes=m.get("quote_count", 0),
            impressions=m.get("impression_count", 0),
        )

    def recent_tweets(self, user_id: str, since: datetime, since_id: str | None = None) -> list[Tweet]:
        """Original posts (no reposts/replies). With since_id, only posts newer than it."""
        tweets: list[Tweet] = []
        params = {"max_results": 100, "exclude": "retweets,replies", "tweet.fields": self.TWEET_FIELDS}
        if since_id:
            params["since_id"] = since_id
        else:
            params["start_time"] = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        while True:
            data = self._get(f"/users/{user_id}/tweets", params)
            tweets += [self._tweet(t) for t in data.get("data", [])]
            token = data.get("meta", {}).get("next_token")
            if not token or len(tweets) >= 300:
                return tweets
            params["pagination_token"] = token

    def tweets_by_ids(self, ids: list[str]) -> list[Tweet]:
        """Fresh metrics for posts we already track (deleted posts are simply absent)."""
        out: list[Tweet] = []
        for i in range(0, len(ids), 100):
            data = self._get("/tweets", {"ids": ",".join(ids[i:i + 100]), "tweet.fields": self.TWEET_FIELDS})
            out += [self._tweet(t) for t in data.get("data", [])]
        return out

    def replies(self, tweet_id: str, author_username: str, since_id: str | None = None,
                max_fetch: int = 500) -> list[Reply]:
        """Replies to a post, newest first. With since_id, only replies newer than it.

        Recent search covers the last 7 days, which is more than the 48-hour window."""
        params = {
            "query": f"conversation_id:{tweet_id} is:reply -from:{author_username}",
            "max_results": 100,
            "tweet.fields": "author_id,public_metrics,created_at",
            "expansions": "author_id",
            "user.fields": "username",
        }
        if since_id:
            params["since_id"] = since_id
        out: list[Reply] = []
        while len(out) < max_fetch:
            data = self._get("/tweets/search/recent", params)
            users = {u["id"]: u["username"] for u in data.get("includes", {}).get("users", [])}
            out += [
                Reply(
                    id=t["id"], author_username=users.get(t.get("author_id", ""), "unknown"),
                    text=t.get("text", ""), likes=t.get("public_metrics", {}).get("like_count", 0),
                    created_at=t.get("created_at", ""),
                )
                for t in data.get("data", [])
            ]
            token = data.get("meta", {}).get("next_token")
            if not token:
                break
            params["next_token"] = token
        return out[:max_fetch]


def popularity(account: Account) -> float:
    """Reach x activity: log-followers, boosted by how much they posted and the engagement it got."""
    reach = math.log10(max(account.followers, 10))
    activity = math.log1p(account.tweets_in_window)
    engagement = math.log10(max(account.engagement_in_window, 1) + 1)
    return round(reach * 2 + activity * 1.5 + engagement, 3)


def window_start(hours: int, now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) - timedelta(hours=hours)
