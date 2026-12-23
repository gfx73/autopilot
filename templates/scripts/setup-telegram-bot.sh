#!/bin/sh
# Install the pinned opencode-telegram-bot fork, write its app-home .env from
# local secret files, and (unless --no-install) install its launchd agent.
#
# Usage:
#   scripts/setup-telegram-bot.sh [--no-install] [--bot-ref REF]
#                                  [--bot-repo OWNER/REPO] [--skip-build]
#                                  [--reinstall] [--restart]
#
# Secrets are read from (first match):
#   TELEGRAM_BOT_TOKEN env or ~/.config/opencode/telegram-bot-token
#   TELEGRAM_ALLOWED_USER_ID env or ~/.config/opencode/telegram-user-id
# Secrets are never echoed.
set -eu

REPO=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
HOME_DIR=${HOME:?HOME is not set}
CONFIG_DIR="$HOME_DIR/.config/opencode"
APP_DIR="${OPENCODE_TELEGRAM_HOME:-$HOME_DIR/Library/Application Support/opencode-telegram-bot}"
case "$APP_DIR" in
  "~/"*) APP_DIR="$HOME_DIR/${APP_DIR#\~/}" ;;
  "~") APP_DIR="$HOME_DIR" ;;
esac
case "$APP_DIR" in
  /*) ;;
  *) echo "error: OPENCODE_TELEGRAM_HOME must be an absolute path (or start with ~/)" >&2; exit 2 ;;
esac
ENV_FILE="$APP_DIR/.env"
OPENCODE_BIN="${OPENCODE_BIN:-/opt/homebrew/bin/opencode}"
NO_INSTALL=0
SKIP_BUILD=0
REINSTALL=0
RESTART=0
BOT_REPO='{{TELEGRAM_BOT_REPO}}'
BOT_REF='{{TELEGRAM_BOT_REF}}'

usage() {
  cat <<'EOF'
Usage: scripts/setup-telegram-bot.sh [options]

  --no-install          install/build the bot and write .env, but skip launchd
  --bot-ref REF         fork git tag/branch/commit to install
  --bot-repo OWNER/REPO fork repository on GitHub
  --skip-build          skip `npm run build` (requires dist/cli.js to exist)
  --reinstall           rebuild and swap even when the pinned ref is installed
  --restart             kickstart the launchd telegram-bot agent after setup
  -h, --help            show this help
EOF
}

die() {
  echo "error: $*" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --no-install) NO_INSTALL=1 ;;
    --skip-build) SKIP_BUILD=1 ;;
    --reinstall) REINSTALL=1 ;;
    --restart) RESTART=1 ;;
    --bot-ref)
      [ $# -ge 2 ] || die "--bot-ref requires a REF argument"
      BOT_REF=$2
      shift
      ;;
    --bot-ref=*) BOT_REF=${1#*=} ;;
    --bot-repo)
      [ $# -ge 2 ] || die "--bot-repo requires an OWNER/REPO argument"
      BOT_REPO=$2
      shift
      ;;
    --bot-repo=*) BOT_REPO=${1#*=} ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage >&2
      die "unknown option: $1"
      ;;
  esac
  shift
done

case "$BOT_REPO" in
  ''|/*|*/|*/*/*|*[!A-Za-z0-9._/-]*) die "telegram.bot_repo/--bot-repo must look like OWNER/REPO" ;;
  */*) ;;
  *) die "telegram.bot_repo/--bot-repo must look like OWNER/REPO" ;;
esac
case "$BOT_REF" in
  ''|*[!A-Za-z0-9._/@+-]*) die "telegram.bot_ref/--bot-ref must be a non-empty ref without whitespace/control characters" ;;
esac

TMP_DIR=""
ENV_TMP1=""
ENV_TMP2=""
cleanup() {
  if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
  if [ -n "${ENV_TMP1:-}" ]; then
    rm -f "$ENV_TMP1"
  fi
  if [ -n "${ENV_TMP2:-}" ]; then
    rm -f "$ENV_TMP2"
  fi
}
trap cleanup EXIT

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
  printf '%s' "$value" | tr -d '\r\n'
}

TOKEN=$(read_secret TELEGRAM_BOT_TOKEN "$CONFIG_DIR/telegram-bot-token" "Telegram bot token")
case "$TOKEN" in
  *[!0-9A-Za-z:_-]*|"")
    die "TELEGRAM_BOT_TOKEN has an unexpected format"
    ;;
esac
case "$TOKEN" in
  *:*:*) ;;
  *:*) ;;
  *)
    die "TELEGRAM_BOT_TOKEN does not look like a BotFather token"
    ;;
esac

USER_ID=$(read_secret TELEGRAM_ALLOWED_USER_ID "$CONFIG_DIR/telegram-user-id" "Telegram numeric user ID")
case "$USER_ID" in
  *[!0-9]*|"")
    die "TELEGRAM_ALLOWED_USER_ID must be numeric (get it from @userinfobot)"
    ;;
