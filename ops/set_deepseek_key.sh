#!/usr/bin/env bash
set -euo pipefail
umask 077
target=/etc/ai-news-aggregator/deepseek.env

if [[ $EUID != 0 || ! -t 0 ]]; then
  printf '%s\n' 'Run as root in an interactive SSH terminal.' >&2
  exit 1
fi
if [[ -e $target || -L $target ]]; then
  printf '%s\n' 'Credential file already exists; refusing to overwrite it.' >&2
  exit 1
fi
read -rs -p 'DeepSeek API key (hidden): ' api_key
printf '\n'
if [[ ! $api_key =~ ^[A-Za-z0-9_-]+$ ]]; then
  printf '%s\n' 'Invalid API key format.' >&2
  exit 1
fi
(set -o noclobber; printf 'OPENAI_API_KEY=%s\n' "$api_key" > "$target")
unset api_key
printf 'Credential saved to %s (root only).\n' "$target"
