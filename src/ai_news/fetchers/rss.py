from __future__ import annotations

import time
from urllib.parse import urlparse

import feedparser

from ai_news.http import resolve_request_policy, with_request_policy
from ai_news.models import NewsItem, Source, utcnow_iso
from ai_news.normalize import canonicalize_url, clean_text, detect_lang, parse_datetime, stable_id


def hacker_news_discussion_url(source: Source, entry) -> str | None:
    if not source.id.startswith("hn-"):
        return None
    for value in (entry.get("comments"), entry.get("id")):
        if not value:
            continue
        parsed = urlparse(str(value))
        if parsed.scheme in {"http", "https"} and parsed.netloc == "news.ycombinator.com":
            return str(value)
    return None


def fetch_rss(source: Source, defaults: dict) -> list[NewsItem]:
    request_policy = resolve_request_policy(defaults, source)
    configured_urls = source.config.get("urls")
    urls = (
        [str(url) for url in configured_urls]
        if isinstance(configured_urls, list) and configured_urls
        else [source.url]
    )

    def load_feed(client, url: str):
        response = client.get(url)
        response.raise_for_status()
        return response.content

    entries = []
    errors: list[tuple[str, Exception]] = []
    for index, url in enumerate(urls):
        if index and request_policy.request_interval_seconds > 0:
            time.sleep(request_policy.request_interval_seconds)
        try:
            payload = with_request_policy(
                request_policy,
                lambda client, feed_url=url: load_feed(client, feed_url),
            )
            entries.extend(feedparser.parse(payload).entries)
        except Exception as exc:
            errors.append((url, exc))
            if len(urls) == 1:
                raise
            print(
                f"failed {source.id} feed {url}: {type(exc).__name__}: {exc}",
                flush=True,
            )
    if not entries and errors:
        failed_urls = ", ".join(url for url, _ in errors)
        raise RuntimeError(f"all configured feeds failed: {failed_urls}")

    limit = int(source.config.get("per_source_limit") or defaults.get("per_source_limit") or 30)
    items: list[NewsItem] = []
    seen_urls: set[str] = set()
    for entry in entries:
        url = entry.get("link") or source.url
        canonical = canonicalize_url(url)
        if canonical in seen_urls:
            continue
        seen_urls.add(canonical)
        title = clean_text(entry.get("title") or canonical)
        excerpt = clean_text(entry.get("summary") or entry.get("description") or "")
        published = parse_datetime(entry.get("published") or entry.get("updated"))
        discussion_url = hacker_news_discussion_url(source, entry)
        text_for_lang = f"{title} {excerpt}"
        metadata = {"feed_id": entry.get("id")}
        if discussion_url:
            metadata["discussion_url"] = discussion_url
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
                raw_excerpt=excerpt or None,
                content_text=None,
                lang=detect_lang(text_for_lang),
                tags=list(source.tags),
                metadata=metadata,
            )
        )
    items.sort(key=lambda item: item.published_at or item.fetched_at, reverse=True)
    return items[:limit]
