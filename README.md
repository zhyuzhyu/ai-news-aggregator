# AI 资讯聚合器

本项目用于在本地自动抓取 AI/技术资讯，写入 SQLite，调用 LLM 做中文摘要、相关性判断和重要度评分，再用 SQLite 历史记录和本地 SimHash/词组相似度去重，从最近 3 天候选里生成每日 Top10 静态网页。

## 快速开始

```bash
uv venv
uv pip install -e .
cp .env.example .env
uv run ai-news refresh
uv run ai-news serve --daemon
```

打开：

```text
http://127.0.0.1:8787/
```

首页和每个日期页顶部都有最近 7 天日期按钮，可以直接在不同日报之间跳转。

每条新闻右上角都有“☆ 收藏”按钮。收藏记录保存在本地 SQLite 的 `favorites` 表中，不受浏览器切换或普通 7 天内容清理影响；新闻条目超过 7 天后仍会保留在“我的收藏”页面。点击“★ 已收藏”可以取消收藏，取消后该条目恢复正常清理规则。

站点内可直接访问：

```text
http://127.0.0.1:8787/favorites.html
```

首次运行可以先自动写入本机 Codex LLM 配置和可探测到的代理：

```bash
uv run ai-news setup-env
```

## 常用命令

```bash
uv run ai-news fetch
uv run ai-news summarize
uv run ai-news render
uv run ai-news prune
uv run ai-news refresh
```

`refresh` 会按顺序执行：采集、候选评估、日报筛选、渲染、清理。
定时脚本进一步把采集和分析发布拆成两个阶段。采集阶段每成功一个来源就立即写入 SQLite；分析阶段只读取缓存，不会因为模型失败而重复抓取。默认只展示每天 Top10，并记录到 `daily_reports` 表。日报会保留 90 天展示历史，因此已经进入过日报的同一 canonical URL 不会在 90 天内再次出现；跨日事件去重按最近 14 天使用 SQLite 历史、本地 SimHash 和词组相似度完成，不调用 LLM。服务中断类报道还会在 72 小时内按共享实体与 outage/中断事件合并，避免同一事故因不同媒体 URL 重复上榜。同一天重复运行会复用当天日报及已经生成的摘要。
候选池默认取最近 3 天，适合每天跑，也适合周末隔 2-3 天补跑：

```bash
uv run ai-news refresh --lookback-days 3 --top-n 10
```

日报候选必须先完成中文标题、中文摘要、AI 相关性和重要度评估。中文摘要按 2–4 句、通常 120–220 字生成，要求交代主体、具体事实及影响；摘要提示词带有版本号，升级后重新生成日报时会重写入选条目的旧摘要。默认只允许重要度不低于 `3.0/5` 的条目入选；不足 10 条时刷新失败并保留旧日报，不会用未评估或低质量内容凑数。页面显示的综合分为 10 分制：`重要度（最多 5）+ 基础信号（最多 5）`。基础信号包含来源权重、时效、HN points/comments、GitHub stars 和关键词。

重要度是日报的一级排序键，越重要的资讯越靠前。重要度相同时先比较综合分，再比较来源优先级、基础信号和发布时间。来源优先级的数字越小越优先：

1. 官网：OpenAI、Anthropic、DeepSeek、智谱
2. Hacker News：RSS 快照及 Algolia Model Watch
3. GitHub Trending
4. 其他媒体、社区和聚合来源

来源层级只用于打破同重要度、同综合分的并列，不会让较低重要度的官网条目压过高重要度的 Hacker News 或媒体条目。来自 Hacker News 但指向一级官网的链接会自动提升到官网层。

Hacker News 外链在摘要前会尝试补抓正文。正文足够长时直接提供给模型；访问受限（如 `401/402/403/429`）不会被误判为“无内容”，而是保留标题和讨论信号继续评估；只有抓不到正文且 HN points/comments 也很弱时，才按“仅有标题的低信息条目”过滤。

可调整重要度和跨日去重窗口：

```bash
NEWS_MIN_IMPORTANCE=3.0
NEWS_REPORT_HISTORY_DAYS=90
NEWS_SEMANTIC_DEDUPE_DAYS=14
OPENAI_SUMMARY_WORKERS=3
OPENAI_SUMMARY_JSON_ATTEMPTS=2
NEWS_FETCH_MAX_ATTEMPTS=3
NEWS_FETCH_RETRY_DELAY_SECONDS=15
NEWS_ANALYSIS_MAX_ATTEMPTS=4
```

