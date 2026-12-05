"""Runtime configuration.

Everything lives in one file, `config/ytf.yaml` (refresh timings, limits and the X accounts).
Its path can be changed with YTF_CONFIG. Environment variables override single values
(e.g. YTF_TOP_N=10), and carry the things that never go in a file: secrets and bucket names.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# Repo checkout: <repo>/config/ytf.yaml. Docker image: /app/config/ytf.yaml.
_DEFAULT_PATHS = [
    Path(__file__).resolve().parents[2] / "config" / "ytf.yaml",
    Path(__file__).resolve().parents[1] / "config" / "ytf.yaml",
]


def config_path() -> Path:
    if os.environ.get("YTF_CONFIG"):
        return Path(os.environ["YTF_CONFIG"])
    for p in _DEFAULT_PATHS:
        if p.exists():
            return p
    raise SystemExit("config/ytf.yaml not found; set YTF_CONFIG to its path.")


def load_file(path: Path | None = None) -> dict:
    with open(path or config_path(), encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def handles(raw) -> list[str]:
    """Accounts may be a plain list or grouped lists; return deduplicated handles (case-insensitive), in order."""
    if isinstance(raw, dict):
        raw = [h for group in raw.values() for h in (group or [])]
    seen: set[str] = set()
    out: list[str] = []
    for h in raw or []:
        h = str(h).strip().lstrip("@")
        if h and h.lower() not in seen:
            seen.add(h.lower())
            out.append(h)
    return out


@dataclass(frozen=True)
class Config:
    # Credentials (injected from AWS Secrets Manager in production)
    x_bearer_token: str
    # Model: provider "ergo" (Amazon Ergo on Bedrock) or "claude" (Anthropic API), and its model id
    model: str
    llm_provider: str = "ergo"
    llm_region: str = "us-east-1"  # Bedrock region the pipeline calls (ergo)
    # Web search used by Ergo (Claude has its own)
    search_provider: str = "brave"
    search_api_key: str = ""
    # Candidate X accounts (individuals only are kept)
    accounts: list[str] = field(default_factory=list)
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
    dossier_update_hours: int = 24
    dossier_rebuild_days: int = 14
    dossier_searches: int = 10
    score_threshold: int = 80  # "hit the nail on the head" cut-off (0-100)
    concurrency: int = 4
    # Incremental refresh
    refresh_minutes: int = 30  # how often the pipeline is scheduled (informational for the pipeline)
    reselect_hours: int = 6
    reply_refresh_minutes: int = 30
    lock_stale_seconds: int = 3 * 3600  # a lock older than this is assumed abandoned
    # Output: results the web server reads, and private pipeline state
    out_dir: str = "out"
    s3_bucket: str | None = None
    state_dir: str = ".ytf-state"
    state_bucket: str | None = None

    @staticmethod
    def from_env(path: Path | None = None) -> "Config":
        f = load_file(path)
        r, lim = f.get("refresh") or {}, f.get("limits") or {}

        def val(env: str, default):
            v = os.environ.get(env)
            return int(v) if (v not in (None, "") and isinstance(default, int)) else (v or default)

        llm, search = f.get("llm") or {}, f.get("search") or {}
        provider = (os.environ.get("YTF_LLM_PROVIDER") or llm.get("provider") or "ergo").lower()
        model = os.environ.get("YTF_MODEL") or llm.get("model") or ""
        if not model:
            raise SystemExit("No model id: set `llm.model` in config/ytf.yaml (or YTF_MODEL).")
        env_accounts = os.environ.get("YTF_ACCOUNTS")  # comma-separated override, handy for a quick test
        return Config(
            x_bearer_token=os.environ.get("X_BEARER_TOKEN", ""),
            model=model,
            llm_provider=provider,
            llm_region=os.environ.get("YTF_LLM_REGION") or llm.get("region") or os.environ.get("AWS_REGION")
            or "us-east-1",
            search_provider=(search.get("provider") or "brave").lower(),
            search_api_key=os.environ.get("SEARCH_API_KEY", ""),
            accounts=handles(env_accounts.split(",") if env_accounts else f.get("accounts")),
            top_n=val("YTF_TOP_N", int(f.get("top_n", 100))),
            score_threshold=val("YTF_SCORE_THRESHOLD", int(f.get("score_threshold", 80))),
            refresh_minutes=val("YTF_REFRESH_MINUTES", int(r.get("every_minutes", 30))),
            window_hours=val("YTF_WINDOW_HOURS", int(r.get("window_hours", 48))),
            reply_refresh_minutes=val("YTF_REPLY_REFRESH_MINUTES", int(r.get("reply_check_minutes", 30))),
            reselect_hours=val("YTF_RESELECT_HOURS", int(r.get("rerank_hours", 6))),
            dossier_days=val("YTF_DOSSIER_DAYS", int(r.get("dossier_days", 90))),
            dossier_update_hours=val("YTF_DOSSIER_UPDATE_HOURS", int(r.get("dossier_update_hours", 24))),
            dossier_rebuild_days=val("YTF_DOSSIER_REBUILD_DAYS", int(r.get("dossier_rebuild_days", 14))),
            max_tweets_per_account=val("YTF_MAX_TWEETS_PER_ACCOUNT", int(lim.get("max_tweets_per_account", 0))),
            max_replies_fetch_per_check=val("YTF_MAX_REPLIES_FETCH_PER_CHECK",
                                            int(lim.get("max_replies_fetch_per_check", 500))),
            max_replies_scored_per_run=val("YTF_MAX_REPLIES_SCORED_PER_RUN",
                                           int(lim.get("max_replies_scored_per_run", 50))),
            max_replies_kept_per_tweet=val("YTF_MAX_REPLIES_KEPT_PER_TWEET",
                                           int(lim.get("max_replies_kept_per_tweet", 1000))),
            web_searches_per_account=val("YTF_WEB_SEARCHES_PER_ACCOUNT",
                                         int(lim.get("web_searches_per_post_batch", 5))),
            dossier_searches=val("YTF_DOSSIER_SEARCHES", int(lim.get("dossier_searches", 10))),
            concurrency=val("YTF_CONCURRENCY", int(lim.get("concurrency", 4))),
            out_dir=os.environ.get("YTF_OUT_DIR", "out"),
            s3_bucket=os.environ.get("YTF_S3_BUCKET") or None,
            state_dir=os.environ.get("YTF_STATE_DIR", ".ytf-state"),
            state_bucket=os.environ.get("YTF_STATE_BUCKET") or None,
        )
