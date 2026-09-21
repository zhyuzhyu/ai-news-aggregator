#!/usr/bin/env bash
set -euo pipefail

PROXY_HOST="${NEWS_PROXY_HOST:-127.0.0.1}"
PROXY_PORT="${NEWS_PROXY_PORT:-7890}"
NETWORK_SERVICE="${NEWS_NETWORK_SERVICE:-Wi-Fi}"
CLASH_APP="${NEWS_CLASH_APP:-/Applications/Clash Verge.app}"
CLASH_BUNDLE_ID="${NEWS_CLASH_BUNDLE_ID:-io.github.clash-verge-rev.clash-verge-rev}"
CLASH_CONTROLLER_URL="${NEWS_CLASH_CONTROLLER_URL:-http://127.0.0.1:9097}"
STATE_FILE="${NEWS_PROXY_STATE_FILE:-/tmp/ai-news-proxy-managed.state}"
WAIT_SECONDS="${NEWS_PROXY_WAIT_SECONDS:-40}"
STOP_WAIT_SECONDS="${NEWS_PROXY_STOP_WAIT_SECONDS:-10}"

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

log() {
  printf 'proxy: %s\n' "$*"
}

enable_system_proxy() {
  if ! /usr/sbin/networksetup -getwebproxy "$NETWORK_SERVICE" >/dev/null 2>&1; then
    log "network service not available: $NETWORK_SERVICE"
    return 1
  fi
  /usr/sbin/networksetup -setwebproxy "$NETWORK_SERVICE" "$PROXY_HOST" "$PROXY_PORT" >/dev/null
  /usr/sbin/networksetup -setsecurewebproxy "$NETWORK_SERVICE" "$PROXY_HOST" "$PROXY_PORT" >/dev/null
  /usr/sbin/networksetup -setsocksfirewallproxy "$NETWORK_SERVICE" "$PROXY_HOST" "$PROXY_PORT" >/dev/null
  /usr/sbin/networksetup -setwebproxystate "$NETWORK_SERVICE" on >/dev/null
  /usr/sbin/networksetup -setsecurewebproxystate "$NETWORK_SERVICE" on >/dev/null
  /usr/sbin/networksetup -setsocksfirewallproxystate "$NETWORK_SERVICE" on >/dev/null
}

system_proxy_is_enabled() {
  if ! /usr/sbin/networksetup -getwebproxy "$NETWORK_SERVICE" >/dev/null 2>&1; then
    return 1
  fi
  {
    /usr/sbin/networksetup -getwebproxy "$NETWORK_SERVICE"
    /usr/sbin/networksetup -getsecurewebproxy "$NETWORK_SERVICE"
    /usr/sbin/networksetup -getsocksfirewallproxy "$NETWORK_SERVICE"
  } | /usr/bin/grep -q '^Enabled: Yes$'
}

disable_system_proxy() {
  if ! /usr/sbin/networksetup -getwebproxy "$NETWORK_SERVICE" >/dev/null 2>&1; then
    return 0
  fi
  /usr/sbin/networksetup -setwebproxystate "$NETWORK_SERVICE" off >/dev/null
  /usr/sbin/networksetup -setsecurewebproxystate "$NETWORK_SERVICE" off >/dev/null
  /usr/sbin/networksetup -setsocksfirewallproxystate "$NETWORK_SERVICE" off >/dev/null
}

proxy_is_ready() {
  /usr/bin/nc -z "$PROXY_HOST" "$PROXY_PORT" >/dev/null 2>&1
}

clash_app_is_running() {
  /usr/bin/pgrep -f "${CLASH_APP}/Contents/MacOS/clash-verge" >/dev/null 2>&1
}

write_state() {
  {
    printf 'managed_at=%s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')"
    printf 'opened_app=%s\n' "${OPENED_APP:-0}"
    printf 'system_proxy=%s\n' "${SYSTEM_PROXY_ENABLED:-0}"
    printf 'controller_url=%s\n' "$CLASH_CONTROLLER_URL"
  } > "$STATE_FILE"
}

quit_clash_app() {
  /usr/bin/osascript -e "tell application id \"${CLASH_BUNDLE_ID}\" to quit" >/dev/null
}

disable_clash_mixed_port() {
  local controller_url="${1:-$CLASH_CONTROLLER_URL}"

  if ! proxy_is_ready; then
    log "$PROXY_HOST:$PROXY_PORT is already closed"
    return 0
  fi

  log "disabling Clash mixed port through ${controller_url}"
  if ! /usr/bin/curl --silent --show-error --fail --max-time 5 \
    --request PATCH \
    --header 'Content-Type: application/json' \
    --data '{"mixed-port":0}' \
    --output /dev/null \
    "${controller_url%/}/configs"; then
    log "failed to disable Clash mixed port"
    return 1
  fi

  for (( second = 1; second <= STOP_WAIT_SECONDS; second++ )); do
    if ! proxy_is_ready; then
      log "$PROXY_HOST:$PROXY_PORT is closed"
      return 0
    fi
    sleep 1
  done

  log "$PROXY_HOST:$PROXY_PORT is still listening after controller update"
  return 1
}

case "${1:-start}" in
  stop)
    if [[ -f "$STATE_FILE" ]]; then
      if /usr/bin/grep -q '^opened_app=1$' "$STATE_FILE"; then
        controller_url="$(/usr/bin/sed -n 's/^controller_url=//p' "$STATE_FILE" | /usr/bin/head -n 1)"
        if ! disable_clash_mixed_port "$controller_url"; then
          log "keep Clash open because its managed proxy port did not close"
          exit 1
        fi
      fi
      if /usr/bin/grep -q '^system_proxy=1$' "$STATE_FILE"; then
        log "turning off system proxy managed by ai-news"
        disable_system_proxy || true
      fi
      if /usr/bin/grep -q '^opened_app=1$' "$STATE_FILE"; then
        log "quitting Clash app opened by ai-news"
        if ! quit_clash_app; then
          log "failed to quit Clash app"
          exit 1
        fi
      fi
      rm -f "$STATE_FILE"
    else
      log "system proxy was not managed by ai-news; leave it unchanged"
    fi
    exit 0
    ;;
  start)
    ;;
  *)
    log "usage: $0 [start|stop]"
    exit 2
    ;;
esac

if proxy_is_ready; then
  log "$PROXY_HOST:$PROXY_PORT is ready"
  log "leave system proxy unchanged"
  exit 0
fi

if [[ -d "$CLASH_APP" ]] && ! clash_app_is_running; then
  log "opening $CLASH_APP"
  if /usr/bin/open -gj "$CLASH_APP"; then
    OPENED_APP=1
    write_state
  else
    log "failed to open $CLASH_APP"
  fi
elif [[ -d "$CLASH_APP" ]]; then
  log "Clash app is already running; leave ownership unchanged"
else
  log "app not found: $CLASH_APP"
fi

if system_proxy_is_enabled; then
  log "system proxy is already enabled; leave ownership unchanged"
elif [[ "${OPENED_APP:-0}" == "1" ]]; then
  log "turning on system proxy for $NETWORK_SERVICE before waiting for $PROXY_HOST:$PROXY_PORT"
  if enable_system_proxy; then
    SYSTEM_PROXY_ENABLED=1
    write_state
  fi
else
  log "skip system proxy change because Clash app was not opened by ai-news"
fi

for (( second = 1; second <= WAIT_SECONDS; second++ )); do
  if proxy_is_ready; then
    log "$PROXY_HOST:$PROXY_PORT is ready"
    write_state
    exit 0
  fi
  sleep 1
done

log "$PROXY_HOST:$PROXY_PORT is not ready"
exit 1
