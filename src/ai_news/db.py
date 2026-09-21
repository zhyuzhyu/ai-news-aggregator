from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from .models import NewsItem, Source, utcnow_iso
from .normalize import stable_id, text_hash, title_key
from .score import ranking_score


LOCAL_TZ = ZoneInfo("Asia/Shanghai")


STORY_NOISE_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "by",
    "for",
    "from",
    "in",
    "inside",
    "into",
    "is",
    "its",
    "may",
    "might",
    "powerful",
    "strongest",
    "frontier",
    "new",
    "of",
    "on",
    "or",
    "that",
    "the",
    "their",
    "to",
    "with",
    "will",
    "可能",
    "拟",
    "将",
    "或",
    "其",
    "最新",
    "发布",
    "推出",
    "宣布",
    "前沿",
    "最强",
    "强大",
}

STORY_TERM_PATTERNS = {
    "agent": ("agent", "agents", "智能体", "代理"),
    "anthropic": ("anthropic", "claude"),
    "attack": (
        "attack",
        "attacked",
        "attacks",
        "cyber attack",
        "hack",
        "hacked",
        "hacking",
        "intrusion",
        "入侵",
        "攻击",
        "网络攻击",
    ),
    "benchmark": ("benchmark", "bench", "eval", "evaluation", "评测", "基准"),
    "browser": ("browser", "浏览器"),
    "chip": ("chip", "chips", "gpu", "nvidia", "芯片", "显卡"),
    "china": ("china", "chinese", "中国"),
    "coding": ("code", "coding", "developer", "programming", "代码", "编码", "编程"),
    "database": ("database", "db", "sql", "数据库"),
    "dataset": ("dataset", "data", "数据"),
    "export": ("export", "exports", "出口"),
    "github": ("github",),
    "google": ("google", "gemini"),
    "llm": ("llm", "llms", "大模型"),
    "loss_control": (
        "broke out",
        "escaped sandbox",
        "out of control",
        "rogue",
        "sandbox escape",
        "失控",
        "未经授权",
        "脱离沙箱",
        "越权",
    ),
    "meta": ("meta", "llama"),
    "microsoft": ("microsoft", "微软"),
    "model": ("model", "models", "模型"),
    "open_weight": ("open weight", "open-weight", "open source", "open-source", "开源", "权重"),
    "openai": ("openai", "gpt"),
    "paper": ("paper", "论文"),
    "restrict": ("restrict", "restriction", "restrictions", "ban", "bans", "限制", "管制"),
    "robot": ("robot", "robotics", "机器人"),
    "security": ("security", "cyber", "安全", "漏洞", "攻防"),
}

STORY_OBJECT_TERMS = {
    "agent",
    "attack",
    "benchmark",
    "browser",
    "chip",
    "coding",
    "database",
    "dataset",
    "llm",
    "model",
    "paper",
    "robot",
    "security",
}

STORY_ENTITY_TERMS = {
    "anthropic",
    "google",
    "meta",
    "microsoft",
    "openai",
}

STORY_EVENT_TERMS = {
    "attack",
    "loss_control",
}


def _pattern_key(value: str) -> str:
    text = value.lower()
    text = re.sub(r"[\W_]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


STORY_TERM_PATTERNS_NORMALIZED = {
    term: tuple(pattern for pattern in (_pattern_key(item) for item in patterns) if pattern)
    for term, patterns in STORY_TERM_PATTERNS.items()
}


SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  type TEXT NOT NULL,
  url TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  weight REAL NOT NULL DEFAULT 1.0,
  tags_json TEXT NOT NULL DEFAULT '[]',
  config_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  source_name TEXT NOT NULL,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  canonical_url TEXT NOT NULL,
  published_at TEXT,
  fetched_at TEXT NOT NULL,
  lang TEXT,
  raw_excerpt TEXT,
  content_text TEXT,
  content_hash TEXT,
  title_hash TEXT,
  score REAL NOT NULL DEFAULT 0,
  tags_json TEXT NOT NULL DEFAULT '[]',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  summary TEXT,
  neutral_title TEXT,
  importance REAL,
  is_ai_related INTEGER,
  UNIQUE(canonical_url)
);

