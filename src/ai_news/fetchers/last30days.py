from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from ai_news.config import PROJECT_ROOT, data_dir
from ai_news.models import NewsItem, Source, utcnow_iso
from ai_news.normalize import canonicalize_url, clean_text, detect_lang, parse_datetime, stable_id


DEFAULT_SOURCES = ["reddit", "digg", "techmeme"]
DEFAULT_QUERIES = [
    {
        "label": "model-releases",
        "search_query": "AI model launches OpenAI Anthropic Gemini Llama Mistral",
        "ranking_query": "important AI model launches and major model updates",
        "sources": DEFAULT_SOURCES,
        "weight": 1.3,
    },
    {
        "label": "china-models",
        "search_query": "Kimi Moonshot Qwen DeepSeek GLM MiniMax AI model",
        "ranking_query": "important Chinese AI model launches and community discussion",
        "sources": DEFAULT_SOURCES,
        "weight": 1.3,
    },
    {
        "label": "agents-tools",
        "search_query": "AI coding agents developer tools open source",
        "ranking_query": "important AI agents, coding tools, and open-source developer releases",
        "sources": DEFAULT_SOURCES,
        "weight": 1.0,
    },
    {
        "label": "industry-policy",
        "search_query": "AI industry policy security chips infrastructure",
        "ranking_query": "major AI policy, security, chips, infrastructure, and business developments",
        "sources": ["reddit", "digg", "techmeme"],
        "weight": 1.0,
    },
]


