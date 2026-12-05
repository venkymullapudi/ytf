"""Model backends for the analysis.

ErgoBackend   Amazon Ergo on Amazon Bedrock (Converse API). Ergo has no built-in web search, so it
              is given a `web_search` tool that this code runs against a search API (SearchClient).
              Structured output is a forced call to a single `submit` tool whose input schema is the
              JSON schema we need.
ClaudeBackend Claude via the Anthropic API, with its server-side web search tool.

Pick one with `llm.provider` in config/ytf.yaml.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta

import requests

from .analyze import AnalysisRefused, Research

log = logging.getLogger(__name__)


# ============================================================ web search (for Ergo)
class SearchClient:
    """Web search for the model's `web_search` tool. Brave Search API (https://brave.com/search/api/)."""

    BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str, provider: str = "brave", results: int = 8, session=None):
        if provider != "brave":
            raise SystemExit(f"Unknown search provider {provider!r} (supported: brave).")
        if not api_key:
            raise SystemExit("SEARCH_API_KEY is not set (needed for web search with Amazon Ergo).")
        self.api_key, self.results = api_key, results
        self.http = session or requests.Session()

    def search(self, query: str, recency_days: int | None = None) -> list[dict]:
        params = {"q": query[:400], "count": self.results, "extra_snippets": "true"}
        if recency_days:
            start = date.today() - timedelta(days=int(recency_days))
            params["freshness"] = f"{start.isoformat()}to{date.today().isoformat()}"
        r = self.http.get(self.BRAVE_URL, params=params, timeout=30,
                          headers={"X-Subscription-Token": self.api_key, "Accept": "application/json"})
        r.raise_for_status()
        out = []
        for item in (r.json().get("web") or {}).get("results", []):
            url = item.get("url", "")
            if not url.startswith("https://"):
                continue
            snippet = " ".join([item.get("description", "")] + item.get("extra_snippets", [])[:2])
            out.append({"title": _plain(item.get("title", url)), "url": url,
                        "date": item.get("page_age", "")[:10], "snippet": _plain(snippet)[:800]})
        return out


def _plain(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "").strip()


# ============================================================ Amazon Ergo on Bedrock
SEARCH_TOOL = {
    "toolSpec": {
        "name": "web_search",
        "description": "Search the web for news and facts. Returns results with title, url, date and snippet. "
                       "Cite only URLs returned by this tool.",
        "inputSchema": {"json": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "search query"},
                "recency_days": {"type": "integer", "description": "only results from the last N days (optional)"},
            },
            "required": ["query"],
        }},
    }
}
SUBMIT = "submit"