CREATE INDEX IF NOT EXISTS idx_items_published_at ON items(published_at);
CREATE INDEX IF NOT EXISTS idx_items_fetched_at ON items(fetched_at);
CREATE INDEX IF NOT EXISTS idx_items_source_id ON items(source_id);

CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  stats_json TEXT NOT NULL DEFAULT '{}',
  error TEXT
);

CREATE TABLE IF NOT EXISTS daily_reports (
  report_date TEXT NOT NULL,
  item_id TEXT NOT NULL,
  rank INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (report_date, item_id)
);

CREATE INDEX IF NOT EXISTS idx_daily_reports_date ON daily_reports(report_date);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")

    def close(self) -> None:
        self.conn.close()

    def init(self) -> None:
        self.conn.executescript(SCHEMA)
        self.migrate_daily_reports_unique_item()
        self.conn.commit()

    def migrate_daily_reports_unique_item(self) -> None:
        row = self.conn.execute(
            """
            SELECT sql
            FROM sqlite_master
            WHERE type = 'table' AND name = 'daily_reports'
            """
        ).fetchone()
        if not row or "UNIQUE(item_id)" not in str(row["sql"]):
            return
        self.conn.execute("ALTER TABLE daily_reports RENAME TO daily_reports_old")
        self.conn.execute(
            """
            CREATE TABLE daily_reports (
              report_date TEXT NOT NULL,
              item_id TEXT NOT NULL,
              rank INTEGER NOT NULL,
              created_at TEXT NOT NULL,
              PRIMARY KEY (report_date, item_id)
            )
            """
        )
        self.conn.execute(
            """
            INSERT OR IGNORE INTO daily_reports (report_date, item_id, rank, created_at)
            SELECT report_date, item_id, rank, created_at
            FROM daily_reports_old
            """
        )
        self.conn.execute("DROP TABLE daily_reports_old")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_daily_reports_date ON daily_reports(report_date)")

    def upsert_sources(self, sources: Iterable[Source]) -> None:
        rows = [
            (
                source.id,
                source.name,
                source.type,
                source.url,
                1 if source.enabled else 0,
                source.weight,
                json.dumps(source.tags, ensure_ascii=False),
                json.dumps({"selectors": source.selectors, **source.config}, ensure_ascii=False),
            )
            for source in sources
        ]
        self.conn.executemany(
            """
            INSERT INTO sources (id, name, type, url, enabled, weight, tags_json, config_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              name=excluded.name,
              type=excluded.type,
              url=excluded.url,
              enabled=excluded.enabled,
              weight=excluded.weight,
              tags_json=excluded.tags_json,
              config_json=excluded.config_json
            """,
            rows,
        )
        self.conn.commit()

    def upsert_items(self, items: Iterable[NewsItem]) -> tuple[int, int]:
        inserted = 0
        updated = 0
        for item in items:
            existed = self.conn.execute(
                "SELECT source_id FROM items WHERE canonical_url = ?",
                (item.canonical_url,),
            ).fetchone()
            if (
                existed
                and item.source_id.startswith("last30days-community-")
                and not str(existed["source_id"]).startswith("last30days-community-")
            ):
                continue
            content_hash = text_hash(item.content_text or item.raw_excerpt)
            row = (
                item.id,
                item.source_id,
                item.source_name,
                item.title,
                item.url,
                item.canonical_url,
                item.published_at,
                item.fetched_at,
                item.lang,
                item.raw_excerpt,
                item.content_text,
                content_hash,
                stable_id(title_key(item.title)),
                item.score,
                json.dumps(item.tags, ensure_ascii=False),
                json.dumps(item.metadata, ensure_ascii=False),
                item.summary,
                item.neutral_title,
                item.importance,
                None if item.is_ai_related is None else int(item.is_ai_related),
            )
            self.conn.execute(
                """
                INSERT INTO items (
                  id, source_id, source_name, title, url, canonical_url, published_at, fetched_at,
                  lang, raw_excerpt, content_text, content_hash, title_hash, score, tags_json,
                  metadata_json, summary, neutral_title, importance, is_ai_related
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_url) DO UPDATE SET
                  source_id=excluded.source_id,
                  source_name=excluded.source_name,
                  title=excluded.title,
                  url=excluded.url,
                  published_at=COALESCE(excluded.published_at, items.published_at),
                  fetched_at=excluded.fetched_at,
                  lang=COALESCE(excluded.lang, items.lang),
                  raw_excerpt=COALESCE(excluded.raw_excerpt, items.raw_excerpt),
                  content_text=COALESCE(excluded.content_text, items.content_text),
                  content_hash=COALESCE(excluded.content_hash, items.content_hash),
                  title_hash=excluded.title_hash,
                  score=excluded.score,
                  tags_json=excluded.tags_json,
                  metadata_json=excluded.metadata_json
                """,
                row,
            )
            if existed:
                updated += 1
            else:
                inserted += 1
        self.conn.commit()
        return inserted, updated

    def items_for_summary(self, limit: int = 40) -> list[NewsItem]:
        rows = self.conn.execute(
            """
            SELECT * FROM items
            WHERE (summary IS NULL OR neutral_title IS NULL)
              AND (
                published_at IS NOT NULL
                OR source_id LIKE 'github-trending%'
              )
            ORDER BY score DESC, COALESCE(published_at, fetched_at) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [row_to_item(row) for row in rows]

    def update_summary(
        self,
        item_id: str,
        summary: str | None,
        neutral_title: str | None,
        importance: float | None,
        tags: list[str] | None,
        is_ai_related: bool | None,
    ) -> None:
        current = self.conn.execute("SELECT tags_json FROM items WHERE id = ?", (item_id,)).fetchone()
        merged_tags = tags or []
        if current:
            for tag in json.loads(current["tags_json"] or "[]"):
                if tag not in merged_tags:
                    merged_tags.append(tag)
        self.conn.execute(
            """
            UPDATE items
            SET summary = ?, neutral_title = ?, importance = ?, tags_json = ?, is_ai_related = ?
            WHERE id = ?
            """,
            (
                summary,
                neutral_title,
                importance,
                json.dumps(merged_tags, ensure_ascii=False),
                None if is_ai_related is None else int(is_ai_related),
                item_id,
            ),
        )
        self.conn.commit()

    def recent_items(self, days: int) -> list[NewsItem]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        rows = self.conn.execute(
            """
            SELECT * FROM items
            WHERE (
                published_at >= ?
                OR (published_at IS NULL AND source_id LIKE 'github-trending%' AND fetched_at >= ?)
              )
              AND COALESCE(is_ai_related, 1) = 1
            ORDER BY COALESCE(importance, 0) DESC, score DESC, COALESCE(published_at, fetched_at) DESC
            """,
            (cutoff, cutoff),
        ).fetchall()
        return [row_to_item(row) for row in rows]

    def report_items(self, report_date: str) -> list[NewsItem]:
        rows = self.conn.execute(
            """
            SELECT items.*
            FROM daily_reports
            JOIN items ON items.id = daily_reports.item_id
            WHERE daily_reports.report_date = ?
            ORDER BY daily_reports.rank ASC
            """,
            (report_date,),
        ).fetchall()
        return [row_to_item(row) for row in rows]

    def prior_report_items(self, report_date: str, days: int = 7) -> list[NewsItem]:
        try:
            cutoff_date = (datetime.strptime(report_date, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
        except ValueError:
            cutoff_date = ""
        rows = self.conn.execute(
            """
            SELECT items.*
            FROM daily_reports
            JOIN items ON items.id = daily_reports.item_id
            WHERE daily_reports.report_date >= ?
              AND daily_reports.report_date < ?
            ORDER BY daily_reports.report_date DESC, daily_reports.rank ASC
            """,
            (cutoff_date, report_date),
        ).fetchall()
        return [row_to_item(row) for row in rows]

    def report_dates(self, limit: int = 7) -> list[str]:
        rows = self.conn.execute(
            """
            SELECT report_date
            FROM daily_reports
            GROUP BY report_date
            ORDER BY report_date DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [str(row["report_date"]) for row in rows]

    def item_dates(self, limit: int = 7, min_items: int = 1) -> list[str]:
        rows = self.conn.execute(
            """
            SELECT date(COALESCE(published_at, fetched_at), '+8 hours') AS item_date
            FROM items
            WHERE COALESCE(is_ai_related, 1) = 1
            GROUP BY item_date
            HAVING COUNT(*) >= ?
            ORDER BY item_date DESC
            LIMIT ?
            """,
            (min_items, limit),
        ).fetchall()
        return [str(row["item_date"]) for row in rows if row["item_date"]]

    def daily_candidates(
        self,
        report_date: str,
        lookback_days: int,
        *,
        evaluated_only: bool = False,
        min_importance: float = 0.0,
    ) -> list[NewsItem]:
        cutoff, upper_bound = report_window(report_date, lookback_days)
        rows = self.conn.execute(
            """
            SELECT *
            FROM items
            WHERE (
                (published_at >= ? AND published_at < ?)
                OR (
                  published_at IS NULL
                  AND source_id LIKE 'github-trending%'
                  AND fetched_at >= ?
                  AND fetched_at < ?
                )
              )
              AND COALESCE(is_ai_related, 1) = 1
              AND id NOT IN (SELECT item_id FROM daily_reports WHERE report_date < ?)
            ORDER BY
              CASE WHEN importance IS NULL THEN 1 ELSE 0 END,
              (COALESCE(importance, 0) + MIN(MAX(score, 0), 5)) DESC,
              score DESC,
              COALESCE(published_at, fetched_at) DESC
            """,
            (cutoff, upper_bound, cutoff, upper_bound, report_date),
        ).fetchall()
        candidates = remove_story_duplicates(
            [row_to_item(row) for row in rows],
            self.prior_report_items(report_date),
            debug_log_path=self.path.parent / "dedupe.log",
            report_date=report_date,
        )
        if evaluated_only:
            candidates = [
                item
                for item in candidates
                if item.is_ai_related is True
                and item.importance is not None
                and item.importance >= min_importance
                and bool(item.neutral_title)
                and bool(item.summary)
            ]
        candidates.sort(
            key=lambda item: (
                item.importance is not None,
                ranking_score(item),
                item.score,
                item.published_at or item.fetched_at,
            ),
            reverse=True,
        )
        return candidates

    def select_daily_items(
        self,
        report_date: str,
        lookback_days: int,
        limit: int,
        max_per_source: int = 3,
        replace: bool = False,
        min_importance: float = 3.0,
    ) -> list[NewsItem]:
        existing = self.report_items(report_date)
        if existing and not replace:
            return existing[:limit]
        candidates = self.daily_candidates(
            report_date,
            lookback_days,
            evaluated_only=True,
            min_importance=min_importance,
        )
        items = diverse_top_items(candidates, limit, max_per_source)
        if len(items) < limit:
            raise RuntimeError(
                f"only {len(items)} candidates met importance >= {min_importance:.1f} "
                f"for {report_date}; need {limit}"
            )
        self.save_daily_report(report_date, items)
        return items

    def save_daily_report(self, report_date: str, items: list[NewsItem]) -> None:
        now = utcnow_iso()
        self.conn.execute("DELETE FROM daily_reports WHERE report_date = ?", (report_date,))
        self.conn.executemany(
            """
            INSERT OR IGNORE INTO daily_reports (report_date, item_id, rank, created_at)
            VALUES (?, ?, ?, ?)
            """,
            [(report_date, item.id, rank, now) for rank, item in enumerate(items, start=1)],
        )
        self.conn.commit()

    def prune(self, days: int) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        report_cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        self.conn.execute("DELETE FROM daily_reports WHERE report_date < ?", (report_cutoff,))
        cursor = self.conn.execute(
            """
            DELETE FROM items
            WHERE COALESCE(published_at, fetched_at) < ?
              AND id NOT IN (SELECT item_id FROM daily_reports)
            """,
            (cutoff,),
        )
        self.conn.commit()
        return cursor.rowcount

    def start_run(self) -> str:
        run_id = stable_id("run", utcnow_iso())
        self.conn.execute(
            "INSERT INTO runs (id, started_at, status) VALUES (?, ?, ?)",
            (run_id, utcnow_iso(), "running"),
        )
        self.conn.commit()
        return run_id

    def finish_run(self, run_id: str, status: str, stats: dict, error: str | None = None) -> None:
        self.conn.execute(
            """
            UPDATE runs
            SET finished_at = ?, status = ?, stats_json = ?, error = ?
            WHERE id = ?
            """,
            (utcnow_iso(), status, json.dumps(stats, ensure_ascii=False), error, run_id),
        )
        self.conn.commit()


def row_to_item(row: sqlite3.Row) -> NewsItem:
    return NewsItem(
        id=row["id"],
        source_id=row["source_id"],
        source_name=row["source_name"],
        title=row["title"],
        url=row["url"],
        canonical_url=row["canonical_url"],
        published_at=row["published_at"],
        fetched_at=row["fetched_at"],
        raw_excerpt=row["raw_excerpt"],
        content_text=row["content_text"],
        lang=row["lang"],
        score=float(row["score"] or 0),
        tags=json.loads(row["tags_json"] or "[]"),
        metadata=json.loads(row["metadata_json"] or "{}"),
        summary=row["summary"],
        neutral_title=row["neutral_title"],
        importance=row["importance"],
        is_ai_related=None if row["is_ai_related"] is None else bool(row["is_ai_related"]),
    )


def report_window(report_date: str, lookback_days: int) -> tuple[str, str]:
    report_start = datetime.strptime(report_date, "%Y-%m-%d").replace(tzinfo=LOCAL_TZ)
    now = datetime.now(LOCAL_TZ)
    report_end = report_start + timedelta(days=1)
    if report_start.date() == now.date():
        report_end = now
    cutoff = report_end - timedelta(days=lookback_days)
    return cutoff.astimezone(timezone.utc).isoformat(), report_end.astimezone(timezone.utc).isoformat()


def source_group(source_id: str) -> str:
    if source_id.startswith("last30days-community-"):
        return "last30days-community"
    if source_id == "hn-model-watch":
        return source_id
    if source_id.startswith("github-trending"):
        return "github"
    if source_id.startswith("hn-"):
        return "hacker-news"
    return source_id


def story_text(item: NewsItem) -> str:
    parts = [
        item.neutral_title,
        item.title,
    ]
    return " ".join(part for part in parts if part)


def _normalized_story_text(text_value: str) -> str:
    text = title_key(text_value)
    for word in sorted(STORY_NOISE_WORDS, key=len, reverse=True):
        if re.search(r"[\u4e00-\u9fff]", word):
            text = text.replace(word, " ")
        else:
            text = re.sub(rf"\b{re.escape(word)}\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalized_story_text(item: NewsItem) -> str:
    return story_signature(item)["normalized"]


def _story_compact_text(normalized: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", normalized)


def story_compact_text(item: NewsItem) -> str:
    return story_signature(item)["compact"]


def story_grams(item: NewsItem, width: int = 2) -> set[str]:
    if width != 2:
        text = story_compact_text(item)
        if len(text) <= width:
            return {text} if text else set()
        return {text[index : index + width] for index in range(len(text) - width + 1)}
    return story_signature(item)["grams"]


def _story_terms(normalized: str, compact: str) -> set[str]:
    text = f" {normalized} "
    terms: set[str] = set()
    for term, patterns in STORY_TERM_PATTERNS_NORMALIZED.items():
        for pattern in patterns:
            if re.search(r"[\u4e00-\u9fff]", pattern):
                if pattern.replace(" ", "") in compact:
                    terms.add(term)
                    break
            elif re.search(rf"\b{re.escape(pattern)}\b", text):
                terms.add(term)
                break
    return terms


@lru_cache(maxsize=4096)
def _story_signature(item_id: str, canonical_url: str, text_value: str) -> dict[str, object]:
    del item_id, canonical_url
    normalized = _normalized_story_text(text_value)
    compact = _story_compact_text(normalized)
    if len(compact) <= 2:
        grams = {compact} if compact else set()
    else:
        grams = {compact[index : index + 2] for index in range(len(compact) - 1)}
    terms = _story_terms(normalized, compact)
    return {
        "normalized": normalized,
        "compact": compact,
        "grams": grams,
        "terms": terms,
    }


def story_signature(item: NewsItem) -> dict[str, object]:
    return _story_signature(item.id, item.canonical_url, story_text(item))


def story_terms(item: NewsItem) -> set[str]:
    return story_signature(item)["terms"]


def story_similarity(left: NewsItem, right: NewsItem) -> float:
    left_grams = story_grams(left)
    right_grams = story_grams(right)
    if not left_grams or not right_grams:
        return 0.0
    overlap = len(left_grams & right_grams)
    return max(overlap / len(left_grams | right_grams), overlap / min(len(left_grams), len(right_grams)))


def same_story(left: NewsItem, right: NewsItem) -> bool:
    if left.id == right.id or left.canonical_url == right.canonical_url:
        return True
    left_terms = story_terms(left)
    right_terms = story_terms(right)
    shared_terms = left_terms & right_terms
    shared_object_terms = shared_terms & STORY_OBJECT_TERMS
    similarity = story_similarity(left, right)
    if (
        shared_terms & STORY_ENTITY_TERMS
        and STORY_EVENT_TERMS.issubset(shared_terms)
    ):
        return True
    if similarity >= 0.62 and len(shared_terms) >= 2 and shared_object_terms:
        return True
    if similarity >= 0.46 and len(shared_terms) >= 3 and shared_object_terms:
        return True
    if similarity >= 0.35 and len(shared_terms) >= 4 and shared_object_terms:
        return True
    return False


def remove_story_duplicates(
    items: list[NewsItem],
    already_shown: Iterable[NewsItem] = (),
    debug_log_path: Path | None = None,
    report_date: str | None = None,
) -> list[NewsItem]:
    selected: list[NewsItem] = []
    seen = list(already_shown)
    historical_count = len(seen)
    debug_rows: list[dict[str, object]] = []
    for item in items:
        duplicate = next((existing for existing in seen if same_story(item, existing)), None)
        if duplicate:
            if debug_log_path and duplicate in seen[:historical_count]:
                item_terms = story_terms(item)
                duplicate_terms = story_terms(duplicate)
                debug_rows.append(
                    {
                        "at": utcnow_iso(),
                        "report_date": report_date,
                        "item_id": item.id,
                        "item_title": item.neutral_title or item.title,
                        "item_url": item.url,
                        "duplicate_id": duplicate.id,
                        "duplicate_title": duplicate.neutral_title or duplicate.title,
                        "duplicate_url": duplicate.url,
                        "similarity": round(story_similarity(item, duplicate), 4),
                        "shared_terms": sorted(item_terms & duplicate_terms),
                    }
                )
            continue
        selected.append(item)
        seen.append(item)
    if debug_log_path and debug_rows:
        debug_log_path.parent.mkdir(parents=True, exist_ok=True)
        with debug_log_path.open("a", encoding="utf-8") as handle:
            for row in debug_rows:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    return selected


def diverse_top_items(all_items: list[NewsItem], limit: int, max_per_source: int = 3) -> list[NewsItem]:
    selected: list[NewsItem] = []
    selected_ids: set[str] = set()
    source_counts: dict[str, int] = {}

    for item in all_items:
        if item.id in selected_ids:
            continue
        if any(same_story(item, selected_item) for selected_item in selected):
            continue
        group = source_group(item.source_id)
        count = source_counts.get(group, 0)
        if count >= max_per_source:
            continue
        selected.append(item)
        selected_ids.add(item.id)
        source_counts[group] = count + 1
        if len(selected) >= limit:
            break
    return selected
