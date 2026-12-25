from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

import trafilatura
from bs4 import BeautifulSoup

from ai_news.http import resolve_request_policy, with_request_policy
from ai_news.models import NewsItem, Source, utcnow_iso
from ai_news.normalize import canonicalize_url, clean_text, detect_lang, parse_datetime, stable_id


DATE_PATTERNS = [
    re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},\s+\d{4}\b", re.IGNORECASE),
    re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b"),
    re.compile(r"\b\d{4}年\d{1,2}月\d{1,2}日\b"),
]

PUBLISHED_META_KEYS = {
    "article:published_time",
    "date",
    "datepublished",
    "dc.date",
    "publish-date",
    "published_time",
}


def allowed_link(href: str, base_url: str) -> bool:
    if not href or href.startswith("#") or href.startswith("mailto:"):
        return False
    absolute = urljoin(base_url, href)
    parsed_base = urlparse(base_url)
    parsed = urlparse(absolute)
    return parsed.scheme in {"http", "https"} and parsed.netloc == parsed_base.netloc


def extract_meta_date(soup: BeautifulSoup) -> str | None:
    for meta in soup.find_all("meta"):
        key = str(meta.get("property") or meta.get("name") or meta.get("itemprop") or "").lower()
        if key in PUBLISHED_META_KEYS and meta.get("content"):
            parsed = parse_datetime(meta.get("content"))
            if parsed:
                return parsed
    for time_el in soup.find_all("time"):
        parsed = parse_datetime(time_el.get("datetime") or time_el.get_text(" ", strip=True))
        if parsed:
            return parsed
    return None


def extract_article(client, url: str) -> tuple[str | None, str | None]:
    try:
        response = client.get(url)
        response.raise_for_status()
    except Exception:
        return None, None
    extracted = trafilatura.extract(response.text, include_comments=False, include_tables=False)
    content = clean_text(extracted) if extracted else None
    soup = BeautifulSoup(response.text, "html.parser")
    main = soup.find("main") or soup.find("article") or soup.body
    visible_text = clean_text(main.get_text(" ", strip=True) if main else "")[:10000]
    published = (
        extract_meta_date(soup)
        or extract_date_from_text(content[:500] if content else "")
        or extract_date_from_text(visible_text)
    )
    return content, published


def extract_article_text(client, url: str) -> str | None:
    content, _published = extract_article(client, url)
    return content


def extract_date_from_text(text: str) -> str | None:
    normalized = clean_text(text)
    for pattern in DATE_PATTERNS:
        match = pattern.search(normalized)
        if match:
            return parse_datetime(match.group(0))
    return None


def clean_title_without_date(text: str) -> str:
    title = clean_text(text)
    for pattern in DATE_PATTERNS:
        title = pattern.sub("", title)
    title = re.sub(r"\b(Announcements|News|Product|Research|Case Study)\b", "", title, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", title).strip(" -·|")


def fetch_webpage(source: Source, defaults: dict) -> list[NewsItem]:
    limit = int(source.config.get("per_source_limit") or defaults.get("per_source_limit") or 30)
    request_policy = resolve_request_policy(defaults, source)
    selector = source.selectors.get("item") or "a"
    title_selector = source.selectors.get("title")
    date_selector = source.selectors.get("date")
    excerpt_selector = source.selectors.get("excerpt")
    fetch_content = bool(source.config.get("fetch_content", defaults.get("fetch_content", False)))

    def collect(client):
        response = client.get(source.url)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        seen: set[str] = set()
        items: list[NewsItem] = []
        for link in soup.select(selector):
            href = link.get("href")
            if not href or not allowed_link(href, source.url):
                continue
            url = urljoin(source.url, href)
            canonical = canonicalize_url(url)
            if canonical in seen:
                continue
            raw_link_text = clean_text(link.get_text(" ", strip=True))
            title_el = link.select_one(title_selector) if title_selector else None
            raw_title = clean_text(title_el.get_text(" ", strip=True)) if title_el else raw_link_text
            date_el = link.select_one(date_selector) if date_selector else None
            date_text = clean_text(date_el.get_text(" ", strip=True)) if date_el else raw_link_text
            published = extract_date_from_text(date_text)
            title = clean_title_without_date(raw_title)
            if not title or len(title) < 4:
                continue
            seen.add(canonical)
            excerpt_el = link.select_one(excerpt_selector) if excerpt_selector else None
            excerpt = clean_text(excerpt_el.get_text(" ", strip=True)) if excerpt_el else None
            content = None
            if fetch_content:
                content, article_published = extract_article(client, canonical)
                excerpt = excerpt or (content[:300] if content else None)
                published = published or article_published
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
                    raw_excerpt=excerpt,
                    content_text=content,
                    lang=detect_lang(f"{title} {excerpt or ''}"),
                    tags=list(source.tags),
                    metadata={},
                )
            )
            if len(items) >= limit:
                break
        return items

    return with_request_policy(request_policy, collect)
