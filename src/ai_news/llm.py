from __future__ import annotations

import json
import os
from dataclasses import dataclass

import httpx
from openai import OpenAI

from .models import NewsItem


SUMMARY_PROMPT_VERSION = 2


@dataclass(slots=True)
class SummaryResult:
    summary: str | None
    neutral_title: str | None
    importance: float | None
    tags: list[str]
    is_ai_related: bool | None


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


def _parse_summary_response(content: str) -> dict[str, object] | None:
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
    for candidate in dict.fromkeys(candidates):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _summary_result_from_data(data: dict[str, object]) -> SummaryResult:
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


def _summary_completion(
    client: OpenAI,
    model: str,
    prompt: str,
    payload: dict[str, object],
) -> tuple[dict[str, object] | None, bool]:
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        response_format={"type": "json_object"},
    )
    choice = response.choices[0]
    if choice.finish_reason == "content_filter":
        return None, True
    return _parse_summary_response(choice.message.content or ""), False


def summarize_item(item: NewsItem) -> SummaryResult:
    model = os.getenv("OPENAI_MODEL") or "gpt-5.4"
    client = create_openai_client()
    payload = {
        "title": item.title,
        "source": item.source_name,
        "url": item.url,
        "published_at": item.published_at,
        "excerpt": item.raw_excerpt,
        "content": (item.content_text or "")[:6000],
        "tags": item.tags,
        "metadata": item.metadata,
    }
    prompt = (
        "You are summarizing AI and technology news for a Chinese reader. "
        "Return compact JSON only. If the item is not relevant to AI, developer tools, "
        "open-source software, chips, robotics, research, model releases, infrastructure, "
        "or tech business, set is_ai_related to false. Reject promotional landing pages, "
        "sales pages, subscription or login walls, security-verification pages, and items "
        "whose available evidence is only a headline without a concrete development. "
        "Fields: neutral_title_zh, summary_zh, tags, importance, is_ai_related. "
        "Write summary_zh as 2-4 complete Chinese sentences, usually 120-220 Chinese "
        "characters: state what happened, identify the key actors or numbers, and explain "
        "why it matters. Do not merely paraphrase the title and do not invent details. "
        "importance is a number from 0 to 5. Use 5 only for frontier model launches, "
        "major industry shifts, critical vulnerabilities, or policy changes with broad impact; "
        "4 for consequential product, research, infrastructure, or business developments; "
        "3 for notable but specialized developments; 2 for incremental updates or ordinary "
        "projects; and 0-1 for mundane, weakly related, promotional, or low-signal items. "
        "Do not inflate an item merely because it is trending or mentions AI."
    )
    attempts = max(1, int(os.getenv("OPENAI_SUMMARY_JSON_ATTEMPTS") or "2"))
    data: dict[str, object] | None = None
    content_filtered = False
    for _attempt in range(attempts):
        data, content_filtered = _summary_completion(client, model, prompt, payload)
        if data is not None:
            break
        if content_filtered:
            break
    if content_filtered:
        safe_payload = {
            **payload,
            "content": None,
            "excerpt": None,
        }
        safe_prompt = (
            prompt
            + " The source body was withheld by a safety filter. Summarize only the safe metadata "
            "and title. Do not reconstruct, quote, or infer any operational harmful instructions."
        )
        data, filtered_again = _summary_completion(client, model, safe_prompt, safe_payload)
        if filtered_again or data is None:
            return SummaryResult(
                summary="未生成摘要：来源内容触发了模型安全过滤。",
                neutral_title="内容触发安全过滤，已跳过该条",
                importance=0.0,
                tags=["content_filtered"],
                is_ai_related=False,
            )
    if data is None:
        raise ValueError(f"LLM summary returned invalid JSON after {attempts} attempt(s)")
    return _summary_result_from_data(data)