class ErgoBackend:
    def __init__(self, model: str, region: str, search: SearchClient, client=None):
        self.model, self.search_client = model, search
        if client is None:
            import boto3
            from botocore.config import Config as BotoConfig

            client = boto3.client("bedrock-runtime", region_name=region, config=BotoConfig(
                read_timeout=900, connect_timeout=10, retries={"max_attempts": 6, "mode": "adaptive"}))
        self.client = client

    def _converse(self, system: str, messages: list, max_tokens: int, tool_config: dict | None, what: str) -> dict:
        kwargs = {"modelId": self.model, "system": [{"text": system}], "messages": messages,
                  "inferenceConfig": {"maxTokens": max_tokens}}
        if tool_config:
            kwargs["toolConfig"] = tool_config
        resp = self.client.converse(**kwargs)
        if resp.get("stopReason") in ("content_filtered", "guardrail_intervened"):
            raise AnalysisRefused(f"{what} declined ({resp['stopReason']})")
        return resp

    def search(self, system: str, content: str, max_uses: int, what: str) -> Research:
        """Let the model call web_search up to max_uses times, then write its answer.
        Every URL a search returned is recorded as a source (only these may be cited)."""
        messages: list = [{"role": "user", "content": [{"text": content}]}]
        sources: dict[str, dict] = {}
        used = 0
        resp = None
        for _ in range(max_uses + 3):
            resp = self._converse(system, messages, 16000, {"tools": [SEARCH_TOOL]}, what)
            msg = resp["output"]["message"]
            messages.append(msg)
            calls = [b["toolUse"] for b in msg["content"] if "toolUse" in b]
            if resp["stopReason"] != "tool_use" or not calls:
                break
            results = []
            for call in calls:
                if used >= max_uses:
                    body = {"text": "Search limit reached. Write your answer now from what you have."}
                else:
                    used += 1
                    args = call.get("input") or {}
                    try:
                        hits = self.search_client.search(str(args.get("query", "")), args.get("recency_days"))
                    except Exception as e:  # noqa: BLE001 - a failed search is reported to the model
                        log.warning("%s: search failed: %s", what, e)
                        hits = []
                    for h in hits:
                        sources.setdefault(h["url"], {"title": h["title"], "url": h["url"]})
                    body = {"json": {"results": hits}}
                results.append({"toolResult": {"toolUseId": call["toolUseId"], "content": [body]}})
            if used >= max_uses:
                results.append({"text": "No more searches are available. Write your final answer now."})
            messages.append({"role": "user", "content": results})
        text = _text(messages[-1]) if messages[-1]["role"] == "assistant" else ""
        if resp is not None and resp["stopReason"] == "tool_use":
            # Still asking for searches after the limit: one last turn to get the written answer.
            final = self._converse(system, messages, 16000, {"tools": [SEARCH_TOOL]}, what)
            text = _text(final["output"]["message"])
        return Research(brief=text.strip(), sources=list(sources.values()))

    def structured(self, system: str, content: str, schema: dict, effort: str, what: str,
                   max_tokens: int = 64000) -> dict:
        tool = {"toolSpec": {"name": SUBMIT, "description": "Submit the result.", "inputSchema": {"json": schema}}}
        messages = [{"role": "user", "content": [{"text": content + f"\n\nReturn the result by calling `{SUBMIT}`."}]}]
        max_tokens = min(max_tokens, 32000)
        try:
            resp = self._converse(system, messages, max_tokens, {"tools": [tool], "toolChoice": {"any": {}}}, what)
        except Exception as e:  # some models reject a forced tool choice; ask for it instead
            if "toolChoice" not in str(e) and "tool_choice" not in str(e):
                raise
            resp = self._converse(system, messages, max_tokens, {"tools": [tool]}, what)
        if resp["stopReason"] == "max_tokens":
            raise RuntimeError(f"{what} output truncated")
        msg = resp["output"]["message"]
        for b in msg["content"]:
            if "toolUse" in b and b["toolUse"].get("name") == SUBMIT:
                data = b["toolUse"].get("input")
                return json.loads(data) if isinstance(data, str) else data
        return _json_in(_text(msg), what)  # fallback: JSON written as text


def _text(msg: dict) -> str:
    return "".join(b.get("text", "") for b in msg.get("content", []) if "text" in b)


def _json_in(text: str, what: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError(f"{what}: no JSON in the response")
    return json.loads(text[start:end + 1])


# ============================================================ Claude (Anthropic API)
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeBackend:
    def __init__(self, model: str, client=None):
        import anthropic

        self.model = model
        self.client = client or anthropic.Anthropic(max_retries=4)

    def search(self, system: str, content: str, max_uses: int, what: str) -> Research:
        """One turn with the server-side web search tool; collects every result URL as a source."""
        messages: list = [{"role": "user", "content": content}]
        sources: dict[str, dict] = {}
        resp = None
        for _ in range(4):  # resume on pause_turn (long server-tool turns)
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=32000,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                thinking={"type": "adaptive"},
                output_config={"effort": "medium"},
                system=system,
                tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": max_uses}],
                messages=messages,
            ) as stream:
                resp = stream.get_final_message()
            for block in resp.content:
                if block.type == "web_search_tool_result" and isinstance(block.content, list):
                    for r in block.content:
                        if getattr(r, "url", None):
                            sources[r.url] = {"title": getattr(r, "title", r.url), "url": r.url}
            if resp.stop_reason != "pause_turn":
                break
            messages = messages + [{"role": "assistant", "content": resp.content}]
        if resp is None or resp.stop_reason == "refusal":
            raise AnalysisRefused(f"{what} declined")
        return Research(brief=_claude_text(resp).strip(), sources=list(sources.values()))

    def structured(self, system: str, content: str, schema: dict, effort: str, what: str,
                   max_tokens: int = 64000) -> dict:
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=max_tokens,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            system=system,
            messages=[{"role": "user", "content": content}],
        ) as stream:
            resp = stream.get_final_message()
        if resp.stop_reason == "refusal":
            raise AnalysisRefused(f"{what} declined")
        if resp.stop_reason == "max_tokens":
            raise RuntimeError(f"{what} output truncated")
        return json.loads(_claude_text(resp))


def _claude_text(resp) -> str:
    return "".join(b.text for b in resp.content if b.type == "text")


# ============================================================ factory
def make_backend(cfg):
    if cfg.llm_provider == "ergo":
        return ErgoBackend(cfg.model, cfg.llm_region, SearchClient(cfg.search_api_key, cfg.search_provider))
    if cfg.llm_provider == "claude":
        return ClaudeBackend(cfg.model)
    raise SystemExit(f"Unknown llm.provider {cfg.llm_provider!r} (use ergo or claude).")
