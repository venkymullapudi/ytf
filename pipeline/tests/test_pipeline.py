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
    assert an.calls["judge"] == 4  # one per individual (the outlet and the company are left out)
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


def test_new_comments_on_existing_posts_are_fetched_and_ranked(tmp_path):
    c, x, an = setup(tmp_path, reply_refresh_minutes=30)
    post = x.post("demo_founder", "Big announcement tomorrow. You won't want to miss it.",
                  T0 - timedelta(hours=1), n_replies=2)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    x.reply(post.id, "This is about the earnings call next week, obviously.", 50)
    x.reply(post.id, "lol", 51)

    run(c, demo=True, now=T0 + timedelta(minutes=10), x=x, analyzer=an)  # too soon to re-check
    assert an.calls["score_replies"] == 0

    index = run(c, demo=True, now=T0 + timedelta(minutes=40), x=x, analyzer=an)
    assert an.calls["score_replies"] == 1  # only the post that got new comments
    replies = state(tmp_path)["accounts"]["demo_founder"]["tweets"][post.id]["replies"]
    assert len(replies) == 4 and all(r["score"] is not None for r in replies.values())
    assert replies[f"{post.id}050"]["score"] == 91
    top = [h for h in index["leaderboard"] if h["tweet_id"] == post.id]
    assert [h["reply_id"] for h in top][0] == f"{post.id}050"


def test_unchanged_reply_count_means_no_reply_fetch(tmp_path):
    c, x, an = setup(tmp_path)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    calls = []
    orig = x.replies
    x.replies = lambda *a, **k: calls.append(a) or orig(*a, **k)
    run(c, demo=True, now=T0 + timedelta(minutes=30), x=x, analyzer=an)
    assert calls == []


def test_reply_backlog_is_scored_over_several_runs(tmp_path):
    c, x, an = setup(tmp_path, max_replies_scored_per_run=3)
    post = x.post("demo_founder", "Big announcement tomorrow. You won't want to miss it.",
                  T0 - timedelta(hours=1), n_replies=7)

    def pending():
        return sum(r["score"] is None
                   for r in state(tmp_path)["accounts"]["demo_founder"]["tweets"][post.id]["replies"].values())

    run(c, demo=True, now=T0, x=x, analyzer=an)
    assert pending() == 4
    run(c, demo=True, now=T0 + timedelta(minutes=30), x=x, analyzer=an)
    assert pending() == 1
    run(c, demo=True, now=T0 + timedelta(minutes=60), x=x, analyzer=an)
    assert pending() == 0


def test_ranked_reply_likes_are_refreshed(tmp_path):
    c, x, an = setup(tmp_path)
    index = run(c, demo=True, now=T0, x=x, analyzer=an)
    hit = index["leaderboard"][0]
    reply = next(r for r in x.replies_by_tweet[hit["tweet_id"]] if r.id == hit["reply_id"])
    reply.likes = 123_456
    index = run(c, demo=True, now=T0 + timedelta(minutes=30), x=x, analyzer=an)
    assert next(h for h in index["leaderboard"] if h["reply_id"] == reply.id)["reply_likes"] == 123_456


def test_posts_older_than_48_hours_are_deleted(tmp_path):
    c, x, an = setup(tmp_path)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    ids_before = all_tweet_ids(tmp_path)
    oldest = min(ids_before, key=int)

    later = T0 + timedelta(hours=20)
    run(c, demo=True, now=later, x=x, analyzer=an)
    after = all_tweet_ids(tmp_path)
    assert oldest not in after and after < ids_before
    cutoff = later - timedelta(hours=48)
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
    later = T0 + timedelta(days=3)  # everything is now older than 48 hours; one account posts again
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


def test_only_individuals_are_tracked_and_classification_is_cached(tmp_path):
    c, x, an = setup(tmp_path, reselect_hours=6)
    index = run(c, demo=True, now=T0, x=x, analyzer=an)
    names = {a["username"] for a in index["accounts"]}
    assert "demo_newsdesk" not in names  # caught by the classifier (an outlet)
    assert "demo_brandco" not in names  # X "business" label, never sent to the model
    assert "demo_brandco" not in an.classified
    assert names == {"demo_founder", "demo_senator", "demo_popstar", "demo_investor"}
    calls = an.calls["classify"]
    run(c, demo=True, now=T0 + timedelta(hours=7), x=x, analyzer=an)  # re-rank: everyone already cached
    assert an.calls["classify"] == calls


