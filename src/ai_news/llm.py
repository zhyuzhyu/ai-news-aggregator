from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass

import httpx
from openai import OpenAI

from .models import NewsItem


logger = logging.getLogger(__name__)


@dataclass(slots=True)
class SummaryResult:
    summary: str | None
    neutral_title: str | None
    importance: float | None
    tags: list[str]
    is_ai_related: bool | None


@dataclass(slots=True)
class EventDedupeResult:
    items: list[NewsItem]
    duplicate_groups: list[list[str]]


def llm_available() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


def create_openai_client(*, timeout_seconds: float | None = None) -> OpenAI:
    base_url = os.getenv("OPENAI_BASE_URL") or None
    configured_timeout = (
        float(os.getenv("OPENAI_TIMEOUT_SECONDS") or "35")
        if timeout_seconds is None
        else timeout_seconds
    )
    timeout = httpx.Timeout(configured_timeout)
    http_client = httpx.Client(timeout=timeout, trust_env=False)
    return OpenAI(api_key=os.getenv("OPENAI_API_KEY"), base_url=base_url, http_client=http_client)


def summarize_item(item: NewsItem) -> SummaryResult:
    model = os.getenv("OPENAI_MODEL") or "gpt-5.4"
    client = create_openai_client()
    payload = {
        "title": item.title,
        "source": item.source_name,
        "url": item.url,
        "published_at": item.published_at,
        "excerpt": item.raw_excerpt,
        "content": (item.content_text or "")[:1600],
        "tags": item.tags,
        "metadata": item.metadata,
    }
    prompt = (
        "You are summarizing AI and technology news for a Chinese reader. "
        "Return compact JSON only. If the item is not relevant to AI, developer tools, "
        "open-source software, chips, robotics, research, model releases, infrastructure, "
        "or tech business, set is_ai_related to false. "
        "Fields: neutral_title_zh, summary_zh, tags, importance, is_ai_related. "
        "importance is a number from 0 to 5. Use 5 only for frontier model launches, "
        "major industry shifts, critical vulnerabilities, or policy changes with broad impact; "
        "4 for consequential product, research, infrastructure, or business developments; "
        "3 for notable but specialized developments; 2 for incremental updates or ordinary "
        "projects; and 0-1 for mundane, weakly related, promotional, or low-signal items. "
        "Do not inflate an item merely because it is trending or mentions AI."
    )
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content or "{}"
    data = json.loads(content)
    tags = data.get("tags") or []
    if not isinstance(tags, list):
        tags = []
    importance = data.get("importance")
    try:
        importance_value = None if importance is None else float(importance)
    except (TypeError, ValueError):
        importance_value = None
    related = data.get("is_ai_related")
    if related is not None:
        related = bool(related)
    return SummaryResult(
        summary=data.get("summary_zh") or None,
        neutral_title=data.get("neutral_title_zh") or None,
        importance=importance_value,
        tags=[str(tag) for tag in tags[:8]],
        is_ai_related=related,
    )


def _event_entry(ref: str, item: NewsItem, previously_shown: bool) -> dict[str, object]:
    return {
        "ref": ref,
        "previously_shown": previously_shown,
        "published_at": item.published_at,
        "source": item.source_name,
        "title": (item.neutral_title or item.title)[:220],
        "original_title": item.title[:220],
        "summary": (item.summary or item.raw_excerpt or "")[:360],
    }


def apply_event_duplicate_groups(
    items: list[NewsItem],
    already_shown: list[NewsItem],
    duplicate_groups: list[list[str]],
) -> list[NewsItem]:
    history_refs = {f"H{index:03d}": item for index, item in enumerate(already_shown, start=1)}
    candidate_refs = {f"C{index:03d}": item for index, item in enumerate(items, start=1)}
    known_refs = set(history_refs) | set(candidate_refs)
    parents = {ref: ref for ref in known_refs}

    def find(ref: str) -> str:
        while parents[ref] != ref:
            parents[ref] = parents[parents[ref]]
            ref = parents[ref]
        return ref

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parents[right_root] = left_root

    for group in duplicate_groups:
        refs = [ref for ref in group if ref in known_refs]
        for ref in refs[1:]:
            union(refs[0], ref)

    components: dict[str, set[str]] = {}
    for ref in known_refs:
        components.setdefault(find(ref), set()).add(ref)

    duplicate_candidate_refs: set[str] = set()
    for refs in components.values():
        if len(refs) < 2:
            continue
        historical_refs = refs & set(history_refs)
        if historical_refs:
            duplicate_candidate_refs.update(refs & set(candidate_refs))
            continue
        ordered_candidates = sorted(refs & set(candidate_refs))
        duplicate_candidate_refs.update(ordered_candidates[1:])

    return [
        item
        for ref, item in candidate_refs.items()
        if ref not in duplicate_candidate_refs
    ]


