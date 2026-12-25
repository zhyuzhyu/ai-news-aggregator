from __future__ import annotations

from ai_news.fetchers.github import fetch_github_trending
from ai_news.fetchers.hackernews import fetch_hackernews_search
from ai_news.fetchers.last30days import fetch_last30days
from ai_news.fetchers.rss import fetch_rss
from ai_news.fetchers.telegram import fetch_telegram_public
from ai_news.fetchers.webpage import fetch_webpage
from ai_news.fetchers.wordpress import fetch_wordpress_rest
from ai_news.models import NewsItem, Source


def fetch_source(source: Source, defaults: dict) -> list[NewsItem]:
    if source.type == "rss":
        return fetch_rss(source, defaults)
    if source.type == "github_trending":
        return fetch_github_trending(source, defaults)
    if source.type == "hackernews_search":
        return fetch_hackernews_search(source, defaults)
    if source.type == "last30days_community":
        return fetch_last30days(source, defaults)
    if source.type == "webpage":
        return fetch_webpage(source, defaults)
    if source.type == "telegram_public":
        return fetch_telegram_public(source, defaults)
    if source.type == "wordpress_rest":
        return fetch_wordpress_rest(source, defaults)
    raise ValueError(f"Unsupported source type: {source.type}")
