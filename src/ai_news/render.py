from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from dateutil import parser as date_parser
from jinja2 import Environment, select_autoescape

from .models import NewsItem
from .score import ranking_score


LOCAL_TZ = ZoneInfo("Asia/Shanghai")


def item_datetime(item: NewsItem) -> datetime:
    raw = item.published_at or item.fetched_at
    try:
        parsed = date_parser.parse(raw)
    except (TypeError, ValueError):
        parsed = datetime.now(timezone.utc)
    if not parsed.tzinfo:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(LOCAL_TZ)


def day_key(item: NewsItem) -> str:
    return item_datetime(item).strftime("%Y-%m-%d")


def display_time(item: NewsItem) -> str:
    return item_datetime(item).strftime("%m-%d %H:%M")


def display_time_label(item: NewsItem) -> str:
    if item.metadata.get("time_kind") == "trending_observed":
        return f"趋势采集 {display_time(item)}"
    return f"发布 {display_time(item)}"


def display_extra_meta(item: NewsItem) -> list[str]:
    values: list[str] = []
    stars_today = item.metadata.get("stars_today")
    if stars_today:
        values.append(f"今日 +{stars_today} stars")
    created_at = item.metadata.get("created_at")
    if created_at:
        values.append(f"项目创建 {format_short_date(str(created_at))}")
    pushed_at = item.metadata.get("pushed_at")
    if pushed_at:
        values.append(f"最近 push {format_short_date(str(pushed_at))}")
    return values


def format_short_date(value: str) -> str:
    try:
        parsed = date_parser.parse(value)
    except (TypeError, ValueError):
        return value[:10]
    if not parsed.tzinfo:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(LOCAL_TZ).strftime("%Y-%m-%d")


def display_title(item: NewsItem) -> str:
    return item.neutral_title or item.title


def display_url(item: NewsItem) -> str:
    hostname = (urlparse(item.url).hostname or "").lower()
    if hostname == "reddit.com" or hostname.endswith(".reddit.com"):
        discussion_url = str(item.metadata.get("discussion_url") or item.metadata.get("feed_id") or "")
        if (urlparse(discussion_url).hostname or "").lower() == "news.ycombinator.com":
            return discussion_url
    return item.url


def display_related_sources(item: NewsItem) -> list[tuple[str, str]]:
    sources = item.metadata.get("report_related_sources")
    if not isinstance(sources, list):
        return []
    links = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        label, url = source.get("label"), source.get("url")
        if isinstance(label, str) and isinstance(url, str) and url.startswith(("https://", "http://")):
            links.append((label, url))
    return links


def search_text(item: NewsItem) -> str:
    parts = [
        item.title,
        item.neutral_title or "",
        item.summary or "",
        item.raw_excerpt or "",
        item.source_name,
        " ".join(item.tags),
    ]
    return " ".join(part for part in parts if part)


def build_search_entries(pages: dict[str, list[NewsItem]], days: list[str]) -> list[dict[str, object]]:
    seen: set[str] = set()
    entries: list[dict[str, object]] = []
    for day in days:
        for rank, item in enumerate(pages.get(day, []), start=1):
            if item.id in seen:
                continue
            seen.add(item.id)
            entries.append({"item": item, "report_date": day, "rank": rank})
    return entries


