# Contributing

1. 使用 Python 3.12 创建虚拟环境并安装依赖：

```bash
uv venv --python 3.12
uv pip install -e .
cp .env.example .env
```

2. 运行测试：

```bash
uv run python -m unittest discover -s tests -v
```

提交前请确认：

- 不要提交 `.env`、API key、`data/`、`public/`、`state/`、备份文件或本机日志。
- 不要在代码、配置或文档中写入个人路径、公司内部地址或账号信息。
- 新增 LLM 服务应通过 `OPENAI_BASE_URL` / `OPENAI_MODEL` / `OPENAI_API_KEY` 配置，不要把供应商写死在业务逻辑中。
