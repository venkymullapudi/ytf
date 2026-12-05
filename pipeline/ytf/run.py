"""YTF pipeline, built to run every 30 minutes.

Each run is incremental. The pipeline keeps state between runs (a private store), and:
  1. deletes every post older than the 48-hour window (and its replies and analysis),
  2. re-ranks the top-N accounts from the full candidate pool every few hours, keeping only
     individuals (brands, outlets, offices, groups and bots are filtered out; cached)
     (otherwise only fetches posts newer than the last one seen),
  3. refreshes engagement numbers for the posts it tracks, and drops deleted posts,
  4. pulls new replies (since the last one seen) on every post whose reply count rose,
  5. keeps a 3-month news dossier per person (built once, updated daily, rebuilt every 2 weeks),
     and runs the LLM analysis (motive, emotion, benefit, correlated with the dossier)
     only for posts it has not analysed yet,
  6. scores only replies that have not been scored yet (a capped batch per post per run),
  7. refreshes likes on ranked replies, republishes the site JSON, and deletes files
     for accounts that left the list.

    python -m ytf.run            # real run: X API + Amazon Ergo (or Claude)
    python -m ytf.run --demo     # offline run on fictional fixture data, no API keys needed
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import logging
from datetime import datetime, timedelta, timezone

from .analyze import ANALYSIS_FIELDS, AnalysisRefused, Analyzer, Research
from .config import Config
from .llm import make_backend
from .models import Account, Reply, Tweet, to_dict
from .publish import publish
from .store import LocalStore, S3Store
from .x_client import XClient, popularity, window_start

log = logging.getLogger("ytf")
STATE_KEY = "state.json"
STATE_VERSION = 4
TWEET_METRICS = ("likes", "retweets", "replies_count", "quotes", "impressions")


# ---------------------------------------------------------------- state helpers
def empty_state() -> dict:
    # classified: username -> {"is_individual", "reason"}; cached across runs, never expires.
    return {"version": STATE_VERSION, "selected_at": None, "accounts": {}, "classified": {}}


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def tweet_rec(t: Tweet) -> dict:
    rec = to_dict(t)
    rec.pop("replies")
    rec.update({"analysis": None, "replies": {}, "replies_checked_at": None,
                "replies_since_id": None, "replies_count_at_check": 0})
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
    return {"account": to_dict(a), "since_id": None, "summary": "", "research_sources": [], "tweets": {},
            "dossier": None}


# ---------------------------------------------------------------- fetching
def individuals_only(users: list[Account], state: dict, analyzer) -> list[Account]:
    """Keep accounts run by one identifiable person. X's business/government labels are excluded
    outright; the rest are classified by the model once and cached."""
    cache = state.setdefault("classified", {})
    for u in users:
        if u.verified_type in ("business", "government") and u.username.lower() not in cache:
            cache[u.username.lower()] = {"is_individual": False, "reason": f"X label: {u.verified_type}"}
    todo = [u for u in users if u.username.lower() not in cache]
    for i in range(0, len(todo), 50):
        try:
            cache.update(analyzer.classify_accounts(todo[i:i + 50]))
        except Exception as e:  # noqa: BLE001 - unclassified accounts are left out and retried later
            log.warning("account classification failed: %s", e)
    kept = [u for u in users if cache.get(u.username.lower(), {}).get("is_individual")]
    left_out = sorted(u.username for u in users if u not in kept)
    if left_out:
        log.info("not individuals (or not yet classified), left out: %s", left_out)
    return kept


def refresh_accounts(state: dict, x, cfg: Config, since: datetime, now: datetime, candidates: list[str],
                     analyzer=None) -> None:
    selected_at = _ts(state.get("selected_at"))
    reselect = not state["accounts"] or not selected_at or now - selected_at >= timedelta(hours=cfg.reselect_hours)
    handles = candidates if reselect else [a["account"]["username"] for a in state["accounts"].values()]
    users = x.lookup_users(handles)
    log.info("%s: %d accounts looked up", "re-ranking" if reselect else "refreshing", len(users))
    users = individuals_only(users, state, analyzer)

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
def _chunks(items: list, n: int):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def _trim_replies(rec: dict, keep: int) -> None:
    """Cap stored replies per post: keep scored ones first, then the most-liked."""
    if len(rec["replies"]) <= keep:
        return
    ranked = sorted(rec["replies"].values(),
                    key=lambda r: (r["score"] is not None, r["score"] or 0, r["likes"]), reverse=True)
    rec["replies"] = {r["id"]: r for r in ranked[:keep]}


def refresh_replies(rec: dict, username: str, cfg: Config, x, now: datetime) -> int:
    """Pull replies newer than the last one seen. Only when the post's reply count went up
    since the last check (or it was never checked). Returns how many new replies were stored."""
    checked = _ts(rec.get("replies_checked_at"))
    if checked:
        if now - checked < timedelta(minutes=cfg.reply_refresh_minutes):
            return 0
        if rec["replies_count"] <= rec.get("replies_count_at_check", 0):
            return 0
    fresh = x.replies(rec["id"], username, rec.get("replies_since_id"), cfg.max_replies_fetch_per_check)
    added = 0
    for r in fresh:
        if r.id not in rec["replies"]:
            rec["replies"][r.id] = {**to_dict(r), "score": None, "reason": ""}
            added += 1
        if not rec.get("replies_since_id") or int(r.id) > int(rec["replies_since_id"]):
            rec["replies_since_id"] = r.id
    rec["replies_checked_at"] = _iso(now)
    rec["replies_count_at_check"] = rec["replies_count"]
    _trim_replies(rec, cfg.max_replies_kept_per_tweet)
    return added


def unscored(rec: dict, limit: int) -> list[Reply]:
    """The next batch of replies to score: unscored, most-liked first. The rest wait for the next run."""
    todo = sorted((r for r in rec["replies"].values() if r["score"] is None), key=lambda r: r["likes"], reverse=True)
    return [Reply(**{k: r[k] for k in ("id", "author_username", "text", "likes", "created_at")})
            for r in todo[:limit]]


def ensure_dossier(acc: dict, account: Account, cfg: Config, analyzer, now: datetime) -> None:
    """Build the 3-month dossier if missing or stale; otherwise add the latest news once a day."""
    d = acc.get("dossier")
    built, updated = _ts((d or {}).get("built_at")), _ts((d or {}).get("updated_at"))
    full = not d or not built or now - built >= timedelta(days=cfg.dossier_rebuild_days)
    if not full and updated and now - updated < timedelta(hours=cfg.dossier_update_hours):
        return
    today, start = now.strftime("%Y-%m-%d"), (now - timedelta(days=cfg.dossier_days)).strftime("%Y-%m-%d")
    try:
        r = analyzer.build_dossier(account, today, start, existing=None if full else d)
    except Exception as e:  # noqa: BLE001 - analysis continues with the old dossier (or none)
        log.warning("dossier for @%s failed: %s", account.username, e)
        return
    acc["dossier"] = {"text": r.brief, "sources": r.sources[-150:], "window_start": start,
                      "built_at": _iso(now) if full else d["built_at"], "updated_at": _iso(now)}


def process_account(acc: dict, cfg: Config, x, analyzer, now: datetime) -> dict:
    account = Account(**{k: v for k, v in acc["account"].items() if k in Account.__dataclass_fields__})
    stats = {"analysed": 0, "replies_fetched": 0, "replies_scored": 0}
    tracked = sorted(acc["tweets"].values(), key=engagement, reverse=True)
    if cfg.max_tweets_per_account:
        tracked = tracked[: cfg.max_tweets_per_account]

    # 1. New replies on every post in the window.
    for rec in tracked:
        try:
            stats["replies_fetched"] += refresh_replies(rec, account.username, cfg, x, now)
        except Exception as e:  # noqa: BLE001
            log.warning("replies for %s failed: %s", rec["id"], e)

    # 2. Background: the person's last 3 months of news.
    ensure_dossier(acc, account, cfg, analyzer, now)
    d = acc.get("dossier") or {}
    dossier = Research(brief=d.get("text", ""), sources=d.get("sources", []))

    # 3. Posts not analysed yet: trigger research + analysis correlated with the dossier,
    #    scoring a first batch of replies.
    new = [r for r in tracked if r["analysis"] is None]
    new_ids = {r["id"] for r in new}
    for batch in _chunks(new, 10):
        tweets = []
        for rec in batch:
            t = rec_tweet(rec)
            t.replies = unscored(rec, cfg.max_replies_scored_per_run)
            tweets.append(t)
        earlier = [{k: r["text"] if k == "text" else r["analysis"].get(k, "")
                    for k in ("text", "intent", "motive", "emotion", "benefit")}
                   for r in acc["tweets"].values() if r["analysis"] and r["analysis"].get("status") == "ok"]
        try:
            research = analyzer.research(account, tweets, now.strftime("%Y-%m-%d"), dossier.brief)
            verdict = analyzer.judge(account, tweets, research, earlier=earlier, dossier=dossier)
        except AnalysisRefused as e:
            log.warning("%s", e)
            for rec in batch:  # don't retry every 30 minutes
                rec["analysis"] = {"status": "declined", "analyzed_at": _iso(now)}
            continue
        by_id = {v["tweet_id"]: v for v in verdict.get("tweets", [])}
        for rec in batch:
            v = by_id.get(rec["id"])
            if not v:
                continue
            rec["analysis"] = {"status": "ok", "analyzed_at": _iso(now),
                               **{k: v[k] for k in ANALYSIS_FIELDS}}
            for sc in v.get("replies", []):
                if sc["reply_id"] in rec["replies"]:
                    rec["replies"][sc["reply_id"]].update(score=sc["score"], reason=sc["reason"])
                    stats["replies_scored"] += 1
            stats["analysed"] += 1
        if verdict.get("account_summary"):
            acc["summary"] = verdict["account_summary"]
        known = {src["url"] for src in acc["research_sources"]}
        acc["research_sources"] = (acc["research_sources"]
                                   + [src for src in research.sources if src["url"] not in known])[-60:]

    # 4. Analysed posts: score replies that are still unscored, against the established intent.
    for rec in tracked:
        a = rec["analysis"]
        if not a or a.get("status") != "ok" or rec["id"] in new_ids:
            continue
        batch = unscored(rec, cfg.max_replies_scored_per_run)
        if not batch:
            continue
        t = rec_tweet(rec)
        t.replies = batch
        try:
            for sc in analyzer.score_replies(account, t, a):
                rec["replies"][sc["reply_id"]].update(score=sc["score"], reason=sc["reason"])
                stats["replies_scored"] += 1
        except AnalysisRefused as e:
            log.warning("%s", e)
            for r in batch:  # mark so the same replies are not retried forever
                rec["replies"][r.id].update(score=0, reason="Not scored (declined).")
        except Exception as e:  # noqa: BLE001
            log.warning("reply scoring for %s failed: %s", rec["id"], e)
    return stats


def refresh_hit_likes(state: dict, x, threshold: int) -> None:
    """Fresh like counts for the replies that are ranked (score >= threshold); drop deleted ones."""
    where = {rid: rec for acc in state["accounts"].values() for rec in acc["tweets"].values()
             for rid, r in rec["replies"].items() if (r["score"] or 0) >= threshold}
    if not where:
        return
    fresh = {t.id: t for t in x.tweets_by_ids(list(where))}
    for rid, rec in where.items():
        if rid in fresh:
            rec["replies"][rid]["likes"] = fresh[rid].likes
        else:
            del rec["replies"][rid]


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
            **{k: a.get(k) for k in ANALYSIS_FIELDS},
            "analyzed_at": a["analyzed_at"],
            "replies_scored": sum(1 for r in replies if r["score"] is not None),
            "replies_pending": sum(1 for r in replies if r["score"] is None),
            "hits": hits,
            "other_replies": [r for r in replies if r["score"] is not None and r["score"] < threshold][:10],
        })
    pending = sum(1 for r in acc["tweets"].values() if r["analysis"] is None)
    return {
        "account": dict(acc["account"]),
        "status": "ok" if tweets or not pending else "pending",
        "summary": acc["summary"],
        "research_sources": acc["research_sources"],
        "dossier": {k: (acc.get("dossier") or {}).get(k) for k in ("text", "sources", "window_start", "updated_at")},
        "tweets": tweets,
    }


# ---------------------------------------------------------------- main
def stores(cfg: Config):
    state = S3Store(cfg.state_bucket) if cfg.state_bucket else LocalStore(cfg.state_dir)
    site = S3Store(cfg.s3_bucket, prefix="data/") if cfg.s3_bucket else LocalStore(cfg.out_dir)
    return state, site


def run(cfg: Config, demo: bool = False, now: datetime | None = None, x=None, analyzer=None) -> dict | None:
    now = now or datetime.now(timezone.utc)
    since = window_start(cfg.window_hours, now)
    state_store, site_store = stores(cfg)
    if demo:
        from .demo import DEMO_HANDLES, DemoAnalyzer, FakeXClient
        x, analyzer, candidates = x or FakeXClient(now), analyzer or DemoAnalyzer(), DEMO_HANDLES
    else:
        x = x or XClient(cfg.x_bearer_token)
        analyzer = analyzer or Analyzer(make_backend(cfg), cfg.web_searches_per_account, cfg.dossier_searches)
        candidates = cfg.accounts
        if not candidates:
            raise SystemExit("No accounts listed in config/ytf.yaml.")

    if not state_store.try_lock(cfg.lock_stale_seconds):
        log.info("another run is in progress; skipping this one")
        return None
    try:
        state = state_store.read_json(STATE_KEY)
        if not state or state.get("version") != STATE_VERSION:
            # Keep the (expensive) classification cache across format changes.
            classified = (state or {}).get("classified", {})
            state = empty_state()
            state["classified"] = classified
        removed = prune(state, since)
        log.info("deleted %d posts older than %d hours", removed, cfg.window_hours)

        refresh_accounts(state, x, cfg, since, now, candidates, analyzer)
        refresh_metrics(state, x)
        # Save fetched data before the (slow) analysis so a crash loses little.
        state_store.write_json(STATE_KEY, state)

        totals = {"analysed": 0, "replies_fetched": 0, "replies_scored": 0}
        accs = list(state["accounts"].values())
        with cf.ThreadPoolExecutor(max_workers=cfg.concurrency) as pool:
            futs = {pool.submit(process_account, acc, cfg, x, analyzer, now): acc for acc in accs}
            for f in cf.as_completed(futs):
                try:
                    for k, v in f.result().items():
                        totals[k] += v
                except Exception:
                    log.exception("account @%s failed", futs[f]["account"]["username"])
        log.info("analysed %d new posts; fetched %d and scored %d replies",
                 totals["analysed"], totals["replies_fetched"], totals["replies_scored"])
        try:
            refresh_hit_likes(state, x, cfg.score_threshold)
        except Exception as e:  # noqa: BLE001
            log.warning("refreshing likes on ranked replies failed: %s", e)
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
