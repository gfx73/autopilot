#!/bin/sh
# Create the labels used by the hybrid autopilot lanes.
# Usage: scripts/setup-labels.sh [owner/repo]
set -eu

REPO=${1:-}

create() {
  if [ -n "$REPO" ]; then
    gh label create "$1" --description "$2" --color "$3" --repo "$REPO" --force >/dev/null
  else
    gh label create "$1" --description "$2" --color "$3" --force >/dev/null
  fi
  echo "label $1"
}

create proposal "Idea awaiting human decision" "#fbca04"
create approved "Human approved this task" "#0e8a16"
create local "Intended for the local long-running lane" "#1d76db"
create local-wip "Claimed by the local lane or its PR is open; do not touch" "#5319e7"
create research "Research or experiment task" "#006b75"
create needs-human "Blocked on a human answer or decision" "#d93f0b"
create automation "Created by automation" "#ededed"
create repo-assist "Repo Assist cloud lane" "#ededed"
create agentic-workflows "Agentic workflow bookkeeping" "#ededed"
create {{UPSTREAM_LABEL}} "Framework improvement proposal for {{UPSTREAM_REPO}}; forward upstream" "#c5def5"
