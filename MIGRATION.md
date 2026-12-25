# 部署到另一台机器

## 1. 拉取与依赖

```bash
git clone https://github.com/zhyuzhyu/ai-news-aggregator.git
cd ai-news-aggregator

uv venv --python 3.12
uv pip install -e .

# 可选：安装社区的 Last30Days 数据源
bash scripts/setup_last30days.sh
```

## 2. 配置

```bash
cp .env.example .env
```

按需填写 `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`OPENAI_MODEL`，以及可选的代理、GitHub、RSSHub、Telegram 配置。任何兼容 OpenAI Chat Completions 接口的模型服务均可使用。

## 3. 定时任务

macOS（launchd）：

```bash
cp config/com.example.ai-news.daily-refresh.plist ~/Library/LaunchAgents/
# 将模板中的 /path/to/ai-news-aggregator 改成实际项目路径和 uv 路径
launchctl load ~/Library/LaunchAgents/com.example.ai-news.daily-refresh.plist
```

Linux（systemd）：参考 `ops/` 下的 service、timer 和 socket 文件，按实际安装目录、运行用户及 LLM 密钥文件路径调整。也可以使用 cron：

```cron
40 9 * * 1-5 /path/to/ai-news-aggregator/scripts/daily_refresh.sh >> /path/to/ai-news-aggregator/data/daily-refresh.log 2>&1
```

## 4. 站点

```bash
uv run ai-news serve --daemon     # http://127.0.0.1:8787
```

`data/`、`public/`、`state/` 等运行产物会在本地生成，不应提交到仓库。
