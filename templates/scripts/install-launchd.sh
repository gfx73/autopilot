#!/bin/sh
# Install (or reinstall) local autopilot launchd agents for this repository.
# Usage: scripts/install-launchd.sh [all|queue|cycle|bot]
set -eu

REPO=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
HOME_DIR=${HOME:?HOME is not set}
AGENTS_DIR="$HOME_DIR/Library/LaunchAgents"
FALLBACK_DIR="$HOME_DIR/.config/autopilot/launchd"
MODE=${1:-all}
LABEL_PREFIX="{{LABEL_PREFIX}}"
BOT_APP_HOME="${OPENCODE_TELEGRAM_HOME:-$HOME_DIR/Library/Application Support/opencode-telegram-bot}"
case "$BOT_APP_HOME" in
  "~/"*) BOT_APP_HOME="$HOME_DIR/${BOT_APP_HOME#\~/}" ;;
  "~") BOT_APP_HOME="$HOME_DIR" ;;
esac
case "$BOT_APP_HOME" in
  /*) ;;
  *) echo "error: OPENCODE_TELEGRAM_HOME must be an absolute path (or start with ~/)" >&2; exit 2 ;;
esac
BOT_ENV="$BOT_APP_HOME/.env"
BOT_HOME="${OPENCODE_TELEGRAM_INSTALL_DIR:-$HOME_DIR/.local/share/autopilot/opencode-telegram-bot}"
case "$BOT_HOME" in
  "~/"*) BOT_HOME="$HOME_DIR/${BOT_HOME#\~/}" ;;
  "~") BOT_HOME="$HOME_DIR" ;;
esac
case "$BOT_HOME" in
  /*) ;;
  *) echo "error: OPENCODE_TELEGRAM_INSTALL_DIR must be an absolute path (or start with ~/)" >&2; exit 2 ;;
esac
DEFAULT_BOT_HOME="$HOME_DIR/.local/share/autopilot/opencode-telegram-bot"
BOT_WRAPPER="$BOT_HOME/bin/opencode-telegram-autopilot"

mkdir -p "$REPO/.autopilot/logs"

if [ -d "$AGENTS_DIR" ] && [ -w "$AGENTS_DIR" ]; then
  TARGET_DIR="$AGENTS_DIR"
  PERSISTENT=1
else
  TARGET_DIR="$FALLBACK_DIR"
  PERSISTENT=0
  mkdir -p "$TARGET_DIR"
fi

check_bot() {
  if [ ! -f "$BOT_ENV" ]; then
    echo "error: $BOT_ENV not found; run scripts/setup-telegram-bot.sh first" >&2
    exit 2
  fi
  if [ ! -x "$BOT_WRAPPER" ]; then
    echo "error: wrapper not found or not executable: $BOT_WRAPPER; run scripts/setup-telegram-bot.sh first" >&2
    exit 2
  fi
}

install_one() {
  name=$1
  label="$LABEL_PREFIX.$name"
  template="$REPO/ops/launchd/$label.plist.template"
  target="$TARGET_DIR/$label.plist"
  if [ ! -f "$template" ]; then
    echo "error: launchd template not found: $template (run scripts/autopilot sync)" >&2
    exit 2
  fi
  sed -e "s|__REPO__|$REPO|g" -e "s|__HOME__|$HOME_DIR|g" "$template" > "$target"
  if [ "$name" = "telegram-bot" ] && [ "$BOT_HOME" != "$DEFAULT_BOT_HOME" ]; then
    escaped_default=$(printf '%s' "$DEFAULT_BOT_HOME" | sed 's/[&|\\]/\\&/g')
    escaped_home=$(printf '%s' "$BOT_HOME" | sed 's/[&|\\]/\\&/g')
    sed "s|$escaped_default|$escaped_home|g" "$target" > "$target.tmp"
    mv "$target.tmp" "$target"
  fi
  plutil -lint "$target" >/dev/null
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$target"
  echo "installed $label -> $target"
}

case "$MODE" in
  all)
    install_one queue
    install_one cycle
    if [ -f "$BOT_ENV" ]; then
      check_bot
      install_one telegram-bot
    else
      echo "skipping telegram-bot: $BOT_ENV not configured (run scripts/setup-telegram-bot.sh)"
    fi
    ;;
  queue|cycle|bot)
    if [ "$MODE" = "bot" ]; then
      check_bot
      install_one telegram-bot
    else
      install_one "$MODE"
    fi
    ;;
  *)
    echo "usage: $0 [all|queue|cycle|bot]" >&2
    exit 2
    ;;
esac

if [ "$PERSISTENT" -eq 0 ]; then
  echo "WARNING: $AGENTS_DIR is not writable by $(id -un)." >&2
  echo "Agents are loaded now from $TARGET_DIR, but will not auto-load after reboot." >&2
  echo "Fix once with: sudo chown -R $(id -un):staff \"$AGENTS_DIR\"" >&2
  echo "Then re-run: $0 $MODE" >&2
fi

launchctl list | grep "$LABEL_PREFIX" || true
