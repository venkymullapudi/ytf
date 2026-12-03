"""Offline demo data: FICTIONAL accounts and posts, used for local previews and tests.

Nothing here represents a real person. The demo analyser returns deterministic
results so the site can be built and checked without X or Anthropic credentials.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from .analyze import Research
from .models import Account, Reply, Tweet
from .x_client import popularity

_PEOPLE = [
    ("demo_founder", "Demo Founder (fictional)", 41_000_000, "Builds rockets and apps. Fictional."),
    ("demo_senator", "Demo Senator (fictional)", 12_500_000, "Represents a made-up state."),
    ("demo_popstar", "Demo Popstar (fictional)", 88_000_000, "New album out Friday. Fictional."),
    ("demo_investor", "Demo Investor (fictional)", 3_200_000, "Long-term thinker. Fictional."),
    ("demo_newsdesk", "Demo Newsdesk (fictional)", 60_000_000, "Breaking news. Fictional outlet."),
]

_POSTS = [
    ("Big announcement tomorrow. You won't want to miss it.", "promote"),
    ("The vote today was a disgrace. We will keep fighting.", "rally_supporters"),
    ("Rates are going nowhere. Position accordingly.", "persuade"),
    ("Grateful for every one of you. Tour dates soon.", "announce"),
]

_REPLIES = [
    ("This is about the earnings call next week, obviously.", 91),
    ("lol", 5),
    ("Classic distraction from the lawsuit headlines this week.", 84),
    ("Love this!!", 10),
    ("They are front-running the regulator's decision on Thursday.", 88),
    ("Who asked?", 3),
    ("Probably testing the waters before the official launch.", 72),
]


def _h(s: str) -> int:
    return int(hashlib.sha1(s.encode()).hexdigest(), 16)


def demo_selection() -> list[tuple[Account, list[Tweet]]]:
    now = datetime.now(timezone.utc)
    out = []
    for pi, (user, name, followers, bio) in enumerate(_PEOPLE):
        a = Account(id=str(1000 + pi), username=user, name=name, followers=followers, description=bio)
        tweets = []
        for ti, (text, _) in enumerate(_POSTS[: 2 + pi % 3]):
            tid = f"{1000 + pi}{ti:03d}"
            replies = [
                Reply(id=f"{tid}{ri:02d}", author_username=f"reader_{ri}", text=rt,
                      likes=_h(tid + str(ri)) % 500)
                for ri, (rt, _) in enumerate(_REPLIES)
            ]
            tweets.append(Tweet(
                id=tid, text=text, created_at=(now - timedelta(days=ti + 1)).isoformat(timespec="seconds"),
                likes=_h(tid) % 90_000, retweets=_h(tid + "r") % 9_000, replies_count=len(replies),
                replies=replies,
            ))
        a.tweets_in_window = len(tweets)
        a.engagement_in_window = sum(t.engagement for t in tweets)
        a.popularity_score = popularity(a)
        out.append((a, tweets))
    out.sort(key=lambda p: p[0].popularity_score, reverse=True)
    return out


class DemoAnalyzer:
    def research(self, account, tweets, today) -> Research:
        return Research(
            brief=f"Demo brief for @{account.username}: https://example.com/news/{account.username}",
            sources=[{"title": f"Example coverage of {account.name}",
                      "url": f"https://example.com/news/{account.username}"}],
        )

    def judge(self, account, tweets, research) -> dict:
        cats = dict(_POSTS)
        scores = dict(_REPLIES)
        return {
            "account_summary": f"{account.name} spent the week on announcements and replies to critics (demo data).",
            "tweets": [
                {
                    "tweet_id": t.id,
                    "intent": "Build anticipation ahead of a scheduled event and steer the news cycle (demo).",
                    "intent_category": cats.get(t.text, "other"),
                    "why_now": "Timed a day before a widely covered event (demo).",
                    "confidence": 60 + _h(t.id) % 35,
                    "news_links": research.sources,
                    "replies": [{"reply_id": r.id, "score": scores[r.text],
                                 "reason": "Names the concrete trigger." if scores[r.text] >= 80
                                 else "Does not address the motive."} for r in t.replies],
                }
                for t in tweets
            ],
        }