def render_site(
    items: list[NewsItem],
    public_dir: Path,
    keep_days: int,
    report_date: str | None = None,
    daily_pages: dict[str, list[NewsItem]] | None = None,
    favorite_ids: set[str] | None = None,
    favorites: list[NewsItem] | None = None,
) -> None:
    public_dir.mkdir(parents=True, exist_ok=True)
    (public_dir / "days").mkdir(parents=True, exist_ok=True)
    (public_dir / "assets").mkdir(parents=True, exist_ok=True)
    write_css(public_dir / "assets" / "style.css")
    write_app_js(public_dir / "assets" / "app.js")

    now = datetime.now(LOCAL_TZ)
    report_day = report_date or now.strftime("%Y-%m-%d")
    favorite_ids = favorite_ids or set()
    favorites = favorites or []
    favorites_count = len(favorites)
    asset_version = current_asset_version()
    env = Environment(autoescape=select_autoescape(["html", "xml"]))
    env.filters["display_time"] = display_time
    env.filters["display_time_label"] = display_time_label
    env.filters["display_title"] = display_title
    env.filters["display_url"] = display_url
    env.filters["ranking_score"] = ranking_score
    env.filters["display_extra_meta"] = display_extra_meta
    env.filters["display_related_sources"] = display_related_sources
    env.filters["search_text"] = search_text

    index_template = env.from_string(INDEX_TEMPLATE)
    day_template = env.from_string(DAY_TEMPLATE)
    search_template = env.from_string(SEARCH_TEMPLATE)
    available_days = sorted(set(daily_pages or {}) | {report_day}, reverse=True)[:keep_days]
    history_days = history_entries(available_days, report_day)
    page_items = {day: list(day_items) for day, day_items in (daily_pages or {}).items()}
    page_items.setdefault(report_day, list(items))
    search_entries = build_search_entries(page_items, available_days)

    html = day_template.render(
        day=report_day,
        items=items,
        generated_at=now.strftime("%Y-%m-%d %H:%M:%S %Z"),
        history_days=history_entries(available_days, report_day, prefix=""),
        favorite_ids=favorite_ids,
        favorites_count=favorites_count,
        asset_version=asset_version,
    )
    (public_dir / "days" / f"{report_day}.html").write_text(html, encoding="utf-8")

    for day, day_items in (daily_pages or {}).items():
        if day == report_day:
            continue
        html = day_template.render(
            day=day,
            items=day_items,
            generated_at=now.strftime("%Y-%m-%d %H:%M:%S %Z"),
            history_days=history_entries(available_days, day, prefix=""),
            favorite_ids=favorite_ids,
            favorites_count=favorites_count,
            asset_version=asset_version,
        )
        (public_dir / "days" / f"{day}.html").write_text(html, encoding="utf-8")

    html = index_template.render(
        items=items,
        keep_days=keep_days,
        report_date=report_day,
        generated_at=now.strftime("%Y-%m-%d %H:%M:%S %Z"),
        total_items=len(items),
        source_count=len({item.source_id for item in items}),
        top_items=items,
        history_days=history_days,
        favorite_ids=favorite_ids,
        favorites_count=favorites_count,
        asset_version=asset_version,
    )
    (public_dir / "index.html").write_text(html, encoding="utf-8")

    html = search_template.render(
        entries=search_entries,
        search_days=len(available_days),
        search_total=len(search_entries),
        generated_at=now.strftime("%Y-%m-%d %H:%M:%S %Z"),
        favorite_ids=favorite_ids,
        favorites_count=favorites_count,
        asset_version=asset_version,
    )
    (public_dir / "search.html").write_text(html, encoding="utf-8")

    render_favorites_page(
        favorites,
        public_dir,
        favorite_ids=favorite_ids,
        generated_at=now.strftime("%Y-%m-%d %H:%M:%S %Z"),
    )


def render_favorites_page(
    items: list[NewsItem],
    public_dir: Path,
    *,
    favorite_ids: set[str] | None = None,
    generated_at: str | None = None,
) -> None:
    public_dir.mkdir(parents=True, exist_ok=True)
    (public_dir / "assets").mkdir(parents=True, exist_ok=True)
    favorite_ids = favorite_ids if favorite_ids is not None else {item.id for item in items}
    asset_version = current_asset_version()
    env = Environment(autoescape=select_autoescape(["html", "xml"]))
    env.filters["display_time"] = display_time
    env.filters["display_time_label"] = display_time_label
    env.filters["display_title"] = display_title
    env.filters["display_url"] = display_url
    env.filters["ranking_score"] = ranking_score
    env.filters["display_extra_meta"] = display_extra_meta
    template = env.from_string(FAVORITES_TEMPLATE)
    html = template.render(
        items=items,
        favorite_ids=favorite_ids,
        favorites_count=len(items),
        asset_version=asset_version,
        generated_at=generated_at or datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S %Z"),
    )
    (public_dir / "favorites.html").write_text(html, encoding="utf-8")


def history_entries(days: list[str], current_day: str, prefix: str = "days/") -> list[dict[str, str | bool]]:
    return [
        {
            "day": day,
            "href": f"{prefix}{day}.html",
            "current": day == current_day,
        }
        for day in days
    ]


