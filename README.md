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
  autopilot.md autopilot-worker.md autopilot-researcher.md autopilot-engineer.md autopilot-reviewer.md
prompts/                   generic local-runner prompt templates
  local_issue.md local_research.md local_task.md dispatch_issue.md
templates/
  scripts/                 autopilot, autopilot-local, install/uninstall-launchd,
                           setup-telegram-bot, setup-labels
  launchd/                 queue/telegram-bot plist templates
  github/ISSUE_TEMPLATE/   autopilot-upstream.md issue template
  github/workflows/        version-bump.yml (self-hosted-only pre-merge bump workflow)
src/autopilot_lane/        stdlib-only Python package
  config.py                config loading/validation + {{PLACEHOLDER}} rendering
  local_runner.py          local lane runner (lock, branches, opencode, draft PR, owner-confirmed merge)
  agent_output.py          safe agent-output sanitization/formatting + CLI fallback parser
  opencode_server.py       local OpenCode v2 server API/SSE client + event translation
  sync.py                  sync / check / update CLI
  versioning.py            semver bump planning + merge-gate logic (version-bump.yml helper)
tests/                     unittest suite (stdlib only, no network)
docs/                      framework docs + the framework's own overlay docs
VERSION                    framework version (pinned in consumers' lock file)
autopilot.config.json      this repository's own config (self-hosted)
```

The TypeScript Telegram bot fork lives in the separate public repository
[`gfx73/opencode-telegram-bot`](https://github.com/gfx73/opencode-telegram-bot)
(MIT fork of `grinev/opencode-telegram-bot`, pinned release
`v0.31.0-autopilot.8`); it is not vendored into projects. It is a generic
OpenCode Telegram client owning transport/streaming/credentials and generic
session features (optional `sessionUi` metadata with origin/interactive/tags,
grouped `/sessions`/`/recent` browser, read-only missing-folder sessions with
blocked continuation, noninteractive permission/question/background
suppression, owner-confirmed session deletion); it has no Autopilot
job/merge/ship commands or job monitoring. The Python runner never talks to
Telegram or reads bot credentials.

The framework repository is **self-hosted**: the root files
`.github/workflows/{repo-assist.md,repo-assist.lock.yml,shared/opencode.md,version-bump.yml}`,
`.github/aw/actions-lock.json`, `.opencode/agents/*.md`, `scripts/*`,
`ops/launchd/*.plist.template`, and `.github/ISSUE_TEMPLATE/autopilot-upstream.md`
are generated from the templates above by `scripts/autopilot sync`
(`prompts/` is the template source here, so it is not rewritten in place).
`.github/workflows/version-bump.yml` is self-hosted-only; consumers never
receive it.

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

# local lane (isolated worktree is the single executor; queue runs approved+local issues)
scripts/autopilot-local doctor
scripts/autopilot-local worktree "Implement ..."   # isolated worktree from origin/main
scripts/autopilot-local worktree --issue 12         # optional instructions; claim/Closes #12
scripts/autopilot-local worktree --research "Question?"
scripts/autopilot-local worktree --base 15 "Implement ..."  # stack on parent PR/branch
scripts/autopilot-local dispatch "..."             # default queue route: issue approved+local
scripts/autopilot-local dispatch --route cloud "..."  # issue approved only
scripts/autopilot-local dispatch --base 15 "Follow-up task"  # stacked queue issue
scripts/autopilot-local merge 16                   # owner-requested interactive merge (never task mode)
scripts/autopilot-local queue                      # oldest approved+local issue
scripts/autopilot-local queue 12                   # target one issue (or queue --issue 12)

# cloud lane (after workflow template changes upstream)
gh aw compile repo-assist
```

## Development (this repository)

Python 3.11+, standard library only; shell scripts are POSIX `sh`.

Framework `VERSION` uses **pre-merge bump + merge gate** (variant B) via the
self-hosted `.github/workflows/version-bump.yml` workflow (generated from
`templates/github/workflows/version-bump.yml`; consumer projects do not receive
it):

- When a same-repository PR to `main` is moved out of draft
  (`ready_for_review`), reopened, or gets a `bump:patch` / `bump:minor` /
  `bump:major` label added or removed while not a draft, the workflow computes
  the target from the latest `origin/main` `VERSION` (default `patch`;
  conflicting labels pick deterministic precedence `major > minor > patch`) and
  pushes a `github-actions[bot]` commit `chore(version): bump VERSION to X.Y.Z`
  to the PR branch. It does **not** run on every `synchronize` push or on PR
  title/body edits, does not touch `main`, and is idempotent. A label added
  while draft takes effect when the PR becomes ready. Manual `VERSION` edits in
  a PR are respected when above `main` (and must be valid/above main or the job
  fails clearly); do not hand-bump `VERSION` in self-hosted task prompts — the
  workflow defaults to `patch` (add a `bump:*` label for minor/major). The
  owner can also trigger the same logic manually via `workflow_dispatch` with a
  required `pr_number` input; it validates that the PR is open,
  same-repository, and targets `main`, reuses the same plan/check/commit/push
  logic (idempotent no-op when no bump is needed), and reports `version-check`
  on a pushed bump commit through the Checks API.
- Merge is gated by the `version-check` job / required status check: PR head
  `VERSION` must be valid `X.Y.Z` semver and strictly greater than the latest
  `origin/main` `VERSION` (compared to latest `main`, not a stale PR base).
  It runs on non-draft PR `opened`/`reopened`/`ready_for_review`/`labeled`/
  `unlabeled`/`synchronize` events (not `edited`) and is skipped while the PR
  is a draft, so draft PR creation shows the gate as skipped instead of
  failing before the bump. Enable `version-check` as a required status check
  on `main` in branch
  protection/ruleset, preferably with "Require branches to be up to date";
  GitHub Actions cannot block merge by itself.
- Fork PRs skip auto-bump (no write token/secrets on fork PR events) and must
  bump `VERSION` manually to pass `version-check`. Auto-bump uses
  `secrets.VERSION_BUMP_TOKEN || secrets.AUTOPILOT_VERSION_TOKEN ||
  github.token`.
- Consumers are unaffected: they never get the workflow and keep refreshing
  their lock and `autopilot/VERSION` via `scripts/autopilot update`. See
  [`docs/AUTOPILOT.md`](docs/AUTOPILOT.md#automatic-version-bumps-self-hosted).

Local lane agent profiles are split: `autopilot` (the interactive chat
orchestrator, `agent.default_agent` / `opencode.jsonc` `default_agent`) follows
the dispatch flow by default and has permission-`ask` (confirm-before-action)
rules for risky actions like workflow/protected-doc edits, push, tags, PR
merge/create, and issue/label/release mutations, so a direct, explicit owner
request in chat can be performed after confirmation (secrets and `sudo *` stay
denied). The strict headless `autopilot-worker` profile (`agent.task_agent`,
default `autopilot-worker`) keeps the previous hard deny-list (plus read-only
`gh issue view/list/status`, `gh label list`, `gh release list/view` allowed)
and is used by the runner for `worktree` and queue runs; `agent.task_agent`
must differ from `agent.default_agent`,
explicit `--agent`/`AUTOPILOT_AGENT` may override for non-interactive agents,
and the runner refuses the interactive agent for headless runs (its `ask`
rules would otherwise be auto-approved under `--auto`). Consumers pick up both
generated profiles with `scripts/autopilot sync` after updating; Telegram bot
interactive sessions use the interactive `default_agent` profile (no bot-repo
change for the default setup). See
[`docs/AUTOPILOT.md`](docs/AUTOPILOT.md#local-lane) and the consumer migration
notes.

Local worktree/queue runs never talk to Telegram or read bot credentials; the
runner has no background job store or notification presets. The separate
TypeScript Telegram bot fork
[`gfx73/opencode-telegram-bot`](https://github.com/gfx73/opencode-telegram-bot)
(release `v0.31.0-autopilot.8`, tarball + sha256) is a generic OpenCode client
owning Telegram transport, streaming, credentials, optional `sessionUi`
metadata, the unified `/sessions`/`/recent` browser, read-only missing-folder
sessions, and `sessionUi.interactive === false` prompt/background suppression.
It has no Autopilot job monitoring/journal/config or `AUTOPILOT_*` job env, and
no `/jobs`, `/job`, `/ship`, or `/merge` commands; owner-requested merges are
natural-language requests handled by the interactive `autopilot` agent via
`scripts/autopilot-local merge`. OpenCode v2 server endpoint and password come
from the registered service file
or `AUTOPILOT_OPENCODE_*`/`opencode.*` overrides (CLI fallback documented;
secrets are redacted and never printed). See
[`docs/AUTOPILOT.md`](docs/AUTOPILOT.md#local-lane) and
[`docs/AUTOPILOT.md`](docs/AUTOPILOT.md#telegram-control-optional).
`scripts/setup-telegram-bot.sh` installs/builds the pinned fork
(`telegram.bot_repo`/`telegram.bot_ref`, defaults
`gfx73/opencode-telegram-bot`/`v0.31.0-autopilot.8`) under
`~/.local/share/autopilot/opencode-telegram-bot`, merges the bot app-home
`.env`, and `scripts/install-launchd.sh bot` points launchd at its wrapper
(`KeepAlive`/`RunAtLoad`); see the setup and migration runbook in
`docs/AUTOPILOT.md#telegram-control-optional`.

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
