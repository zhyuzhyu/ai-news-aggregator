#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UV_BIN="${UV_BIN:-uv}"
LOCK_DIR="$PROJECT_DIR/data/daily-refresh.lock"
STAMP_FILE="$PROJECT_DIR/data/daily-refresh-success.date"
MAX_ATTEMPTS="${NEWS_REFRESH_MAX_ATTEMPTS:-4}"
BASE_BACKOFF_SECONDS="${NEWS_REFRESH_BASE_BACKOFF_SECONDS:-300}"

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

notify_success() {
  local attempts="$1"
  local title="AI 资讯日报已更新"
  local message="$(date '+%Y-%m-%d %H:%M') · Top10 已生成"
  if (( attempts > 1 )); then
    message="$message · 第 ${attempts} 次尝试成功"
  fi
  /usr/bin/osascript -e "display notification \"${message}\" with title \"${title}\"" >/dev/null 2>&1 || true
}

cd "$PROJECT_DIR"
mkdir -p "$PROJECT_DIR/data"

exec >> "$PROJECT_DIR/data/daily-refresh.log" 2>&1

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "== $(date '+%Y-%m-%d %H:%M:%S %Z') another daily refresh is running =="
  exit 0
fi
cleanup() {
  "$PROJECT_DIR/scripts/ensure_proxy.sh" stop || true
  rmdir "$LOCK_DIR"
}
trap cleanup EXIT

today="$(date '+%Y-%m-%d')"
if [[ "${1:-}" != "--force" ]] && [[ -f "$STAMP_FILE" ]] && [[ "$(cat "$STAMP_FILE")" == "$today" ]]; then
  echo "== $(date '+%Y-%m-%d %H:%M:%S %Z') ai-news daily refresh already succeeded today =="
  "$UV_BIN" run ai-news serve --daemon
  exit 0
fi

echo "== $(date '+%Y-%m-%d %H:%M:%S %Z') ai-news daily refresh =="

"$PROJECT_DIR/scripts/ensure_proxy.sh" || echo "proxy: continue without confirmed proxy"

attempt=1
while (( attempt <= MAX_ATTEMPTS )); do
  echo "-- attempt $attempt/$MAX_ATTEMPTS --"
  if "$UV_BIN" run ai-news refresh \
    --replace-report \
    --lookback-days 3 \
    --top-n 10 \
    --max-per-source 3 \
    --limit 40 \
    --fail-on-source-error; then
    printf '%s\n' "$today" > "$STAMP_FILE"
    "$UV_BIN" run ai-news serve --daemon
    echo "== $(date '+%Y-%m-%d %H:%M:%S %Z') done =="
    notify_success "$attempt"
    exit 0
  fi

  if (( attempt == MAX_ATTEMPTS )); then
    break
  fi
  sleep_seconds=$(( BASE_BACKOFF_SECONDS * (2 ** (attempt - 1)) ))
  echo "-- retry in ${sleep_seconds}s --"
  sleep "$sleep_seconds"
  attempt=$(( attempt + 1 ))
done

"$UV_BIN" run ai-news serve --daemon

echo "== $(date '+%Y-%m-%d %H:%M:%S %Z') failed after $MAX_ATTEMPTS attempts =="
exit 1