def write_css(path: Path) -> None:
    path.write_text(STYLE_CSS, encoding="utf-8")


def write_app_js(path: Path) -> None:
    path.write_text(APP_JS, encoding="utf-8")


def current_asset_version() -> str:
    return hashlib.sha1(f"{STYLE_CSS}\n{APP_JS}".encode("utf-8")).hexdigest()[:12]


INDEX_TEMPLATE = """{% macro favorite_button(item, favorite_ids) -%}
<button class="favorite-toggle" type="button" data-item-id="{{ item.id }}" aria-pressed="{{ 'true' if item.id in favorite_ids else 'false' }}">{% if item.id in favorite_ids %}★ 已收藏{% else %}☆ 收藏{% endif %}</button>
{%- endmacro %}
{% macro render_item(item, favorite_ids) -%}
<article class="news-item" data-item-id="{{ item.id }}">
  <div class="item-main">
    <div class="item-heading">
      <a class="item-title" href="{{ item|display_url }}" target="_blank" rel="noreferrer">{{ item|display_title }}</a>
      <div class="item-actions">{{ favorite_button(item, favorite_ids) }}</div>
    </div>
    <div class="item-copy">
    {% if item.summary %}
    <p class="summary">{{ item.summary }}</p>
    {% elif item.raw_excerpt %}
    <p class="summary">{{ item.raw_excerpt[:220] }}</p>
    {% endif %}
    <div class="meta">
      <span class="source">{{ item.source_name }}</span>
      {% for label, url in item|display_related_sources %}<span><a href="{{ url }}" target="_blank" rel="noreferrer">{{ label }}</a></span>{% endfor %}
      <span>{{ item|display_time_label }}</span>
      {% for value in item|display_extra_meta %}<span>{{ value }}</span>{% endfor %}
      <span>综合分 {{ "%.1f"|format(item|ranking_score) }}/10</span>
      {% if item.importance is not none %}<span>重要性 {{ "%.1f"|format(item.importance) }}/5</span>{% endif %}
    </div>
    {% if item.tags %}
    <div class="tags">
      {% for tag in item.tags %}<span class="tag">{{ tag }}</span>{% endfor %}
    </div>
    {% endif %}
    </div>
  </div>
</article>
{%- endmacro %}
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="icon" href="data:,">
  <title>AI 资讯日报</title>
  <link rel="stylesheet" href="assets/style.css?v={{ asset_version }}">
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <h1>AI 资讯日报</h1>
      <p>{{ report_date }} · Top {{ total_items }} · {{ source_count }} 个来源 · 生成于 {{ generated_at }}</p>
    </div>
    <nav class="topnav" aria-label="页面导航">
      <a href="search.html">搜索</a>
      <a href="favorites.html">我的收藏 <span class="favorite-count" data-favorite-count>{{ favorites_count }}</span></a>
    </nav>
  </header>

  <main class="layout">
    {% if history_days %}
    <nav class="history-strip" aria-label="最近日报">
      {% for entry in history_days %}
      <a href="{{ entry.href }}" {% if entry.current %}aria-current="page"{% endif %}>{{ entry.day }}</a>
      {% endfor %}
    </nav>
    {% endif %}

    <section class="section">
      <div class="section-title">
        <h2>今日 Top{{ total_items }}</h2>
        <form class="tag-search-form" action="search.html" method="get">
          <input class="tag-search" type="search" name="q" placeholder="搜索 7 天内容…" aria-label="搜索标签" title="搜索最近 7 天日报的标题、摘要、标签和来源，多个关键词用空格分隔" autocomplete="off">
          <button class="tag-search-button" type="submit">搜索</button>
        </form>
      </div>
      <div class="news-list">
        {% for item in top_items %}
        {{ render_item(item, favorite_ids) }}
        {% else %}
        <p class="empty">暂无内容。运行 <code>uv run ai-news refresh</code> 后刷新页面。</p>
        {% endfor %}
      </div>
    </section>

  </main>
  <script src="assets/app.js?v={{ asset_version }}" defer></script>
</body>
</html>
"""


