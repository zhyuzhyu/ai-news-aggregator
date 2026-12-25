from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class Source:
    id: str
    name: str
    type: str
    url: str
    enabled: bool = True
    required: bool = True
    priority: int = 4
    weight: float = 1.0
    tags: list[str] = field(default_factory=list)
    selectors: dict[str, str] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class NewsItem:
    id: str
    source_id: str
    source_name: str
    title: str
    url: str
    canonical_url: str
    published_at: str | None
    fetched_at: str
    raw_excerpt: str | None = None
    content_text: str | None = None
    lang: str | None = None
    score: float = 0.0
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    summary: str | None = None
    neutral_title: str | None = None
    importance: float | None = None
    is_ai_related: bool | None = None
