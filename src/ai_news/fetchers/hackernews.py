from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ai_news.http import resolve_request_policy, with_request_policy
from ai_news.models import NewsItem, Source, utcnow_iso
from ai_news.normalize import canonicalize_url, clean_text, detect_lang, parse_datetime, stable_id


DEFAULT_QUERIES = [
    "Kimi",
    "Moonshot",
    "Qwen",
    "DeepSeek",
    "GLM",
    "MiniMax",
    "Mistral",
    "Llama",
    "Gemini",
    "Claude",
    "OpenAI",
]


def fetch_hackernews_search(source: Source, defaults: dict) -> list[NewsItem]:
    request_policy = resolve_request_policy(defaults, source)
    queries = [str(query) for query in source.config.get("queries", DEFAULT_QUERIES)]
    lookback_days = int(source.config.get("search_lookback_days") or 7)
    per_query_limit = int(source.config.get("per_query_limit") or 30)
    limit = int(source.config.get("per_source_limit") or defaults.get("per_source_limit") or 30)
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=lookback_days)).timestamp())
    hits_by_id: dict[str, dict] = {}

    for query in queries:
        def load(client, search_query=query):
            response = client.get(
                source.url,
                params={
                    "query": search_query,
                    "tags": "story",
                    "numericFilters": f"created_at_i>{cutoff}",
                    "hitsPerPage": per_query_limit,
                },
            )
            response.raise_for_status()
            return response.json()

        payload = with_request_policy(request_policy, load)
        for hit in payload.get("hits", []):
            object_id = str(hit.get("objectID") or "")
            title = clean_text(hit.get("title") or "")
            if object_id and title:
                hits_by_id[object_id] = hit

    hits = sorted(
        hits_by_id.values(),
        key=lambda hit: (
            int(hit.get("points") or 0),
            int(hit.get("num_comments") or 0),
            int(hit.get("created_at_i") or 0),
        ),
        reverse=True,
    )[:limit]

    items: list[NewsItem] = []
    for hit in hits:
        object_id = str(hit["objectID"])
        discussion_url = f"https://news.ycombinator.com/item?id={object_id}"
        url = str(hit.get("url") or discussion_url)
        canonical = canonicalize_url(url)
        title = clean_text(hit.get("title") or canonical)
        points = int(hit.get("points") or 0)
        comments = int(hit.get("num_comments") or 0)
        items.append(
            NewsItem(
                id=stable_id(source.id, canonical),
                source_id=source.id,
                source_name=source.name,
                title=title,
                url=url,
                canonical_url=canonical,
                published_at=parse_datetime(hit.get("created_at")),
                fetched_at=utcnow_iso(),
                raw_excerpt=f"Hacker News: {points} points, {comments} comments",
                content_text=None,
                lang=detect_lang(title),
                tags=list(source.tags),
                metadata={
                    "hn_object_id": object_id,
                    "discussion_url": discussion_url,
                    "points": points,
                    "comments": comments,
                    "author": hit.get("author"),
                },
            )
        )
    return items
