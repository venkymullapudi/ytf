"""Amazon Ergo backend against a fake Bedrock client and a fake search API."""

import pytest

from ytf.analyze import AnalysisRefused
from ytf.llm import ErgoBackend, SearchClient


class FakeSearch:
    def __init__(self):
        self.queries = []

    def search(self, query, recency_days=None):
        self.queries.append((query, recency_days))
        n = len(self.queries)
        return [{"title": f"Story {n}", "url": f"https://news.example/{n}", "date": "2026-12-01", "snippet": "..."}]


class FakeBedrock:
    """Replays scripted Converse responses and records the requests."""

    def __init__(self, responses):
        self.responses, self.requests = list(responses), []

    def converse(self, **kw):
        self.requests.append(kw)
        return self.responses.pop(0)


def tool_use(i, name="web_search", **inp):
    return {"toolUse": {"toolUseId": f"t{i}", "name": name, "input": inp}}


def reply(*blocks, stop="end_turn"):
    return {"output": {"message": {"role": "assistant", "content": list(blocks)}}, "stopReason": stop}


def test_search_runs_tool_loop_and_collects_sources():
    bedrock = FakeBedrock([
        reply(tool_use(1, query="who said what", recency_days=7), stop="tool_use"),
        reply(tool_use(2, query="follow up"), stop="tool_use"),
        reply({"text": "Brief citing https://news.example/1"}),
    ])
    search = FakeSearch()
    r = ErgoBackend("global.amazon.ergo-1.0", "us-east-1", search, client=bedrock).search("sys", "q", 5, "test")
    assert r.brief == "Brief citing https://news.example/1"
    assert [s["url"] for s in r.sources] == ["https://news.example/1", "https://news.example/2"]
    assert search.queries == [("who said what", 7), ("follow up", None)]
    req = bedrock.requests[-1]
    assert req["modelId"] == "global.amazon.ergo-1.0"
    assert req["toolConfig"]["tools"][0]["toolSpec"]["name"] == "web_search"
    # tool results are passed back with the matching ids
    results = [b for b in req["messages"][2]["content"] if "toolResult" in b]
    assert results[0]["toolResult"]["toolUseId"] == "t1"


def test_search_respects_the_search_limit():
    bedrock = FakeBedrock([
        reply(tool_use(1, query="a"), stop="tool_use"),
        reply(tool_use(2, query="b"), stop="tool_use"),
        reply({"text": "done"}),
    ])
    search = FakeSearch()
    r = ErgoBackend("m", "us-east-1", search, client=bedrock).search("sys", "q", 1, "test")
    assert len(search.queries) == 1 and r.brief == "done"


def test_structured_uses_forced_submit_tool():
    bedrock = FakeBedrock([reply(tool_use(1, name="submit", accounts=[{"username": "a"}]), stop="tool_use")])
    out = ErgoBackend("m", "us-east-1", FakeSearch(), client=bedrock).structured(
        "sys", "q", {"type": "object"}, "low", "test", max_tokens=1000)
    assert out == {"accounts": [{"username": "a"}]}
    cfg = bedrock.requests[0]["toolConfig"]
    assert cfg["toolChoice"] == {"any": {}} and cfg["tools"][0]["toolSpec"]["name"] == "submit"


def test_structured_falls_back_to_json_text():
    bedrock = FakeBedrock([reply({"text": '```json\n{"ok": true}\n```'})])
    assert ErgoBackend("m", "r", FakeSearch(), client=bedrock).structured("s", "q", {}, "low", "t") == {"ok": True}


def test_filtered_output_is_a_refusal():
    bedrock = FakeBedrock([reply({"text": ""}, stop="content_filtered")])
    with pytest.raises(AnalysisRefused):
        ErgoBackend("m", "r", FakeSearch(), client=bedrock).structured("s", "q", {}, "low", "t")


def test_brave_search_parses_results():
    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"web": {"results": [
                {"title": "<strong>Hi</strong>", "url": "https://a.example/x", "description": "d",
                 "page_age": "2026-12-01T00:00:00"},
                {"title": "insecure", "url": "http://b.example/", "description": "d"},
            ]}}

    class Session:
        def get(self, url, params, timeout, headers):
            self.params, self.headers = params, headers
            return Resp()

    s = Session()
    hits = SearchClient("key", session=s).search("news", recency_days=3)
    assert hits == [{"title": "Hi", "url": "https://a.example/x", "date": "2026-12-01", "snippet": "d"}]
    assert s.headers["X-Subscription-Token"] == "key" and "to" in s.params["freshness"]
