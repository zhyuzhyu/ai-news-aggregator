from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .config import (
    data_dir,
    daily_top_n,
    ensure_runtime_environment,
    keep_days,
    load_codex_llm_defaults,
    load_environment,
    load_keywords,
    load_sources,
    minimum_importance,
    source_statuses,
    proxy_url,
    public_dir,
    lookback_days,
    report_history_days,
    semantic_dedupe_days,
)
from .db import Database, deduplicate_local_events, diverse_top_items
from .fetchers.registry import fetch_source
from .llm import SUMMARY_PROMPT_VERSION, llm_available, summarize_item
from .models import NewsItem
from .quality import (
    ContentReview,
    review_article_content,
    review_github_repository,
    should_fetch_github_readme,
    should_verify_content,
)
from .render import render_site
from .score import daily_rank_key, score_item


def log(message: str) -> None:
    print(message, flush=True)


def database() -> Database:
    db = Database(data_dir() / "news.sqlite")
    db.init()
    return db


def command_fetch(args: argparse.Namespace) -> None:
    defaults, sources = load_sources()
    requested_sources = set(getattr(args, "source", None) or [])
    if requested_sources:
        known_sources = {source.id for source in sources}
        unknown_sources = sorted(requested_sources - known_sources)
        if unknown_sources:
            raise RuntimeError("unknown sources: " + ", ".join(unknown_sources))
        sources = [source for source in sources if source.id in requested_sources]
    keywords = load_keywords()
    db = database()
    db.upsert_sources(sources)
    errors: dict[str, str] = {}
    inserted = 0
    updated = 0
    max_attempts = max(1, int(getattr(args, "max_attempts", 1) or 1))
    retry_delay = max(0.0, float(getattr(args, "retry_delay_seconds", 0) or 0))
    pending = list(sources)
    try:
        for attempt in range(1, max_attempts + 1):
            if attempt > 1:
                log(f"-- fetch retry {attempt}/{max_attempts} for {len(pending)} source(s) --")
            failed = []
            for source in pending:
                try:
                    items = fetch_source(source, defaults)
                    items = [
                        score_item(item, source, keywords.get("include", []), keywords.get("exclude", []))
                        for item in items
                    ]
                    source_inserted, source_updated = db.upsert_items(items)
                    inserted += source_inserted
                    updated += source_updated
                    errors.pop(source.id, None)
                    log(
                        f"fetched {len(items):>3} items from {source.id}; "
                        f"cached {source_inserted} new, {source_updated} updated"
                    )
                except Exception as exc:
                    errors[source.id] = f"{type(exc).__name__}: {exc}"
                    failed.append(source)
                    log(f"failed {source.id}: {errors[source.id]}")
                    if args.verbose:
                        traceback.print_exc()
            pending = failed
            if not pending or attempt == max_attempts:
                break
            delay_seconds = retry_delay * (2 ** (attempt - 1))
            if delay_seconds:
                log(f"fetch retry in {delay_seconds:.0f}s")
                time.sleep(delay_seconds)
        log(f"stored {inserted} candidate items, updated {updated}; errors={len(errors)}")
        required_errors = [source.id for source in sources if source.required and source.id in errors]
        if required_errors and getattr(args, "fail_on_source_error", False):
            raise RuntimeError("required source fetch errors: " + ", ".join(sorted(required_errors)))
    finally:
        db.close()


def command_summarize(args: argparse.Namespace) -> None:
    if not llm_available():
        log("OPENAI_API_KEY is not set; skip LLM summaries")
        return
    db = database()
    try:
        items = db.items_for_summary(limit=args.limit)
        summarize_items(db, items, args)
    finally:
        db.close()


def needs_llm_summary(item: NewsItem) -> bool:
    return (
        not item.summary
        or not item.neutral_title
        or item.importance is None
        or item.is_ai_related is None
        or item.metadata.get("summary_prompt_version") != SUMMARY_PROMPT_VERSION
    )


def merge_tags(existing: list[str], incoming: list[str]) -> list[str]:
    merged = list(incoming)
    for tag in existing:
        if tag not in merged:
            merged.append(tag)
    return merged


