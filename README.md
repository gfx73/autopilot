# Autopilot Framework

Canonical upstream for the **hybrid agentic-development framework** used across
projects: GitHub Actions (gh-aw Repo Assist on the OpenCode engine) for small
bounded cloud tasks plus a local OpenCode lane on the owner's Mac for research,
experiments, and long tasks. Both lanes share one rulebook, one task queue
(GitHub Issues), and draft-PR-only workflows.

The framework is **public** so every project and agent can inspect and reuse
it. Project-specific knowledge (vision, roadmap, hypotheses, journal, research,
product code, `AGENTS.md`) stays in each project; only the generic machinery
lives here. Never commit secrets or private project data to this repository.

See:

- [`docs/FRAMEWORK.md`](docs/FRAMEWORK.md) — architecture: upstream repo,
  vendored pinned copy, generated files, config reference, sync/check/update.
- [`docs/AUTOPILOT.md`](docs/AUTOPILOT.md) — operating guide: local lane,
  cloud lane, setup of a new project, update/contribution loop, upstream
  protocol, launchd, Telegram.
- [`docs/VISION.md`](docs/VISION.md), [`docs/ROADMAP.md`](docs/ROADMAP.md),
  [`docs/HYPOTHESES.md`](docs/HYPOTHESES.md), [`docs/JOURNAL.md`](docs/JOURNAL.md)
  — the framework project's own overlay docs.
- [`AGENTS.md`](AGENTS.md) — rules for agents working on the framework itself.

## Layout

```
workflows/                 generic gh-aw workflow sources
  repo-assist.md           Repo Assist adapted to OpenCode Go (gh-aw v1.5.4)
  shared/opencode.md       vendored experimental OpenCode engine definition
agents/                    generic OpenCode V2 agent templates
  autopilot.md autopilot-researcher.md autopilot-engineer.md autopilot-reviewer.md
prompts/                   generic local-runner prompt templates
  local_cycle.md local_issue.md local_research.md local_task.md dispatch_issue.md
templates/
  scripts/                 autopilot, autopilot-local, install/uninstall-launchd,
                           setup-telegram-bot, setup-labels
  launchd/                 queue/cycle/telegram-bot plist templates
  github/ISSUE_TEMPLATE/   autopilot-upstream.md issue template
src/autopilot_lane/        stdlib-only Python package
  config.py                config loading/validation + {{PLACEHOLDER}} rendering
  local_runner.py          local lane runner (lock, branches, opencode, draft PR)
  notifications.py         Telegram chat notifications + safe JSON event parsing
  sync.py                  sync / check / update CLI
tests/                     unittest suite (stdlib only, no network)
docs/                      framework docs + the framework's own overlay docs
VERSION                    framework version (pinned in consumers' lock file)
autopilot.config.json      this repository's own config (self-hosted)
```

The framework repository is **self-hosted**: the root files
`.github/workflows/{repo-assist.md,repo-assist.lock.yml,shared/opencode.md}`,
`.github/aw/actions-lock.json`, `.opencode/agents/*.md`, `scripts/*`,
`ops/launchd/*.plist.template`, and `.github/ISSUE_TEMPLATE/autopilot-upstream.md`
are generated from the templates above by `scripts/autopilot sync`
(`prompts/` is the template source here, so it is not rewritten in place).

## Using the framework in a project

A consumer project commits:

- `autopilot/` — vendored snapshot of this repository (plain files, no
  submodule, no nested `.git`);
- `autopilot.config.json` — project overlay config (name/slug, launchd label
  prefix, layout, protected docs, test commands, upstream repo, branch
  prefixes);
- `autopilot.lock.json` — pinned upstream commit/version + vendored tree hash +
  hashes of every generated file;
- the generated root files (workflows, agents, prompts, scripts, launchd
  templates, issue template) marked `DO NOT EDIT` with a static marker (no
  upstream commit/version; the pin lives in `autopilot.lock.json`);
- project-owned overlay: `AGENTS.md`, `opencode.jsonc`, `docs/*`, product code.

```bash
# one-time / update: vendor or refresh from the upstream (gh auth required)
scripts/autopilot update                      # latest upstream main; prints a review summary
scripts/autopilot update --dry-run            # preview changes
scripts/autopilot update --ref v0.2.0         # pin a tag/branch/commit

# daily: regenerate or verify generated files
scripts/autopilot sync
scripts/autopilot check                       # non-zero on drift; use in CI

# local lane
scripts/autopilot-local doctor
scripts/autopilot-local cycle
scripts/autopilot-local task 12
scripts/autopilot-local research "Question?"
scripts/autopilot-local prompt "Implement ..."
scripts/autopilot-local worktree "Implement ..."   # isolated worktree from origin/main
scripts/autopilot-local worktree --detach "..."   # background job + `job <id>`
scripts/autopilot-local worktree --notify compact "..."  # one edited Telegram status card
scripts/autopilot-local worktree --notify off "..."      # silence Telegram for this job
scripts/autopilot-local dispatch "..."            # Telegram-first dispatcher (local/queue/cloud)
scripts/autopilot-local queue

# cloud lane (after workflow template changes upstream)
gh aw compile repo-assist
```

## Development (this repository)

Python 3.11+, standard library only; shell scripts are POSIX `sh`.

Local worktree/dispatch jobs report Telegram updates (`--notify
messages|compact|off`, default config `telegram.notifications: messages`).
`messages` is a chat-style live feed: phase updates, assistant text blocks,
compact tool-call lines, idle heartbeats and the final PR link/failure summary
arrive promptly as separate new messages (never edits, no raw file contents,
tool outputs or reasoning). `compact` edits one status card per job plus a
separate final message; `off` silences notifications. Credentials come from
`AUTOPILOT_TELEGRAM_BOT_TOKEN`/`AUTOPILOT_TELEGRAM_CHAT_ID` or the private files
under `~/.config/opencode/` and are never logged. See
[`docs/AUTOPILOT.md`](docs/AUTOPILOT.md#telegram-notifications-chat-style-live-feed).

```bash
scripts/autopilot sync
scripts/autopilot check
PYTHONPATH=src python3 -m unittest discover -s tests -v
gh aw validate repo-assist      # or: gh aw compile repo-assist (gh-aw v1.5.4)
```

After editing anything under `workflows/`, `agents/`, `prompts/`, `templates/`,
or `autopilot.config.json`, run `scripts/autopilot sync` and commit the
regenerated root files. If a workflow template changes, recompile with
`gh aw compile repo-assist` **before** syncing/committing so consumers receive
the updated compiled lock file.

## Contributing framework improvements

1. Open an issue (template or plain) describing the problem; use labels
   `proposal` (and `local` when it is a good local-lane task). Nothing is
   implemented before the owner adds `approved` (or comments
   `/repo-assist ...` / asks the local lane directly).
2. Implement on a `local/*` or `repo-assist/*` branch, update tests and docs,
   run `scripts/autopilot sync`, `scripts/autopilot check`, the test suite, and
   `gh aw validate repo-assist` when workflows changed.
3. Open a draft PR; the owner reviews and merges. Consumers then run
   `scripts/autopilot update` to pull the new commit.

Project repos forward their `autopilot-upstream` issues upstream; see
[`docs/AUTOPILOT.md`](docs/AUTOPILOT.md#upstream-contribution-protocol).
