"""Runtime configuration, all from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Config:
    # Credentials (injected from AWS Secrets Manager in production)
    x_bearer_token: str
    # Claude model id, e.g. set YTF_MODEL in the task definition / .env
    model: str
    # Selection
    top_n: int = 100
    window_hours: int = 48  # only posts from the last 48 hours are kept, analysed and shown
    # Cost guards
    max_tweets_per_account: int = 0  # 0 = analyse every post in the window
    max_replies_fetch_per_check: int = 500  # new replies pulled per post per run (paged, newest first)
    max_replies_scored_per_run: int = 50  # new replies sent to the model per post per run (most-liked first)
    max_replies_kept_per_tweet: int = 1000  # stored replies per post; least-liked unscored ones dropped first
    web_searches_per_account: int = 5
    # 3-month news dossier per person (the background each post is correlated with)
    dossier_days: int = 90
    dossier_update_hours: int = 24  # add the latest news this often
    dossier_rebuild_days: int = 14  # rebuild from scratch this often (keeps it from drifting)
    dossier_searches: int = 10  # web searches for a full build (updates use a third)
    score_threshold: int = 80  # "hit the nail on the head" cut-off (0-100)
    concurrency: int = 4
    # Incremental refresh (the pipeline runs every 30 minutes)
    reselect_hours: int = 6  # how often the top-N list is re-ranked from the whole candidate pool
    reply_refresh_minutes: int = 30  # min gap between reply checks on one post (checked only if its reply count rose)
    lock_stale_seconds: int = 3 * 3600  # a lock older than this is assumed abandoned
    # Output: public site data, and private pipeline state
    out_dir: str = "out"
    s3_bucket: str | None = None
    state_dir: str = ".ytf-state"
    state_bucket: str | None = None

    @staticmethod
    def from_env() -> "Config":
        model = os.environ.get("YTF_MODEL", "")
        if not model:
            raise SystemExit("YTF_MODEL is not set (the Claude model id to use).")
        return Config(
            x_bearer_token=os.environ.get("X_BEARER_TOKEN", ""),
            model=model,
            top_n=_int("YTF_TOP_N", 100),
            window_hours=_int("YTF_WINDOW_HOURS", 48),
            max_tweets_per_account=_int("YTF_MAX_TWEETS_PER_ACCOUNT", 0),
            max_replies_fetch_per_check=_int("YTF_MAX_REPLIES_FETCH_PER_CHECK", 500),
            max_replies_scored_per_run=_int("YTF_MAX_REPLIES_SCORED_PER_RUN", 50),
            max_replies_kept_per_tweet=_int("YTF_MAX_REPLIES_KEPT_PER_TWEET", 1000),
            web_searches_per_account=_int("YTF_WEB_SEARCHES_PER_ACCOUNT", 5),
            dossier_days=_int("YTF_DOSSIER_DAYS", 90),
            dossier_update_hours=_int("YTF_DOSSIER_UPDATE_HOURS", 24),
            dossier_rebuild_days=_int("YTF_DOSSIER_REBUILD_DAYS", 14),
            dossier_searches=_int("YTF_DOSSIER_SEARCHES", 10),
            score_threshold=_int("YTF_SCORE_THRESHOLD", 80),
            concurrency=_int("YTF_CONCURRENCY", 4),
            reselect_hours=_int("YTF_RESELECT_HOURS", 6),
            reply_refresh_minutes=_int("YTF_REPLY_REFRESH_MINUTES", 30),
            out_dir=os.environ.get("YTF_OUT_DIR", "out"),
            s3_bucket=os.environ.get("YTF_S3_BUCKET") or None,
            state_dir=os.environ.get("YTF_STATE_DIR", ".ytf-state"),
            state_bucket=os.environ.get("YTF_STATE_BUCKET") or None,
        )
