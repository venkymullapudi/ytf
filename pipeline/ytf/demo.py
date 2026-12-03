"""Offline demo: a fake X API and a fake analyser with FICTIONAL accounts and posts.

Nothing here represents a real person. Used for local previews (`--demo`) and tests,
so the incremental pipeline can be exercised without X or Anthropic credentials.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

from .analyze import Research
from .models import Account, Reply, Tweet

_PEOPLE = [
    ("demo_founder", "Demo Founder (fictional)", 41_000_000, "Builds rockets and apps. Fictional."),
    ("demo_senator", "Demo Senator (fictional)", 12_500_000, "Represents a made-up state."),
    ("demo_popstar", "Demo Popstar (fictional)", 88_000_000, "New album out Friday. Fictional."),
    ("demo_investor", "Demo Investor (fictional)", 3_200_000, "Long-term thinker. Fictional."),
    ("demo_newsdesk", "Demo Newsdesk (fictional)", 60_000_000, "Breaking news. Fictional outlet."),
]
DEMO_HANDLES = [p[0] for p in _PEOPLE]

_POSTS = [
    ("Big announcement tomorrow. You won't want to miss it.", "promote"),
    ("The vote today was a disgrace. We will keep fighting.", "rally_supporters"),
    ("Rates are going nowhere. Position accordingly.", "persuade"),
    ("Grateful for every one of you. Tour dates soon.", "announce"),
]
INTENTS = dict(_POSTS)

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
            user: Account(id=str(1000 + i), username=user, name=name, followers=f, description=bio)
            for i, (user, name, f, bio) in enumerate(_PEOPLE)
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
        self.calls = {"research": 0, "judge": 0, "score_replies": 0}

    def research(self, account, tweets, today) -> Research:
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

    def judge(self, account, tweets, research, earlier=None) -> dict:
        self.calls["judge"] += 1
        return {
            "account_summary": f"{account.name} spent the last two days on announcements and replies "
                               "to critics (demo data).",
            "tweets": [
                {
                    "tweet_id": t.id,
                    "intent": "Build anticipation ahead of a scheduled event and steer the news cycle (demo).",
                    "intent_category": INTENTS.get(t.text, "other"),
                    "why_now": "Timed a day before a widely covered event (demo).",
                    "confidence": 60 + _h(t.id) % 35,
                    "news_links": research.sources,
                    "replies": [self._score(r) for r in t.replies],
                }
                for t in tweets
            ],
        }

    def score_replies(self, account, tweet, analysis) -> list[dict]:
        self.calls["score_replies"] += 1
        return [self._score(r) for r in tweet.replies]
