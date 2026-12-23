# Operating guide — hybrid lanes, setup, and the upstream contribution loop

This guide covers how the hybrid agentic-development system runs in a project
and how framework improvements travel between a project and the canonical
upstream `gfx73/autopilot`. Architecture/layout details are in
[`FRAMEWORK.md`](FRAMEWORK.md).

## Two lanes, one rulebook

- **Cloud lane** — gh-aw **Repo Assist** on GitHub Actions with the OpenCode
  engine (OpenCode Go endpoint, model configured in the workflow). Runs daily on
  a schedule and on demand via `/repo-assist <instructions>`, the `approved`
  label command, or manual `workflow_dispatch`. Handles small bounded work:
  triage, small fixes, docs, tests, routine improvements; opens draft PRs
  (max 2 per run, 30-minute timeout). Branch prefix `repo-assist/`.
- **Local lane** — OpenCode CLI on the owner's Mac (`opencode-go` subscription
  login). Handles long, research-heavy, multi-step work. Driven by
  `scripts/autopilot-local`, launchd (`queue` every 10 minutes, daily `cycle`),
  or the Telegram bot. Branch prefix `local/`.
- **Shared** — `AGENTS.md`, `docs/VISION.md`, `docs/ROADMAP.md`,
  `docs/ARCHITECTURE.md`, `docs/AUTOPILOT.md`, `docs/HYPOTHESES.md`,
  `docs/JOURNAL.md`, and GitHub Issues/PRs. Both lanes open draft PRs against
  `main`; neither merges, pushes to `main`, or force-pushes.

Task protocol (GitHub labels, created by `scripts/setup-labels.sh`):

| Label | Meaning |
|---|---|
| `proposal` | Idea/task awaiting human decision |
| `approved` | Human approved; may be implemented |
| `local` | Intended for the local long-running lane |
| `local-wip` | Claimed by the local lane / its PR is open; cloud must not touch |
| `research` | Research/experiment task; output is a sourced report + hypotheses |
| `needs-human` | Blocked on an owner answer/decision |
| `automation`, `repo-assist` | Added by cloud Repo Assist outputs |
| `autopilot-upstream` | Project-side framework improvement proposal to forward upstream |

Lifecycle: **propose** → **approve** (cloud: `approved` without `local`, or
`/repo-assist ...`; local: `approved` + `local`, or direct CLI/Telegram) →
**execute** (fresh lane branch, tests, draft PR linking the issue, comment on
the issue) → **review/merge by owner** → **reflect** (`JOURNAL.md`, and
`HYPOTHESES.md`/report for research).

Cloud lane skips issues labelled `local`, `local-wip`, or `research` in
scheduled/label-triggered runs; local runner claims an issue with `local-wip` +
comment, keeps the label while the draft PR awaits review/merge, and removes it
on failure/no-op/blocked.

## Framework files in a project (what is editable)

Project-owned overlay — edit freely in normal project tasks:

- `AGENTS.md`, `opencode.jsonc`, `autopilot.config.json`, `autopilot.lock.json`
  (the lock only through `scripts/autopilot sync`/`update`), project
  `docs/*`, `docs/research/*`, `tests/`, product code.

Framework-owned — **never hand-edit in a project**:

- `autopilot/` — vendored upstream snapshot, pinned by `autopilot.lock.json`.
- Generated files marked `DO NOT EDIT`: `.github/workflows/repo-assist.md`,
  `.github/workflows/repo-assist.lock.yml`, `.github/workflows/shared/opencode.md`,
  `.github/aw/actions-lock.json`, `.github/ISSUE_TEMPLATE/autopilot-upstream.md`,
  `.opencode/agents/*.md`, `prompts/*.md`, `scripts/*`, `ops/launchd/*.plist.template`.
  Their `DO NOT EDIT` markers are static (no upstream commit/version; the pin is
  in `autopilot.lock.json`), so version-only/commit-only updates do not change
  generated files whose content is unchanged.
- `.github/workflows/` is maintained by the owner/upstream; agents never edit
  workflows or lock files.

```bash
scripts/autopilot check      # fails on missing/stale generated files, tampered autopilot/, lock mismatch
scripts/autopilot sync       # regenerate root files from autopilot/ + autopilot.config.json
scripts/autopilot update     # pull the latest upstream framework commit, update lock, sync
```