def fetch_last30days(source: Source, defaults: dict) -> list[NewsItem]:
    script = resolve_last30days_script(source)
    if not script:
        raise RuntimeError(
            "last30days engine is not installed; run scripts/setup_last30days.sh"
        )

    lookback_days = int(
        source.config.get("lookback_days")
        or os.getenv("NEWS_LOOKBACK_DAYS")
        or defaults.get("lookback_days")
        or 3
    )
    limit = int(
        source.config.get("per_source_limit")
        or defaults.get("per_source_limit")
        or 30
    )
    sources = [str(item) for item in source.config.get("sources", DEFAULT_SOURCES)]
    queries = normalize_queries(source.config.get("queries", DEFAULT_QUERIES), sources)
    plan = {
        "intent": "breaking_news",
        "freshness_mode": "strict",
        "cluster_mode": "story",
        "raw_topic": "AI industry news",
        "source_weights": {
            "reddit": 1.2,
            "digg": 1.2,
            "techmeme": 1.2,
        },
        "subqueries": queries,
        "notes": ["daily-ai-news", "exclude-arxiv"],
    }

    runtime_dir = data_dir() / "last30days"
    cache_dir = runtime_dir / "cache"
    config_dir = runtime_dir / "config"
    cache_dir.mkdir(parents=True, exist_ok=True)
    config_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(
        prefix="results-",
        suffix=".json",
        dir=cache_dir,
        delete=False,
    ) as handle:
        output_path = Path(handle.name)

    command = [
        sys.executable,
        str(script),
        "AI industry news",
        "--days",
        str(lookback_days),
        "--search",
        ",".join(sources),
        "--emit=json",
        "--json-profile=agent",
        "--output",
        str(output_path),
        "--no-browser-cookies",
        "--max-results",
        str(limit),
        "--max-per-source",
        str(max(limit // max(len(sources), 1), 8)),
        "--plan",
        json.dumps(plan, ensure_ascii=False),
    ]
    env = os.environ.copy()
    env["LAST30DAYS_CONFIG_DIR"] = str(config_dir)
    env["LAST30DAYS_MEMORY_DIR"] = str(runtime_dir / "memory")
    env["LAST30DAYS_REASONING_PROVIDER"] = "auto"
    env["NO_COLOR"] = "1"
    for key in (
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_MODEL",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_GENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "XAI_API_KEY",
    ):
        env.pop(key, None)
    local_bin = runtime_dir / "runtime-home" / ".local" / "bin"
    env["PATH"] = os.pathsep.join([str(local_bin), env.get("PATH", "")])
    proxy = os.getenv("NEWS_PROXY_URL")
    if proxy:
        env.setdefault("HTTP_PROXY", proxy)
        env.setdefault("HTTPS_PROXY", proxy)

    try:
        completed = subprocess.run(
            command,
            cwd=script.parents[3],
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=int(source.config.get("timeout_seconds") or 240),
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()[-1200:]
            raise RuntimeError(
                f"last30days exited with {completed.returncode}: {detail}"
            )
        payload = json.loads(output_path.read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"last30days timed out after {exc.timeout}s") from exc
    finally:
        output_path.unlink(missing_ok=True)

    return parse_last30days_results(payload, source, limit)


def resolve_last30days_script(source: Source) -> Path | None:
    configured = source.config.get("skill_dir") or os.getenv("LAST30DAYS_SKILL_DIR")
    candidates = [
        Path(str(configured)).expanduser() if configured else None,
        PROJECT_ROOT / "vendor" / "last30days-skill" / "skills" / "last30days",
        Path.home() / ".codex" / "skills" / "last30days",
        Path.home() / ".agents" / "skills" / "last30days",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        script = candidate / "scripts" / "last30days.py"
        if script.is_file():
            return script
    return None


def normalize_queries(raw_queries: Any, default_sources: list[str]) -> list[dict[str, Any]]:
    queries: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_queries or []):
        if isinstance(raw, str):
            query = raw.strip()
            if not query:
                continue
            queries.append(
                {
                    "label": f"query-{index + 1}",
                    "search_query": query,
                    "ranking_query": query,
                    "sources": list(default_sources),
                    "weight": 1.0,
                }
            )
            continue
        if not isinstance(raw, dict):
            continue
        search_query = str(raw.get("search_query") or "").strip()
        if not search_query:
            continue
        queries.append(
            {
                "label": str(raw.get("label") or f"query-{index + 1}"),
                "search_query": search_query,
                "ranking_query": str(raw.get("ranking_query") or search_query),
                "sources": [str(item) for item in raw.get("sources", default_sources)],
                "weight": float(raw.get("weight") or 1.0),
            }
        )
    if not queries:
        raise ValueError("last30days source requires at least one valid query")
    return queries


def parse_last30days_results(
    payload: dict[str, Any],
    source: Source,
    limit: int,
) -> list[NewsItem]:
    results = payload.get("results") or []
    if not isinstance(results, list):
        raise ValueError("last30days JSON output does not contain a results list")

    best_by_url: dict[str, NewsItem] = {}
    for raw in results:
        if not isinstance(raw, dict):
            continue
        url = str(raw.get("url") or "").strip()
        title = clean_text(str(raw.get("title") or ""))
        if not url or not title:
            continue
        canonical = canonicalize_url(url)
        origin = str(raw.get("source") or "community").strip().lower()
        engagement = raw.get("engagement") if isinstance(raw.get("engagement"), dict) else {}
        relevance = clamp_float(raw.get("relevance_score"), 0.0, 1.0)
        summary = clean_text(str(raw.get("summary") or ""))
        metadata = {
            "last30days_candidate_id": raw.get("candidate_id"),
            "last30days_cluster": raw.get("cluster"),
            "last30days_relevance": relevance,
            "last30days_source": origin,
            "engagement": engagement,
            "source_status": payload.get("source_status") or {},
        }
        normalized_engagement = normalize_engagement(origin, engagement)
        metadata["engagement"] = normalized_engagement
        for key in ("points", "comments", "stars", "upvotes", "likes", "views"):
            value = normalized_engagement.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                metadata[key] = int(value)

        if not passes_quality_floor(origin, title, relevance, normalized_engagement, url):
            continue

        item = NewsItem(
            id=stable_id(f"{source.id}-{origin}", canonical),
            source_id=f"{source.id}-{origin}",
            source_name=f"{source.name} · {origin.title()}",
            title=title,
            url=url,
            canonical_url=canonical,
            published_at=parse_datetime(raw.get("published_at")),
            fetched_at=utcnow_iso(),
            raw_excerpt=summary or None,
            content_text=None,
            lang=detect_lang(title),
            tags=[*source.tags, origin],
            metadata=metadata,
        )
        existing = best_by_url.get(canonical)
        if not existing or relevance > float(
            existing.metadata.get("last30days_relevance") or 0
        ):
            best_by_url[canonical] = item

    items = list(best_by_url.values())
    items.sort(
        key=lambda item: (
            float(item.metadata.get("last30days_relevance") or 0),
            max(
                (
                    float(value)
                    for value in item.metadata.get("engagement", {}).values()
                    if isinstance(value, (int, float)) and not isinstance(value, bool)
                ),
                default=0.0,
            ),
            item.published_at or "",
        ),
        reverse=True,
    )
    return items[:limit]


def clamp_float(value: Any, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return minimum
    return max(minimum, min(number, maximum))


def normalize_engagement(origin: str, engagement: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(engagement)
    if origin == "reddit":
        normalized.setdefault("upvotes", engagement.get("score"))
        normalized.setdefault("comments", engagement.get("num_comments"))
    elif origin == "github":
        normalized.setdefault("likes", engagement.get("reactions"))
    return {key: value for key, value in normalized.items() if value is not None}


def passes_quality_floor(
    origin: str,
    title: str,
    relevance: float,
    engagement: dict[str, Any],
    url: str,
) -> bool:
    lower_title = title.lower()
    if relevance < 0.2:
        return False
    if origin == "reddit":
        upvotes = numeric_value(engagement.get("upvotes"))
        comments = numeric_value(engagement.get("comments"))
        return upvotes >= 25 or comments >= 20
    if origin == "github":
        if "/pull/" in url or "/issues/" in url:
            return False
        if "daily digest" in lower_title or "tools digest" in lower_title:
            return False
    return True


def numeric_value(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
