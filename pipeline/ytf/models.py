"""Plain data shapes shared by the fetcher, the analyser and the publisher."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Account:
    id: str
    username: str
    name: str
    followers: int
    description: str = ""
    profile_image_url: str = ""
    verified: bool = False
    verified_type: str = "none"  # X's label: blue / business / government / none
    tweets_in_window: int = 0
    engagement_in_window: int = 0
    popularity_score: float = 0.0


@dataclass
class Reply:
    id: str
    author_username: str
    text: str
    likes: int = 0
    created_at: str = ""


@dataclass
class Tweet:
    id: str
    text: str
    created_at: str
    likes: int = 0
    retweets: int = 0
    replies_count: int = 0
    quotes: int = 0
    impressions: int = 0
    replies: list[Reply] = field(default_factory=list)

    @property
    def engagement(self) -> int:
        return self.likes + 2 * self.retweets + self.replies_count + 2 * self.quotes


def to_dict(obj: Any) -> Any:
    return asdict(obj)
