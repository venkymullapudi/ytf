"""Offline demo: a fake X API and a fake analyser with FICTIONAL accounts and posts.

Nothing here represents a real person. Used for local previews (`--demo`) and tests,
so the incremental pipeline can be exercised without X or Anthropic credentials.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

from .analyze import Research, sanitize
from .models import Account, Reply, Tweet

# (handle, name, followers, bio, X verified_type). The last two are not individuals: the outlet is
# caught by the classifier, the company by X's "business" label.
_PEOPLE = [
    ("demo_founder", "Demo Founder (fictional)", 41_000_000, "Builds rockets and apps. Fictional.", "blue"),
    ("demo_senator", "Demo Senator (fictional)", 12_500_000, "Represents a made-up state.", "blue"),
    ("demo_popstar", "Demo Popstar (fictional)", 88_000_000, "New album out Friday. Fictional.", "blue"),
    ("demo_investor", "Demo Investor (fictional)", 3_200_000, "Long-term thinker. Fictional.", "none"),
    ("demo_newsdesk", "Demo Newsdesk (fictional)", 60_000_000, "Breaking news. Fictional outlet.", "none"),
    ("demo_brandco", "Demo BrandCo (fictional)", 20_000_000, "Official account. Fictional company.", "business"),
]
DEMO_HANDLES = [p[0] for p in _PEOPLE]

_POSTS = [
    ("Big announcement tomorrow. You won't want to miss it.", ("business", "calculated")),
    ("The vote today was a disgrace. We will keep fighting.", ("political_power", "spite")),
    ("Rates are going nowhere. Position accordingly.", ("financial_markets", "calculated")),
    ("Grateful for every one of you. Tour dates soon.", ("self_promotion", "gratitude")),
]
MOTIVES = dict(_POSTS)

_REPLIES = [
    ("This is about the earnings call next week, obviously.", 91),
    ("lol", 5),
    ("Classic distraction from the lawsuit headlines this week.", 84),
    ("Love this!!", 10),
    ("They are front-running the regulator's decision on Thursday.", 88),
    ("Who asked?", 3),
    ("Probably testing the waters before the official launch.", 72),
]
SCORES = dict(_REPLIES)


def _h(s: str) -> int:
    return int(hashlib.sha1(s.encode()).hexdigest(), 16)


def tweet_id(created: datetime, account_index: int) -> str:
    """Time-ordered ids, like X's snowflake ids."""
    return f"{int(created.timestamp() * 1000)}{account_index}"


class FakeXClient:
    def __init__(self, now: datetime):
        self.accounts = {
            user: Account(id=str(1000 + i), username=user, name=name, followers=f, description=bio,
                          verified_type=vt)
            for i, (user, name, f, bio, vt) in enumerate(_PEOPLE)
        }
        self.tweets: dict[str, list[Tweet]] = {a.id: [] for a in self.accounts.values()}
        self.replies_by_tweet: dict[str, list[Reply]] = {}
        for i, a in enumerate(self.accounts.values()):
            for ti, (text, _) in enumerate(_POSTS[: 2 + i % 3]):
                self.post(a.username, text, now - timedelta(hours=4 + ti * 10 + i))

    def post(self, username: str, text: str, created: datetime, n_replies: int = len(_REPLIES)) -> Tweet:
        a = self.accounts[username]
        tid = tweet_id(created, int(a.id) - 1000)
        t = Tweet(id=tid, text=text, created_at=created.isoformat(timespec="seconds"),
                  likes=_h(tid) % 90_000, retweets=_h(tid + "r") % 9_000, replies_count=n_replies)
        self.tweets[a.id].append(t)
        self.replies_by_tweet[tid] = []
        for ri in range(n_replies):
            self.reply(tid, _REPLIES[ri % len(_REPLIES)][0], ri)
        return t

    def reply(self, tid: str, text: str, n: int) -> Reply:
        """Add a reply; bumps the post's reply count like X does."""
        r = Reply(id=f"{tid}{n:03d}", author_username=f"reader_{n}", text=text, likes=_h(tid + str(n)) % 500)
        self.replies_by_tweet[tid].append(r)
        for ts in self.tweets.values():
            for t in ts:
                if t.id == tid:
                    t.replies_count = len(self.replies_by_tweet[tid])
        return r

    # --- same interface as XClient ---
    def lookup_users(self, handles):
        return [self.accounts[h] for h in handles if h in self.accounts]

    def recent_tweets(self, user_id, since, since_id=None):
        return [t for t in self.tweets[user_id]
                if (int(t.id) > int(since_id) if since_id else datetime.fromisoformat(t.created_at) >= since)]

    def tweets_by_ids(self, ids):
        want = set(ids)
        posts = [t for ts in self.tweets.values() for t in ts if t.id in want]
        replies = [Tweet(id=r.id, text=r.text, created_at=r.created_at, likes=r.likes)
                   for rs in self.replies_by_tweet.values() for r in rs if r.id in want]
        return posts + replies

    def replies(self, tweet_id, author_username, since_id=None, max_fetch=500):
        rs = [r for r in self.replies_by_tweet.get(tweet_id, []) if not since_id or int(r.id) > int(since_id)]
        return sorted(rs, key=lambda r: int(r.id), reverse=True)[:max_fetch]


