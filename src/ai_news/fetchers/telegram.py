from __future__ import annotations

from bs4 import BeautifulSoup

from ai_news.http import resolve_request_policy, with_request_policy
from ai_news.models import NewsItem, Source, utcnow_iso
from ai_news.normalize import canonicalize_url, clean_text, detect_lang, parse_datetime, stable_id


def fetch_telegram_public(source: Source, defaults: dict) -> list[NewsItem]:
    limit = int(source.config.get("per_source_limit") or defaults.get("per_source_limit") or 30)
    request_policy = resolve_request_policy(defaults, source)

    def load_html(client):
        response = client.get(source.url)
        response.raise_for_status()
        return response.text

    html = with_request_policy(request_policy, load_html)
    soup = BeautifulSoup(str(html), "html.parser")
    items: list[NewsItem] = []
    for message in soup.select(".tgme_widget_message")[:limit]:
        text_el = message.select_one(".tgme_widget_message_text")
        text = clean_text(text_el.get_text(" ", strip=True) if text_el else "")
        if not text:
            continue
        link_el = message.select_one(".tgme_widget_message_date a")
        href = link_el.get("href") if link_el else source.url
        canonical = canonicalize_url(href, source.url)
        time_el = message.select_one("time")
        published = parse_datetime(time_el.get("datetime") if time_el else None)
        title = text[:120]
        items.append(
            NewsItem(
                id=stable_id(source.id, canonical),
                source_id=source.id,
                source_name=source.name,
                title=title,
                url=canonical,
                canonical_url=canonical,
                published_at=published,
                fetched_at=utcnow_iso(),
                raw_excerpt=text[:300],
                content_text=text,
                lang=detect_lang(text),
                tags=list(source.tags),
                metadata={"readonly": True},
            )
        )
    return items
