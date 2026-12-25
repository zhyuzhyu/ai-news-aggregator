from __future__ import annotations

import hashlib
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
from .score import daily_rank_key, ranking_score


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
    "apple": ("apple", "苹果"),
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
    "restrict": (
        "restrict", "restriction", "restrictions", "ban", "bans", "block", "blocks", "blocked",
        "prohibit", "prohibited", "forbid", "forbids", "forbidden", "限制", "管制", "禁止", "阻止", "禁用", "封禁",
    ),
    "ai_research_restriction": (
        "pretrain", "pre-train", "pretraining", "pre-training", "预训练",
        "ai research", "ai 研究",
    ),
    "robot": ("robot", "robotics", "机器人"),
    "security": ("security", "cyber", "安全", "漏洞", "攻防"),
    "service_outage": (
        "outage",
        "outages",
        "service outage",
        "service disruption",
        "service disruptions",
        "service interruption",
        "service interruptions",
        "downtime",
        "中断",
        "服务中断",
        "宕机",
        "停服",
        "服务故障",
    ),
    "siri": ("siri",),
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
    "siri",
}

STORY_ENTITY_TERMS = {
    "anthropic",
    "apple",
    "google",
    "meta",
    "microsoft",
    "openai",
}

STORY_EVENT_TERMS = {
    "attack",
    "loss_control",
}

STORY_ENTITY_EVENT_TERMS = {
    "service_outage",
}
STORY_POLICY_EVENT_TERMS = {
    "ai_research_restriction",
}

STORY_RELEASE_PATTERNS = (
    "release",
    "released",
    "launch",
    "launched",
    "announce",
    "announced",
    "introduce",
    "introduced",
    "now available",
    "rolling out",
    "rolls out",
    "open to",
    "发布",
    "推出",
    "上线",
    "开放",
    "面世",
    "可用",
)
STORY_MODEL_RELEASE_HOURS = 72
STORY_ENTITY_EVENT_HOURS = 72
STORY_POLICY_EVENT_HOURS = 120
STORY_MODEL_TOKEN_PATTERN = re.compile(r"[a-z][a-z0-9.]*|\d+(?:\.\d+)*")

STORY_VERSIONED_MODEL_PATTERN = re.compile(
    r"\b([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)[- ]+"
    r"(?:(?:开源|更新|发布|推出|开放|上线)\s*)?"
    r"(v\d+(?:\.\d+)+(?:-[a-z0-9]+)+)(?![a-z0-9_-]|\.\d)"
)
STORY_VERSIONED_RELEASE_PATTERNS = ("开源", "更新", "weights are out")
STORY_LEXICAL_EVENT_HOURS = 48
STORY_LEXICAL_WORD_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*")
STORY_LEXICAL_CJK_PATTERN = re.compile(r"[一-鿿]+")
STORY_LEXICAL_STOPWORDS = frozenset(
    """
    the a an and or but if then than so of in on at to for with from by as is are was were be been being
    it its this that these those their there they we you he she his her has have had will would can could
    should may might not no do does did into over after before about across under more most very just also
    only up out off per via new now today latest first best major company companies user users use uses using
    based build builds built make makes made get gets bring brings introduce introduces introducing introduced
    release releases released launch launches launched announce announces announced unveil unveils unveiled
    reveal reveals revealed report reports reported say says said according available availability general reach
    reaches reached expand expands expanded expanding partnership partnerships partner partners update updates
    updated support supports supported start starts started work works working help helps helped allow allows
    allowed give gives given take takes taken show shows shown find finds found open opens opened source sources
    project projects tool tools system systems service services platform platforms model models agent agents data
    your yours our ours their theirs block blocks blocked blocking ban bans banned banning
    halt halts halted halting stop stops stopped stopping prevent prevents prevented preventing
    refuse refuses refused reject rejects rejected
    ai llm llms github trending artificial intelligence hacker news hn show
    """.split()
)
STORY_LEXICAL_CJK_GENERIC = (
    "发布", "推出", "宣布", "公告", "正式", "全面", "可用", "上线", "更新", "扩大",
    "合作", "接入", "支持", "开源", "项目", "工具", "系统", "服务", "平台", "模型",
    "用户", "公司", "报道", "消息", "正在", "已经", "进行", "提供", "实现", "通过",
    "使用", "面向", "全新", "首次", "全球", "行业", "产品", "功能", "版本", "开发者",
    "研究", "报告", "数据", "一个", "目前", "今日", "最新",
)


