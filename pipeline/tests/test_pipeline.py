import json
import os

from ytf.analyze import Research, sanitize
from ytf.config import Config
from ytf.models import Reply, Tweet
from ytf.run import run


def cfg(tmp_path, **kw):
    return Config(x_bearer_token="", model="demo", out_dir=str(tmp_path), **kw)


def test_demo_run_writes_index_and_accounts(tmp_path):
    index = run(cfg(tmp_path), demo=True)
    assert index["demo"] is True
    assert [a["rank"] for a in index["accounts"]] == list(range(1, len(index["accounts"]) + 1))
    # leaderboard only holds replies at or above the threshold, best first
    scores = [h["score"] for h in index["leaderboard"]]
    assert scores and min(scores) >= 80 and scores == sorted(scores, reverse=True)
    first = index["accounts"][0]["username"]
    with open(os.path.join(tmp_path, "accounts", f"{first}.json")) as f:
        detail = json.load(f)
    for t in detail["tweets"]:
        assert all(h["score"] >= 80 for h in t["hits"])
        assert [h["rank"] for h in t["hits"]] == list(range(1, len(t["hits"]) + 1))
    assert os.path.exists(os.path.join(tmp_path, "archive"))


def test_threshold_is_configurable(tmp_path):
    index = run(cfg(tmp_path, score_threshold=90), demo=True)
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