def summarize_items(db: Database, items: list[NewsItem], args: argparse.Namespace) -> int:
    if not items:
        return 0

    try:
        configured_workers = int(os.getenv("OPENAI_SUMMARY_WORKERS") or "3")
    except ValueError:
        configured_workers = 3
    workers = max(1, min(configured_workers, 8, len(items)))
    log(f"summarizing {len(items)} items with {workers} parallel worker(s)")

    summarized = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(summarize_item, item): item for item in items}
        for future in as_completed(futures):
            item = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                log(f"failed summary {item.id}: {type(exc).__name__}: {exc}")
                if getattr(args, "verbose", False):
                    traceback.print_exc()
                if getattr(args, "stop_on_summary_error", False):
                    for pending in futures:
                        pending.cancel()
                    raise
                continue

            # Keep database writes on this thread; the SQLite connection is not shared.
            db.update_summary(
                item.id,
                result.summary,
                result.neutral_title,
                result.importance,
                result.tags,
                result.is_ai_related,
                summary_prompt_version=SUMMARY_PROMPT_VERSION,
            )
            item.summary = result.summary
            item.neutral_title = result.neutral_title
            item.importance = result.importance
            item.is_ai_related = result.is_ai_related
            item.tags = merge_tags(item.tags, result.tags)
            item.metadata = {**item.metadata, "summary_prompt_version": SUMMARY_PROMPT_VERSION}
            summarized += 1
            log(f"summarized {item.id} {item.title[:72]}")
    return summarized


def summarize_selected_items(db: Database, items: list[NewsItem], args: argparse.Namespace) -> None:
    if not llm_available():
        raise RuntimeError("OPENAI_API_KEY is not set; cannot generate a Chinese daily report")
    missing = [item for item in items if needs_llm_summary(item)]
    if not missing:
        return
    count = summarize_items(db, missing, args)
    log(f"summarized {count} selected daily items before render")
    remaining = [item for item in missing if needs_llm_summary(item)]
    if remaining:
        raise RuntimeError(f"{len(remaining)} selected daily items are still missing LLM evaluation")


def review_selected_content(db: Database, items: list[NewsItem]) -> list[NewsItem]:
    pending = [
        item
        for item in items
        if should_verify_content(item) or should_fetch_github_readme(item)
    ]
    if not pending:
        return items

    def review(item: NewsItem) -> tuple[NewsItem, ContentReview]:
        if should_fetch_github_readme(item):
            return item, review_github_repository(item)
        return item, review_article_content(item)

    with ThreadPoolExecutor(max_workers=min(6, len(pending))) as executor:
        reviewed = list(executor.map(review, pending))

    decisions = {item.id: result for item, result in reviewed}
    for item, result in reviewed:
        metadata = dict(item.metadata)
        metadata["content_status"] = "accepted" if result.allowed else "rejected"
        metadata["content_reason"] = result.reason
        if result.reason == "github_readme":
            metadata["content_source"] = "github_readme"
        if result.status_code is not None:
            metadata["content_http_status"] = result.status_code
        item.metadata = metadata
        if result.content_text:
            item.content_text = result.content_text
        db.update_content_review(item.id, result.content_text, metadata)
        if not result.allowed:
            log(f"rejected low-information link {item.id}: {result.reason} {item.url}")
    return [item for item in items if decisions.get(item.id, ContentReview(True, "not_required")).allowed]