def _pattern_key(value: str) -> str:
    text = value.lower()
    text = re.sub(r"[\W_]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


STORY_TERM_PATTERNS_NORMALIZED = {
    term: tuple(pattern for pattern in (_pattern_key(item) for item in patterns) if pattern)
    for term, patterns in STORY_TERM_PATTERNS.items()
}
STORY_ENTITY_LEXICAL_ALIASES = frozenset(
    pattern.replace(" ", "")
    for term in STORY_ENTITY_TERMS
    for pattern in STORY_TERM_PATTERNS_NORMALIZED.get(term, ())
)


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

CREATE TABLE IF NOT EXISTS favorites (
  item_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_favorites_created_at ON favorites(created_at);

CREATE TABLE IF NOT EXISTS featured_items (
  canonical_url TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  first_report_date TEXT NOT NULL,
  last_report_date TEXT NOT NULL,
  times_featured INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_featured_items_last_date ON featured_items(last_report_date);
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
        self.backfill_featured_items()
        self.conn.commit()

    def backfill_featured_items(self) -> None:
        self.conn.execute(
            """
            INSERT OR IGNORE INTO featured_items (
              canonical_url, item_id, first_report_date, last_report_date, times_featured
            )
            SELECT
              items.canonical_url,
              MAX(items.id),
              MIN(daily_reports.report_date),
              MAX(daily_reports.report_date),
              COUNT(DISTINCT daily_reports.report_date)
            FROM daily_reports
            JOIN items ON items.id = daily_reports.item_id
            GROUP BY items.canonical_url
            """
        )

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
                  metadata_json=CASE
                    WHEN json_type(items.metadata_json, '$.report_related_sources') = 'array'
                    THEN json_set(excluded.metadata_json, '$.report_related_sources',
                                  json_extract(items.metadata_json, '$.report_related_sources'))
                    ELSE excluded.metadata_json
                  END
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
        summary_prompt_version: int | None = None,
    ) -> None:
        current = self.conn.execute(
            "SELECT tags_json, metadata_json FROM items WHERE id = ?",
            (item_id,),
        ).fetchone()
        merged_tags = tags or []
        metadata: dict = {}
        if current:
            for tag in json.loads(current["tags_json"] or "[]"):
                if tag not in merged_tags:
                    merged_tags.append(tag)
            metadata = json.loads(current["metadata_json"] or "{}")
        if summary_prompt_version is not None:
            metadata["summary_prompt_version"] = summary_prompt_version
        self.conn.execute(
            """
            UPDATE items
            SET summary = ?, neutral_title = ?, importance = ?, tags_json = ?,
                metadata_json = ?, is_ai_related = ?
            WHERE id = ?
            """,
            (
                summary,
                neutral_title,
                importance,
                json.dumps(merged_tags, ensure_ascii=False),
                json.dumps(metadata, ensure_ascii=False),
                None if is_ai_related is None else int(is_ai_related),
                item_id,
            ),
        )
        self.conn.commit()

    def update_content_review(
        self,
        item_id: str,
        content_text: str | None,
        metadata: dict,
    ) -> None:
        self.conn.execute(
            """
            UPDATE items
            SET content_text = COALESCE(?, content_text),
                content_hash = COALESCE(?, content_hash),
                metadata_json = ?
            WHERE id = ?
            """,
            (
                content_text,
                text_hash(content_text),
                json.dumps(metadata, ensure_ascii=False),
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

    def item_by_id(self, item_id: str) -> NewsItem | None:
        row = self.conn.execute(
            "SELECT * FROM items WHERE id = ?",
            (item_id,),
        ).fetchone()
        return row_to_item(row) if row else None

    def favorite_ids(self, item_ids: Iterable[str] | None = None) -> set[str]:
        ids = list(dict.fromkeys(item_ids)) if item_ids is not None else None
        if ids is not None and not ids:
            return set()
        if ids is None:
            rows = self.conn.execute("SELECT item_id FROM favorites").fetchall()
        else:
            placeholders = ", ".join("?" for _ in ids)
            rows = self.conn.execute(
                f"SELECT item_id FROM favorites WHERE item_id IN ({placeholders})",
                ids,
            ).fetchall()
        return {str(row["item_id"]) for row in rows}

    def favorite_count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS count FROM favorites").fetchone()
        return int(row["count"] if row else 0)

    def set_favorite(self, item_id: str, favorite: bool) -> bool:
        if self.item_by_id(item_id) is None:
            raise KeyError(item_id)
        if favorite:
            self.conn.execute(
                """
                INSERT INTO favorites (item_id, created_at)
                VALUES (?, ?)
                ON CONFLICT(item_id) DO NOTHING
                """,
                (item_id, utcnow_iso()),
            )
        else:
            self.conn.execute("DELETE FROM favorites WHERE item_id = ?", (item_id,))
        self.conn.commit()
        return favorite

    def favorite_items(self, limit: int = 200) -> list[NewsItem]:
        rows = self.conn.execute(
            """
            SELECT items.*
            FROM favorites
            JOIN items ON items.id = favorites.item_id
            ORDER BY favorites.created_at DESC
            LIMIT ?
            """,
            (max(1, int(limit)),),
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

    def prior_report_items(self, report_date: str, days: int = 90) -> list[NewsItem]:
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
        history_days: int = 90,
        semantic_dedupe_days: int = 14,
    ) -> list[NewsItem]:
        cutoff, upper_bound = report_window(report_date, lookback_days)
        try:
            history_start = (
                datetime.strptime(report_date, "%Y-%m-%d") - timedelta(days=history_days)
            ).strftime("%Y-%m-%d")
        except ValueError:
            history_start = ""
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
              AND canonical_url NOT IN (
                SELECT canonical_url
                FROM featured_items
                WHERE last_report_date >= ? AND last_report_date < ?
              )
            ORDER BY
              CASE WHEN importance IS NULL THEN 1 ELSE 0 END,
              (COALESCE(importance, 0) + MIN(MAX(score, 0), 5)) DESC,
              score DESC,
              COALESCE(published_at, fetched_at) DESC
            """,
            (cutoff, upper_bound, cutoff, upper_bound, report_date, history_start, report_date),
        ).fetchall()
        loaded = [row_to_item(row) for row in rows]
        loaded = [item for item in loaded if item.metadata.get("content_status") != "rejected"]
        candidates = remove_story_duplicates(
            loaded,
            self.prior_report_items(report_date, days=min(history_days, semantic_dedupe_days)),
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
        candidates.sort(key=daily_rank_key, reverse=True)
        return candidates

    def select_daily_items(
        self,
        report_date: str,
        lookback_days: int,
        limit: int,
        max_per_source: int = 3,
        replace: bool = False,
        min_importance: float = 3.0,
        history_days: int = 90,
        semantic_dedupe_days: int = 14,
    ) -> list[NewsItem]:
        existing = self.report_items(report_date)
        if existing and not replace:
            return existing[:limit]
        candidates = self.daily_candidates(
            report_date,
            lookback_days,
            evaluated_only=True,
            min_importance=min_importance,
            history_days=history_days,
            semantic_dedupe_days=semantic_dedupe_days,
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
        prior = self.conn.execute(
            """
            SELECT items.canonical_url, items.id
            FROM daily_reports
            JOIN items ON items.id = daily_reports.item_id
            WHERE daily_reports.report_date = ?
            """,
            (report_date,),
        ).fetchall()
        featured_by_url = {row["canonical_url"]: row["id"] for row in prior}
        featured_by_url.update((item.canonical_url, item.id) for item in items)
        featured = list(featured_by_url.items())
        self.conn.executemany(
            """
            INSERT INTO featured_items (
              canonical_url, item_id, first_report_date, last_report_date, times_featured
            )
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(canonical_url) DO UPDATE SET
              item_id=excluded.item_id,
              last_report_date=excluded.last_report_date,
              times_featured=featured_items.times_featured + 1
            """,
            [(url, item_id, report_date, report_date) for url, item_id in featured],
        )
        self.conn.execute("DELETE FROM daily_reports WHERE report_date = ?", (report_date,))
        self.conn.executemany(
            """
            INSERT OR IGNORE INTO daily_reports (report_date, item_id, rank, created_at)
            VALUES (?, ?, ?, ?)
            """,
            [(report_date, item.id, rank, now) for rank, item in enumerate(items, start=1)],
        )
        self.conn.commit()

    def prune(self, days: int, report_history_days: int = 90) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        report_cutoff = (datetime.now() - timedelta(days=report_history_days)).strftime("%Y-%m-%d")
        self.conn.execute("DELETE FROM daily_reports WHERE report_date < ?", (report_cutoff,))
        self.conn.execute("DELETE FROM featured_items WHERE last_report_date < ?", (report_cutoff,))
        cursor = self.conn.execute(
            """
            DELETE FROM items
            WHERE COALESCE(published_at, fetched_at) < ?
              AND id NOT IN (SELECT item_id FROM daily_reports)
              AND id NOT IN (SELECT item_id FROM favorites)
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


def _model_release_keys(normalized: str) -> frozenset[str]:
    tokens = STORY_MODEL_TOKEN_PATTERN.findall(normalized)
    keys: set[str] = set()
    for width in (3, 4):
        for start in range(len(tokens) - width + 1):
            candidate = tokens[start : start + width]
            alpha_count = sum(bool(re.search(r"[a-z]", token)) for token in candidate)
            number_count = sum(bool(re.match(r"\d", token)) for token in candidate)
            if (
                re.match(r"[a-z]", candidate[0])
                and alpha_count >= 2
                and 1 <= number_count <= 2
            ):
                keys.add(" ".join(candidate))
    return frozenset(keys)


def _has_release_term(normalized: str) -> bool:
    for pattern in STORY_RELEASE_PATTERNS:
        if re.search(r"[\u4e00-\u9fff]", pattern):
            if pattern in normalized:
                return True
        elif re.search(rf"\b{re.escape(pattern)}\b", normalized):
            return True
    return False


def _published_within_hours(left: NewsItem, right: NewsItem, hours: int) -> bool:
    if not left.published_at or not right.published_at:
        return False
    try:
        left_at = datetime.fromisoformat(left.published_at)
        right_at = datetime.fromisoformat(right.published_at)
    except ValueError:
        return False
    if left_at.tzinfo is None:
        left_at = left_at.replace(tzinfo=timezone.utc)
    if right_at.tzinfo is None:
        right_at = right_at.replace(tzinfo=timezone.utc)
    return abs((left_at - right_at).total_seconds()) <= hours * 3600


def _simhash_from_grams(grams: set[str]) -> int:
    if not grams:
        return 0
    vector = [0] * 64
    for gram in grams:
        digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        for bit in range(64):
            vector[bit] += 1 if value & (1 << bit) else -1
    result = 0
    for bit, weight in enumerate(vector):
        if weight >= 0:
            result |= 1 << bit
    return result


@lru_cache(maxsize=4096)
def _story_lexical_tokens(
    item_id: str,
    canonical_url: str,
    title: str,
    neutral_title: str,
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    del item_id, canonical_url
    title_words = STORY_LEXICAL_WORD_PATTERN.findall(title)
    content_tokens = frozenset(
        word.lower()
        for word in title_words
        if len(word) >= 2
        and word.lower() not in STORY_LEXICAL_STOPWORDS
        and word.lower() not in STORY_ENTITY_LEXICAL_ALIASES
    )
    lowercase_tokens = frozenset(
        word.lower()
        for word in title_words
        if word.islower() and word.lower() in content_tokens
    )
    normalized = _normalized_story_text(" ".join(part for part in (neutral_title, title) if part))
    cjk_tokens = set()
    for chunk in STORY_LEXICAL_CJK_PATTERN.findall(normalized):
        for index in range(max(0, len(chunk) - 2)):
            gram = chunk[index : index + 3]
            if not any(generic in gram for generic in STORY_LEXICAL_CJK_GENERIC):
                cjk_tokens.add(gram)
    return lowercase_tokens, content_tokens, frozenset(cjk_tokens)


def story_lexical_tokens(
    item: NewsItem,
) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    return _story_lexical_tokens(
        item.id,
        item.canonical_url,
        item.title,
        item.neutral_title or "",
    )


@lru_cache(maxsize=4096)
def _story_signature(item_id: str, canonical_url: str, text_value: str) -> dict[str, object]:
    del item_id, canonical_url
    raw_normalized = title_key(text_value)
    normalized = _normalized_story_text(text_value)
    compact = _story_compact_text(normalized)
    if len(compact) <= 2:
        grams = {compact} if compact else set()
    else:
        grams = {compact[index : index + 2] for index in range(len(compact) - 1)}
    terms = _story_terms(normalized, compact)
    release = _has_release_term(raw_normalized)
    return {
        "normalized": normalized,
        "compact": compact,
        "grams": grams,
        "terms": terms,
        "model_release_keys": _model_release_keys(normalized),
        "release": release,
        "versioned_model_keys": frozenset(STORY_VERSIONED_MODEL_PATTERN.findall(text_value.lower())),
        "versioned_release": release or any(
            pattern in raw_normalized for pattern in STORY_VERSIONED_RELEASE_PATTERNS
        ),
        "simhash": _simhash_from_grams(grams),
    }


def story_signature(item: NewsItem) -> dict[str, object]:
    return _story_signature(item.id, item.canonical_url, story_text(item))


def story_terms(item: NewsItem) -> set[str]:
    return story_signature(item)["terms"]


def story_simhash(item: NewsItem) -> int:
    return int(story_signature(item)["simhash"])


def story_similarity(left: NewsItem, right: NewsItem) -> float:
    left_grams = story_grams(left)
    right_grams = story_grams(right)
    if not left_grams or not right_grams:
        return 0.0
    overlap = len(left_grams & right_grams)
    return max(overlap / len(left_grams | right_grams), overlap / min(len(left_grams), len(right_grams)))


def story_hash_similarity(left: NewsItem, right: NewsItem) -> float:
    distance = (story_simhash(left) ^ story_simhash(right)).bit_count()
    return 1.0 - distance / 64.0


def same_story(left: NewsItem, right: NewsItem) -> bool:
    if left.id == right.id or left.canonical_url == right.canonical_url:
        return True
    left_signature = story_signature(left)
    right_signature = story_signature(right)
    left_versions = left_signature["versioned_model_keys"]
    right_versions = right_signature["versioned_model_keys"]
    if (
        left_versions
        and right_versions
        and left_signature["versioned_release"]
        and right_signature["versioned_release"]
    ):
        # Exact model identifiers take precedence over fuzzy title fragments.
        return bool(left_versions & right_versions) and _published_within_hours(
            left, right, STORY_MODEL_RELEASE_HOURS
        )
    left_terms = left_signature["terms"]
    right_terms = right_signature["terms"]
    shared_terms = left_terms & right_terms
    shared_object_terms = shared_terms & STORY_OBJECT_TERMS
    similarity = story_similarity(left, right)
    shared_model_release_keys = (
        left_signature["model_release_keys"] & right_signature["model_release_keys"]
    )
    if (
        shared_model_release_keys
        and left_signature["release"]
        and right_signature["release"]
        and _published_within_hours(left, right, STORY_MODEL_RELEASE_HOURS)
    ):
        return True
    if (
        shared_terms & STORY_ENTITY_TERMS
        and STORY_EVENT_TERMS.issubset(shared_terms)
    ):
        return True
    if (
        shared_terms & STORY_ENTITY_TERMS
        and shared_terms & STORY_ENTITY_EVENT_TERMS
        and _published_within_hours(left, right, STORY_ENTITY_EVENT_HOURS)
    ):
        return True
    if (
        shared_terms & STORY_ENTITY_TERMS
        and "restrict" in shared_terms
        and shared_terms & STORY_POLICY_EVENT_TERMS
        and _published_within_hours(left, right, STORY_POLICY_EVENT_HOURS)
    ):
        return True
    if (
        shared_terms & STORY_ENTITY_TERMS
        and _published_within_hours(left, right, STORY_LEXICAL_EVENT_HOURS)
    ):
        # General lexical fallback for same-day coverage of one breaking event.
        # Character-bigram similarity undercounts paraphrases and place aliases,
        # so use shared distinctive content words instead of a brittle threshold.
        # Require a lowercase/shared content word plus another specific word, or
        # two shared CJK trigrams.
        left_lowercase, left_lexical, left_cjk = story_lexical_tokens(left)
        right_lowercase, right_lexical, right_cjk = story_lexical_tokens(right)
        shared_lexical = left_lexical & right_lexical
        shared_common = (left_lowercase | right_lowercase) & shared_lexical
        if (shared_common and len(shared_lexical) >= 2) or len(left_cjk & right_cjk) >= 2:
            return True
    if similarity >= 0.62 and len(shared_terms) >= 2 and shared_object_terms:
        return True
    if similarity >= 0.46 and len(shared_terms) >= 3 and shared_object_terms:
        return True
    if similarity >= 0.35 and len(shared_terms) >= 4 and shared_object_terms:
        return True
    if (
        story_hash_similarity(left, right) >= 0.88
        and len(shared_terms) >= 2
        and shared_object_terms
    ):
        return True
    return False


def remove_story_duplicates(
    items: list[NewsItem],
    already_shown: Iterable[NewsItem] = (),
    debug_log_path: Path | None = None,
    report_date: str | None = None,
    duplicate_groups: list[list[str]] | None = None,
) -> list[NewsItem]:
    selected: list[NewsItem] = []
    seen = list(already_shown)
    historical_count = len(seen)
    debug_rows: list[dict[str, object]] = []
    for item in items:
        duplicate = next((existing for existing in seen if same_story(item, existing)), None)
        if duplicate:
            if duplicate_groups is not None:
                duplicate_groups.append([duplicate.id, item.id])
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
                        "simhash_similarity": round(story_hash_similarity(item, duplicate), 4),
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


def deduplicate_local_events(
    items: list[NewsItem],
    already_shown: Iterable[NewsItem] = (),
) -> tuple[list[NewsItem], list[list[str]]]:
    duplicate_groups: list[list[str]] = []
    unique = remove_story_duplicates(
        items,
        already_shown,
        duplicate_groups=duplicate_groups,
    )
    return unique, duplicate_groups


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
