#!/bin/sh
# Uninstall local autopilot launchd agents for this repository.
set -eu

LABEL_PREFIX="{{LABEL_PREFIX}}"

for dir in "$HOME/Library/LaunchAgents" "$HOME/.config/autopilot/launchd"; do
  for name in queue cycle telegram-bot; do
    label="$LABEL_PREFIX.$name"
    launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
    rm -f "$dir/$label.plist"
  done
done
echo "uninstalled $LABEL_PREFIX.queue, $LABEL_PREFIX.cycle, $LABEL_PREFIX.telegram-bot"
