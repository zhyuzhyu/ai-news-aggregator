from __future__ import annotations

import os
import json
import socket
import tomllib
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from .models import Source


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_environment() -> None:
    load_dotenv(PROJECT_ROOT / ".env")


def project_path(value: str | None, default: str) -> Path:
    raw = value or default
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def data_dir() -> Path:
    return project_path(os.getenv("NEWS_DATA_DIR"), "data")


def public_dir() -> Path:
    return project_path(os.getenv("NEWS_PUBLIC_DIR"), "public")


def keep_days() -> int:
    return int(os.getenv("NEWS_KEEP_DAYS") or "7")


def lookback_days() -> int:
    return int(os.getenv("NEWS_LOOKBACK_DAYS") or "3")


def report_history_days() -> int:
    return int(os.getenv("NEWS_REPORT_HISTORY_DAYS") or "90")


def semantic_dedupe_days() -> int:
    return int(os.getenv("NEWS_SEMANTIC_DEDUPE_DAYS") or "14")


def daily_top_n() -> int:
    return int(os.getenv("NEWS_DAILY_TOP_N") or "10")


def minimum_importance() -> float:
    return float(os.getenv("NEWS_MIN_IMPORTANCE") or "3.0")


def proxy_url() -> str | None:
    return (
        os.getenv("NEWS_PROXY_URL")
        or os.getenv("HTTPS_PROXY")
        or os.getenv("HTTP_PROXY")
        or os.getenv("ALL_PROXY")
        or detect_local_proxy()
    )


def detect_local_proxy() -> str | None:
    for port in (7890, 7891, 7898, 1087, 1080, 8080):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.08)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return f"http://127.0.0.1:{port}"
    return None


def load_codex_llm_defaults() -> dict[str, str]:
    defaults: dict[str, str] = {}
    config_path = Path.home() / ".codex" / "config.toml"
    if config_path.exists():
        try:
            config = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except Exception:
            config = {}
        provider_name = config.get("model_provider")
        providers = config.get("model_providers") or {}
        provider = providers.get(provider_name) if provider_name else None
        if isinstance(provider, dict):
            base_url = provider.get("base_url")
            if base_url:
                defaults["OPENAI_BASE_URL"] = str(base_url)
            token = provider.get("api_key") or provider.get("experimental_bearer_token")
            if token:
                defaults["OPENAI_API_KEY"] = str(token)
        model = config.get("model")
        if model:
            defaults["OPENAI_MODEL"] = str(model)

    auth_path = Path.home() / ".codex" / "auth.json"
    if auth_path.exists() and "OPENAI_API_KEY" not in defaults:
        try:
            auth = json.loads(auth_path.read_text(encoding="utf-8"))
        except Exception:
            auth = {}
        token = auth.get("OPENAI_API_KEY")
        if token:
            defaults["OPENAI_API_KEY"] = str(token)
    return defaults


def ensure_runtime_environment() -> None:
    for key, value in load_codex_llm_defaults().items():
        os.environ.setdefault(key, value)
    proxy = proxy_url()
    if proxy:
        os.environ.setdefault("NEWS_PROXY_URL", proxy)


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def load_sources(config_path: Path | None = None) -> tuple[dict[str, Any], list[Source]]:
    path = config_path or PROJECT_ROOT / "config" / "sources.yaml"
    data = load_yaml(path)
    defaults = data.get("defaults", {})
    sources: list[Source] = []
    for entry in data.get("sources", []):
        url = expand_env(str(entry["url"]))
        if "${" in url:
            continue
        source = Source(
            id=str(entry["id"]),
            name=str(entry["name"]),
            type=str(entry["type"]),
            url=url,
            enabled=bool(entry.get("enabled", True)),
            required=bool(entry.get("required", True)),
            priority=max(1, min(int(entry.get("priority", 4)), 4)),
            weight=float(entry.get("weight", 1.0)),
            tags=list(entry.get("tags", [])),
            selectors=dict(entry.get("selectors", {})),
            config={k: v for k, v in entry.items() if k not in {"id", "name", "type", "url", "enabled", "required", "priority", "weight", "tags", "selectors"}},
        )
        if source.enabled:
            sources.append(source)
    return defaults, sources


def source_statuses(config_path: Path | None = None) -> list[dict[str, Any]]:
    path = config_path or PROJECT_ROOT / "config" / "sources.yaml"
    data = load_yaml(path)
    statuses: list[dict[str, Any]] = []
    for entry in data.get("sources", []):
        raw_url = str(entry["url"])
        expanded_url = expand_env(raw_url)
        enabled = bool(entry.get("enabled", True))
        missing_env = unresolved_env_names(expanded_url)
        if not enabled:
            status = "disabled"
            reason = str(entry.get("disabled_reason") or "disabled in config")
        elif missing_env:
            status = "skipped"
            reason = "missing env: " + ", ".join(missing_env)
        else:
            status = "enabled"
            reason = ""
        statuses.append(
            {
                "id": str(entry["id"]),
                "name": str(entry["name"]),
                "type": str(entry["type"]),
                "url": expanded_url,
                "priority": max(1, min(int(entry.get("priority", 4)), 4)),
                "status": status,
                "reason": reason,
            }
        )
    return statuses


def expand_env(value: str) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return os.getenv(key) or match.group(0)

    return re.sub(r"\$\{([A-Z0-9_]+)\}", replace, value)


def unresolved_env_names(value: str) -> list[str]:
    return re.findall(r"\$\{([A-Z0-9_]+)\}", value)


def load_keywords(path: Path | None = None) -> dict[str, list[str]]:
    data = load_yaml(path or PROJECT_ROOT / "config" / "keywords.yaml")
    return {
        "include": [str(item).lower() for item in data.get("include", [])],
        "exclude": [str(item).lower() for item in data.get("exclude", [])],
    }