def merge_event_duplicate_groups(duplicate_groups: list[list[str]]) -> list[list[str]]:
    parents: dict[str, str] = {}

    def find(ref: str) -> str:
        parents.setdefault(ref, ref)
        while parents[ref] != ref:
            parents[ref] = parents[parents[ref]]
            ref = parents[ref]
        return ref

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parents[right_root] = left_root

    for group in duplicate_groups:
        refs = list(dict.fromkeys(group))
        if len(refs) < 2:
            continue
        for ref in refs:
            find(ref)
        for ref in refs[1:]:
            union(refs[0], ref)

    components: dict[str, list[str]] = {}
    for ref in parents:
        components.setdefault(find(ref), []).append(ref)
    return [sorted(refs) for refs in components.values() if len(refs) >= 2]


EVENT_DEDUPE_PROMPT = (
    "You deduplicate a ranked AI news digest by concrete real-world event. "
    "Return compact JSON only with the field duplicate_groups. Each group is an object "
    "with item_refs (an array of refs) and reason. Group reports when they describe the "
    "same occurrence, even when headlines emphasize different actors, targets, victims, "
    "consequences, or use different wording. A previously_shown report and a new report "
    "must be grouped when they cover the same event. Do not group items that merely share "
    "a company, product, broad topic, recurring trend, or follow-up development. Independent "
    "analysis of the same launch or incident is still the same event unless it contains a "
    "materially new occurrence. Omit singleton groups. Use only the supplied refs."
)


def _parse_event_duplicate_response(content: str) -> dict[str, object] | None:
    text = content.strip()
    if not text:
        return None

    candidates = [text]
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            candidates.append("\n".join(lines[1:-1]).strip())

    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start : end + 1])

    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _request_event_duplicate_groups(
    client: OpenAI,
    model: str,
    entries: list[dict[str, object]],
) -> list[list[str]]:
    json_attempts = max(1, int(os.getenv("OPENAI_EVENT_DEDUPE_JSON_ATTEMPTS") or "2"))
    data: dict[str, object] | None = None
    for attempt in range(1, json_attempts + 1):
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": EVENT_DEDUPE_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps({"items": entries}, ensure_ascii=False),
                },
            ],
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content or ""
        data = _parse_event_duplicate_response(content)
        if data is not None:
            break
        logger.warning(
            "LLM event dedupe returned invalid JSON on attempt %d/%d",
            attempt,
            json_attempts,
        )
    if data is None:
        logger.warning("skipping event dedupe for this batch after invalid responses")
        return []
    raw_groups = data.get("duplicate_groups") or []
    if not isinstance(raw_groups, list):
        raise ValueError("LLM event dedupe returned a non-list duplicate_groups value")

    duplicate_groups: list[list[str]] = []
    for raw_group in raw_groups:
        if not isinstance(raw_group, dict):
            continue
        refs = raw_group.get("item_refs") or []
        if not isinstance(refs, list):
            continue
        normalized_refs = [str(ref) for ref in refs if isinstance(ref, str)]
        if len(normalized_refs) >= 2:
            duplicate_groups.append(normalized_refs)
    return duplicate_groups


def deduplicate_events(
    items: list[NewsItem],
    already_shown: list[NewsItem] | None = None,
) -> EventDedupeResult:
    history = already_shown or []
    if not items:
        return EventDedupeResult(items=[], duplicate_groups=[])

    model = os.getenv("OPENAI_MODEL") or "gpt-5.4"
    timeout_seconds = float(os.getenv("OPENAI_EVENT_DEDUPE_TIMEOUT_SECONDS") or "120")
    batch_size = max(1, int(os.getenv("OPENAI_EVENT_DEDUPE_BATCH_SIZE") or "30"))
    client = create_openai_client(timeout_seconds=timeout_seconds)
    history_entries = [
        _event_entry(f"H{index:03d}", item, True)
        for index, item in enumerate(history, start=1)
    ]
    candidate_entries = [
        _event_entry(f"C{index:03d}", item, False)
        for index, item in enumerate(items, start=1)
    ]
    candidate_batches = [
        candidate_entries[index : index + batch_size]
        for index in range(0, len(candidate_entries), batch_size)
    ]

    duplicate_groups: list[list[str]] = []
    for batch in candidate_batches:
        duplicate_groups.extend(
            _request_event_duplicate_groups(client, model, history_entries + batch)
        )
    for left_index, left_batch in enumerate(candidate_batches):
        for right_batch in candidate_batches[left_index + 1 :]:
            duplicate_groups.extend(
                _request_event_duplicate_groups(client, model, left_batch + right_batch)
            )

    duplicate_groups = merge_event_duplicate_groups(duplicate_groups)

    return EventDedupeResult(
        items=apply_event_duplicate_groups(items, history, duplicate_groups),
        duplicate_groups=duplicate_groups,
    )