def summarize_daily_candidates(
    db: Database,
    report_date: str,
    args: argparse.Namespace,
) -> list[NewsItem]:
    if not llm_available():
        raise RuntimeError("OPENAI_API_KEY is not set; cannot evaluate daily candidates")
    attempted: set[str] = set()
    batch_size = max(int(getattr(args, "limit", 40)), args.top_n * 2)
    min_importance = float(getattr(args, "min_importance", minimum_importance()))

    while True:
        history_days = report_history_days()
        candidates = db.daily_candidates(
            report_date,
            args.lookback_days,
            history_days=history_days,
            semantic_dedupe_days=semantic_dedupe_days(),
        )
        ready = db.daily_candidates(
            report_date,
            args.lookback_days,
            evaluated_only=True,
            min_importance=min_importance,
            history_days=history_days,
            semantic_dedupe_days=semantic_dedupe_days(),
        )
        selected: list[NewsItem] = []
        if ready:
            pool_size = max(args.top_n * 8, batch_size)
            deduped_items, duplicate_groups = deduplicate_local_events(
                ready[:pool_size],
                db.prior_report_items(report_date, days=semantic_dedupe_days()),
            )
            selected = diverse_top_items(
                deduped_items,
                args.top_n,
                args.max_per_source,
            )
            removed = len(ready[:pool_size]) - len(deduped_items)
            log(
                f"local event dedupe kept {len(deduped_items)}/{len(ready[:pool_size])} "
                f"candidates for {report_date}; removed={removed}, "
                f"groups={len(duplicate_groups)}"
            )
            before_review = len(selected)
            selected = review_selected_content(db, selected)
            if len(selected) >= args.top_n:
                return selected[: args.top_n]
            if len(selected) < before_review:
                continue

        missing = [
            item
            for item in candidates
            if item.id not in attempted and needs_llm_summary(item)
        ]
        missing.sort(key=daily_rank_key, reverse=True)
        if not missing:
            if selected:
                log(
                    f"only {len(selected)} qualifying candidates available for {report_date}; "
                    f"rendering up to {args.top_n}"
                )
                return selected[: args.top_n]
            raise RuntimeError(
                f"only {len(selected)} semantically unique "
                f"candidates met importance >= {min_importance:.1f} for {report_date}; "
                f"need {args.top_n}"
            )
        batch = missing[:batch_size]
        attempted.update(item.id for item in batch)
        batch = review_selected_content(db, batch)
        if not batch:
            log(f"all {len(missing[:batch_size])} candidates were rejected as low-information")
            continue
        count = summarize_items(db, batch, args)
        log(f"summarized {count} candidates for {report_date}")


def command_render(args: argparse.Namespace) -> None:
    db = database()
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        report_date = args.report_date or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")
        if getattr(args, "daily", False):
            dates = sorted(
                set(db.item_dates(args.days, min_items=args.top_n))
                | set(db.report_dates(args.days))
                | {report_date},
                reverse=True,
            )[: args.days]
            daily_pages: dict[str, list[NewsItem]] = {}
            for day in sorted(dates):
                existing = db.report_items(day)
                replace = bool(args.replace_report and day == report_date)
                if not existing or replace:
                    if getattr(args, "summarize_selected", False):
                        day_items = summarize_daily_candidates(db, day, args)
                        db.save_daily_report(day, day_items)
                    else:
                        day_items = db.select_daily_items(
                            day,
                            args.lookback_days,
                            args.top_n,
                            max_per_source=args.max_per_source,
                            replace=replace,
                            min_importance=float(getattr(args, "min_importance", minimum_importance())),
                            history_days=report_history_days(),
                            semantic_dedupe_days=semantic_dedupe_days(),
                        )
                else:
                    day_items = existing[: args.top_n]
                if day == report_date and getattr(args, "summarize_selected", False):
                    summarize_selected_items(db, day_items, args)
                daily_pages[day] = day_items
            items = daily_pages[report_date]
        else:
            items = db.recent_items(days=args.days)[: args.top_n]
            daily_pages = None
        render_site(
            items,
            public_dir(),
            args.days,
            report_date=report_date,
            daily_pages=daily_pages,
            favorite_ids=db.favorite_ids(),
            favorites=db.favorite_items(),
        )
        log(f"rendered {len(items)} items to {public_dir() / 'index.html'}")
    finally:
        db.close()


def command_prune(args: argparse.Namespace) -> None:
    db = database()
    try:
        deleted = db.prune(args.days, report_history_days=report_history_days())
        prune_html(public_dir(), args.days)
        log(f"pruned {deleted} database items older than {args.days} days")
    finally:
        db.close()