`OPENAI_SUMMARY_WORKERS` 控制候选摘要的有界并发数（1–8，默认 3）。模型请求并行执行，数据库写入仍保持串行，避免批量补生成日报时单条调用串行累积成数十分钟；设为 `1` 可恢复完全串行。`OPENAI_SUMMARY_JSON_ATTEMPTS` 控制单条摘要遇到空响应或非法 JSON 时的有限重试次数。`NEWS_FETCH_MAX_ATTEMPTS` 和 `NEWS_ANALYSIS_MAX_ATTEMPTS` 分别控制抓取、分析发布阶段的重试次数。

## 定时运行

当前本地程序本身不会后台轮询；只有执行 `refresh` 时才会采集。

已配置 macOS `launchd`：每个工作日 09:40（Asia/Shanghai）在 `/path/to/ai-news-aggregator` 运行：

```bash
scripts/daily_refresh.sh
```

脚本把流程拆成两个独立阶段：

1. `ai-news fetch --fail-on-source-error`：每个来源成功后立即缓存，失败时只重试失败来源。
2. `ai-news render --summarize-selected`：只读取 SQLite 缓存做摘要、本地去重、筛选和渲染；单条模型响应为空或 JSON 非法时先在代码内有限重试，仍失败则跳过该条并继续使用其他合格候选。分析失败只重试分析发布阶段，已完成摘要不会重复请求。

标记为非必需的来源失败时不会阻断发布；必需来源抓取失败会单独重试。分析阶段默认按 5、10、20 分钟指数退避重试，最多执行 4 次。所有阶段成功后才写入当天成功标记，然后确认本地静态服务已启动。

脚本会写入 `data/daily-refresh-success.date` 作为当天成功标记。launchd 设置了 `RunAtLoad`，如果 09:30 时机器没开或用户没登录，之后登录/加载时会补跑；当天已经成功时不会重复采集。实际刷新成功后会发送 macOS 本地通知。

日志写入：

```text
data/daily-refresh.log
```

launchd 配置安装在：

```text
~/Library/LaunchAgents/com.example.ai-news.daily-refresh.plist
```

项目内保留一份模板：

```text
config/com.example.ai-news.daily-refresh.plist
```

查看 launchd 状态：

```bash
launchctl print gui/$(id -u)/com.example.ai-news.daily-refresh
```

Codex App automation 已改为工作日 09:55 巡检日志和页面，不负责执行刷新；Codex App 关闭时不影响 09:40 的 launchd 刷新。

手动触发同一流程：

```bash
./scripts/daily_refresh.sh
```

## 源配置

默认启用：

- HNRSS：`best`、`frontpage`、`show`、`newest?q=AI`、`active?q=AI`
- Hacker News Model Watch：通过 Algolia 按 `Kimi`、`Moonshot`、`Qwen`、`DeepSeek`、`GLM`、`MiniMax`、`Mistral`、`Llama`、`Gemini`、`Claude`、`OpenAI` 回溯最近 7 天，避免周末或采集间隔漏掉重要模型发布
- GitHub Trending：网页解析 daily trending
- 一级官网：OpenAI、Anthropic、DeepSeek、智谱。OpenAI 使用 RSS；其余官网从新闻列表解析标题、日期及可获取正文
- Last30Days Community：通过上游 `last30days-skill` 搜索 Reddit、Digg 和 Techmeme，作为社区候选发现层；GitHub 继续使用本项目已有的 Trending 抓取，避免引入普通 PR 和自动 digest 噪声
- InfoQ AI RSS
- 若配置可用，本地 RSSHub / RSS-Bridge 会自动接入 Telegram 和 GitHub Trending 桥接源

arXiv 已从日常 Top10 中禁用。论文内容保留给后续独立的研究型阅读流程，不参与每天的资讯筛选。

首次启用 Last30Days Community：

```bash
./scripts/setup_last30days.sh
```

安装脚本将上游仓库固定到项目 `vendor/last30days-skill`，并把 Digg、Techmeme CLI 安装在项目自己的 `data/last30days/runtime-home` 下，不写入全局 CLI 目录，也不会安装 arXiv CLI。该来源为非必需来源；外部引擎或单个社区平台失败不会阻断日报刷新。上游结果只作为候选及互动信号，仍需经过本项目的中文摘要、重要性评分、事件去重和跨日去重才能进入 Top10。

查看源状态：

```bash
uv run ai-news sources --urls
```

只抓取指定来源：

```bash
uv run ai-news fetch --source hn-model-watch
```