## Upstream contribution protocol

Framework improvements must not live only in a project.

1. **Any agent or human notices a generic framework gap** (workflow, agent
   template, prompt, runner, sync CLI, launchd/Telegram/labels script, docs).
2. **Local agents** (and humans) with `gh` access may open an issue or draft PR
   directly in the upstream repo:
   ```bash
   gh issue create --repo gfx73/autopilot \
     --title "[proposal] <short summary>" --label proposal \
     --body-file <file>
   ```
   Follow the upstream workflow: issue `proposal` → owner adds `approved` →
   change on `local/*` or `repo-assist/*` → draft PR (tests + `scripts/autopilot
   sync` + `scripts/autopilot check` + `gh aw validate repo-assist` when
   workflows changed). The local runner can also pick an upstream issue:
   `scripts/autopilot-local task N` in the upstream checkout.
3. **Cloud agents** (Repo Assist in a project) cannot write to another repo
   with the project's default token. They open a **structured issue in the
   project** using `.github/ISSUE_TEMPLATE/autopilot-upstream.md` and label
   `autopilot-upstream` (problem, proposed change, affected framework files,
   evidence). The generated workflow prompt and `AGENTS.md` state this rule and
   forbid editing `autopilot/` or generated files in project PRs.
4. **Forwarding** project `autopilot-upstream` issues upstream (local agent or
   owner):
   ```bash
   gh issue list --repo <project> --label autopilot-upstream --state open
   gh issue view <N> --repo <project> --json title,body,url
   gh issue create --repo gfx73/autopilot --label proposal \
     --title "[from <project>] <title>" --body "<body + source issue URL>"
   # then comment the upstream link on the project issue and optionally close it
   ```
   Once the upstream change is merged, add a comment with the upstream commit
   so the project issue can be closed after the update PR lands.
5. **Pulling an improvement into a project**: `scripts/autopilot update`
   (latest `main` or `--ref <sha/tag>`) vendors the new commit, updates
   `autopilot.lock.json`, regenerates root files with the newly vendored
   framework code in a fresh process (so new template variables/files work in
   one command), and prints a concise summary (upstream repo old→new commit,
   GitHub compare URL when both commits are known, vendored/generated change
   counts, and a capped changed-path list) plus next steps. If sync fails after `autopilot/`
   and the lock were replaced, the error states how to recover: fix the cause
   and run `scripts/autopilot sync`, or restore both from git and re-run
   `update`. Review, run `scripts/autopilot check` + project tests +
   `scripts/autopilot-local doctor`, commit and open a draft PR. For workflow
   changes, the compiled lock ships from upstream; verify with
   `gh aw validate repo-assist` and (if needed) `gh aw compile repo-assist`.

## Local lane

Agents live in generated `.opencode/agents/`:

| Agent | Mode | Purpose |
|---|---|---|
| `autopilot` | primary | Orchestrator: reads `AGENTS.md`/docs, plans, delegates, verifies, writes result |
| `autopilot-researcher` | subagent | Web/source research and reproducible experiments; repo read-only |
| `autopilot-engineer` | subagent | Bounded code/docs implementation and check runs |
| `autopilot-reviewer` | subagent | Read-only review of diff, tests, boundaries, honesty |

Permissions deny reading `.env*`, `~/.config/opencode/autopilot-opencode-key`,
`service.json`, `telegram-*`; deny editing `.github/workflows/`, `.git/`,
`autopilot/**`, `docs/VISION.md`, `docs/ROADMAP.md` (configurable via
`protected_docs`/`protected_paths`); deny `git push`, `gh pr create/merge`,
`git reset --hard`, `git clean`, `sudo`; the orchestrator may launch only its
three subagents. These are guardrails, not a security sandbox (shell runs with
user authority; do not put secrets in the repo). The runner enforces branch,
push, and PR ownership independently.

`scripts/autopilot-local` wraps `python3 -m autopilot_lane.local_runner --repo
<project>` (stdlib only). Options come before the subcommand:

