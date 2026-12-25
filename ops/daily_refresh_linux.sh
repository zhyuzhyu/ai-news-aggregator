#!/usr/bin/env bash
set -euo pipefail

: "${NEWS_DATA_DIR:?Configure the data directory}"
: "${OPENAI_API_KEY:?Configure the DeepSeek API key}"
export TZ=Asia/Shanghai
venv=/var/lib/ai-news-aggregator/venv
ai_news="$venv/bin/ai-news"
stamp="$NEWS_DATA_DIR/daily-refresh-success.date"

exec 9>"$NEWS_DATA_DIR/daily-refresh.flock"
if ! flock -n 9; then
  printf '%s\n' 'Daily refresh is already running.'
  exit 0
fi

today=$(date +%F)
if [[ ${1:-} != --force && -f $stamp && $(<"$stamp") == "$today" ]]; then
  printf 'Daily refresh already succeeded on %s.\n' "$today"
  exit 0
fi

"$ai_news" fetch --fail-on-source-error --max-attempts 3 --retry-delay-seconds 15
for attempt in 1 2 3 4; do
  if "$ai_news" render --replace-report --lookback-days 3 --top-n 10 \
      --max-per-source 3 --limit 40 --summarize-selected; then
    "$ai_news" prune --days 7
    printf '%s\n' "$today" > "$stamp.next"
    mv -f -- "$stamp.next" "$stamp"
    exit 0
  fi
  if (( attempt < 4 )); then
    delay=$(( 300 * 2 ** (attempt - 1) ))
    printf 'Analysis failed; retrying in %s seconds without refetching.\n' "$delay" >&2
    sleep "$delay"
  fi
done
printf '%s\n' 'Daily analysis failed after four attempts.' >&2
exit 1