def command_refresh(args: argparse.Namespace) -> None:
    db = database()
    run_id = db.start_run()
    db.close()
    stats = {}
    try:
        command_fetch(args)
        args.summarize_selected = args.summarize
        args.daily = True
        command_render(args)
        command_prune(args)
        stats["ok"] = True
        db = database()
        db.finish_run(run_id, "ok", stats)
        db.close()
    except Exception as exc:
        db = database()
        db.finish_run(run_id, "failed", stats, f"{type(exc).__name__}: {exc}")
        db.close()
        raise


def command_setup_env(args: argparse.Namespace) -> None:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    existing = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    values = {
        **load_codex_llm_defaults(),
        "NEWS_PROXY_URL": proxy_url() or "",
        "NEWS_DATA_DIR": "./data",
        "NEWS_PUBLIC_DIR": "./public",
        "NEWS_KEEP_DAYS": str(keep_days()),
        "NEWS_LOOKBACK_DAYS": str(lookback_days()),
        "NEWS_REPORT_HISTORY_DAYS": str(report_history_days()),
        "NEWS_SEMANTIC_DEDUPE_DAYS": str(semantic_dedupe_days()),
        "NEWS_DAILY_TOP_N": str(daily_top_n()),
        "NEWS_MIN_IMPORTANCE": str(minimum_importance()),
        "OPENAI_TIMEOUT_SECONDS": os.getenv("OPENAI_TIMEOUT_SECONDS") or "35",
        "OPENAI_SUMMARY_JSON_ATTEMPTS": os.getenv("OPENAI_SUMMARY_JSON_ATTEMPTS") or "2",
        "NEWS_FETCH_MAX_ATTEMPTS": os.getenv("NEWS_FETCH_MAX_ATTEMPTS") or "3",
        "NEWS_FETCH_RETRY_DELAY_SECONDS": os.getenv("NEWS_FETCH_RETRY_DELAY_SECONDS") or "15",
        "NEWS_ANALYSIS_MAX_ATTEMPTS": os.getenv("NEWS_ANALYSIS_MAX_ATTEMPTS") or "4",
    }
    lines: list[str] = []
    seen: set[str] = set()
    for raw_line in existing.splitlines():
        if "=" in raw_line and not raw_line.strip().startswith("#"):
            key = raw_line.split("=", 1)[0].strip()
            if key in values:
                value = values[key]
                lines.append(f"{key}={value}" if value else raw_line)
                seen.add(key)
                continue
        lines.append(raw_line)
    if not lines:
        lines.extend(["OPENAI_API_KEY=", "OPENAI_BASE_URL=", "OPENAI_MODEL=", "NEWS_PROXY_URL="])
    for key, value in values.items():
        if key not in seen:
            lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    log(f"wrote {env_path}")
    log(f"proxy={values.get('NEWS_PROXY_URL') or 'not detected'}")
    log(f"base_url={values.get('OPENAI_BASE_URL') or 'not detected'}")
    log(f"model={values.get('OPENAI_MODEL') or 'not detected'}")
    log(f"openai_key={'set' if values.get('OPENAI_API_KEY') else 'not detected'}")


def command_sources(args: argparse.Namespace) -> None:
    statuses = source_statuses()
    if args.status:
        statuses = [item for item in statuses if item["status"] == args.status]
    for item in statuses:
        line = f"P{item['priority']} {item['status']:<8} {item['id']:<28} {item['name']} ({item['type']})"
        if item["reason"]:
            line += f" - {item['reason']}"
        if args.urls:
            line += f"\n         {item['url']}"
        log(line)


def command_serve(args: argparse.Namespace) -> None:
    root = public_dir()
    if not (root / "index.html").exists():
        command_render(
            argparse.Namespace(
                days=args.days,
                lookback_days=lookback_days(),
                top_n=daily_top_n(),
                report_date=None,
                daily=True,
                max_per_source=3,
                replace_report=False,
                summarize_selected=False,
                limit=40,
                min_importance=minimum_importance(),
            )
        )
    port = args.port
    host = args.host
    if is_port_open(host, port):
        log(f"serving http://{host}:{port}/ from {root} already running")
        return
    if args.daemon:
        log_path = data_dir() / "server.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log_file:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "ai_news.server",
                    "--port",
                    str(port),
                    "--host",
                    host,
                    "--directory",
                    str(root),
                ],
                stdout=log_file,
                stderr=log_file,
                cwd=str(Path(__file__).resolve().parents[2]),
                start_new_session=True,
            )
        (data_dir() / "server.pid").write_text(str(process.pid), encoding="utf-8")
        log(f"serving http://{host}:{port}/ from {root} pid={process.pid}")
        log(f"log {log_path}")
        return
    log(f"serving http://{host}:{port}/ from {root}")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "ai_news.server",
            "--port",
            str(port),
            "--host",
            host,
            "--directory",
            str(root),
        ],
        check=True,
    )


