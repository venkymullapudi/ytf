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
    window_days: int = 7
    # Cost guards
    max_tweets_per_account: int = 5  # most-engaged original posts analysed per account
    max_replies_per_tweet: int = 40  # most-liked replies sent to the model for scoring
    web_searches_per_account: int = 5
    score_threshold: int = 80  # "hit the nail on the head" cut-off (0-100)
    concurrency: int = 4
    # Output
    out_dir: str = "out"
    s3_bucket: str | None = None
    cloudfront_distribution_id: str | None = None

    @staticmethod
    def from_env() -> "Config":
        model = os.environ.get("YTF_MODEL", "")
        if not model:
            raise SystemExit("YTF_MODEL is not set (the Claude model id to use).")
        return Config(
            x_bearer_token=os.environ.get("X_BEARER_TOKEN", ""),
            model=model,
            top_n=_int("YTF_TOP_N", 100),
            window_days=_int("YTF_WINDOW_DAYS", 7),
            max_tweets_per_account=_int("YTF_MAX_TWEETS_PER_ACCOUNT", 5),
            max_replies_per_tweet=_int("YTF_MAX_REPLIES_PER_TWEET", 40),
            web_searches_per_account=_int("YTF_WEB_SEARCHES_PER_ACCOUNT", 5),
            score_threshold=_int("YTF_SCORE_THRESHOLD", 80),
            concurrency=_int("YTF_CONCURRENCY", 4),
            out_dir=os.environ.get("YTF_OUT_DIR", "out"),
            s3_bucket=os.environ.get("YTF_S3_BUCKET") or None,
            cloudfront_distribution_id=os.environ.get("YTF_CLOUDFRONT_ID") or None,
        )
