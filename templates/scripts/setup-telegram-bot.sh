#!/bin/sh
# Write the opencode-telegram-bot .env from local secret files and install its
# launchd agent. Usage: scripts/setup-telegram-bot.sh [--no-install]
#
# Secrets are read from (first match):
#   TELEGRAM_BOT_TOKEN env or ~/.config/opencode/telegram-bot-token
#   TELEGRAM_ALLOWED_USER_ID env or ~/.config/opencode/telegram-user-id
# Secrets are never echoed.
set -eu

REPO=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
HOME_DIR=${HOME:?HOME is not set}
CONFIG_DIR="$HOME_DIR/.config/opencode"
APP_DIR="$HOME_DIR/Library/Application Support/opencode-telegram-bot"
ENV_FILE="$APP_DIR/.env"
OPENCODE_BIN="${OPENCODE_BIN:-/opt/homebrew/bin/opencode}"
BOT_BIN="${OPENCODE_TELEGRAM_BIN:-/opt/homebrew/bin/opencode-telegram}"
NO_INSTALL=0
[ "${1:-}" = "--no-install" ] && NO_INSTALL=1

read_secret() {
  var=$1
  file=$2
  label=$3
  value=$(eval "printf '%s' \"\${$var:-}\"")
  if [ -z "$value" ] && [ -f "$file" ]; then
    value=$(tr -d '\r\n' < "$file")
  fi
  if [ -z "$value" ]; then
    echo "error: $label not set" >&2
    echo "  set $var or write it to $file (chmod 600), then re-run" >&2
    exit 2
  fi
  printf '%s' "$value"
}

TOKEN=$(read_secret TELEGRAM_BOT_TOKEN "$CONFIG_DIR/telegram-bot-token" "Telegram bot token" | tr -d '\r\n')
case "$TOKEN" in
  *[!0-9A-Za-z:_-]*|"")
    echo "error: TELEGRAM_BOT_TOKEN has an unexpected format" >&2
    exit 2
    ;;
esac
case "$TOKEN" in
  *:*:*) ;;
  *:*) ;;
  *)
    echo "error: TELEGRAM_BOT_TOKEN does not look like a BotFather token" >&2
    exit 2
    ;;
esac

USER_ID=$(read_secret TELEGRAM_ALLOWED_USER_ID "$CONFIG_DIR/telegram-user-id" "Telegram numeric user ID" | tr -d '\r\n')
case "$USER_ID" in
  *[!0-9]*|"")
    echo "error: TELEGRAM_ALLOWED_USER_ID must be numeric (get it from @userinfobot)" >&2
    exit 2
    ;;
esac

if [ ! -x "$OPENCODE_BIN" ]; then
  echo "error: opencode binary not found at $OPENCODE_BIN" >&2
  exit 2
fi
if [ ! -x "$BOT_BIN" ]; then
  echo "error: opencode-telegram not found at $BOT_BIN" >&2
  echo "  install with: npm install -g @grinev/opencode-telegram-bot@0.31.0" >&2
  exit 2
fi

PASSWORD=$("$OPENCODE_BIN" service get password 2>/dev/null || true)
PASSWORD=$(printf '%s' "$PASSWORD" | tr -d '\r\n')
if [ -z "$PASSWORD" ]; then
  echo "error: could not read the local OpenCode server password" >&2
  echo "  make sure OpenCode v2 service is running and has a password" >&2
  exit 2
fi
case "$PASSWORD" in
  *[!0-9A-Za-z:_./+=-]*)
    echo "error: OpenCode server password contains unexpected characters" >&2
    exit 2
    ;;
esac

# Only include projects under this root so the Telegram bot can reach the
# intended project repositories. "~/" is expanded against HOME.
PROJECTS_ROOT="{{TELEGRAM_PROJECTS_ROOT}}"
case "$PROJECTS_ROOT" in
  "~/"*) PROJECTS_ROOT="$HOME_DIR/${PROJECTS_ROOT#\~/}" ;;
  "~") PROJECTS_ROOT="$HOME_DIR" ;;
esac

umask 077
mkdir -p "$APP_DIR"
TMP_ENV=$(mktemp "$APP_DIR/.env.XXXXXX")
trap 'rm -f "$TMP_ENV"' EXIT
{
  printf 'TELEGRAM_BOT_TOKEN=%s\n' "$TOKEN"
  printf 'TELEGRAM_ALLOWED_USER_ID=%s\n' "$USER_ID"
  printf 'OPENCODE_SERVER_VERSION=v2\n'
  printf 'OPENCODE_SERVER_MODE=service\n'
  printf 'OPENCODE_API_URL=http://127.0.0.1:49374\n'
  printf 'OPENCODE_SERVER_USERNAME=opencode\n'
  printf 'OPENCODE_SERVER_PASSWORD=%s\n' "$PASSWORD"
  printf 'OPENCODE_BIN_PATH=%s\n' "$OPENCODE_BIN"
  printf 'OPENCODE_MODEL_PROVIDER=%s\n' "{{MODEL_PROVIDER}}"
  printf 'OPENCODE_MODEL_ID=%s\n' "{{MODEL_ID}}"
  printf 'OPENCODE_AUTO_RESTART_ENABLED=true\n'
  printf 'OPENCODE_MONITOR_INTERVAL_SEC=300\n'
  printf 'BOT_LOCALE=%s\n' "{{TELEGRAM_LOCALE}}"
  printf 'PROJECT_FOLDERS_INCLUDE=%s\n' "$PROJECTS_ROOT"
  printf 'TASK_LIMIT=%s\n' "{{TELEGRAM_TASK_LIMIT}}"
  printf 'SCHEDULED_TASK_EXECUTION_TIMEOUT_MINUTES=%s\n' "{{TELEGRAM_SCHEDULED_TIMEOUT_MINUTES}}"
} > "$TMP_ENV"
chmod 600 "$TMP_ENV"
mv "$TMP_ENV" "$ENV_FILE"
trap - EXIT
chmod 600 "$ENV_FILE"
echo "wrote $ENV_FILE (mode 600); secrets not shown"

if [ "$NO_INSTALL" -eq 0 ]; then
  "$REPO/scripts/install-launchd.sh" bot
fi