esac
# Do not pass caller-exported Telegram secrets to git/npm/node children.
unset TELEGRAM_BOT_TOKEN TELEGRAM_ALLOWED_USER_ID 2>/dev/null || true

if [ ! -x "$OPENCODE_BIN" ]; then
  die "opencode binary not found at $OPENCODE_BIN"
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
    die "OpenCode server password contains unexpected characters"
    ;;
esac

# Only include projects under this root so the Telegram bot can reach the
# intended project repositories. "~/" is expanded against HOME.
PROJECTS_ROOT='{{TELEGRAM_PROJECTS_ROOT}}'
case "$PROJECTS_ROOT" in
  "~/"*) PROJECTS_ROOT="$HOME_DIR/${PROJECTS_ROOT#\~/}" ;;
  "~") PROJECTS_ROOT="$HOME_DIR" ;;
esac
[ -n "$PROJECTS_ROOT" ] || die "telegram.projects_root must not be empty"

# Tool checks: absolute node path, fork's Node rules (^22.14 || ^23.6 || >=24),
# plus git and npm for the pinned source install/build.
NODE_BIN=$(command -v node 2>/dev/null || true)
GIT_BIN=$(command -v git 2>/dev/null || true)
NPM_BIN=$(command -v npm 2>/dev/null || true)
[ -n "$NODE_BIN" ] || die "node not found on PATH (need Node 22.14+, 23.6+, or 24+)"
[ -n "$GIT_BIN" ] || die "git not found on PATH (needed to clone the pinned bot ref)"
[ -n "$NPM_BIN" ] || die "npm not found on PATH (needed to install/build the pinned bot ref)"
case "$NODE_BIN" in
  /*) ;;
  *) NODE_BIN=$(CDPATH= cd -- "$(dirname -- "$NODE_BIN")" && pwd)/$(basename -- "$NODE_BIN") ;;
esac
NODE_VERSION=$("$NODE_BIN" --version 2>/dev/null | tr -d 'v\r\n' || true)
NODE_MAJOR=${NODE_VERSION%%.*}
NODE_REST=${NODE_VERSION#*.}
NODE_MINOR=${NODE_REST%%.*}
case "$NODE_MAJOR" in
  ''|*[!0-9]*) die "could not determine Node version (found: ${NODE_VERSION:-unknown}); need Node 22.14+, 23.6+, or 24+" ;;
esac
case "$NODE_MINOR" in
  ''|*[!0-9]*) die "could not determine Node version (found: ${NODE_VERSION:-unknown}); need Node 22.14+, 23.6+, or 24+" ;;
esac
if [ "$NODE_MAJOR" -lt 22 ]; then
  die "Node $NODE_VERSION is too old; need Node 22.14+, 23.6+, or 24+"
elif [ "$NODE_MAJOR" -eq 22 ] && [ "$NODE_MINOR" -lt 14 ]; then
  die "Node $NODE_VERSION is too old; need Node 22.14+, 23.6+, or 24+"
elif [ "$NODE_MAJOR" -eq 23 ] && [ "$NODE_MINOR" -lt 6 ]; then
  die "Node $NODE_VERSION is too old; need Node 22.14+, 23.6+, or 24+"
fi

BOT_HOME="${OPENCODE_TELEGRAM_INSTALL_DIR:-$HOME_DIR/.local/share/autopilot/opencode-telegram-bot}"
case "$BOT_HOME" in
  "~/"*) BOT_HOME="$HOME_DIR/${BOT_HOME#\~/}" ;;
  "~") BOT_HOME="$HOME_DIR" ;;
esac
case "$BOT_HOME" in
  /*) ;;
  *) die "OPENCODE_TELEGRAM_INSTALL_DIR must be an absolute path (or start with ~/)" ;;
esac
BOT_PARENT=$(dirname -- "$BOT_HOME")
CLONE_URL="https://github.com/$BOT_REPO.git"

write_wrapper() {
  target_dir=$1
  mkdir -p "$target_dir/bin"
  cat > "$target_dir/bin/opencode-telegram-autopilot" <<EOF
#!/bin/sh
exec "$NODE_BIN" "$BOT_HOME/dist/cli.js" "\$@"
EOF
  chmod 755 "$target_dir/bin/opencode-telegram-autopilot"
}

show_log_tail() {
  log_file=$1
  if [ -s "$log_file" ]; then
    tail -n 20 "$log_file" | sed 's/^/  /' >&2
  fi
}

INSTALLED_REPO=""
INSTALLED_REF=""
INSTALLED_COMMIT=""
if [ -f "$BOT_HOME/.installed-ref" ]; then
  while IFS='=' read -r stamp_key stamp_value; do
    case "$stamp_key" in
      repo) INSTALLED_REPO=$stamp_value ;;
      ref) INSTALLED_REF=$stamp_value ;;
      commit) INSTALLED_COMMIT=$stamp_value ;;
    esac
  done < "$BOT_HOME/.installed-ref"
fi

if [ "$REINSTALL" -eq 0 ] && [ "$INSTALLED_REPO" = "$BOT_REPO" ] && [ "$INSTALLED_REF" = "$BOT_REF" ] && [ -f "$BOT_HOME/dist/cli.js" ]; then
  write_wrapper "$BOT_HOME"
  echo "install: $BOT_REPO@$BOT_REF already installed at $BOT_HOME (commit ${INSTALLED_COMMIT:-unknown}); skipping build"
else
  mkdir -p "$BOT_PARENT"
  TMP_DIR=$(mktemp -d "$BOT_PARENT/.install.XXXXXX")
  SRC_DIR="$TMP_DIR/src"
  CLONE_LOG="$TMP_DIR/clone.log"
  NPM_LOG="$TMP_DIR/npm.log"
  NATIVE_LOG="$TMP_DIR/native.log"

  echo "install: cloning $CLONE_URL at $BOT_REF"
  if ! "$GIT_BIN" clone --quiet --depth 1 --branch "$BOT_REF" "$CLONE_URL" "$SRC_DIR" >"$CLONE_LOG" 2>&1; then
    rm -rf "$SRC_DIR"
    if ! "$GIT_BIN" clone --quiet "$CLONE_URL" "$SRC_DIR" >"$CLONE_LOG" 2>&1; then
      show_log_tail "$CLONE_LOG"
      die "failed to clone $CLONE_URL at $BOT_REF"
    fi
    if ! "$GIT_BIN" -C "$SRC_DIR" checkout --quiet "$BOT_REF" >>"$CLONE_LOG" 2>&1; then
      show_log_tail "$CLONE_LOG"
      die "failed to check out $BOT_REF in $BOT_REPO"
    fi
  fi
  RESOLVED_COMMIT=$("$GIT_BIN" -C "$SRC_DIR" rev-parse HEAD 2>/dev/null | tr -d '\r\n' || true)
  case "$RESOLVED_COMMIT" in
    ''|*[!0-9a-f]*) die "failed to resolve commit for $BOT_REPO@$BOT_REF" ;;
  esac
  if [ "${#RESOLVED_COMMIT}" -lt 7 ]; then
    die "failed to resolve commit for $BOT_REPO@$BOT_REF"
  fi

  if ! (cd "$SRC_DIR" && "$NPM_BIN" ci --no-audit --no-fund --cache "$TMP_DIR/npm-cache") >"$NPM_LOG" 2>&1; then
    show_log_tail "$NPM_LOG"
    die "npm ci failed in $BOT_REPO@$BOT_REF"
  fi
  if [ "$SKIP_BUILD" -eq 0 ]; then
    if ! (cd "$SRC_DIR" && "$NPM_BIN" run build) >"$NPM_LOG" 2>&1; then
      show_log_tail "$NPM_LOG"
      die "npm run build failed in $BOT_REPO@$BOT_REF"
    fi
  fi
  if [ ! -f "$SRC_DIR/dist/cli.js" ]; then
    die "dist/cli.js missing after install (do not pass --skip-build, or pinned ref has no build output)"
  fi

  if ! (cd "$SRC_DIR" && "$NODE_BIN" -e "const {createRequire}=require('node:module');const r=createRequire(process.cwd()+'/package.json');r('better-sqlite3');") >"$NATIVE_LOG" 2>&1; then
    show_log_tail "$NATIVE_LOG"
    die "native module sanity check failed (better-sqlite3 could not be loaded); try: cd \"$BOT_HOME\" && npm rebuild better-sqlite3, or approve npm install scripts, then re-run"
  fi

  write_wrapper "$SRC_DIR"
  INSTALL_DATE=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  {
    printf 'repo=%s\n' "$BOT_REPO"
    printf 'ref=%s\n' "$BOT_REF"
    printf 'commit=%s\n' "$RESOLVED_COMMIT"
    printf 'date=%s\n' "$INSTALL_DATE"
  } > "$SRC_DIR/.installed-ref"
  chmod 644 "$SRC_DIR/.installed-ref"

  if [ -e "$BOT_HOME" ]; then
    rm -rf "$BOT_HOME.prev"
    mv "$BOT_HOME" "$BOT_HOME.prev" || die "failed to move existing install to $BOT_HOME.prev"
  fi
  if ! mv "$SRC_DIR" "$BOT_HOME"; then
    if [ -e "$BOT_HOME.prev" ] && [ ! -e "$BOT_HOME" ]; then
      mv "$BOT_HOME.prev" "$BOT_HOME" || true
    fi
    die "failed to move new install into $BOT_HOME"
  fi
  echo "installed $BOT_REPO@$BOT_REF (commit $RESOLVED_COMMIT) -> $BOT_HOME"
fi

# Write/merge the bot app-home .env atomically (mode 600). Existing unknown /
# upstream keys, comments, and state files (settings.json, etc.) are preserved;
# the previous .env is backed up to .env.bak.
OLD_UMASK=$(umask)
umask 077
mkdir -p "$APP_DIR"
  NEW_ENV=$(mktemp "$APP_DIR/.env.new.XXXXXX")
  ENV_TMP1=$NEW_ENV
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
    printf 'AUTOPILOT_PROJECT_ROOTS=%s\n' "$PROJECTS_ROOT"
    printf 'AUTOPILOT_NOTIFY_MODE=%s\n' "{{TELEGRAM_NOTIFICATIONS}}"
    printf 'AUTOPILOT_HEARTBEAT_SECONDS=%s\n' "{{TELEGRAM_HEARTBEAT_SECONDS}}"
    printf 'AUTOPILOT_POLL_MS=1000\n'
    printf 'AUTOPILOT_JOB_CATCHUP_MINUTES=%s\n' "{{TELEGRAM_JOB_CATCHUP_MINUTES}}"
    printf 'AUTOPILOT_MERGE_TIMEOUT_MINUTES=%s\n' "{{TELEGRAM_MERGE_TIMEOUT_MINUTES}}"
    printf 'AUTOPILOT_MERGE_POLL_SECONDS=%s\n' "{{TELEGRAM_MERGE_POLL_SECONDS}}"
    printf 'AUTOPILOT_MERGE_CONFIRMATION=%s\n' "{{TELEGRAM_MERGE_CONFIRMATION}}"
    printf 'AUTOPILOT_STATE_PRUNE_DAYS=14\n'
  } > "$NEW_ENV"
  chmod 600 "$NEW_ENV"

  MERGED_ENV=$(mktemp "$APP_DIR/.env.merged.XXXXXX")
  ENV_TMP2=$MERGED_ENV
  if [ -f "$ENV_FILE" ]; then
    cp "$ENV_FILE" "$APP_DIR/.env.bak"
    chmod 600 "$APP_DIR/.env.bak"
    awk '
      BEGIN { n = 0 }
      FNR == NR {
        if ($0 ~ /^[A-Za-z_][A-Za-z0-9_]*=/) {
          i = index($0, "=")
          k = substr($0, 1, i - 1)
          if (!(k in newval)) {
            order[++n] = k
          }
          newval[k] = substr($0, i + 1)
        }
        next
      }
      {
        if ($0 ~ /^[A-Za-z_][A-Za-z0-9_]*=/) {
          i = index($0, "=")
          k = substr($0, 1, i - 1)
          if (k in newval) {
            if (!(k in printed)) {
              print k "=" newval[k]
              printed[k] = 1
            }
            next
          }
        }
        print
      }
      END {
        for (i = 1; i <= n; i++) {
          k = order[i]
          if (!(k in printed)) {
            print k "=" newval[k]
            printed[k] = 1
          }
        }
      }
    ' "$NEW_ENV" "$ENV_FILE" > "$MERGED_ENV"
  else
    cp "$NEW_ENV" "$MERGED_ENV"
  fi
  chmod 600 "$MERGED_ENV"
  mv "$MERGED_ENV" "$ENV_FILE"
  ENV_TMP2=""
  rm -f "$NEW_ENV"
  ENV_TMP1=""
chmod 600 "$ENV_FILE"
umask "$OLD_UMASK"
echo "wrote $ENV_FILE (mode 600); secrets not shown"

# Warn (without printing command lines) if a legacy upstream bot process is
# still running: Telegram allows only one getUpdates consumer at a time.
if command -v pgrep >/dev/null 2>&1; then
  OLD_PIDS=$(pgrep -f '(@grinev/opencode-telegram-bot|opencode-telegram( |$))' 2>/dev/null || true)
  if [ -n "$OLD_PIDS" ]; then
    OLD_PIDS=$(printf '%s' "$OLD_PIDS" | tr '\n' ' ')
    echo "warning: old opencode-telegram process(es) running (pids: ${OLD_PIDS% }); stop the old bot/daemon first to avoid dual polling" >&2
  fi
fi

if [ "$NO_INSTALL" -eq 0 ]; then
  "$REPO/scripts/install-launchd.sh" bot
fi

if [ "$RESTART" -eq 1 ]; then
  LABEL="{{LABEL_PREFIX}}.telegram-bot"
  command -v launchctl >/dev/null 2>&1 || die "launchctl not found; cannot --restart $LABEL"
  launchctl kickstart -k "gui/$(id -u)/$LABEL" || die "failed to restart launchd agent $LABEL"
fi