DAY_TEMPLATE = """{% macro favorite_button(item, favorite_ids) -%}
<button class="favorite-toggle" type="button" data-item-id="{{ item.id }}" aria-pressed="{{ 'true' if item.id in favorite_ids else 'false' }}">{% if item.id in favorite_ids %}★ 已收藏{% else %}☆ 收藏{% endif %}</button>
{%- endmacro %}
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="icon" href="data:,">
  <title>{{ day }} · AI 资讯聚合</title>
  <link rel="stylesheet" href="../assets/style.css?v={{ asset_version }}">
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <h1>{{ day }}</h1>
      <p>Top {{ items|length }} · 生成于 {{ generated_at }}</p>
    </div>
    <nav class="topnav" aria-label="页面导航">
      <a href="../index.html">首页</a>
      <a href="../search.html">搜索</a>
      <a href="../favorites.html">我的收藏 <span class="favorite-count" data-favorite-count>{{ favorites_count }}</span></a>
    </nav>
  </header>
  <main class="layout">
    {% if history_days %}
    <nav class="history-strip" aria-label="最近日报">
      {% for entry in history_days %}
      <a href="{{ entry.href }}" {% if entry.current %}aria-current="page"{% endif %}>{{ entry.day }}</a>
      {% endfor %}
    </nav>
    {% endif %}

    <section class="section">
      <div class="section-title">
        <h2>{{ day }} Top{{ items|length }}</h2>
        <form class="tag-search-form" action="../search.html" method="get">
          <input class="tag-search" type="search" name="q" placeholder="搜索 7 天内容…" aria-label="搜索标签" title="搜索最近 7 天日报的标题、摘要、标签和来源，多个关键词用空格分隔" autocomplete="off">
          <button class="tag-search-button" type="submit">搜索</button>
        </form>
      </div>
      <div class="news-list">
        {% for item in items %}
        <article class="news-item" data-item-id="{{ item.id }}">
          <div class="item-main">
            <div class="item-heading">
              <a class="item-title" href="{{ item|display_url }}" target="_blank" rel="noreferrer">{{ item|display_title }}</a>
              <div class="item-actions">{{ favorite_button(item, favorite_ids) }}</div>
            </div>
            <div class="item-copy">
            {% if item.summary %}
            <p class="summary">{{ item.summary }}</p>
            {% elif item.raw_excerpt %}
            <p class="summary">{{ item.raw_excerpt[:260] }}</p>
            {% endif %}
            <div class="meta">
              <span class="source">{{ item.source_name }}</span>
              {% for label, url in item|display_related_sources %}<span><a href="{{ url }}" target="_blank" rel="noreferrer">{{ label }}</a></span>{% endfor %}
              <span>{{ item|display_time_label }}</span>
              {% for value in item|display_extra_meta %}<span>{{ value }}</span>{% endfor %}
              <span>综合分 {{ "%.1f"|format(item|ranking_score) }}/10</span>
              {% if item.importance is not none %}<span>重要性 {{ "%.1f"|format(item.importance) }}/5</span>{% endif %}
            </div>
            {% if item.tags %}
            <div class="tags">
              {% for tag in item.tags %}<span class="tag">{{ tag }}</span>{% endfor %}
            </div>
            {% endif %}
            </div>
          </div>
        </article>
        {% endfor %}
      </div>
    </section>
  </main>
  <script src="../assets/app.js?v={{ asset_version }}" defer></script>
</body>
</html>
"""


