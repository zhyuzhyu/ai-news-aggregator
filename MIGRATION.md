# 迁移到另一台机器 / 远端

本项目是“每天自动抓取 AI 资讯 → 生成 Top10 日报”的完整工程，定时任务与 Codex 健康检查配置一并存放在本仓库。

## 1. 拉取与依赖

```bash
git clone git@github.com:zhyuzhyu/ai-news-aggregator.git
cd ai-news-aggregator

uv venv --python 3.12
uv pip install -e .

# 依赖的 last30days 运行时（未入库，按固定 revision 拉取，需要本地 7890 代理或可用网络）
bash scripts/setup_last30days.sh
```

## 2. 配置

```bash
cp .env.example .env
```

需要填写的键：`OPENAI_API_KEY`（或改用本机 Codex 配置）、`OPENAI_BASE_URL`、`GITHUB_TOKEN`、`NEWS_PROXY_URL`/`HTTP_PROXY`、`RSSHUB_BASE_URL`、`TELEGRAM_AI_CHANNEL` 等。

也可先运行 `uv run ai-news setup-env` 自动写入本机 Codex LLM 配置与探测到的代理。

## 3. 恢复历史数据（可选）

```bash
mkdir -p data
cp state/news.sqlite data/news.sqlite          # 历史抓取与 Top10 日报
cp state/daily-refresh-success.date data/      # 上次成功日期
```

## 4. 定时任务

macOS（launchd）：

```bash
cp config/com.example.ai-news.daily-refresh.plist ~/Library/LaunchAgents/
# 把模板中的 /path/to/ai-news-aggregator 改成实际项目路径
launchctl load ~/Library/LaunchAgents/com.example.ai-news.daily-refresh.plist
```

Linux（crontab，替换路径后）：

```cron
40 9 * * 1-5 /path/to/ai-news-aggregator/scripts/daily_refresh.sh >> /path/to/ai-news-aggregator/data/daily-refresh.log 2>&1
```

工作日 09:40 运行 `scripts/daily_refresh.sh`：先确保代理可用，再执行 `ai-news refresh`。

## 5. 定时健康检查（Codex 自动化）

`automations/automation.toml` 是自动化定义，`automations/memory.md` 是它累积的检查记录。恢复到新机器：

```bash
mkdir -p ~/.codex/automations/ai-news-daily-refresh
cp automations/automation.toml automations/memory.md ~/.codex/automations/ai-news-daily-refresh/
```

该自动化会先归档 7 天前的同名任务，再检查当天日报是否生成、站点是否 200、`data/launchd.err.log` 是否为空，并把结论追加到 `memory.md`。

## 6. 站点

```bash
uv run ai-news serve --daemon     # http://127.0.0.1:8787
```

公开页面输出在 `public/`（已入库，含最近日报的静态页），`output/` 是本地调试产物，不入库。

