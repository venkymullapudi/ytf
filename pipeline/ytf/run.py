"""Weekly YTF pipeline.

    python -m ytf.run            # real run: X API + Claude, writes ./out and (optionally) S3
    python -m ytf.run --demo     # offline run on fictional fixture data, no API keys needed
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import logging
from datetime import datetime, timezone

from . import accounts as account_pool
from .analyze import AnalysisRefused, Analyzer
from .config import Config
from .models import Account, Tweet, to_dict
from .publish import publish
from .x_client import XClient, popularity, window_start

log = logging.getLogger("ytf")


def select_accounts(x: XClient, cfg: Config, since: datetime) -> list[tuple[Account, list[Tweet]]]:
    users = x.lookup_users(account_pool.candidates())
    log.info("resolved %d candidate accounts", len(users))
    scored: list[tuple[Account, list[Tweet]]] = []
    for u in users:
        try:
            tweets = x.recent_tweets(u.id, since)
        except Exception as e:  # one bad account should not sink the run
            log.warning("tweets for @%s failed: %s", u.username, e)
            continue
        if not tweets:
            continue
        u.tweets_in_window = len(tweets)
        u.engagement_in_window = sum(t.engagement for t in tweets)
        u.popularity_score = popularity(u)
        scored.append((u, tweets))
    scored.sort(key=lambda p: p[0].popularity_score, reverse=True)
    return scored[: cfg.top_n]


def process_account(account: Account, tweets: list[Tweet], cfg: Config, x: XClient | None,
                    analyzer, today: str) -> dict:
    top = sorted(tweets, key=lambda t: t.engagement, reverse=True)[: cfg.max_tweets_per_account]
    if x is not None:
        for t in top:
            try:
                t.replies = x.replies(t.id, account.username, cfg.max_replies_per_tweet)
            except Exception as e:
                log.warning("replies for %s failed: %s", t.id, e)
    try:
        research = analyzer.research(account, top, today)
        verdict = analyzer.judge(account, top, research)
        status = "ok"
    except AnalysisRefused as e:
        log.warning("%s", e)
        research, verdict, status = None, {"account_summary": "", "tweets": []}, "declined"
    return build_account_record(account, top, verdict, research, cfg.score_threshold, status)


def build_account_record(account, tweets, verdict, research, threshold, status="ok") -> dict:
    by_id = {v["tweet_id"]: v for v in verdict.get("tweets", [])}
    out_tweets = []
    for t in tweets:
        v = by_id.get(t.id, {})
        scores = {r["reply_id"]: r for r in v.get("replies", [])}
        replies = []
        for r in t.replies:
            s = scores.get(r.id)
            replies.append({**to_dict(r), "score": s["score"] if s else None,
                            "reason": s["reason"] if s else ""})
        replies.sort(key=lambda r: (r["score"] or -1, r["likes"]), reverse=True)
        hits = [r for r in replies if (r["score"] or 0) >= threshold]
        for i, r in enumerate(hits, 1):
            r["rank"] = i
        rec = to_dict(t)
        rec.pop("replies")
        rec.update({
            "url": f"https://x.com/{account.username}/status/{t.id}",
            "intent": v.get("intent", ""), "intent_category": v.get("intent_category", "other"),
            "why_now": v.get("why_now", ""), "confidence": v.get("confidence", 0),
            "news_links": v.get("news_links", []),
            "replies_scored": len([r for r in replies if r["score"] is not None]),
            "hits": hits,
            "other_replies": [r for r in replies if (r["score"] or 0) < threshold][:10],
        })
        out_tweets.append(rec)
    return {
        "account": to_dict(account),
        "status": status,
        "summary": verdict.get("account_summary", ""),
        "research_sources": research.sources if research else [],
        "tweets": out_tweets,
    }


def run(cfg: Config, demo: bool = False) -> dict:
    now = datetime.now(timezone.utc)
    since = window_start(cfg.window_days)
    today = now.strftime("%Y-%m-%d")
    if demo:
        from .demo import DemoAnalyzer, demo_selection
        selection, x, analyzer = demo_selection(), None, DemoAnalyzer()
    else:
        x = XClient(cfg.x_bearer_token)
        analyzer = Analyzer(cfg.model, cfg.web_searches_per_account)
        selection = select_accounts(x, cfg, since)
    log.info("analysing %d accounts", len(selection))

    records: list[dict] = []
    with cf.ThreadPoolExecutor(max_workers=cfg.concurrency) as pool:
        futs = {pool.submit(process_account, a, t, cfg, x, analyzer, today): a for a, t in selection}
        for f in cf.as_completed(futs):
            a = futs[f]
            try:
                records.append(f.result())
                log.info("done @%s (%d/%d)", a.username, len(records), len(selection))
            except Exception:
                log.exception("account @%s failed", a.username)

    records.sort(key=lambda r: r["account"]["popularity_score"], reverse=True)
    for i, r in enumerate(records, 1):
        r["account"]["rank"] = i
    meta = {
        "generated_at": now.isoformat(timespec="seconds"),
        "window_start": since.isoformat(timespec="seconds"),
        "window_end": now.isoformat(timespec="seconds"),
        "threshold": cfg.score_threshold,
        "demo": demo,
    }
    return publish(records, meta, cfg)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--demo", action="store_true", help="offline run on fictional fixture data")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.demo:
        import os
        os.environ.setdefault("YTF_MODEL", "demo")
    cfg = Config.from_env()
    index = run(cfg, demo=args.demo)
    log.info("published %d accounts, %d hits", len(index["accounts"]), len(index["leaderboard"]))


if __name__ == "__main__":
    main()