class DemoAnalyzer:
    def __init__(self):
        self.calls = {"classify": 0, "dossier_full": 0, "dossier_update": 0,
                      "research": 0, "judge": 0, "score_replies": 0}
        self.classified: list[str] = []

    def classify_accounts(self, accounts) -> dict:
        self.calls["classify"] += 1
        self.classified += [a.username for a in accounts]
        return {a.username.lower(): {"is_individual": "outlet" not in a.description and "company" not in a.description,
                                     "reason": "demo rule"} for a in accounts}

    def build_dossier(self, account, today, window_start, existing=None) -> Research:
        self.calls["dossier_update" if existing else "dossier_full"] += 1
        url = f"https://example.com/dossier/{account.username}"
        return Research(
            brief=(f"STAKES: {account.name} has a product launch and a lawsuit in play (demo).\n"
                   f"TIMELINE:\n- {today} | Latest demo development | Example | {url}/latest\n"
                   f"- {window_start} | Lawsuit filed against their company (demo) | Example | {url}/lawsuit"),
            sources=[{"title": "Example: latest", "url": f"{url}/latest"},
                     {"title": "Example: lawsuit", "url": f"{url}/lawsuit"}],
        )

    def research(self, account, tweets, today, dossier="") -> Research:
        self.calls["research"] += 1
        return Research(
            brief=f"Demo brief for @{account.username}: https://example.com/news/{account.username}",
            sources=[{"title": f"Example coverage of {account.name}",
                      "url": f"https://example.com/news/{account.username}"}],
        )

    def _score(self, r):
        s = SCORES.get(r.text, 50)
        return {"reply_id": r.id, "score": s,
                "reason": "Names the concrete trigger." if s >= 80 else "Does not address the motive."}

    def judge(self, account, tweets, research, earlier=None, dossier=None) -> dict:
        self.calls["judge"] += 1
        dossier = dossier or Research(brief="")
        result = {
            "account_summary": f"{account.name}'s posts in the last two days protect a product launch and "
                               "push back on a lawsuit (demo data).",
            "tweets": [
                {
                    "tweet_id": t.id,
                    "intent": "Build anticipation and steer the news cycle away from the lawsuit (demo).",
                    "motive": MOTIVES.get(t.text, ("other", "other"))[0],
                    "emotion": MOTIVES.get(t.text, ("other", "other"))[1],
                    "benefit": "Keeps attention on the launch while the lawsuit headlines fade (demo).",
                    "why_this_way": "Teaser tone invites speculation and reposts (demo).",
                    "why_now": "Timed a day before a widely covered event (demo).",
                    "confidence": 60 + _h(t.id) % 35,
                    "background": [{**src, "date": "2026-09-15", "connection": "Same dispute (demo)."}
                                   for src in dossier.sources[1:2]]
                                  + [{"title": "Invented", "url": "https://invented.example", "date": "",
                                      "connection": "should be dropped"}],
                    "news_links": research.sources,
                    "replies": [self._score(r) for r in t.replies],
                }
                for t in tweets
            ],
        }
        return sanitize(result, tweets, research, dossier)

    def score_replies(self, account, tweet, analysis) -> list[dict]:
        self.calls["score_replies"] += 1
        return [self._score(r) for r in tweet.replies]