HN 条目会保留原文地址和 discussion 地址。原文指向 Reddit 时，网页自动跳转到对应 HN discussion，避免 `old.reddit.com` 对匿名网络请求的访问限制。

RSSHub / RSS-Bridge 通过 `.env` 配置：

```bash
RSSHUB_BASE_URL=http://127.0.0.1:1200
RSSBRIDGE_BASE_URL=http://127.0.0.1:3000
TELEGRAM_AI_CHANNEL=some_public_channel
```

未配置这些变量时，带 `${...}` 的桥接源会被跳过，不影响日报生成。

机器之心和量子位当前保留在配置中但默认禁用：裸域名可以解析，但机器之心 RSS 会跳到 `www.jiqizhixin.com`，量子位有效页面也依赖 `www.qbitai.com`，而这两个 `www` 记录当前解析到 `127.0.0.1`。裸域名 `qbitai.com` 返回的是占位页，不是可用资讯列表。后续可以通过可用 RSSHub/RSS-Bridge 实例或新的官方入口恢复。

新智元 `https://aiera.com.cn/wp-json/wp/v2/posts` 已接入过 WordPress REST API，但 2026-07-09 站点 TLS 证书过期；这不是 proxy 能解决的问题，因此暂时禁用，等证书恢复后可重新启用。

## 代理

如果国外源需要本地代理，在 `.env` 中设置：

```bash
NEWS_PROXY_URL=http://127.0.0.1:7890
```

未设置 `NEWS_PROXY_URL` 时，会回退读取 `HTTPS_PROXY`、`HTTP_PROXY`、`ALL_PROXY`。
如果这些都没有设置，程序会自动探测常见本地代理端口，包括 `7890`、`7891`、`7898`、`1087`。

定时刷新前会调用：

```bash
scripts/ensure_proxy.sh
```

该脚本会检查 `127.0.0.1:7890`。端口不通时会先尝试打开 `/Applications/Clash Verge.app`，立即打开 `Wi-Fi` 的 HTTP/HTTPS/SOCKS 系统代理，然后等待本地代理端口就绪。可通过环境变量调整：

```bash
NEWS_PROXY_HOST=127.0.0.1
NEWS_PROXY_PORT=7890
NEWS_NETWORK_SERVICE=Wi-Fi
NEWS_CLASH_APP="/Applications/Clash Verge.app"
NEWS_PROXY_WAIT_SECONDS=40
NEWS_CLASH_CONTROLLER_URL=http://127.0.0.1:9097
NEWS_PROXY_STOP_WAIT_SECONDS=10
```

代理遵循“谁开谁关”：如果端口本来已通，脚本只使用现有代理，不修改也不关闭系统代理；只有脚本自己打开 Clash/系统代理时，刷新结束才会恢复这些状态。清理时会先通过 Clash Verge 的 Mihomo 控制接口将 `mixed-port` 设为 `0`，确认 `7890` 已关闭，再关闭系统代理和退出 Clash App。若端口未成功关闭，脚本会保留 Clash 和状态文件，不会误报清理成功。

当前默认源里，Hacker News、GitHub Trending、OpenAI News、Anthropic News 已可形成基础日报。Hugging Face、机器之心、量子位等源如果出现连接超时，优先开启本地代理后再运行：

```bash
uv run ai-news --verbose refresh --no-summarize
```

## Telegram

当前只支持只读采集公开频道网页，例如 `https://t.me/s/<channel>`。不发送 Telegram 消息，也不对接 IM 推送。

## LLM

配置 OpenAI 或 OpenAI-compatible 服务：

```bash
OPENAI_API_KEY=...
OPENAI_BASE_URL=https://your-compatible-endpoint/v1
OPENAI_MODEL=your-model-name
```

任何兼容 OpenAI Chat Completions 接口的服务都可以使用：按服务商文档填写 `OPENAI_API_KEY`、`OPENAI_BASE_URL` 和 `OPENAI_MODEL` 即可切换 LLM。



不配置 `OPENAI_API_KEY` 时仍可单独抓取，但默认日报刷新不会生成未翻译、未评估的 Top10。
如果本机 `~/.codex/auth.json` 里已有 `OPENAI_API_KEY`，程序会自动读取；`~/.codex/config.toml` 里的当前 provider `base_url` 和 `model` 也会自动读取。

只验证采集流程时可以显式跳过新的 LLM 评估；渲染只会使用数据库里已经评估合格的候选：

```bash
uv run ai-news refresh --no-summarize
```
