from __future__ import annotations

import os
import re
from dataclasses import replace

from bs4 import BeautifulSoup

from ai_news.http import RequestPolicy, resolve_request_policy, with_request_policy
from ai_news.models import NewsItem, Source, utcnow_iso
from ai_news.normalize import canonicalize_url, clean_text, detect_lang, stable_id


def parse_int(value: str | None) -> int | None:
    if not value:
        return None
    text = value.replace(",", "").strip()
    match = re.search(r"\d+", text)
    if not match:
        return None
    return int(match.group(0))


def fetch_github_trending(source: Source, defaults: dict) -> list[NewsItem]:
    limit = int(source.config.get("per_source_limit") or defaults.get("per_source_limit") or 30)
    request_policy = resolve_request_policy(defaults, source)

    def load_html(client):
        response = client.get(source.url)
        response.raise_for_status()
        return response.text

    html = with_request_policy(request_policy, load_html)
    soup = BeautifulSoup(str(html), "html.parser")
    items: list[NewsItem] = []
    for article in soup.select("article.Box-row")[:limit]:
        title_link = article.select_one("h2 a")
        if not title_link:
            continue
        href = title_link.get("href") or ""
        repo_url = canonicalize_url(href, "https://github.com")
        repo_name = clean_text(title_link.get_text(" ", strip=True)).replace(" / ", "/").replace(" ", "")
        description_el = article.select_one("p")
        description = clean_text(description_el.get_text(" ", strip=True) if description_el else "")
        language_el = article.select_one("[itemprop='programmingLanguage']")
        language = clean_text(language_el.get_text(" ", strip=True) if language_el else "")
        stars_link = article.select_one("a[href$='/stargazers']")
        forks_link = article.select_one("a[href$='/forks']")
        stars_today_el = article.select_one("span.d-inline-block.float-sm-right")
        stars = parse_int(stars_link.get_text(" ", strip=True) if stars_link else None)
        forks = parse_int(forks_link.get_text(" ", strip=True) if forks_link else None)
        stars_today = parse_int(stars_today_el.get_text(" ", strip=True) if stars_today_el else None)
        title = repo_name
        if description:
            title = f"{repo_name}: {description[:120]}"
        metadata = {
            "repo": repo_name,
            "language": language or None,
            "stars": stars,
            "forks": forks,
            "stars_today": stars_today,
            "time_kind": "trending_observed",
        }
        metadata.update(fetch_repo_metadata(repo_name, request_policy))
        items.append(
            NewsItem(
                id=stable_id(source.id, repo_url),
                source_id=source.id,
                source_name=source.name,
                title=title,
                url=repo_url,
                canonical_url=repo_url,
                published_at=None,
                fetched_at=utcnow_iso(),
                raw_excerpt=description or None,
                content_text=description or None,
                lang=detect_lang(f"{title} {description}"),
                tags=list(source.tags),
                metadata=metadata,
            )
        )
    return items


def fetch_repo_metadata(repo_name: str, request_policy: RequestPolicy) -> dict:
    token = os.getenv("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    def load_json(client):
        response = client.get(f"https://api.github.com/repos/{repo_name}", headers=headers)
        response.raise_for_status()
        data = response.json()
        return {
            "created_at": data.get("created_at"),
            "pushed_at": data.get("pushed_at"),
            "updated_at": data.get("updated_at"),
            "visibility": data.get("visibility"),
            "private": data.get("private"),
            "open_issues": data.get("open_issues_count"),
        }

    try:
        metadata_policy = replace(
            request_policy,
            timeout_seconds=min(request_policy.timeout_seconds, 8),
        )
        result = with_request_policy(metadata_policy, load_json)
    except Exception:
        return {}
    return result if isinstance(result, dict) else {}