def test_dossier_is_built_once_updated_daily_and_rebuilt(tmp_path):
    c, x, an = setup(tmp_path, dossier_update_hours=24, dossier_rebuild_days=14)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    assert an.calls["dossier_full"] == 4 and an.calls["dossier_update"] == 0
    run(c, demo=True, now=T0 + timedelta(hours=1), x=x, analyzer=an)
    assert an.calls["dossier_full"] == 4 and an.calls["dossier_update"] == 0
    x.post("demo_popstar", "Grateful for every one of you. Tour dates soon.", T0 + timedelta(hours=24))
    run(c, demo=True, now=T0 + timedelta(hours=25), x=x, analyzer=an)
    assert an.calls["dossier_update"] >= 1
    d = state(tmp_path)["accounts"]["demo_popstar"]["dossier"]
    assert d["built_at"] == T0.isoformat(timespec="seconds")
    assert d["window_start"] == (T0 + timedelta(hours=25) - timedelta(days=90)).strftime("%Y-%m-%d")


def test_analysis_has_motive_emotion_benefit_and_dossier_links(tmp_path):
    c, x, an = setup(tmp_path)
    run(c, demo=True, now=T0, x=x, analyzer=an)
    with open(tmp_path / "site" / "accounts" / "demo_senator.json") as f:
        detail = json.load(f)
    assert "STAKES" in detail["dossier"]["text"] and detail["dossier"]["sources"]
    vote = next(t for t in detail["tweets"] if "vote" in t["text"])
    assert (vote["motive"], vote["emotion"]) == ("political_power", "spite")
    assert vote["benefit"] and vote["why_this_way"]
    assert [b["url"] for b in vote["background"]] == ["https://example.com/dossier/demo_senator/lawsuit"]
    with open(tmp_path / "site" / "latest.json") as f:
        index = json.load(f)
    assert all(a["top_motive"] for a in index["accounts"])


def test_sanitize_drops_invented_ids_and_links():
    t = Tweet(id="1", text="x", created_at="", replies=[Reply(id="r1", author_username="a", text="y")])
    research = Research(brief="see https://real.example/a.", sources=[])
    out = sanitize({"account_summary": "", "tweets": [
        {"tweet_id": "1", "confidence": 140, "background": [], "news_links": [
            {"title": "ok", "url": "https://real.example/a"}, {"title": "made up", "url": "https://fake"}],
         "replies": [{"reply_id": "r1", "score": 120, "reason": ""},
                     {"reply_id": "nope", "score": 99, "reason": ""}]},
        {"tweet_id": "999", "confidence": 1, "news_links": [], "replies": []},
    ]}, [t], research)
    [item] = out["tweets"]
    assert item["confidence"] == 100
    assert [link["url"] for link in item["news_links"]] == ["https://real.example/a"]
    assert [(r["reply_id"], r["score"]) for r in item["replies"]] == [("r1", 100)]


def test_config_file_is_loaded_and_env_overrides(tmp_path, monkeypatch):
    from ytf.config import Config

    cfg_file = tmp_path / "ytf.yaml"
    cfg_file.write_text(
        "llm: {provider: ergo, model: some-model, region: eu-west-1}\n"
        "refresh: {every_minutes: 15, window_hours: 24, reply_check_minutes: 20}\n"
        "top_n: 5\n"
        "accounts:\n  group_a: [alice, '@Bob']\n  group_b: [ALICE, carol]\n"
    )
    for k in ("YTF_MODEL", "YTF_TOP_N", "YTF_ACCOUNTS", "YTF_WINDOW_HOURS", "YTF_LLM_PROVIDER", "YTF_LLM_REGION"):
        monkeypatch.delenv(k, raising=False)
    cfg = Config.from_env(cfg_file)
    assert cfg.model == "some-model" and cfg.top_n == 5
    assert (cfg.llm_provider, cfg.llm_region) == ("ergo", "eu-west-1")
    assert (cfg.refresh_minutes, cfg.window_hours, cfg.reply_refresh_minutes) == (15, 24, 20)
    assert cfg.accounts == ["alice", "Bob", "carol"]
    assert cfg.dossier_days == 90  # default when not in the file

    monkeypatch.setenv("YTF_TOP_N", "3")
    monkeypatch.setenv("YTF_ACCOUNTS", "dave,erin")
    cfg = Config.from_env(cfg_file)
    assert cfg.top_n == 3 and cfg.accounts == ["dave", "erin"]


def test_repo_config_file_is_valid(monkeypatch):
    from ytf.config import Config, config_path

    monkeypatch.setenv("YTF_MODEL", "test")
    for k in ("YTF_TOP_N", "YTF_ACCOUNTS", "YTF_REFRESH_MINUTES"):
        monkeypatch.delenv(k, raising=False)
    cfg = Config.from_env(config_path())
    assert len(cfg.accounts) > cfg.top_n
    assert cfg.refresh_minutes >= 5