```bash
scripts/autopilot-local doctor
scripts/autopilot-local cycle
scripts/autopilot-local task 12            # requires label approved unless --force
scripts/autopilot-local research "Does X improve Y? Run a small benchmark."
scripts/autopilot-local prompt "Implement the feature described in ..."
scripts/autopilot-local worktree "Implement ..."   # isolated worktree from origin/main
scripts/autopilot-local worktree --issue 12 "..."  # optional issue claim/Closes
scripts/autopilot-local worktree --detach "..."    # background job, prints job id
scripts/autopilot-local worktree --notify compact "..."   # text blocks + final only
scripts/autopilot-local worktree --notify slim "..."      # final result only
scripts/autopilot-local worktree --notify off "..."       # silence Telegram for this job
scripts/autopilot-local job <job-id>               # show job status/phase/progress/session/report/result
scripts/autopilot-local dispatch "..."             # default local worktree route
scripts/autopilot-local dispatch --notify compact "..."   # text blocks + final only
scripts/autopilot-local dispatch --route queue "..."  # auto-created issue: approved+local
scripts/autopilot-local dispatch --route cloud "..."  # auto-created issue: approved
scripts/autopilot-local queue              # one approved+local issue, if any
# options: --repo PATH --model MODEL --agent NAME --timeout-minutes N
#          --notify {full,compact,slim,off} (worktree/dispatch; default full)
#          --opencode-bin PATH --gh-bin PATH --dry-run
```

Defaults (model, agent, timeout, branch prefix, label names, dispatch
settings, Telegram notification mode/credentials paths) come from
`autopilot.config.json`; `AUTOPILOT_*` env vars and CLI flags override them.

Runner behaviour: exclusive lock at `.autopilot/lock` (stale PIDs reclaimed);
clean-worktree check for checkout-in-place modes; `git fetch origin main`;
fresh `local/*` branch from `origin/main`; headless agent execution through the
local **OpenCode v2 server API + SSE event stream** (session created in the
active worktree directory, agent/model selected, prompt sent, events streamed
until idle; `permission.asked` is auto-approved with `once` for a deterministic
headless equivalent of `--auto`, and timeouts interrupt the session cleanly).
The server endpoint/credentials are discovered from the registered service
file (`$XDG_STATE_HOME/opencode/service.json`, else
`~/.local/state/opencode/service.json`, else legacy
`~/.config/opencode/service.json`) with env/config overrides
(`opencode.url`, `opencode.password_file`, `opencode.service_file`,
`AUTOPILOT_OPENCODE_URL`/`OPENCODE_API_URL`,
`AUTOPILOT_OPENCODE_PASSWORD`/`OPENCODE_SERVER_PASSWORD`); secrets are never
printed. `opencode.transport` (`auto` default, `server`, `cli`) controls
fallback: when the server route is unavailable in `auto` mode the runner falls
back to the documented CLI path `opencode run --standalone --auto --format json
--model <model> --agent <agent> <prompt>` with `PWD` pinned to the active
repository/worktree, stdin `/dev/null`, Console API-key env vars removed, and
timeout killed via process group. Logs (including raw server events) live
under `.autopilot/logs/`; commit as `Autopilot Local` if needed; push; draft PR
via `gh` labelled `local` with title prefix `[local] `. The agent writes
`.autopilot/result.json` (`{"status":"changed|noop|blocked","title":"...",
"summary":"..."}`); no repository changes means no PR and the branch is cleaned
up; on agent failure the branch stays checked out for inspection. The agent
never pushes/creates PRs itself. The OpenCode `session_id` is stored in job
JSON (`session_id`), shown by `job <id>` and included in the per-job report so
the owner can reopen the same session later.

Modes:

