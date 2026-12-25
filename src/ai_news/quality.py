from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
import trafilatura
from bs4 import BeautifulSoup

from .http import RequestPolicy, with_request_policy
from .models import NewsItem
from .normalize import clean_text
from .score import source_priority


MIN_ARTICLE_CHARS = 240
GITHUB_README_MAX_CHARS = 12000
GITHUB_RESERVED_OWNERS = {
    "about", "collections", "features", "marketplace", "notifications", "pricing",
    "search", "settings", "sponsors", "topics", "trending",
}
LOW_SIGNAL_MARKERS = (
    "access denied",
    "enable javascript",
    "log in to continue",
    "security verification",
    "sign in to continue",
    "subscribe to continue",
    "subscription required",
    "请登录后",
    "订阅后继续",
    "验证码",
)
NON_ARTICLE_SUFFIXES = (".pdf", ".png", ".jpg", ".jpeg", ".gif", ".mp4", ".mp3")
ACCESS_BLOCKED_STATUSES = {401, 402, 403, 407, 429}


@dataclass(frozen=True, slots=True)
class ContentReview:
    allowed: bool
    reason: str
    content_text: str | None = None
    status_code: int | None = None


def should_verify_content(item: NewsItem) -> bool:
    if item.metadata.get("content_status") == "accepted":
        return False
    if item.content_text and len(item.content_text) >= MIN_ARTICLE_CHARS:
        return False
    if source_priority(item) == 1:
        return False
    if urlparse(item.url).netloc.lower().endswith("github.com"):
        return False
    configured = item.metadata.get("verify_article_content")
    if configured is not None:
        return bool(configured)
    return item.source_id.startswith("hn-")


def github_repo_slug(item: NewsItem) -> str | None:
    parsed = urlparse(item.url)
    hostname = (parsed.hostname or "").lower()
    if hostname not in {"github.com", "www.github.com"}:
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) != 2 or parts[0].lower() in GITHUB_RESERVED_OWNERS:
        return None
    repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
    return f"{parts[0]}/{repo}"


def should_fetch_github_readme(item: NewsItem) -> bool:
    return bool(github_repo_slug(item)) and item.metadata.get("content_status") != "accepted"


def extract_github_readme(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    article = soup.select_one("article.markdown-body")
    if article is None:
        return ""
    return clean_text(article.get_text(" ", strip=True))


def review_github_repository(item: NewsItem) -> ContentReview:
    slug = github_repo_slug(item)
    if not slug:
        return ContentReview(True, "not_required")

    def load(client: httpx.Client) -> ContentReview:
        response = client.get(f"https://github.com/{slug}")
        response.raise_for_status()
        readme = extract_github_readme(response.text)
        if readme:
            return ContentReview(
                True,
                "github_readme",
                content_text=readme[:GITHUB_README_MAX_CHARS],
                status_code=response.status_code,
            )
        return ContentReview(True, "github_readme_missing", status_code=response.status_code)

    policy = RequestPolicy(timeout_seconds=12, fallback_delay_seconds=1)
    result: ContentReview
    try:
        result = with_request_policy(policy, load)
    except httpx.HTTPStatusError as exc:
        return ContentReview(
            True,
            f"github_readme_http_{exc.response.status_code}",
            status_code=exc.response.status_code,
        )
    except Exception as exc:
        return ContentReview(True, f"github_readme_error:{type(exc).__name__}")
    return result


def classify_article_response(status_code: int, content_type: str, body: str) -> ContentReview:
    if status_code in ACCESS_BLOCKED_STATUSES:
        return ContentReview(True, "access_blocked", status_code=status_code)
    if status_code >= 400:
        return ContentReview(False, f"http_{status_code}", status_code=status_code)
    normalized_type = content_type.lower()
    if normalized_type and "html" not in normalized_type and "xml" not in normalized_type:
        return ContentReview(True, "non_html_resource", status_code=status_code)
    extracted = clean_text(trafilatura.extract(body, include_comments=False, include_tables=False) or "")
    if len(extracted) >= MIN_ARTICLE_CHARS:
        return ContentReview(True, "substantive", content_text=extracted, status_code=status_code)
    lowered = body.lower()
    marker = next((value for value in LOW_SIGNAL_MARKERS if value in lowered), None)
    if marker:
        return ContentReview(False, f"low_signal:{marker}", status_code=status_code)
    return ContentReview(False, "insufficient_content", content_text=extracted or None, status_code=status_code)


def community_signal(item: NewsItem) -> tuple[int, int]:
    points = item.metadata.get("points")
    comments = item.metadata.get("comments")

    def as_int(value: object) -> int:
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0

    excerpt = clean_text(item.raw_excerpt)
    point_match = re.search(r"Points:\s*(\d+)", excerpt, re.IGNORECASE)
    comment_match = re.search(r"#\s*Comments:\s*(\d+)", excerpt, re.IGNORECASE)
    return (
        as_int(points) if points is not None else int(point_match.group(1)) if point_match else 0,
        as_int(comments) if comments is not None else int(comment_match.group(1)) if comment_match else 0,
    )


def headline_only_low_signal(item: NewsItem, result: ContentReview) -> bool:
    if result.content_text:
        return False
    if not item.source_id.startswith("hn-"):
        return False
    points, comments = community_signal(item)
    return points < 5 and comments < 2


def review_article_content(item: NewsItem) -> ContentReview:
    if not should_verify_content(item):
        return ContentReview(True, "not_required")
    if urlparse(item.url).path.lower().endswith(NON_ARTICLE_SUFFIXES):
        return ContentReview(True, "non_html_resource")

    def load(client: httpx.Client) -> ContentReview:
        response = client.get(item.url)
        return classify_article_response(
            response.status_code,
            response.headers.get("content-type", ""),
            response.text,
        )

    policy = RequestPolicy(timeout_seconds=10, fallback_delay_seconds=1)
    result: ContentReview
    try:
        result = with_request_policy(policy, load)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in ACCESS_BLOCKED_STATUSES:
            result = ContentReview(True, "access_blocked", status_code=exc.response.status_code)
        else:
            return ContentReview(False, f"http_{exc.response.status_code}", status_code=exc.response.status_code)
    except Exception as exc:
        return ContentReview(False, f"fetch_error:{type(exc).__name__}")
    if result.allowed and headline_only_low_signal(item, result):
        return ContentReview(False, "headline_only_low_signal", result.content_text, result.status_code)
    return result
