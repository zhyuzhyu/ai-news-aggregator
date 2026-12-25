from __future__ import annotations

from collections.abc import Callable

from ai_news.models import NewsItem, Source

Fetcher = Callable[[Source, dict], list[NewsItem]]

