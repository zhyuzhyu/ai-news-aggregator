from __future__ import annotations

from datetime import datetime, timezone

from dateutil import parser as date_parser

from .models import NewsItem, Source


MAX_BASE_SCORE = 5.0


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
    item.score = source.weight + recency_score(item) + external_signal_score(item) + keyword_score(item, include, exclude)
    return item


def ranking_score(item: NewsItem) -> float:
    importance = max(0.0, min(float(item.importance or 0), 5.0))
    base_score = max(0.0, min(float(item.score), MAX_BASE_SCORE))
    return importance + base_score