FAVORITES_TEMPLATE = """{% macro favorite_button(item, favorite_ids) -%}
<button class="favorite-toggle" type="button" data-item-id="{{ item.id }}" aria-pressed="{{ 'true' if item.id in favorite_ids else 'false' }}">{% if item.id in favorite_ids %}★ 已收藏{% else %}☆ 收藏{% endif %}</button>
{%- endmacro %}
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="icon" href="data:,">
  <title>我的收藏 · AI 资讯日报</title>
  <link rel="stylesheet" href="assets/style.css?v={{ asset_version }}">
</head>
<body data-page="favorites">
  <header class="topbar">
    <div class="topbar-inner">
      <h1>我的收藏</h1>
      <p><span data-favorite-count>{{ favorites_count }}</span> 篇文章 · 收藏不会随 7 天清理删除 · 生成于 {{ generated_at }}</p>
    </div>
    <nav class="topnav" aria-label="页面导航">
      <a href="index.html">返回日报</a>
      <a href="search.html">搜索</a>
    </nav>
  </header>
  <main class="layout">
    <section class="section">
      <div class="section-title">
        <h2>以后慢慢读</h2>
        <form class="tag-search-form" action="search.html" method="get">
          <input class="tag-search" type="search" name="q" placeholder="搜索 7 天内容…" aria-label="搜索标签" title="搜索最近 7 天日报的标题、摘要、标签和来源，多个关键词用空格分隔" autocomplete="off">
          <button class="tag-search-button" type="submit">搜索</button>
        </form>
      </div>
      <div class="news-list">
        {% for item in items %}
        <article class="news-item" data-item-id="{{ item.id }}">
          <div class="item-main">
            <div class="item-heading">
              <a class="item-title" href="{{ item|display_url }}" target="_blank" rel="noreferrer">{{ item|display_title }}</a>
              <div class="item-actions">{{ favorite_button(item, favorite_ids) }}</div>
            </div>
            <div class="item-copy">
            {% if item.summary %}
            <p class="summary">{{ item.summary }}</p>
            {% elif item.raw_excerpt %}
            <p class="summary">{{ item.raw_excerpt[:260] }}</p>
            {% endif %}
            <div class="meta">
              <span class="source">{{ item.source_name }}</span>
              <span>{{ item|display_time_label }}</span>
              {% for value in item|display_extra_meta %}<span>{{ value }}</span>{% endfor %}
              <span>综合分 {{ "%.1f"|format(item|ranking_score) }}/10</span>
              {% if item.importance is not none %}<span>重要性 {{ "%.1f"|format(item.importance) }}/5</span>{% endif %}
            </div>
            {% if item.tags %}
            <div class="tags">
              {% for tag in item.tags %}<span class="tag">{{ tag }}</span>{% endfor %}
            </div>
            {% endif %}
            </div>
          </div>
        </article>
        {% endfor %}
        <p class="empty" id="favorites-empty"{% if items %} hidden{% endif %}>还没有收藏。返回日报，点击文章右上角的“☆ 收藏”即可保存。</p>
      </div>
    </section>
  </main>
  <script src="assets/app.js?v={{ asset_version }}" defer></script>
</body>
</html>
"""


SEARCH_TEMPLATE = """{% macro favorite_button(item, favorite_ids) -%}
<button class="favorite-toggle" type="button" data-item-id="{{ item.id }}" aria-pressed="{{ 'true' if item.id in favorite_ids else 'false' }}">{% if item.id in favorite_ids %}★ 已收藏{% else %}☆ 收藏{% endif %}</button>
{%- endmacro %}
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="icon" href="data:,">
  <title>搜索 · AI 资讯日报</title>
  <link rel="stylesheet" href="assets/style.css?v={{ asset_version }}">
</head>
<body data-page="search">
  <header class="topbar">
    <div class="topbar-inner">
      <h1>搜索</h1>
      <p>最近 {{ search_days }} 天 · <span data-search-count>{{ search_total }}</span> 篇文章 · 生成于 {{ generated_at }}</p>
    </div>
    <nav class="topnav" aria-label="页面导航">
      <a href="index.html">返回日报</a>
      <a href="favorites.html">我的收藏 <span class="favorite-count" data-favorite-count>{{ favorites_count }}</span></a>
    </nav>
  </header>
  <main class="layout">
    <section class="section">
      <div class="section-title">
        <h2>最近 {{ search_days }} 天文章</h2>
        <form class="tag-search-form" action="search.html" method="get">
          <input class="tag-search" type="search" name="q" placeholder="搜索标题、摘要、标签…" aria-label="搜索标签" title="搜索最近 7 天日报的标题、摘要、标签和来源，多个关键词用空格分隔" autocomplete="off" data-tag-search>
          <button class="tag-search-button" type="submit">搜索</button>
        </form>
      </div>
      <div class="news-list">
        {% for entry in entries %}
        <article class="news-item" data-item-id="{{ entry.item.id }}" data-report-date="{{ entry.report_date }}" data-search-text="{{ entry.item|search_text }} {{ entry.report_date }}">
          <div class="item-main">
            <div class="item-heading">
              <a class="item-title" href="{{ entry.item|display_url }}" target="_blank" rel="noreferrer">{{ entry.item|display_title }}</a>
              <div class="item-actions">{{ favorite_button(entry.item, favorite_ids) }}</div>
            </div>
            <div class="item-copy">
            {% if entry.item.summary %}
            <p class="summary">{{ entry.item.summary }}</p>
            {% elif entry.item.raw_excerpt %}
            <p class="summary">{{ entry.item.raw_excerpt[:260] }}</p>
            {% endif %}
            <div class="meta">
              <span class="source">{{ entry.item.source_name }}</span>
              <span class="report-date">{{ entry.report_date }} · 第 {{ entry.rank }} 条</span>
              <span>{{ entry.item|display_time_label }}</span>
              {% for value in entry.item|display_extra_meta %}<span>{{ value }}</span>{% endfor %}
              <span>综合分 {{ "%.1f"|format(entry.item|ranking_score) }}/10</span>
              {% if entry.item.importance is not none %}<span>重要性 {{ "%.1f"|format(entry.item.importance) }}/5</span>{% endif %}
            </div>
            {% if entry.item.tags %}
            <div class="tags">
              {% for tag in entry.item.tags %}<span class="tag">{{ tag }}</span>{% endfor %}
            </div>
            {% endif %}
            </div>
          </div>
        </article>
        {% else %}
        <p class="empty">最近 {{ search_days }} 天没有可搜索的文章。</p>
        {% endfor %}
        <p class="empty search-empty" data-search-empty hidden>没有匹配标签的文章。</p>
      </div>
    </section>
  </main>
  <script src="assets/app.js?v={{ asset_version }}" defer></script>
</body>
</html>
"""