| Mode | Branch | Prompt template | Notes |
|---|---|---|---|
| `cycle` | `local/cycle-YYYYMMDD` | `prompts/local_cycle.md` | proactive research or improvement; one coherent step |
| `task N` | `local/issue-N-slug-YYYYMMDD` | `local_issue.md` (or `local_research.md` with `research` label) | claims issue via `local-wip` + comment, PR with `Closes #N` |
| `research "Q"` | `local/research-slug-YYYYMMDD` | `local_research.md` | updates `HYPOTHESES.md`/`JOURNAL.md` (+ report per `AGENTS.md`) |
| `prompt "..."` | `local/task-slug-YYYYMMDD` | `local_task.md` | arbitrary long task |
| `worktree "..."` | `local/task-slug-YYYYMMDD` (or `issue-N-...` with `--issue`) | `local_task.md` / `local_issue.md` / `local_research.md` | isolated linked worktree from fresh `origin/main` under `.autopilot/worktrees/`; main checkout untouched; cleans up on success/no-op, keeps worktree+branch on failure/timeout |
| `dispatch "..."` | per route | `local_task.md` (local) or `dispatch_issue.md` (issue) | `--route local` (default) runs `worktree`; `--route queue` creates a GitHub issue with `approved`+`local` (+`research`); `--route cloud` creates an issue with `approved` only; `--detach` for local background jobs |
| `job <id>` | — | — | reads `.autopilot/jobs/<id>.json` (status, phase/elapsed/last action, notify mode, session id, report path, PR/issue URL, message, logs; `--json` for raw) |
| `queue` | per issue | — | oldest open issue with `approved` + `local` and no `local-wip`; skips if lock held |
| `doctor` | — | — | repo, clean tree, framework/config, opencode, gh auth, prompts |

Isolated worktree and dispatch behaviour:

- `worktree` does **not** require the main checkout to be clean; it never
  checks out a branch in the shared tree, so chat residue cannot block it. The
  agent works on the fresh branch in the linked worktree; the runner commits,
  pushes and opens the draft PR from there and removes the worktree/branch on
  success, no-op, blocked, dry-run or early error. On agent failure/timeout it
  keeps the worktree and branch for inspection (pruned after
  `dispatch.worktree_ttl_hours` on the next run).
- `worktree --issue N` keeps the existing GitHub label protocol: requires
  `approved` unless `--force`, claims with `local-wip` + comment, opens a PR
  with `Closes #N`, keeps `local-wip` while the PR is open, and releases it on
  no-op/blocked/failure.
- `--detach` starts the same isolated run as a background process with a job
  id; status/progress/log files live under `dispatch.job_root` (default
  `.autopilot/jobs/`): `<id>.json` (structured phases, elapsed, last safe
  action, notify mode, `session_id`, `report` path, PR URL, message, logs),
  optional `<id>.events.jsonl` (phase transition events with
  timestamps/elapsed) and `<id>.md` (concise human-readable report: phase
  timeline, tool/command summary, tests/checks observed, changed files,
  branch/worktree, PR URL, session id, raw log paths; local/gitignored). Poll
  with `scripts/autopilot-local job <id>` (or `--json`) to get `status`,
  `phase`, `elapsed_seconds`, `last_action`, `notify`, `session_id`, `report`,
  `url`, `message`, `log`, `run_log`, `events_file`; no Telegram token is
  exposed to repo scripts.
