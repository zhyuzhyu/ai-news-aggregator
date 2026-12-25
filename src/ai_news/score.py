from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlparse

from dateutil import parser as date_parser

from .models import NewsItem, Source


MAX_BASE_SCORE = 5.0

OFFICIAL_HOSTS = {
    "anthropic.com",
    "deepseek.com",
    "openai.com",
    "zhipuai.cn",
}

OFFICIAL_SOURCE_IDS = {
    "anthropic-news",
    "deepseek-news",
    "openai-news",
    "zhipu-news",
}


def keyword_score(item: NewsItem, include: list[str], exclude: list[str]) -> float:
    text = f"{item.title}\n{item.raw_excerpt or ''}\n{item.content_text or ''}".lower()
    score = 0.0
    for word in include:
        if word in text:
            score += 0.25
    for word in exclude:
        if word in text:
            score -= 2.0
    return min(score, 3.0)


def recency_score(item: NewsItem) -> float:
    raw = item.published_at or item.fetched_at
    try:
        published = date_parser.parse(raw)
    except (TypeError, ValueError):
        return 0.0
    if not published.tzinfo:
        published = published.replace(tzinfo=timezone.utc)
    age_hours = max((datetime.now(timezone.utc) - published.astimezone(timezone.utc)).total_seconds() / 3600, 0)
    if age_hours <= 6:
        return 2.0
    if age_hours <= 24:
        return 1.0
    if age_hours <= 72:
        return 0.4
    return 0.0


def external_signal_score(item: NewsItem) -> float:
    metadata = item.metadata
    score = 0.0
    stars = metadata.get("stars_today") or metadata.get("stars")
    points = metadata.get("points")
    comments = metadata.get("comments")
    upvotes = metadata.get("upvotes")
    likes = metadata.get("likes")
    views = metadata.get("views")
    community_relevance = metadata.get("last30days_relevance")
    if isinstance(stars, int):
        score += min(stars / 100, 2.0)
    if isinstance(points, int):
        score += min(points / 200, 1.5)
    if isinstance(comments, int):
        score += min(comments / 100, 1.0)
    if isinstance(upvotes, int):
        score += min(upvotes / 250, 1.5)
    if isinstance(likes, int):
        score += min(likes / 500, 1.0)
    if isinstance(views, int):
        score += min(views / 25000, 1.0)
    if isinstance(community_relevance, (int, float)):
        score += max(0.0, min(float(community_relevance), 1.0))
    return score


def score_item(item: NewsItem, source: Source, include: list[str], exclude: list[str]) -> NewsItem:
    item.metadata = dict(item.metadata)
    item.metadata["source_priority"] = source.priority
    item.metadata["verify_article_content"] = bool(source.config.get("verify_article_content", False))
    item.score = source.weight + recency_score(item) + external_signal_score(item) + keyword_score(item, include, exclude)
    return item


def _host_matches(host: str, domains: set[str]) -> bool:
    normalized = host.lower().split(":", 1)[0]
    return any(normalized == domain or normalized.endswith(f".{domain}") for domain in domains)


def source_priority(item: NewsItem) -> int:
    configured = item.metadata.get("source_priority")
    try:
        if configured is not None:
            return max(1, min(int(configured), 4))
    except (TypeError, ValueError):
        pass
    if item.source_id in OFFICIAL_SOURCE_IDS or _host_matches(urlparse(item.url).netloc, OFFICIAL_HOSTS):
        return 1
    if item.source_id.startswith("hn-"):
        return 2
    if item.source_id.startswith("github-trending"):
        return 3
    return 4


def ranking_score(item: NewsItem) -> float:
    importance = max(0.0, min(float(item.importance or 0), 5.0))
    base_score = max(0.0, min(float(item.score), MAX_BASE_SCORE))
    return importance + base_score


def daily_rank_key(item: NewsItem) -> tuple:
    importance = max(0.0, min(float(item.importance or 0), 5.0))
    return (
        importance,
        ranking_score(item),
        -source_priority(item),
        float(item.score),
        item.published_at or item.fetched_at,
    )
