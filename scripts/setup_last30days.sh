#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_URL="https://github.com/mvanhorn/last30days-skill.git"
REVISION="a218edadbc3361672f5e5e2cd72a8212b0b3fbb8"
DESTINATION="${PROJECT_ROOT}/vendor/last30days-skill"
RUNTIME_HOME="${PROJECT_ROOT}/data/last30days/runtime-home"
LOCAL_BIN="${RUNTIME_HOME}/.local/bin"

if [[ -f "${PROJECT_ROOT}/.env" ]]; then
  set -a
  source "${PROJECT_ROOT}/.env"
  set +a
fi

mkdir -p "$(dirname "${DESTINATION}")" "${RUNTIME_HOME}"

if [[ ! -d "${DESTINATION}/.git" ]]; then
  git clone --filter=blob:none --no-checkout "${REPO_URL}" "${DESTINATION}"
fi

git -C "${DESTINATION}" fetch --depth 1 origin "${REVISION}"
git -C "${DESTINATION}" sparse-checkout init --cone
git -C "${DESTINATION}" sparse-checkout set skills/last30days
git -C "${DESTINATION}" checkout --detach "${REVISION}"

install_cli() {
  local source_name="$1"
  local binary_name="$2"
  if [[ -x "${LOCAL_BIN}/${binary_name}" ]]; then
    return
  fi
  if HOME="${RUNTIME_HOME}" npx -y @mvanhorn/printing-press-library@0.1.16 install "${source_name}" --cli-only; then
    return
  fi
  if [[ -n "${NEWS_PROXY_URL:-}" ]]; then
    HOME="${RUNTIME_HOME}" \
      HTTP_PROXY="${NEWS_PROXY_URL}" \
      HTTPS_PROXY="${NEWS_PROXY_URL}" \
      npx -y @mvanhorn/printing-press-library@0.1.16 install "${source_name}" --cli-only
    return
  fi
  echo "failed to install ${binary_name}; configure NEWS_PROXY_URL and retry" >&2
  return 1
}

install_cli digg digg-pp-cli
install_cli techmeme techmeme-pp-cli

echo "last30days revision: $(git -C "${DESTINATION}" rev-parse HEAD)"
echo "local tools: ${LOCAL_BIN}"