- `--notify {full,compact,slim,off}` on `worktree`/`dispatch` selects
  Telegram notifications for that job (persisted as `notify` in job state;
  default `telegram.notifications`, default `full`). See
  [Telegram notifications (live streaming)](#telegram-notifications-live-streaming).
- `dispatch` is the dispatcher entry point for interactive sessions; the
  generated orchestrator agent is instructed to keep the shared checkout
  read-only and call this command for formal tasks. Automatic issue creation
  can be disabled with `dispatch.auto_issue=false`; labels come from
  `labels.*`; the issue body uses `prompts/dispatch_issue.md`. The intent
  convention is `dispatch.intent_prefix` (default `/ship`) plus explicit
  "through GitHub"/"cloud"/"repo-assist" routing words documented in the
  generated orchestrator agent.

To release a stuck claim: `gh issue edit N --remove-label local-wip` (remove
`.autopilot/lock` only if its PID is dead).

## Cloud lane workflow

Sources live under `workflows/` in this repo and are generated into
`.github/workflows/` with a static `DO NOT EDIT` marker:

- `workflows/repo-assist.md` — Repo Assist (`githubnext/agentics` pinned to
  `139fa09ef17cde4135e696ff8e7af09bc5ddfa6e`) adapted to the OpenCode engine on
  OpenCode Go: `OPENAI_BASE_URL=https://opencode.ai/inference/go/openai/v1`,
  `OPENAI_API_KEY=${{ secrets.OPENCODE_API_KEY }}`, model
  `openai/deepseek-v4.1-flash`, agent sandbox disabled, `strict: false`,
  schedule daily at 04:23 UTC (explicit cron so the compiled lock is identical
  across repos; gh-aw warns about the fixed time) + `/repo-assist` slash command + `approved` label command
  (kept), `reaction: eyes`, 30-minute timeout, at most 2 draft PRs, repo memory
  (`memory/repo-assist-memory`) validated `notes.json`, hybrid lane
  coordination rules, and safe outputs (comments/issues/PRs/labels).
- `workflows/shared/opencode.md` — vendored experimental OpenCode engine
  definition from `github/gh-aw` pinned to
  `25d7e08d156b19d0322779766f4b03798e37dca5` (OpenCode CLI 2.0.26).

Compile with **gh-aw v1.5.4** (contains the `push_repo_memory` staged-blob fix;
the experimental engine is unsupported upstream, so keep the CLI pinned):

```bash
gh aw compile repo-assist     # writes .github/workflows/repo-assist.lock.yml + .github/aw/actions-lock.json
gh aw validate repo-assist
```

Consumers copy the upstream-compiled lock verbatim through `sync`; after any
workflow change upstream, run `scripts/autopilot sync`, `gh aw compile
repo-assist`, `scripts/autopilot sync` again, validate, and commit.

## Launchd scheduling

Generated templates live at `ops/launchd/<label_prefix>.{queue,cycle,telegram-bot}.plist.template`
(label prefix from config, e.g. `com.game-trader`):

- `<prefix>.queue` — every `queue_interval_seconds` (600) runs `queue`; timeout
  `queue_timeout_minutes` (180), wrapped in `/usr/bin/caffeinate -i`.
- `<prefix>.cycle` — daily at `cycle_hour:cycle_minute` (10:00) runs `cycle`;
  timeout `cycle_timeout_minutes` (90), wrapped in `caffeinate -i`.
- `<prefix>.telegram-bot` — `opencode-telegram start` with `KeepAlive` and
  `RunAtLoad`.

```bash
scripts/install-launchd.sh all       # or: queue | cycle | bot
launchctl list | grep <label_prefix>
launchctl kickstart -k "gui/$(id -u)/<label_prefix>.cycle"
scripts/uninstall-launchd.sh
```

If `~/Library/LaunchAgents` is not writable, `install-launchd.sh` falls back to
`~/.config/autopilot/launchd/` and loads agents for the current login (they do
not auto-load after reboot until the directory permissions are fixed). Logs:
`.autopilot/logs/launchd-*.log` plus per-run logs
`.autopilot/logs/<timestamp>-<mode>.log`. launchd runs only while the Mac is
awake and online; missed events coalesce into one catch-up run.

## Telegram control (optional)

`scripts/setup-telegram-bot.sh` configures
[`grinev/opencode-telegram-bot`](https://github.com/grinev/opencode-telegram-bot)
(v0.31.0, Node 26, OpenCode V2 service) for the local lane:

1. Create a bot with @BotFather; get your numeric ID from @userinfobot. Put
   credentials in private files (never in the repo; mode 600):
   `~/.config/opencode/telegram-bot-token` and
   `~/.config/opencode/telegram-user-id` (or export `TELEGRAM_BOT_TOKEN`,
   `TELEGRAM_ALLOWED_USER_ID`).
2. Run `scripts/setup-telegram-bot.sh` (`--no-install` to only write `.env`).
   It validates the token/user ID, reads the server password via
   `opencode service get password`, writes mode-600 `.env` to
   `~/Library/Application Support/opencode-telegram-bot/.env` (server version
   `v2`, service mode, API URL `http://127.0.0.1:49374`, model
   provider/ID from `agent.model`, locale/task limit/timeout/`projects_root`
   from `telegram.*` in config), and installs/starts the launchd bot agent.
   Secrets are never echoed. The script does not restart a running bot.
3. Open the bot in Telegram, press Start, and send `/status` or `/projects`.
   Useful commands: `/projects`, `/open`, `/new`, `/sessions`, `/models`,
   `/task` + `/tasklist`, `/goal`, `/commands`, `/worktree`, `/status`,
   `/usage`; inline buttons approve permissions/questions.

Do not schedule the same job both as a bot `/task` and in launchd `cycle`; the
bot does not read GitHub labels (use labels + queue for GitHub issues). Never
commit `.env`, tokens, or passwords. `opencode-telegram status` reports the
`--daemon` mode only; launchd runs the foreground command, so it can say
"stopped" while the bot is healthy.

Telegram-first dispatch (no manual GitHub issues/labels):

- Interactive chats are for questions/discussion; the generated orchestrator
  agent treats the shared checkout as read-only there. A formal task is
  recognized by an explicit intent (`dispatch.intent_prefix`, default `/ship`,
  or a clear "implement/ship" request) and dispatched through
  `scripts/autopilot-local dispatch "<instructions>"`.
- By default `dispatch` runs the task in a fresh isolated worktree from
  `origin/main` on a new `local/*` branch and returns the draft PR link (or a
  clear `blocked`/`failed`/`timeout`/`noop` status). Use `--detach` for a
  background job, report the returned job id, and poll
  `scripts/autopilot-local job <id>` for completion/PR URL; the bot process can
  send the final status to Telegram without repo scripts handling tokens.
- If the owner explicitly says "through GitHub" / "local queue", the dispatcher
  uses `--route queue` and creates the GitHub issue itself with `approved` +
  `local` (plus `research` when requested), then reports the issue URL. For
  "cloud" / "repo-assist" it uses `--route cloud` and creates an issue with
  `approved` only. The owner never edits labels or creates issues manually.
- The runner remains the only component that commits, pushes, or opens PRs;
  generated agents still cannot run `git push`/`gh pr create`, and the shared
  checkout stays clean because worktree tasks never touch it.

### Telegram notifications (live streaming)

Dispatched local jobs (`worktree`/`dispatch`, with or without `--detach`) can
report to Telegram. Live progress comes from the OpenCode v2 server event
stream (the same source the interactive Telegram bot uses), so reasoning and
assistant text blocks stream like the bot chat: a message is sent once when a
block starts and edited in place on a progressive throttle (1s base, 2s after
1 minute, 5s after 5 minutes, 10s after 15 minutes), with a final flush when
the block ends. Modes are presets of feature flags selected with `--notify`
(or config `telegram.notifications`, default `full`):

| Mode | Behaviour |
|---|---|
| `full` | default: live reasoning blocks (expandable HTML quote), live assistant text blocks, grouped compact tool-call blocks (consecutive calls in one editable message, one line per call), and the single final result message |
| `compact` | live assistant text blocks only (no reasoning, no tool-call blocks) + the final result; optional silent `⏳ still working…` heartbeat only after `telegram.heartbeat_seconds` (default 45s) of silence |
| `slim` | only the single final result message (agent final answer/summary, PR/status link or error) |
| `off` | no Telegram messages (silent/kill switch; job state/logs still record phases) |

Notifications and silence: every intermediate/new message and every edit is
sent with `disable_notification: true`; only the single final result message
per job notifies normally. Failures, timeouts, blocked and noop outcomes are
final and notify. The agent's final assistant text, if streamed in `full` or
`compact`, stays silent; the runner's final result message is the one
notifying message (status, elapsed, job id, summary, PR URL/error, log tail).
In `slim` it is the only message and includes the useful final answer/summary
plus the PR/status link or error. No double finals or double notifications.

Streaming mechanics and safety:

- Per-job serialized Telegram operation queue keeps sends/edits ordered; one
  active reasoning or text block at a time (start → throttled edits → final
  flush → next block). Consecutive tool calls are grouped into one editable
  message; an intervening text/reasoning block closes the group.
- Reasoning is sanitized (it may contain code/secrets) and rendered as
  `<blockquote expandable>…</blockquote>` with HTML escaping, bounded and
  tail-windowed to stay under Telegram's 4096-character limit. Text/tool
  messages are sanitized/redacted/truncated safely under the same limit.
- Tool events become compact human-readable lines such as `📖 read AGENTS.md`,
  `✏️ edit src/foo.py (+12 -3)`, `🖥 shell: <cmd>`, `🔎 grep <pattern> <path>`,
  `📝 write path (+N lines)`, `🤖 task: <description>` or a safe fallback
  `🔧 <tool> <target>` (fields truncated to ~128 chars; edit/write line counts
  come from metadata patches/content only). File contents, patches/diffs, tool
  outputs, raw JSON inputs, provider metadata and prompts are never sent.
- Synthetic/ignored text parts are dropped; delta and final-snapshot updates
  are deduplicated; stream reconnects continue without duplicating blocks.
- The v2 server events raw log is written to the local run log under
  `.autopilot/logs/`; job JSON keeps a safe compact `last_action`, `step`,
  `session_id`, and `report` path. Telegram API/rate-limit errors (429
  `retry_after` retried) are handled gracefully and never fail the job.

OpenCode v2 server discovery/configuration: `opencode.transport` (`auto`
default, `server`, `cli`), env overrides `AUTOPILOT_OPENCODE_URL` /
`OPENCODE_API_URL`, `AUTOPILOT_OPENCODE_USERNAME` / `OPENCODE_SERVER_USERNAME`,
`AUTOPILOT_OPENCODE_PASSWORD` / `OPENCODE_SERVER_PASSWORD`, project config
`opencode.{url,username,password_file,service_file}`, or the registered service
file (`$XDG_STATE_HOME/opencode/service.json` →
`~/.local/state/opencode/service.json` → legacy
`~/.config/opencode/service.json`; fields `url`, `password`, optional
`version`/`pid`). Credentials and passwords are never printed or stored in
job JSON/logs. In `auto` mode an unavailable server falls back to the legacy
CLI streaming path (`opencode run --format json`; no reasoning deltas there);
`server` mode fails instead of falling back. Headless auto-approval replies
`once` to `permission.asked` for the job session (equivalent to `--auto`,
without widening explicitly denied rules).

Telegram credentials resolve from the environment first
(`AUTOPILOT_TELEGRAM_BOT_TOKEN`, `AUTOPILOT_TELEGRAM_CHAT_ID`; also accepts
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_ID`), then the private files used
by setup (`~/.config/opencode/telegram-bot-token`,
`~/.config/opencode/telegram-user-id`); override the paths in config with
`telegram.token_file` / `telegram.chat_id_file`. Tokens and chat IDs are never
printed, stored in job JSON, or logged. If credentials are missing or the
network fails, notifications are skipped with a one-line warning and the job
continues normally. In chat, the generated orchestrator translates owner
wording: default is `full`, «тихо»/compact → `--notify compact`, «только
финал»/slim → `--notify slim`, and silence/«выключи» → `--notify off`.

## Setting up a new project

1. Create the product repo (usually private) and local clone. Add project overlay:
   `AGENTS.md` (stack, test commands, boundaries, framework/upstream rules),
   `docs/{VISION,ROADMAP,HYPOTHESES,JOURNAL,ARCHITECTURE,AUTOPILOT}.md`,
   `opencode.jsonc`, product code.
2. Copy `autopilot.config.json` as a starting point and set `project.name`,
   `project.slug`, `launchd.label_prefix`, `upstream.repo`, Go/other paths in
   `launchd.path`, `docs.read`, `protected_docs`, `commands.test`,
   `commands.extra`.
3. Vendor the framework + generate files (run from a framework checkout until
   the project has its own `scripts/autopilot`):
   ```bash
   /path/to/autopilot/scripts/autopilot --repo /path/to/project \
     update --source /path/to/autopilot
   # or, once the project is on GitHub and the wrapper exists:
   scripts/autopilot update
   ```
   This creates `autopilot/`, `autopilot.lock.json`, and all generated files.
   Commit them.
4. Add `.gitattributes` (`autopilot/** linguist-vendored=true`,
   `.github/workflows/*.lock.yml linguist-generated=true`) and `.gitignore`
   entries (`__pycache__/`, `.autopilot/`, `.github/aw/logs/`).
5. GitHub setup for the new repo:
   ```bash
   scripts/setup-labels.sh OWNER/REPO
   gh secret set OPENCODE_API_KEY --repo OWNER/REPO < ~/.config/opencode/autopilot-opencode-key
   gh api -X PUT repos/OWNER/REPO/actions/permissions/workflow \
     -f default_workflow_permissions=write -F can_approve_pull_request_reviews=true
   gh aw validate repo-assist
   ```
6. Local setup: `scripts/autopilot-local doctor`; optional
   `scripts/install-launchd.sh all`; optional Telegram setup.
7. Test one small local task and one cloud command run. Do not enable real
   external side effects until the project's `AGENTS.md` and owner approval
   allow them.