STYLE_CSS = """
:root {
  color-scheme: light;
  --bg: #f6f7f9;
  --text: #1f2933;
  --muted: #65717f;
  --line: #d9dee5;
  --surface: #ffffff;
  --accent: #0f766e;
  --tag-bg: #eef6f4;
  --tag-text: #0f625b;
  --code-bg: #eef0f3;
}

* {
  box-sizing: border-box;
}

body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  font-size: 15px;
  line-height: 1.5;
  text-rendering: optimizeLegibility;
  overflow-wrap: anywhere;
}

a {
  color: inherit;
}

.topbar {
  background: var(--surface);
  border-bottom: 1px solid var(--line);
}

.topbar-inner,
.topbar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.topbar {
  padding: 28px clamp(18px, 4vw, 56px) 18px;
}

.topbar-inner {
  width: min(1120px, 100%);
}

h1,
h2,
p {
  margin: 0;
}

h1 {
  font-size: 28px;
  line-height: 1.2;
  font-weight: 750;
  letter-spacing: 0;
}

.topbar p,
.meta {
  color: var(--muted);
}

.back {
  color: var(--accent);
  text-decoration: none;
  font-weight: 650;
}

.topnav {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  align-items: center;
  justify-content: flex-end;
}

.topnav a {
  color: var(--accent);
  text-decoration: none;
  font-weight: 650;
}

.topnav .favorite-count,
.favorite-count {
  display: inline-flex;
  min-width: 22px;
  min-height: 22px;
  align-items: center;
  justify-content: center;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--tag-bg);
  color: var(--tag-text);
  font-size: 12px;
  line-height: 1;
}

.layout {
  width: min(1120px, calc(100vw - 32px));
  margin: 22px auto 56px;
}

.history-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 0 0 18px;
}

.history-strip a,
.history-list a {
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--text);
  text-decoration: none;
}

.history-strip a {
  padding: 7px 10px;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.2;
}

.history-strip a[aria-current="page"],
.history-list a[aria-current="page"] {
  border-color: var(--accent);
  color: var(--accent);
}

.history-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 10px;
}

.history-list a {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 48px;
  padding: 12px 14px;
  border-radius: 8px;
}

.history-list strong {
  color: var(--accent);
  font-size: 13px;
}

.section {
  margin: 0 0 28px;
}

.section-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 0 0 10px;
  border-bottom: 1px solid var(--line);
}

.section-title h2 {
  font-size: 18px;
  line-height: 1.3;
  font-weight: 700;
}

.section-title a {
  color: var(--accent);
  text-decoration: none;
  font-size: 14px;
}

.tag-search-form {
  display: flex;
  align-items: center;
  gap: 6px;
}

.tag-search {
  width: min(230px, 40vw);
  min-height: 34px;
  padding: 6px 11px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  color: var(--text);
  font: inherit;
  font-size: 13px;
}

.tag-search-button {
  min-height: 34px;
  padding: 6px 12px;
  border: 1px solid var(--accent);
  border-radius: 999px;
  background: var(--accent);
  color: #ffffff;
  font: inherit;
  font-size: 13px;
  font-weight: 650;
  cursor: pointer;
  white-space: nowrap;
}

.tag-search-button:hover {
  filter: brightness(0.95);
}

.tag-search-button:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.tag-search:focus {
  outline: 2px solid var(--accent);
  outline-offset: 1px;
  border-color: var(--accent);
}

.news-list {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
  overflow: hidden;
}

.news-item {
  padding: 16px;
  border-bottom: 1px solid var(--line);
}

.news-item:last-child {
  border-bottom: 0;
}

.item-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.item-copy {
  min-width: 0;
  margin-top: 7px;
}

.item-actions {
  display: flex;
  justify-content: flex-end;
  flex: 0 0 auto;
}

.item-title {
  display: inline-block;
  flex: 1 1 auto;
  min-width: 0;
  font-size: 16px;
  line-height: 1.45;
  font-weight: 700;
  text-decoration: none;
  overflow-wrap: anywhere;
}

.item-title:hover {
  color: var(--accent);
}

.favorite-toggle {
  flex: 0 0 auto;
  min-height: 30px;
  padding: 4px 10px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  color: var(--muted);
  font: inherit;
  font-size: 12px;
  font-weight: 650;
  line-height: 1.2;
  cursor: pointer;
  white-space: nowrap;
}

.favorite-toggle:hover {
  border-color: #c99500;
  color: #7a5700;
  background: #fffbeb;
}

.favorite-toggle[aria-pressed="true"] {
  border-color: #d6a600;
  background: #fff5c2;
  color: #7a5700;
}

.favorite-toggle:disabled {
  cursor: wait;
  opacity: 0.65;
}

.summary {
  color: #394653;
  overflow-wrap: anywhere;
}

.meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 8px;
  font-size: 13px;
  line-height: 1.4;
}

.meta span {
  display: inline-flex;
  align-items: center;
  min-width: 0;
}

.meta span + span::before {
  content: "";
  width: 3px;
  height: 3px;
  margin-right: 10px;
  border-radius: 50%;
  background: var(--line);
}

.meta .source {
  color: var(--text);
  font-weight: 650;
}

.meta .source::before,
.meta .source + span::before {
  content: none;
  width: 0;
  margin: 0;
}

.meta .report-date {
  color: var(--accent);
  font-weight: 600;
}

.tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 9px;
}

.tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--tag-bg);
  color: var(--tag-text);
  font-size: 12px;
  line-height: 1.55;
  font-weight: 600;
}

.news-item[hidden] {
  display: none;
}

.search-empty {
  border-top: 1px solid var(--line);
}

.empty {
  padding: 16px;
  color: var(--muted);
}

code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  background: var(--code-bg);
  padding: 2px 5px;
  border-radius: 5px;
}

@media (max-width: 720px) {
  .topbar {
    display: block;
    padding: 22px 16px 16px;
  }

  .topbar-inner {
    display: block;
  }

  .back {
    display: inline-block;
    margin-top: 12px;
  }

  .topnav {
    justify-content: flex-start;
    margin-top: 12px;
  }

  .section-title {
    flex-wrap: wrap;
  }

  .tag-search-form {
    width: 100%;
  }

  .tag-search {
    flex: 1 1 auto;
    width: auto;
    min-width: 0;
  }

  .summary {
    max-width: none;
  }

  .item-actions {
    justify-content: flex-end;
  }
}
"""


