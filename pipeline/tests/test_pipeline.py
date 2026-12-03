import json
import os
from datetime import datetime, timedelta, timezone

from ytf.analyze import Research, sanitize
from ytf.config import Config
from ytf.demo import DemoAnalyzer, FakeXClient
from ytf.models import Reply, Tweet
from ytf.run import STATE_KEY, run
from ytf.store import LocalStore

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def cfg(tmp_path, **kw):
    return Config(x_bearer_token="", model="demo", out_dir=str(tmp_path / "site"),
                  state_dir=str(tmp_path / "state"), **kw)


def setup(tmp_path, **kw):
    c = cfg(tmp_path, **kw)
    x, an = FakeXClient(T0), DemoAnalyzer()
    return c, x, an


def state(tmp_path):
    return LocalStore(str(tmp_path / "state")).read_json(STATE_KEY)


def all_tweet_ids(tmp_path):
    return {tid for a in state(tmp_path)["accounts"].values() for tid in a["tweets"]}


def test_first_run_publishes_index_and_accounts(tmp_path):
    c, x, an = setup(tmp_path)
    index = run(c, demo=True, now=T0, x=x, analyzer=an)
    assert [a["rank"] for a in index["accounts"]] == list(range(1, len(index["accounts"]) + 1))
    scores = [h["score"] for h in index["leaderboard"]]
    assert scores and min(scores) >= 80 and scores == sorted(scores, reverse=True)
    first = index["accounts"][0]["username"]
    with open(tmp_path / "site" / "accounts" / f"{first}.json") as f:
        detail = json.load(f)
    for t in detail["tweets"]:
        assert all(h["score"] >= 80 for h in t["hits"])
        assert [h["rank"] for h in t["hits"]] == list(range(1, len(t["hits"]) + 1))
    assert an.calls["judge"] == 5  # one per account
    assert not os.path.exists(tmp_path / "state" / "run.lock")


def test_second_run_30_min_later_only_does_new_work(tmp_path):
    c, x, an = setup(tmp_path)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    before = dict(an.calls)

    # Nothing new: no model calls at all.
    run(c, demo=True, now=T0 + timedelta(minutes=30), x=x, analyzer=an)
    assert an.calls == before

    # One new post: exactly one research + one judge call, for that account only.
    t1 = T0 + timedelta(minutes=55)
    new = x.post("demo_senator", "Grateful for every one of you. Tour dates soon.", t1, n_replies=3)
    index = run(c, demo=True, now=T0 + timedelta(minutes=60), x=x, analyzer=an)
    assert an.calls["research"] == before["research"] + 1
    assert an.calls["judge"] == before["judge"] + 1
    assert new.id in all_tweet_ids(tmp_path)
    senator = next(a for a in index["accounts"] if a["username"] == "demo_senator")
    assert senator["tweets_in_window"] == 4


def test_new_replies_are_scored_after_refresh_interval(tmp_path):
    c, x, an = setup(tmp_path, reply_refresh_minutes=120)
    t_post = T0 - timedelta(hours=1)
    post = x.post("demo_founder", "Big announcement tomorrow. You won't want to miss it.", t_post, n_replies=2)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    x.reply(post.id, "This is about the earnings call next week, obviously.", 50)

    run(c, demo=True, now=T0 + timedelta(minutes=30), x=x, analyzer=an)  # too soon to re-check
    assert an.calls["score_replies"] == 0

    run(c, demo=True, now=T0 + timedelta(minutes=150), x=x, analyzer=an)
    assert an.calls["score_replies"] == 1
    acc = state(tmp_path)["accounts"]["demo_founder"]
    assert acc["tweets"][post.id]["replies"][f"{post.id}050"]["score"] == 91


def test_posts_older_than_7_days_are_deleted(tmp_path):
    c, x, an = setup(tmp_path)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    ids_before = all_tweet_ids(tmp_path)
    oldest = min(ids_before, key=int)

    later = T0 + timedelta(days=4)
    run(c, demo=True, now=later, x=x, analyzer=an)
    after = all_tweet_ids(tmp_path)
    assert oldest not in after and after < ids_before
    cutoff = later - timedelta(days=7)
    for a in state(tmp_path)["accounts"].values():
        for r in a["tweets"].values():
            assert datetime.fromisoformat(r["created_at"]) >= cutoff
    with open(tmp_path / "site" / "latest.json") as f:
        published = {h["tweet_id"] for h in json.load(f)["leaderboard"]}
    assert published <= after


def test_accounts_that_go_quiet_are_dropped_and_files_deleted(tmp_path):
    c, x, an = setup(tmp_path)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    assert (tmp_path / "site" / "accounts" / "demo_investor.json").exists()
    later = T0 + timedelta(days=8)  # everything is now older than 7 days; one account posts again
    x.post("demo_popstar", "Grateful for every one of you. Tour dates soon.", later - timedelta(hours=1))
    index = run(c, demo=True, now=later, x=x, analyzer=an)
    assert [a["username"] for a in index["accounts"]] == ["demo_popstar"]
    assert not (tmp_path / "site" / "accounts" / "demo_investor.json").exists()


def test_deleted_posts_disappear(tmp_path):
    c, x, an = setup(tmp_path)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    victim = x.tweets["1002"].pop()
    run(c, demo=True, now=T0 + timedelta(minutes=30), x=x, analyzer=an)
    assert victim.id not in all_tweet_ids(tmp_path)


def test_overlapping_run_is_skipped(tmp_path):
    c, x, an = setup(tmp_path)
    store = LocalStore(str(tmp_path / "state"))
    assert store.try_lock(3600)
    assert run(c, demo=True, now=T0, x=x, analyzer=an) is None
    assert an.calls["judge"] == 0
    store.unlock()


def test_threshold_is_configurable(tmp_path):
    c, x, an = setup(tmp_path, score_threshold=90)
    index = run(c, demo=True, now=T0, x=x, analyzer=an)
    assert all(h["score"] >= 90 for h in index["leaderboard"])


def test_sanitize_drops_invented_ids_and_links():
    t = Tweet(id="1", text="x", created_at="", replies=[Reply(id="r1", author_username="a", text="y")])
    research = Research(brief="see https://real.example/a.", sources=[])
    out = sanitize({"account_summary": "", "tweets": [
        {"tweet_id": "1", "confidence": 140, "news_links": [
            {"title": "ok", "url": "https://real.example/a"}, {"title": "made up", "url": "https://fake"}],
         "replies": [{"reply_id": "r1", "score": 120, "reason": ""},
                     {"reply_id": "nope", "score": 99, "reason": ""}]},
        {"tweet_id": "999", "confidence": 1, "news_links": [], "replies": []},
    ]}, [t], research)
    [item] = out["tweets"]
    assert item["confidence"] == 100
    assert [link["url"] for link in item["news_links"]] == ["https://real.example/a"]
    assert [(r["reply_id"], r["score"]) for r in item["replies"]] == [("r1", 100)]
