from __future__ import annotations

from urllib.parse import urlencode, urlsplit, urlunsplit

from ai_news.http import resolve_request_policy, with_request_policy
from ai_news.models import NewsItem, Source, utcnow_iso
from ai_news.normalize import canonicalize_url, clean_text, detect_lang, parse_datetime, stable_id


def fetch_wordpress_rest(source: Source, defaults: dict) -> list[NewsItem]:
    limit = int(source.config.get("per_source_limit") or defaults.get("per_source_limit") or 30)
    request_policy = resolve_request_policy(defaults, source)
    api_url = with_query_params(source.url, {"per_page": str(min(limit, 100))})

    def load_json(client):
        response = client.get(api_url)
        response.raise_for_status()
        return response.json()

    data = with_request_policy(request_policy, load_json)
    if not isinstance(data, list):
        return []

    items: list[NewsItem] = []
    for entry in data[:limit]:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("link") or entry.get("guid", {}).get("rendered") or source.url)
        canonical = canonicalize_url(url)
        title = clean_text(rendered(entry.get("title")))
        excerpt = clean_text(rendered(entry.get("excerpt")) or rendered(entry.get("content")))
        published = parse_datetime(entry.get("date_gmt") or entry.get("date"))
        if not title:
            title = canonical
        items.append(
            NewsItem(
                id=stable_id(source.id, canonical),
                source_id=source.id,
                source_name=source.name,
                title=title,
                url=url,
                canonical_url=canonical,
                published_at=published,
                fetched_at=utcnow_iso(),
                raw_excerpt=excerpt[:300] if excerpt else None,
                content_text=excerpt[:2000] if excerpt else None,
                lang=detect_lang(f"{title} {excerpt}"),
                tags=list(source.tags),
                metadata={"wordpress_id": entry.get("id")},
            )
        )
    return items


def rendered(value: object) -> str:
    if isinstance(value, dict):
        return str(value.get("rendered") or "")
    return str(value or "")


def with_query_params(url: str, params: dict[str, str]) -> str:
    parts = urlsplit(url)
    query = urlencode(params)
    if parts.query:
        query = f"{parts.query}&{query}"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