APP_JS = r"""
(() => {
  const buttons = Array.from(document.querySelectorAll(".favorite-toggle"));
  const countNodes = Array.from(document.querySelectorAll("[data-favorite-count]"));
  const searchInput = document.querySelector("[data-tag-search]");
  const searchEmpty = document.querySelector("[data-search-empty]");
  const searchCountNodes = Array.from(document.querySelectorAll("[data-search-count]"));

  function updateButton(button, favorite) {
    button.setAttribute("aria-pressed", favorite ? "true" : "false");
    button.textContent = favorite ? "★ 已收藏" : "☆ 收藏";
  }

  function updateCount(count) {
    const value = Number.isFinite(count) ? count : 0;
    countNodes.forEach((node) => {
      node.textContent = String(value);
    });
  }

  function updateSearchCount(count) {
    const value = Number.isFinite(count) ? count : 0;
    searchCountNodes.forEach((node) => {
      node.textContent = String(value);
    });
  }

  function currentNewsItems() {
    return Array.from(document.querySelectorAll(".news-list .news-item"));
  }

  function normalizeSearchText(value) {
    return String(value || "").toLowerCase().replace(/\s+/g, "");
  }

  function termMatchesSearch(term, haystack) {
    if (!term) {
      return true;
    }
    if (haystack.includes(term)) {
      return true;
    }
    // Allow "kimi3.2" to match "Kimi K3.2": letters and version pieces can
    // appear separately in the article text.
    const pieces = term.match(/[a-z]+|\d+(?:\.\d+)*/g);
    const hasAlpha = /[a-z]/.test(term);
    const hasDigit = /\d/.test(term);
    if (hasAlpha && hasDigit && pieces && pieces.length >= 2) {
      return pieces.every((piece) => haystack.includes(piece));
    }
    return false;
  }

  function itemMatchesSearch(item, terms) {
    if (!terms.length) {
      return true;
    }
    const text = normalizeSearchText(item.dataset.searchText || item.textContent || "");
    return terms.every((term) => termMatchesSearch(term, text));
  }

  function updateEmptyState() {
    const items = currentNewsItems();
    const visibleItems = items.filter((item) => !item.hidden);
    if (document.body.dataset.page === "favorites") {
      const favoritesEmpty = document.querySelector("#favorites-empty");
      if (favoritesEmpty) {
        favoritesEmpty.hidden = items.length > 0;
      }
    }
    if (searchEmpty) {
      const hasQuery = Boolean(searchInput && searchInput.value.trim());
      searchEmpty.hidden = !(hasQuery && items.length > 0 && visibleItems.length === 0);
    }
  }

  function applySearch() {
    const query = searchInput ? searchInput.value.trim() : "";
    const terms = query.split(/\s+/).map(normalizeSearchText).filter(Boolean);
    const items = currentNewsItems();
    items.forEach((item) => {
      item.hidden = !itemMatchesSearch(item, terms);
    });
    updateSearchCount(items.filter((item) => !item.hidden).length);
    updateEmptyState();
  }

  async function loadFavorites() {
    try {
      const response = await fetch("/api/favorites", {
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        return;
      }
      const data = await response.json();
      const ids = new Set(Array.isArray(data.items) ? data.items : []);
      buttons.forEach((button) => {
        updateButton(button, ids.has(button.dataset.itemId));
      });
      updateCount(Number(data.count));
    } catch (error) {
      console.debug("Unable to load favorite state", error);
    }
  }

  async function toggleFavorite(button) {
    if (!button.dataset.itemId || button.disabled) {
      return;
    }
    const nextFavorite = button.getAttribute("aria-pressed") !== "true";
    button.disabled = true;
    try {
      const response = await fetch("/api/favorites", {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          item_id: button.dataset.itemId,
          favorite: nextFavorite,
        }),
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const data = await response.json();
      updateButton(button, Boolean(data.favorite));
      updateCount(Number(data.count));
      if (document.body.dataset.page === "favorites" && !data.favorite) {
        button.closest(".news-item")?.remove();
        applySearch();
      }
    } catch (error) {
      console.error("Unable to update favorite", error);
      window.alert("收藏操作失败，请确认本地资讯服务正在运行。");
    } finally {
      button.disabled = false;
    }
  }

  buttons.forEach((button) => {
    button.addEventListener("click", () => toggleFavorite(button));
  });

  if (buttons.length || countNodes.length) {
    loadFavorites();
  }

  if (searchInput) {
    const params = new URLSearchParams(window.location.search);
    const initialQuery = params.get("q");
    if (initialQuery) {
      searchInput.value = initialQuery;
    }
    searchInput.addEventListener("input", applySearch);
    applySearch();
  }
})();
"""