def is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex((host, port)) == 0


def prune_html(root: Path, days: int) -> None:
    from datetime import datetime, timedelta

    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    days_dir = root / "days"
    if not days_dir.exists():
        return
    for path in days_dir.glob("*.html"):
        if path.stem < cutoff:
            path.unlink()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai-news")
    parser.add_argument("--verbose", action="store_true", help="print tracebacks for failed sources")
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch")
    fetch.add_argument("--fail-on-source-error", action="store_true")
    fetch.add_argument("--source", action="append", help="fetch only the selected source id")
    fetch.add_argument("--max-attempts", type=int, default=1, help="retry only failed sources")
    fetch.add_argument("--retry-delay-seconds", type=float, default=0.0)
    fetch.set_defaults(func=command_fetch)

    summarize = sub.add_parser("summarize")
    summarize.add_argument("--limit", type=int, default=10)
    summarize.add_argument("--stop-on-summary-error", action="store_true")
    summarize.set_defaults(func=command_summarize)

    render = sub.add_parser("render")
    render.add_argument("--days", type=int, default=keep_days())
    render.add_argument("--lookback-days", type=int, default=lookback_days())
    render.add_argument("--top-n", type=int, default=daily_top_n())
    render.add_argument("--max-per-source", type=int, default=3)
    render.add_argument("--report-date")
    render.add_argument("--replace-report", action="store_true")
    render.add_argument("--summarize-selected", action="store_true")
    render.add_argument("--limit", type=int, default=40, help="LLM candidate batch size")
    render.add_argument("--min-importance", type=float, default=minimum_importance())
    render.add_argument("--stop-on-summary-error", action="store_true")
    render.add_argument("--daily", action=argparse.BooleanOptionalAction, default=True)
    render.set_defaults(func=command_render)

    prune = sub.add_parser("prune")
    prune.add_argument("--days", type=int, default=keep_days())
    prune.set_defaults(func=command_prune)

    refresh = sub.add_parser("refresh")
    refresh.add_argument("--days", type=int, default=keep_days())
    refresh.add_argument("--lookback-days", type=int, default=lookback_days())
    refresh.add_argument("--top-n", type=int, default=daily_top_n())
    refresh.add_argument("--max-per-source", type=int, default=3)
    refresh.add_argument("--report-date")
    refresh.add_argument("--replace-report", action="store_true")
    refresh.add_argument("--limit", type=int, default=10)
    refresh.add_argument("--min-importance", type=float, default=minimum_importance())
    refresh.add_argument("--summarize", action=argparse.BooleanOptionalAction, default=True)
    refresh.add_argument("--fail-on-source-error", action="store_true")
    refresh.add_argument("--stop-on-summary-error", action="store_true")
    refresh.add_argument("--max-attempts", type=int, default=1, help="retry only failed sources")
    refresh.add_argument("--retry-delay-seconds", type=float, default=0.0)
    refresh.set_defaults(func=command_refresh)

    setup_env = sub.add_parser("setup-env")
    setup_env.set_defaults(func=command_setup_env)

    sources = sub.add_parser("sources")
    sources.add_argument("--status", choices=["enabled", "skipped", "disabled"])
    sources.add_argument("--urls", action="store_true")
    sources.set_defaults(func=command_sources)

    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8787)
    serve.add_argument("--days", type=int, default=keep_days())
    serve.add_argument("--daemon", action="store_true")
    serve.set_defaults(func=command_serve)
    return parser


def main() -> None:
    load_environment()
    ensure_runtime_environment()
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
