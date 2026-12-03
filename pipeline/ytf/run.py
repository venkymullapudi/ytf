"""YTF pipeline, built to run every 30 minutes.

Each run is incremental. The pipeline keeps state between runs (a private store), and:
  1. deletes every post older than the 7-day window (and its replies and analysis),
  2. re-ranks the top-N accounts from the full candidate pool every few hours
     (otherwise only fetches posts newer than the last one seen),
  3. refreshes engagement numbers for the posts it tracks, and drops deleted posts,
  4. runs the Claude analysis only for posts it has not analysed yet,
  5. re-checks replies on recent posts every couple of hours and scores only new ones,
  6. republishes the site JSON and deletes files for accounts that left the list.

    python -m ytf.run            # real run: X API + Claude
    python -m ytf.run --demo     # offline run on fictional fixture data, no API keys needed
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import logging
from datetime import datetime, timedelta, timezone

from . import accounts as account_pool
from .analyze import AnalysisRefused, Analyzer
from .config import Config
from .models import Account, Reply, Tweet, to_dict
from .publish import publish
from .store import LocalStore, S3Store
from .x_client import XClient, popularity, window_start

log = logging.getLogger("ytf")
STATE_KEY = "state.json"
STATE_VERSION = 2
TWEET_METRICS = ("likes", "retweets", "replies_count", "quotes", "impressions")


# ---------------------------------------------------------------- state helpers
def empty_state() -> dict:
    return {"version": STATE_VERSION, "selected_at": None, "accounts": {}}


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def tweet_rec(t: Tweet) -> dict:
    rec = to_dict(t)
    rec.pop("replies")
    rec.update({"analysis": None, "replies": {}, "replies_checked_at": None})
    return rec


def rec_tweet(rec: dict, with_replies: bool = False) -> Tweet:
    t = Tweet(**{k: rec[k] for k in ("id", "text", "created_at", *TWEET_METRICS)})
    if with_replies:
        t.replies = [Reply(**{k: r[k] for k in ("id", "author_username", "text", "likes", "created_at")})
                     for r in rec["replies"].values()]
    return t


def engagement(rec: dict) -> int:
    return rec["likes"] + 2 * rec["retweets"] + rec["replies_count"] + 2 * rec["quotes"]


def prune(state: dict, since: datetime) -> int:
    """Delete posts older than the window. Returns how many were removed."""
    removed = 0
    for acc in state["accounts"].values():
        for tid in [tid for tid, r in acc["tweets"].items() if (_ts(r["created_at"]) or since) < since]:
            del acc["tweets"][tid]
            removed += 1
    return removed


def add_tweets(acc: dict, tweets: list[Tweet], since: datetime) -> int:
    added = 0
    for t in tweets:
        if (_ts(t.created_at) or since) < since:
            continue
        if t.id in acc["tweets"]:
            for k in TWEET_METRICS:
                acc["tweets"][t.id][k] = getattr(t, k)
        else:
            acc["tweets"][t.id] = tweet_rec(t)
            added += 1
        if not acc.get("since_id") or int(t.id) > int(acc["since_id"]):
            acc["since_id"] = t.id
    return added


def rescore_account(acc: dict) -> None:
    a = acc["account"]
    a["tweets_in_window"] = len(acc["tweets"])
    a["engagement_in_window"] = sum(engagement(r) for r in acc["tweets"].values())
    a["popularity_score"] = popularity(Account(**{k: v for k, v in a.items() if k in Account.__dataclass_fields__}))


def new_account_state(a: Account) -> dict:
    return {"account": to_dict(a), "since_id": None, "summary": "", "research_sources": [], "tweets": {}}


# ---------------------------------------------------------------- fetching
def refresh_accounts(state: dict, x, cfg: Config, since: datetime, now: datetime, candidates: list[str]) -> None:
    selected_at = _ts(state.get("selected_at"))
    reselect = not state["accounts"] or not selected_at or now - selected_at >= timedelta(hours=cfg.reselect_hours)
    handles = candidates if reselect else [a["account"]["username"] for a in state["accounts"].values()]
    users = x.lookup_users(handles)
    log.info("%s: %d accounts looked up", "re-ranking" if reselect else "refreshing", len(users))

    pool: dict[str, dict] = {}
    for u in users:
        key = u.username.lower()
        acc = state["accounts"].get(key) or new_account_state(u)
        prev = acc["account"]
        acc["account"] = {**to_dict(u), **{k: prev.get(k, 0) for k in ("tweets_in_window", "engagement_in_window",
                                                                         "popularity_score")}}
        try:
            fresh = x.recent_tweets(u.id, since, acc.get("since_id"))
        except Exception as e:  # noqa: BLE001 - one bad account should not sink the run
            log.warning("tweets for @%s failed: %s", u.username, e)
            fresh = []
        add_tweets(acc, fresh, since)
        rescore_account(acc)
        pool[key] = acc

    if reselect:
        ranked = sorted((a for a in pool.values() if a["tweets"]),
                        key=lambda a: a["account"]["popularity_score"], reverse=True)[: cfg.top_n]
        dropped = set(state["accounts"]) - {a["account"]["username"].lower() for a in ranked}
        if dropped:
            log.info("accounts leaving the list (their data is deleted): %s", sorted(dropped))
        state["accounts"] = {a["account"]["username"].lower(): a for a in ranked}
        state["selected_at"] = _iso(now)
    else:
        for key, acc in pool.items():
            state["accounts"][key] = acc


def refresh_metrics(state: dict, x) -> None:
    """Update likes/reposts on tracked posts; drop posts that were deleted on X."""
    owner = {tid: acc for acc in state["accounts"].values() for tid in acc["tweets"]}
    if not owner:
        return
    fresh = {t.id: t for t in x.tweets_by_ids(list(owner))}
    for tid, acc in owner.items():
        t = fresh.get(tid)
        if t is None:
            del acc["tweets"][tid]
            continue
        for k in TWEET_METRICS:
            acc["tweets"][tid][k] = getattr(t, k)
    for acc in state["accounts"].values():
        rescore_account(acc)


# ---------------------------------------------------------------- analysis
def _merge_replies(rec: dict, replies: list[Reply]) -> list[Reply]:
    """Store fetched replies; return the ones we have not seen (and so not scored) before."""
    new = []
    for r in replies:
        old = rec["replies"].get(r.id)
        if old:
            old["likes"] = r.likes
        else:
            rec["replies"][r.id] = {**to_dict(r), "score": None, "reason": ""}
            new.append(r)
    return new


def process_account(acc: dict, cfg: Config, x, analyzer, now: datetime) -> dict:
    account = Account(**{k: v for k, v in acc["account"].items() if k in Account.__dataclass_fields__})
    stats = {"analysed": 0, "replies_scored": 0}
    top = sorted(acc["tweets"].values(), key=engagement, reverse=True)[: cfg.max_tweets_per_account]

    # New posts: research + full analysis.
    new = [r for r in top if r["analysis"] is None]
    new_ids = {r["id"] for r in new}
    if new:
        for rec in new:
            try:
                _merge_replies(rec, x.replies(rec["id"], account.username, cfg.max_replies_per_tweet))
            except Exception as e:  # noqa: BLE001
                log.warning("replies for %s failed: %s", rec["id"], e)
            rec["replies_checked_at"] = _iso(now)
        tweets = [rec_tweet(r, with_replies=True) for r in new]
        earlier = [{"text": r["text"], "intent": r["analysis"].get("intent", "")}
                   for r in acc["tweets"].values() if r["analysis"] and r["analysis"].get("status") == "ok"]
        try:
            research = analyzer.research(account, tweets, now.strftime("%Y-%m-%d"))
            verdict = analyzer.judge(account, tweets, research, earlier=earlier)
        except AnalysisRefused as e:
            log.warning("%s", e)
            for rec in new:  # don't retry every 30 minutes
                rec["analysis"] = {"status": "declined", "analyzed_at": _iso(now)}
        else:
            by_id = {v["tweet_id"]: v for v in verdict.get("tweets", [])}
            for rec in new:
                v = by_id.get(rec["id"])
                if not v:
                    continue
                rec["analysis"] = {"status": "ok", "analyzed_at": _iso(now),
                                   **{k: v[k] for k in ("intent", "intent_category", "why_now",
                                                        "confidence", "news_links")}}
                for s in v.get("replies", []):
                    if s["reply_id"] in rec["replies"]:
                        rec["replies"][s["reply_id"]].update(score=s["score"], reason=s["reason"])
                        stats["replies_scored"] += 1
                stats["analysed"] += 1
            if verdict.get("account_summary"):
                acc["summary"] = verdict["account_summary"]
            known = {s["url"] for s in acc["research_sources"]}
            acc["research_sources"] = (acc["research_sources"]
                                       + [s for s in research.sources if s["url"] not in known])[-60:]

    # Already-analysed recent posts: score replies that arrived since the last check.
    for rec in top:
        a = rec["analysis"]
        if not a or a.get("status") != "ok" or rec["id"] in new_ids:
            continue
        checked = _ts(rec["replies_checked_at"])
        if checked and now - checked < timedelta(minutes=cfg.reply_refresh_minutes):
            continue
        if now - (_ts(rec["created_at"]) or now) > timedelta(hours=cfg.reply_refresh_max_age_hours):
            continue
        try:
            fresh = _merge_replies(rec, x.replies(rec["id"], account.username, cfg.max_replies_per_tweet))
            rec["replies_checked_at"] = _iso(now)
            if fresh:
                t = rec_tweet(rec)
                t.replies = fresh
                for s in analyzer.score_replies(account, t, a):
                    rec["replies"][s["reply_id"]].update(score=s["score"], reason=s["reason"])
                    stats["replies_scored"] += 1
        except AnalysisRefused as e:
            log.warning("%s", e)
        except Exception as e:  # noqa: BLE001
            log.warning("reply refresh for %s failed: %s", rec["id"], e)
    return stats


# ---------------------------------------------------------------- output
def account_record(acc: dict, threshold: int) -> dict:
    tweets = []
    for rec in sorted(acc["tweets"].values(), key=engagement, reverse=True):
        a = rec["analysis"]
        if not a or a.get("status") != "ok":
            continue
        replies = sorted(rec["replies"].values(), key=lambda r: (r["score"] or -1, r["likes"]), reverse=True)
        hits = [dict(r) for r in replies if (r["score"] or 0) >= threshold]
        for i, r in enumerate(hits, 1):
            r["rank"] = i
        tweets.append({
            **{k: rec[k] for k in ("id", "text", "created_at", *TWEET_METRICS)},
            "url": f"https://x.com/{acc['account']['username']}/status/{rec['id']}",
            **{k: a[k] for k in ("intent", "intent_category", "why_now", "confidence", "news_links")},
            "analyzed_at": a["analyzed_at"],
            "replies_scored": sum(1 for r in replies if r["score"] is not None),
            "hits": hits,
            "other_replies": [r for r in replies if r["score"] is not None and r["score"] < threshold][:10],
        })
    pending = sum(1 for r in acc["tweets"].values() if r["analysis"] is None)
    return {
        "account": dict(acc["account"]),
        "status": "ok" if tweets or not pending else "pending",
        "summary": acc["summary"],
        "research_sources": acc["research_sources"],
        "tweets": tweets,
    }


# ---------------------------------------------------------------- main
def stores(cfg: Config):
    state = S3Store(cfg.state_bucket) if cfg.state_bucket else LocalStore(cfg.state_dir)
    site = S3Store(cfg.s3_bucket, prefix="data/") if cfg.s3_bucket else LocalStore(cfg.out_dir)
    return state, site


def run(cfg: Config, demo: bool = False, now: datetime | None = None, x=None, analyzer=None) -> dict | None:
    now = now or datetime.now(timezone.utc)
    since = window_start(cfg.window_days, now)
    state_store, site_store = stores(cfg)
    if demo:
        from .demo import DEMO_HANDLES, DemoAnalyzer, FakeXClient
        x, analyzer, candidates = x or FakeXClient(now), analyzer or DemoAnalyzer(), DEMO_HANDLES
    else:
        x = x or XClient(cfg.x_bearer_token)
        analyzer = analyzer or Analyzer(cfg.model, cfg.web_searches_per_account)
        candidates = account_pool.candidates()

    if not state_store.try_lock(cfg.lock_stale_seconds):
        log.info("another run is in progress; skipping this one")
        return None
    try:
        state = state_store.read_json(STATE_KEY)
        if not state or state.get("version") != STATE_VERSION:
            state = empty_state()
        removed = prune(state, since)
        log.info("deleted %d posts older than %d days", removed, cfg.window_days)

        refresh_accounts(state, x, cfg, since, now, candidates)
        refresh_metrics(state, x)
        # Save fetched data before the (slow) analysis so a crash loses little.
        state_store.write_json(STATE_KEY, state)

        totals = {"analysed": 0, "replies_scored": 0}
        accs = list(state["accounts"].values())
        with cf.ThreadPoolExecutor(max_workers=cfg.concurrency) as pool:
            futs = {pool.submit(process_account, acc, cfg, x, analyzer, now): acc for acc in accs}
            for f in cf.as_completed(futs):
                try:
                    for k, v in f.result().items():
                        totals[k] += v
                except Exception:
                    log.exception("account @%s failed", futs[f]["account"]["username"])
        log.info("analysed %d new posts, scored %d new replies", totals["analysed"], totals["replies_scored"])
        state_store.write_json(STATE_KEY, state)

        records = sorted((account_record(a, cfg.score_threshold) for a in accs),
                         key=lambda r: r["account"]["popularity_score"], reverse=True)
        for i, r in enumerate(records, 1):
            r["account"]["rank"] = i
        meta = {
            "generated_at": _iso(now), "window_start": _iso(since), "window_end": _iso(now),
            "threshold": cfg.score_threshold, "demo": demo,
        }
        return publish(records, meta, site_store)
    finally:
        state_store.unlock()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--demo", action="store_true", help="offline run on fictional fixture data")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.demo:
        import os
        os.environ.setdefault("YTF_MODEL", "demo")
    index = run(Config.from_env(), demo=args.demo)
    if index is not None:
        log.info("published %d accounts, %d hits", len(index["accounts"]), len(index["leaderboard"]))


if __name__ == "__main__":
    main()
