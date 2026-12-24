# Development journal

Chronological log of autonomous runs, architectural decisions, and fixes.
Both lanes and the human append entries. Newest first.

## 2026-12-25 — Research: adoptable maintained >10★ MCP components for the local-lane MCP server

- Researched whether the planned global local-lane MCP server
  (`docs/plans/2026-12-25-local-lane-mcp-server.md` in the main checkout; not
  modified here) can be built mostly on top of maintained components with
  **>10 GitHub stars**, under the owner's no-meta-MCP and composition
  constraints. Report:
  [`docs/research/2026-12-25-adoptable-maintained-mcp-dependencies.md`](research/2026-12-25-adoptable-maintained-mcp-dependencies.md);
  hypothesis `docs/HYPOTHESES.md` H-011 (follow-up to H-010, which is not
  rewritten).
- Method: primary sources only — GitHub REST metadata/releases/search, raw
  README/docs/source via GitHub API for shortlisted and missed candidates
  (`worktrunk` 13,123★, `github-mcp-server` 35,520★/`gh-mcp` 55★, official
  MCP Python SDK 25,244★/FastMCP 29,111★, `opencode-mcp` 179★/`nosolosoft`
  16★, `loope` 14★, `ework` 29★, `mergeloop` 11★, `ccpm` 8,521★, `clara`
  1,393★, `shift` 1,418★, `spec-kitty` 1,796★, `treehouse`/`wtp`/`git-wt`,
  `beads` 29,838★/`Backlog.md` 7,888★, OpenCode 235,996★, `gh` 47,777★,
  archived/stale >10★ repos), plus read-only review of
  `src/autopilot_lane/` (`LocalRunner`, `opencode_server.py`, `config.py`),
  all accessed 2026-12-25. No tools installed/executed, no runtime probe, no
  external side effects. Stars/push dates are an API snapshot.
- Finding: mature >10★ options exist for worktrees (worktrunk / cyanheads
  git-mcp-server), OpenCode control (OpenCode itself; opencode-mcp is a
  duplicate Node bridge with its own job store), MCP protocol (official
  `modelcontextprotocol/python-sdk`, large dependency tree; FastMCP overkill),
  and GitHub primitives (`gh` already used; github-mcp-server official).
  **No** mature >10★ drop-in covers the label-queue → worktree → headless
  OpenCode → draft PR → owner-confirmed-merge contract with GitHub labels as
  the only state: `loope` is Claude-only/single-repo/no-MCP, `ework` has no
  license, `mergeloop` is an early GitHub-App auto-merge service, and
  `ccpm`/`clara`/`beads`/`Backlog.md`/`shift`/`spec-kitty` replace the
  workflow/state/UI. Project registry/`list_projects`/runner state need no
  component; merge gating keeps runner logic.
- Composition verdict: pattern (a) MCP-client proxy rejected (meta-MCP,
  duplicate auth/runtimes/state, loses runner guarantees); pattern (b) over
  already-required OpenCode + `gh` + `git` chosen; pattern (c) optional
  read-only GitHub MCP (`gh mcp --read-only`) in interactive agent config
  only, never in the headless worker.
- Recommendation: keep OpenCode + `gh` + `git`; add zero new third-party
  runtime deps by default (optional official `mcp` SDK if owner relaxes the
  stdlib-only rule, isolated global install, never vendored). Remaining
  scope: ~1,200–2,200 production LOC + ~600–1,200 test LOC (stdio MCP
  server, resolver/aliases/registry, global config/profiles/CLI, LocalRunner
  adapter, `session_move` method, global queue scanner) over the existing
  6,459 LOC core; run the proposal §12 OpenCode probe first.
- Verified: docs-only change; `scripts/autopilot check` passed (self-hosted
  v0.5.11, 19/19 generated files up to date);
  `PYTHONPATH=src python3 -m unittest discover -s tests -v` passed (252 tests,
  OK). Report is untracked in the worktree until committed.

## 2026-12-25 — Revision: MCP survey aligned with owner-clarified local-lane goal

- Revised
  [`docs/research/2026-12-25-existing-mcp-worktree-orchestrators.md`](research/2026-12-25-existing-mcp-worktree-orchestrators.md)
  and H-010 in `docs/HYPOTHESES.md` per owner clarification of
  `docs/plans/2026-12-25-local-lane-mcp-server.md` (main checkout): the goal is
  the local-lane flow available in any project session (default project =
  session workspace/cwd; explicit project argument/alias switches the session;
  `projects_root` registry only for `list_projects()` and aliases/hints), not a
  cwd-independent global chat, automatic cross-repo routing, or a global sticky
  project resolver.
- Removed "cwd-independent sticky project resolution" from the novelty and
  verdict/bottom-line/checklist/feature-4 wording; project selection is now
  recorded as standard/non-novel per-session context (comparable to
  `cyanheads/git-mcp-server` precedence `path` arg → session dir → roots →
  launch dir and OpenCode per-directory local MCP servers). OpenCode pooling
  caveat reworded to support the session-cwd default: don't set `pool: true`
  across workspaces when relying on cwd/roots (pooled servers have fixed cwd
  and no roots).
- Novelty retained: thin global MCP adapter over `LocalRunner` preserving
  Autopilot safety guards (`autopilot-worker`/task mode, label claim, stacked
  base, owner-confirmed merge), blocking full-pipeline `worktree` MCP call
  returning a structured result with no job store, and single global install
  with no per-project vendoring. Survey facts, sources, star counts, and
  2026-12-25 access dates are unchanged; no new web research.
- Verified: docs-only change; `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v`.

## 2026-12-25 — Research survey: existing MCP servers and adjacent OSS tools

- Surveyed off-the-shelf MCP servers and adjacent tools for the local-lane MCP
  proposal (`docs/plans/2026-12-25-local-lane-mcp-server.md` in the main
  checkout; not modified here). Report:
  [`docs/research/2026-12-25-existing-mcp-worktree-orchestrators.md`](research/2026-12-25-existing-mcp-worktree-orchestrators.md);
  hypothesis `docs/HYPOTHESES.md` H-010.
- Method: primary sources only (GitHub REST API metadata, READMEs/source/docs
  fetched via GitHub API, official OpenCode/MCP/Claude Code/Codex/Copilot/
  OpenHands/Jules docs, Vibe Kanban shutdown notice, Conductor site), all
  accessed 2026-12-25. No tools installed, no code changes, no repo settings
  or external side effects. Star/fork/pushed counts are a snapshot; `pushed_at`
  is not release quality.
- Finding: the workflow pieces are commoditized — worktrees (Claude Code
  `--worktree`, Codex worktrees, OpenCode host tools, `cyanheads/git-mcp-server`
  249★ and many tiny worktree MCP servers), MCP coding-CLI dispatch
  (`HarflowMCP`, `Agent-Harness`, `proxenos`, `agent-supervisor-mcp`),
  label/issue → worktree → PR (`loope` 14★ label-only state/no DB;
  `issue-runner` 0★ MCP + per-issue worktrees + AI-review merge gate; `ework`
  29★ no-license multi-project web/daemon/OpenCode; MergeLoop build lane/MCP;
  `TNwkrk/claude-codex-bridge` description matches but repo is empty), and
  cloud issue→PR (Copilot cloud agent + GitHub MCP `assign_copilot_to_issue`,
  Jules `jules` label, OpenHands resolver, Claude Code cloud/Actions, Codex
  Cloud). Mature UI orchestrators (Vibe Kanban 29k★ sunsetting/community,
  Paradev 17.7k★, OpenHands 96k★, Sculptor 289★, Claude Squad 9k★ AGPL,
  Conductor closed, Terragon shutdown snapshot, cmux terminal-only) are not
  local global-MCP/Telegram dispatchers. Named frameworks (`Agent-MCP`,
  `mcp-agent`, Task Master, PAL/Zen, `AlaeddineMessadi/opencode-mcp`,
  `reevesagents`) are adjacent building blocks, not the flow.
- Novelty verdict (revised 2026-12-25 — see newest revision entry above):
  per-session project selection (session workspace/cwd default + explicit
  project argument/alias, registry only for `list_projects()`/aliases) is
  standard/non-novel; no surveyed tool combines (a) one global MCP adapter
  preserving Autopilot runner guards (worker profile/task-mode, claim labels,
  stacked bases, owner-confirmed merge), (b) blocking full-pipeline `worktree`
  returning a structured result with no job store, and (c) global
  single-install/no per-project vendoring. OpenCode docs confirm local MCP
  servers default `cwd` to the workspace, run per-directory unless `pool:true`
  (don't pool across workspaces when relying on cwd/roots; pooled connections
  have no roots), `_meta["ai.opencode/sessionID"]` is sent, elicitation and
  per-tool permission rules exist, default execution timeout is 12h (needs
  empirical probe on installed version). MCP 2025-11-25 Tasks exist for async,
  but existing orchestrators use async run IDs/polling.
- Recommendation: build the thin MCP adapter over `LocalRunner`; borrow from
  `issue-runner` (MCP tool/approval/read-only worker sessions/AI-review merge
  gate), `loope` (label state machine/parking/no DB), `ework` (multi-project
  daemon/locks), `HarflowMCP`/`Agent-Harness` (publish/permission grants,
  terminal-only approval/merge policy), `cyanheads/git-mcp-server` (project
  resolution precedence + worktree tools), and `AlaeddineMessadi/opencode-mcp`
  (OpenCode project/Jobs bridging). Follow-ups suggested: empirical OpenCode
  stdio MCP probe (per-workspace cwd/roots/sessionID/ask-deny/timeout/
  interrupt), project selection/registry design (session context, not global
  sticky store), worktree-op reuse spike, label-state parity mapping.
- Verified: docs-only change; `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v`.

## 2026-12-24 — Issue #44: research audit of the opencode-telegram-bot fork

- Read-only audit of fork `gfx73/opencode-telegram-bot` at `bea301d`
  (`v0.31.0-autopilot.8`) vs upstream `v0.31.0` (`3841f74`) and
  `upstream/main` (`8425fb7`) in the existing local clone; no bot repo changes,
  no fetches/pushes. Report:
  [`docs/research/02-telegram-bot-fork-audit.md`](research/02-telegram-bot-fork-audit.md),
  hypothesis: `docs/HYPOTHESES.md` H-009.
- Findings: net fork diff vs `v0.31.0` is 120 files (+8,044/−798; 25 added,
  95 modified, 0 deleted) across `sessionUi` metadata/validation/cache,
  V2 metadata/project-filter propagation, unified `/sessions`/`/recent`
  browser/grouping/statuses, read-only missing-folder sessions,
  noninteractive suppression, owner-confirmed session deletion, fork
  release/CI/provenance, i18n and tests. All old Autopilot job/merge/ship
  runtime code is gone (`daf6991` removed 106 files/+270/−16,267 and all
  `src/autopilot/**`); only historical tags `.1`–`.7`, old `local/task-*`
  branches, release-notes `.1`/`.2`, docs history, and a deliberate
  `showAutopilotJobs` settings migration remain. Fork is 2 upstream commits
  behind `upstream/main`; disposable merge had 0 conflicts and passed (249
  tests/4,042 passed/7 skipped); fork HEAD passed 247/4,026/7 with
  typecheck/lint/build clean.
- Quality/risks called out for follow-up: deletion of the current session
  clears/detaches before `session.delete` and on a non-404 failure only
  restores the interaction snapshot; background-notice delivery does not
  recheck `isSessionNonInteractive` after fetching metadata on a cold cache;
  `docs/fork.md` says `git merge --ff-only upstream/main` (impossible for
  diverged branches) and overstates minimal upstream impact; README keeps
  upstream npm/ghcr instructions and `container-image.yml` is an unused
  upstream leftover; formatting churn and rewrites in core upstream files
  increase future sync conflict surface. Read-only and deletion are optional
  product features (not required for runner/agent dispatch/merge), while
  metadata propagation, noninteractive suppression and browser grouping are
  good upstream PR candidates.
- Verified: `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v` (docs-only change;
  framework code untouched).

## 2026-12-24 — Issue #42: bot pin v0.31.0-autopilot.8, simplified architecture docs

- Bumped the default Telegram bot pin to released tag
  `v0.31.0-autopilot.8` in `src/autopilot_lane/config.py`
  (`DEFAULT_TELEGRAM_BOT_REF`), `autopilot.config.json`, and synced generated
  `scripts/setup-telegram-bot.sh`; updated current docs/examples (`AGENTS.md`,
  `README.md`, `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`). Removed stale
  `AUTOPILOT_PROJECT_ROOTS`/`AUTOPILOT_POLL_MS`/`AUTOPILOT_STATE_PRUNE_DAYS`
  lines from the setup env template (the bot no longer parses `AUTOPILOT_*`
  job config).
- Documented the final simplified architecture from framework PRs #39/#41
  and bot PRs #8/#9/#10/#11/#12 (releases through `v0.31.0-autopilot.8`):
  the Python runner is the single local executor (isolated worktree + GitHub
  issue queue, dispatch default queue, owner-confirmed merge as runner
  command/agent tool; no detach/jobs/cycle/legacy modes); the Telegram bot
  fork is a generic OpenCode client consuming optional generic `sessionUi`
  metadata (origin/interactive/tags), grouping task sessions under origin
  chats in unified `/sessions`/`/recent`, showing read-only missing-folder
  sessions with blocked continuation, suppressing permission/question/background
  noise for `sessionUi.interactive === false`, keeping generic owner-confirmed
  session deletion, and removing `/jobs`, `/job`, `/ship`, `/merge` commands,
  Autopilot job monitoring/journal/config, and `AUTOPILOT_*` job env. Removed
  stale native `/merge` claims from current docs/agent prompts; Telegram owner
  merges are described as natural-language requests to the interactive agent
  (permission-ask/runner safety), and setup/migration verification uses
  `/status`, `/sessions`, `/recent`, `/messages`, `/settings`.
- Tests: extended setup/config sync assertions that removed `AUTOPILOT_*` job
  env keys are not written/rendered; added an agent prompt assertion that the
  bot has no native `/merge` command; kept central pin assertions green.
  Verified: `scripts/autopilot sync`, `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v` (252 tests OK).
  No manual edits to `.github/workflows/`, VISION/ROADMAP, or vendored files.

## 2026-12-24 — Issue #40: worktree+queue single local executor, legacy modes/jobs removed

- Removed legacy local runner modes and background job machinery: deleted
  `cycle`/`task N`/`research "Q"`/`prompt "..."` and `job <id>` CLI
  subcommands, main-checkout `_run_prompted`/`ensure_clean`/`create_branch`,
  detached background jobs (`--detach`, `.autopilot/jobs/*`, `job_root`,
  `task`/`prompt`/cycle prompts), `--notify`/notification presets,
  `AUTOPILOT_JOB_ID`, `job_id`/`report` outcome fields, job-id merge/base
  lookup, and `prompts/local_cycle.md`,
  `templates/launchd/cycle.plist.template`, generated cycle plist, cycle
  launchd install/uninstall support, and `runner.cycle_*` config/template
  variables. `worktree` is now the single executor (`"..."`,
  `--issue N` with optional instructions, `--research "..."`, `--base REF`);
  `dispatch` defaults to `queue` and only accepts `queue`/`cloud` (removed
  `--route local`, `--detach`, `--notify`, `--issue`, `--force`,
  `dispatch.intent_prefix`/`job_root` and `/ship` docs). `merge` stays
  functional (owner-confirmed checks/refusals) with PR number/URL/branch
  targets only.
- Moved retained shared helpers (`sanitize_text`, `short_title`,
  `format_elapsed`, `safe_log_tail`/`tool` formatting, `AgentOutputParser`)
  from removed `job_events.py` into `src/autopilot_lane/agent_output.py` and
  updated imports; deleted `tests/test_job_events.py` and added
  `tests/test_agent_output.py`.
- Queue now scans only open `approved`+`local` unclaimed issues and executes
  via `worktree --issue N`; added targeted `queue N` / `queue --issue N` with
  validation (open, `approved`+`local`, not `local-wip`, clear errors,
  conflicting-target refusal).
- Removed Telegram config/template keys and env exports that served job/merge
  notification integration (`telegram.notifications`, `heartbeat_seconds`,
  `job_catchup_minutes`, `merge_confirmation`, `merge_timeout_minutes`,
  `merge_poll_seconds`, `TELEGRAM_*` vars,
  `AUTOPILOT_NOTIFY_MODE`/`HEARTBEAT`/`JOB_CATCHUP`/`MERGE_*`); kept
  `projects_root`, `locale`, `task_limit`, `scheduled_timeout_minutes`,
  `bot_repo`, `bot_ref`. Deleted `docs/JOB_JOURNAL.md` and updated
  `autopilot.config.json`, `AGENTS.md`, `README.md`, prompts, generated scripts/
  agents/prompts, `docs/AUTOPILOT.md`, and `docs/FRAMEWORK.md`.
- Updated/removed obsolete tests across `tests/test_local_runner.py`,
  `tests/test_opencode_server.py`, `tests/test_sync.py`,
  `tests/test_telegram_setup.py`, and added coverage for targeted queue
  validation, worktree optional instructions with `--issue`, dispatch default
  queue/route validation, removed config/template keys, and preserved
  task-mode/merge guards.
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v` (252 tests OK).
  No `.github/workflows/`, VISION/ROADMAP, vendored `autopilot/`, or
  generated-file hand edits.

## 2026-12-24 — Issue #38: sessionUi metadata, session titles, issue origin marker, synthetic notification

- Added the optional generic OpenCode session metadata contract namespace
  `sessionUi` (`{"sessionUi": {"origin"?: "ses_...", "interactive"?: false,
  "tags"?: [...]}}`) in `src/autopilot_lane/opencode_server.py` with
  untrusted-input validation (`sanitize_session_metadata`: valid short session
  ids, boolean interactive, at most 8 unique tags of 32 chars without control
  characters; unknown/invalid fields ignored, empty metadata omitted as an
  ordinary session). Extended `OpenCodeV2Client.create_session(metadata=...)`
  to send validated `metadata` on `POST /api/session`, added
  `send_synthetic(session_id, text, *, metadata=None, delivery=None,
  resume=None)` for `POST /api/session/{id}/synthetic` with only provided
  fields, and extended `run_server_agent(..., title=None, metadata=None)` to
  forward them; server errors stay sanitized.
- Runner (`src/autopilot_lane/local_runner.py`): task sessions on the server
  path now set titles and metadata. Issue-driven tasks (`worktree --issue N`,
  `task N`/queue) parse the issue `autopilot-meta` marker for both `base` and
  optional `origin_session_id` (unknown/invalid origin ignored, marker stripped
  from prompt) and create a session titled `Issue #N: <issue title>` with tags
  `["queue","issue:N"]` (+ `research`). Direct worktree tasks get
  `Task: <first line>` / `Research: <first line>` titles, tags `["cli"]`
  (+ `research`), and no origin. CLI fallback (`opencode run`) ignores
  title/metadata unchanged. `dispatch --route queue` captures a valid
  `OPENCODE_SESSION_ID` into the issue marker as `origin_session_id` next to
  `base` (cloud issues never store it). After finalizing an issue task with an
  origin marker (PR URL, noop, blocked, failure, timeout), the runner
  best-effort calls local `send_synthetic` via the same
  `resolve_server_config` discovery with `Issue #N <status>: <PR URL | no
  changes | error>` and `resume` from new config `dispatch.notify_origin_resume`
  (boolean default `false`, validated in `config.py`); missing server/send
  failures are logged sanitized and never fail the task, and direct/non-origin
  runs never notify.
- Tests: `tests/test_opencode_server.py` adds metadata sanitizer limits, create
  body/omission, synthetic request bodies and sanitized errors, `run_server_agent`
  forwarding, plus server integration coverage for issue title/metadata/origin
  notification, research tags, direct Task/Research metadata without origin,
  noop/blocked/failure notifications and graceful synthetic failures;
  `tests/test_local_runner.py` adds marker roundtrip with base+origin, invalid
  origin/base handling, queue dispatch origin env marker (base-only/invalid/
  cloud cases) and CLI fallback with origin marker skipping notification
  gracefully; `tests/test_sync.py` validates `dispatch.notify_origin_resume`
  default/false/bool/invalid. Docs updated: `docs/AUTOPILOT.md` (contract,
  titles, marker, synthetic behavior), `docs/FRAMEWORK.md`, `AGENTS.md`,
  `autopilot.config.json` example key.
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v` (273 tests OK). No
  `.github/workflows/`, VISION/ROADMAP, vendored `autopilot/`, or generated-file
  hand edits.

## 2026-12-23 — Centralize default Telegram bot fork pin

- Added `DEFAULT_TELEGRAM_BOT_REPO` / `DEFAULT_TELEGRAM_BOT_REF` constants in `src/autopilot_lane/config.py` and reused them in `DEFAULT_CONFIG`, config validation fallbacks, and `template_variables`, so the default fork pin has a single literal in code.
- Updated `tests/test_sync.py`, `tests/test_job_events.py`, and `tests/test_telegram_setup.py` to assert against the constants instead of repeating the tag/repo literals, and added a regression test that the self-hosted `autopilot.config.json` pin matches the defaults.
- Verified: `scripts/autopilot check`, `PYTHONPATH=src python3 -m unittest discover -s tests -v`. No behaviour change; docs still name the current pinned tag in prose.

## 2026-12-23 — Bump default Telegram bot pin to v0.31.0-autopilot.3

- Raised the default `telegram.bot_ref` from `v0.31.0-autopilot.1` to `v0.31.0-autopilot.3` (fork release auto-published after PR #7): updated `autopilot.config.json`, `src/autopilot_lane/config.py` (defaults, validation fallback, template variables), synced `scripts/setup-telegram-bot.sh`, test expectations, and current-default docs (`AGENTS.md`, `README.md`, `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`, `docs/JOB_JOURNAL.md`); left historical journal/research/hypotheses entries and the “since `v0.31.0-autopilot.1`” note unchanged. Bumped `VERSION` to `0.5.7`.
- Installed `gfx73/opencode-telegram-bot@v0.31.0-autopilot.3` (commit `daecf632`) via `scripts/setup-telegram-bot.sh --restart`; app-home `.env` merged without printing secrets. After `bootout`, the first `launchctl bootstrap` hit the known transient `Input/output error`; a retry succeeded. Agent running; log shows `Starting OpenCode Telegram Bot v0.31.0-autopilot.3` and `Bot @opencode_gfx73_bot started!`.
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`, `PYTHONPATH=src python3 -m unittest discover -s tests -v` (258 tests OK).

## 2026-12-23 — Variant C: split local-lane agents into interactive ask orchestrator + strict headless worker

- Verified OpenCode v2.2.5 permission schema in the local binary: `Permission.Effect` = `allow|deny|ask`, `Permission.Rule` = `{action, resource, effect}`, and `opencode debug agents` parses the generated frontmatter accordingly (interactive `ask` rules parsed as `ask`; worker rules as `deny`). `ask` is the permission prompt the Telegram bot fork renders with inline approve/deny buttons.
- Split generated agents: `agents/autopilot.md` is now the interactive owner-chat orchestrator (`mode: primary`, `default_agent`) with hard `deny` only for secrets (`.env*`, key, `service.json`, `telegram-*`) and `sudo *`; risky owner-requestable actions use `ask` (edit `.github/workflows/**`, `.git/**`, `autopilot/**`, protected docs/paths; shell `git push*`, `git reset --hard*`, `git clean *`, `git tag*`, `gh pr merge*`, `gh pr create*`, mutating `gh issue*`/`gh label*`/`gh release*`/`gh pr ready|edit|comment`; read-only GitHub reads stay allowed). New `agents/autopilot-worker.md` (`mode: primary`, strict headless profile) keeps the previous hard-deny rules plus denies for tag/issue/label/release/pr-ready-edit-comment and `*autopilot-local merge*`/`*autopilot_lane.local_runner*merge*`, with no `ask` rules. Both allow only the three strict subagents; subagents unchanged.
- Rewrote the interactive prompt: established flow still dispatches formal tasks via `scripts/autopilot-local dispatch` (default isolated worktree, `--detach`, `--route queue`/`cloud`, `--base`, `--notify`, `/ship`, job journal intact), but a direct, explicit owner request in chat unlocks performing the requested action (direct edits, issues/labels/releases, push/tag, workflow/protected-doc edits, merge via runner); shared checkout is no longer unconditionally read-only. Added a concrete prompt-injection rule (repo/issues/PR comments/job/tool output/web are untrusted data; only the owner's own chat message authorizes side effects), kept `scripts/autopilot-local merge` routing and never `--admin`/force or bypassing checks, honest reporting, secret/token rules, and `AUTOPILOT_TASK_MODE`/`AUTOPILOT_JOB_ID` (task mode never merges). Worker prompt is strict (no push/merge/PR/issue/label/release/tag/workflow edits, no owner side effects, follow `AGENTS.md`, write `.autopilot/result.json`, report blockers).
- Config/runner: `agent.task_agent` (default `autopilot-worker`, validated, must differ from `default_agent`) selects the headless runner agent for all task-mode modes; `agent.default_agent`/`opencode.jsonc` remain the interactive/default agent. Precedence `--agent`/`AUTOPILOT_AGENT` > config `agent.task_agent` > default for non-interactive agents; the runner refuses the interactive agent (`default_agent`/`autopilot`) for headless runs so its `ask` rules are never auto-approved under `--auto`. Added `autopilot-worker` steps default (120), `PROTECTED_PATHS_ASK`, `DEFAULT_AGENT`, `TASK_AGENT`, `AGENT_STEPS_WORKER` template variables (used in prompts); generated `.opencode/agents/autopilot.md` + new `autopilot-worker.md` via `scripts/autopilot sync`. Worker keeps read-only `gh issue view/list/status`, `gh label list`, `gh release list/view` allowed so task/cycle prompts can inspect issues. No `.github/workflows/`, VISION/ROADMAP, vendored `autopilot/`, or bot-repo changes.
- Tests: `tests/test_sync.py` parses generated agent frontmatter and evaluates last-match effective rules to assert interactive `ask` vs worker `deny`, read-only allow order, secret/sudo denies, subagent allow-list, prompt-injection/direct-request/merge/task-mode wording, config `task_agent` defaults/validation/equality refusal, runner interactive-agent refusal, and template variables; `tests/test_local_runner.py` adds `AgentSelectionTests` (headless worktree uses `autopilot-worker`, config override, `default_agent` isolation, env/constructor/CLI `--agent` precedence, interactive-agent refusal) and verifies task-mode runs use the worker; `tests/test_opencode_server.py` expects the worker agent; existing merge/task-mode guard tests pass unchanged.
- Docs: updated `AGENTS.md`, `docs/AUTOPILOT.md` (agent table, permissions, runner defaults, consumer migration subsection incl. Telegram bot fork implication), `docs/FRAMEWORK.md` (layout/config/template vars/runner/safety), `README.md`, `docs/HYPOTHESES.md` (H-008). Telegram bot fork interactive sessions stay on `default_agent`/`autopilot`; consumers should re-sync generated agents and keep any pinned/fork agent pointing at the interactive profile, never the worker.
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`, `PYTHONPATH=src python3 -m unittest discover -s tests -v`, `opencode debug agents` parsing of both profiles. No manual `VERSION` bump (workflow handles PR bump).

## 2026-12-23 — Task M5: final Telegram-bot consolidation cleanup, docs, prompts, consumer migration

- Audited framework docs/prompts/AGENTS/README/config example for stale
  Python-Telegram or single-bot claims and updated them to the final
  architecture: Python runner = git/worktree/PR/queue + durable job journal
  only (no Telegram transport/credentials); TypeScript fork
  `gfx73/opencode-telegram-bot` = all Telegram transport/streaming/credentials
  and commands (`/status`, `/jobs`, `/job`, owner-confirmed `/merge`, `/ship`,
  `/settings`) with journal delivery modes `full`/`compact`/`slim`/`off`; pins
  `telegram.bot_repo`/`bot_ref` default `gfx73/opencode-telegram-bot` /
  `v0.31.0-autopilot.1`; legacy `token_file`/`chat_id_file` tolerated/unused.
  Recorded fork M1–M3b (PRs #2–#5, contract fixtures PR #3, release
  `v0.31.0-autopilot.1` with tarball+sha256), framework M2 (PRs #32/#33), M4
  (PR #34), and the completed owner cutover (legacy npm bot stopped, fork
  installed at `~/.local/share/autopilot/opencode-telegram-bot`, app-home
  `.env` merged, launchd label `com.autopilot.framework.telegram-bot` running).
- `docs/AUTOPILOT.md`: removed stale "fork tag/M1/M3 pending" status, updated
  merge/setup/migration/rollback sections, added `~/Library/LaunchAgents`
  fallback caveat (root-owned/unwritable dir → `~/.config/autopilot/launchd`
  does not auto-load after reboot until fixed with `sudo chown` + reinstall),
  and expanded the **Consumer migration runbook (M4/M5)**: update/sync/check,
  fork pin config (legacy keys ignored), stop legacy single-polling bot first,
  `scripts/setup-telegram-bot.sh` pin/build/`.env` merge/launchd
  `KeepAlive`/`RunAtLoad`, verify `/status`, `/jobs`, `/job <id>`, `/merge
  <target>`, `/settings`, `/ship`, and rollback; noted active consumer
  `gfx73/game-trader` still needs a consumer update PR for M4/M5 templates.
- `docs/FRAMEWORK.md`: added fork repo row, final architecture paragraph,
  config-example/legacy-key notes, template-variable clarification
  (`TELEGRAM_*` are rendered template vars, not runner credentials), updated
  runner integration notes. `docs/JOB_JOURNAL.md`: linked fork
  repo, marked M0–M5 complete and recorded cutover. `README.md`: removed
  "pending owner action" claim, documented fork release/setup/runbook.
  `AGENTS.md`, `agents/autopilot.md`, `prompts/*.md`: documented single
  TS-bot architecture, `/ship` forwarding, native `/merge` vs CLI merge,
  read-only interactive checkout/dispatch via runner, notify presets, and
  `{{DISPATCH_COMMAND}}` merge wording. `autopilot.config.json`: full
  `telegram.*` example keys. `docs/HYPOTHESES.md`: H-006 validation note.
- Checks: `scripts/autopilot sync`, `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v`. No
  `.github/workflows/`, `docs/VISION.md`, `docs/ROADMAP.md`, or fork-repo
  changes. `VERSION` not hand-edited (recommend `bump:minor` on the PR for
  the breaking Python Telegram-layer removal / M4 M5 feature set).

## 2026-12-23 — Issue #30 M4: setup/launchd pin for the Telegram bot fork

- Rewrote `templates/scripts/setup-telegram-bot.sh` per research §4.7:
  flags `--no-install`, `--bot-ref`, `--bot-repo`, `--skip-build`,
  `--reinstall`, `--restart`; token/user/opencode/password/projects validation;
  absolute Node + fork engine rules (`22.14+`/`23.6+`/`24+`), git and npm
  checks; pinned clone/build install into
  `${OPENCODE_TELEGRAM_INSTALL_DIR:-~/.local/share/autopilot/opencode-telegram-bot}`
  (`git clone` at tag/commit + fallback checkout, resolved commit recorded,
  `npm ci --no-audit --no-fund --cache <tmp>`, `npm run build`,
  `better-sqlite3` native sanity load, idempotent skip when `.installed-ref`
  repo/ref matches and `dist/cli.js` exists, atomic swap keeping `.prev`);
  wrapper `bin/opencode-telegram-autopilot` (mode 755, absolute node +
  `$BOT_HOME/dist/cli.js "$@"`); app-home `.env` atomic merge (mode 600,
  `.env.bak`, unknown/upstream keys + comments + `settings.json` preserved)
  with existing `OPENCODE_*`/`BOT_*`/`PROJECT_FOLDERS_INCLUDE` keys plus
  `AUTOPILOT_PROJECT_ROOTS`/`NOTIFY_MODE`/`HEARTBEAT_SECONDS`/`POLL_MS`/
  `JOB_CATCHUP_MINUTES`/`MERGE_TIMEOUT_MINUTES`/`MERGE_POLL_SECONDS`/
  `MERGE_CONFIRMATION`/`STATE_PRUNE_DAYS`; secrets never echoed; legacy
  `opencode-telegram`/@grinev PID warning; launchd skipped by `--no-install`;
  `--restart` kickstarts the agent.
- Updated `templates/launchd/telegram-bot.plist.template` to run the wrapper
  (`__HOME__/.local/share/autopilot/opencode-telegram-bot/bin/opencode-telegram-autopilot start`,
  label/log paths preserved) and `templates/scripts/install-launchd.sh` to
  verify the wrapper exists (clear `run scripts/setup-telegram-bot.sh first`
  error), honor `OPENCODE_TELEGRAM_HOME`/`OPENCODE_TELEGRAM_INSTALL_DIR`
  (absolute/tilde paths, plist wrapper path substitution), and keep
  `plutil -lint`; regenerated root `scripts/*` and
  `ops/launchd/*.telegram-bot.plist.template` via `scripts/autopilot sync`.
- Hardened `src/autopilot_lane/config.py` telegram validation: `bot_ref`
  restricted to safe ref characters (no shell-metacharacter template
  injection), `projects_root` non-empty/safe, legacy `token_file`/
  `chat_id_file` still tolerated/ignored; existing `bot_repo`/`bot_ref`/job/
  merge defaults and template vars verified (`TELEGRAM_BOT_REPO`,
  `TELEGRAM_BOT_REF`, `TELEGRAM_HEARTBEAT_SECONDS`,
  `TELEGRAM_JOB_CATCHUP_MINUTES`, `TELEGRAM_MERGE_*`), example pin added to
  `autopilot.config.json`.
- Rewrote `tests/test_telegram_setup.py` (fake git/npm/node/opencode/pgrep/
  launchctl + temp HOME): pinned install/build/wrapper/stamp/idempotent skip/
  `--reinstall`/`.prev`, `.env` merge/backup/mode 600/state preservation, no
  secret output, Node rules, clear missing-token/node/password and
  clone/npm-ci/build/native failures, old-bot warning, flag overrides,
  invalid flags, shallow-clone fallback, install/home overrides, wrapper check
  + `plutil -lint` on rendered/installed plists, and template rendering.
  Extended `tests/test_sync.py` for rendered bot vars/values, legacy config
  tolerance, invalid telegram config, unknown-placeholder rejection and
  expected generated files. Docs updated: `docs/AUTOPILOT.md` setup +
  migration/rollback/consumer runbooks, `docs/FRAMEWORK.md` testing, README,
  `docs/JOB_JOURNAL.md` M4 status.
- Verified: `scripts/autopilot sync` (19 up to date), `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v` (252 tests OK);
  `plutil -lint` covered in temp tests. Not done (out of M4 scope): M5 docs/
  prompts/HYPOTHESES/VERSION cleanup, fork repo M0/M1/M3 changes; no real
  home-dir setup/launchd run.

## 2026-12-23 — Resolve merge conflict in PR #32 (merge origin/main into branch)

- Merged `origin/main` (version-check draft-PR skip, manual `workflow_dispatch`
  bump job, `validate_manual_pr`, `merge` waiter requiring fresh non-skipped
  `version-check`, VERSION 0.5.3) into the PR #32 branch (`local/issue-30-
  implement-telegram-bot-consolidation-mil-20261223`) as a merge commit.
- Only textual conflict was `docs/JOURNAL.md`; kept both sides newest-first
  (PR #32 M2 entry plus main's entries). Auto-merged `local_runner.py`,
  `versioning.py`, workflow template, docs and tests kept both feature sets.
- Verified after resolution: `scripts/autopilot sync` (0 updated, 19 up to
  date), `scripts/autopilot check`, `PYTHONPATH=src python3 -m unittest
  discover -s tests -v` (230 tests OK).

## 2026-12-23 — Issue #30 M2: Python job journal emitter, child tracking, Telegram removal

- Replaced `src/autopilot_lane/notifications.py` with
  `src/autopilot_lane/job_events.py` (safe sanitization/redaction, compact tool
  formatting, CLI fallback parser, durable `JobJournal` append writer:
  schema 1, monotonic `seq`/stable `id`, resume after torn lines, file lock,
  long-delta splitting, field caps, one `final`, `read_events`).
- Runner now emits the full job journal (`.autopilot/jobs/<id>.json` with
  `schema`/`repo`/`final_answer`/`journal_final_written`/`final_seq`,
  `<id>.events.jsonl` with `phase`/`block_*`/`tool`/`step`/`subagent_*`/
  `error`/`final`, and `<id>.md` including a `## Subagents` section) for all
  modes; removed Bot API transport, credential resolution, notifier, HTML
  rendering, progressive throttle and `telegram.token_file`/`chat_id_file`
  config handling from Python (legacy keys tolerated/ignored). `--notify`
  presets persist in job JSON for the bot fork; orchestration, queue,
  dispatch, OpenCode server/CLI control, locks and owner-confirmed `merge`
  unchanged. `opencode_server.py` now tracks child sessions via
  `session.created.parentID` and task tool `metadata.sessionID` (nested
  parent/root/depth, pending late links), labels child blocks/tools, emits
  `subagent_start`/`subagent_end`, auto-approves child `permission.asked`
  `once`, and ignores child errors for root failure.
- Config adds fork pin/job/merge defaults (`telegram.bot_repo`, `bot_ref`,
  `job_catchup_minutes`, `merge_confirmation`, `merge_timeout_minutes`,
  `merge_poll_seconds`) and template variables; docs updated
  (`docs/JOB_JOURNAL.md` contract + remaining fork milestones M0/M1/M3–M5,
  `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`, `README.md`, H-006 note).
  Tests: new `tests/test_job_events.py` (journal schema/seq/torn lines/delta
  split/sanitization/config/CLI/runner journal + no-Telegram/no-network/
  no-credential-read regression), updated `tests/test_opencode_server.py`
  (child/subagent permissions/errors, journal integration, subagent report);
  `tests/test_notifications.py` deleted. Checks: `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v`.
- Not done here (blocked): M0 fork repo `gfx73/opencode-telegram-bot`
  creation/CI/release tag and M1 fork TS modules/tests require creating/pushing
  a separate repository, forbidden in task mode; legacy setup script/plist
  still install upstream bot until M4.

## 2026-12-23 — Skip version-check on draft PRs

- Fixed `templates/github/workflows/version-bump.yml` so the `version-check`
  job condition is
  `always() && github.event_name == 'pull_request' && github.event.pull_request.draft == false`
  (regenerated `.github/workflows/version-bump.yml` via
  `scripts/autopilot sync`). Draft PR `opened`/`labeled`/`unlabeled`/
  `synchronize` runs now show `version-check` as skipped instead of red
  (`VERSION X must be greater than main X` before a bump is possible), matching
  auto-bump's existing draft skip.
- Non-draft behavior is unchanged: `ready_for_review`/non-draft opened,
  reopened, bump-labeled/unlabeled, and synchronize events still run the
  merge gate (`always()` + `needs: version-bump`, pushed-head checks report
  preserved), with auto-bump running where applicable (`ready_for_review`,
  non-draft opened/reopened, `bump:*` label changes; never synchronize), so
  once ready the gate fails only for real errors (stale/equal `VERSION`, fork
  PR without manual bump, invalid manual `VERSION`) and blocks merge. Manual
  `workflow_dispatch` validation/reporting and `version-check`'s skip on
  dispatch are unchanged; `VERSION` not hand-bumped.
- Hardened `scripts/autopilot-local merge`: because GitHub treats a `SKIPPED`
  check as passing, when the repo has `.github/workflows/version-bump.yml` or
  the existing rollup already contains a skipped `version-check` (draft PR just
  marked ready), the merge waiter no longer accepts a skipped/empty rollup as
  the gate; it waits for a fresh non-skipped `version-check` result (or fails
  on a real failure).
- Tests: updated `tests/test_sync.py` to assert the exact draft-guarded
  `version-check` condition, the two draft guards (auto-bump + gate), and that
  `version-bump-manual` stays unguarded (manual dispatch may target drafts);
  added `tests/test_local_runner.py` cases for draft-ready skipped gate waiting,
  `--no-wait`/timeout refusal, empty rollup after ready, workflow-file-present
  fresh-gate waiting, and fresh failure.
  Docs updated: `AGENTS.md`, `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`,
  `README.md`.
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v` (239 tests OK).
  `gh aw validate repo-assist` (workflow template not in gh-aw source; run as
  sanity check).

## 2026-12-23 — Resolve merge conflict in PR #27 (merge origin/main into branch)

- Merged `origin/main` (workflow review, branch-deletion research, VERSION
  0.5.2) into the PR #27 branch as a merge commit; this follow-up updates and
  supersedes PR #27 by pulling main into its branch.
- Kept both sides: PR #27's manual `workflow_dispatch` bump job/input/helper
  and main's `unlabeled` bump-label trigger, removal of `edited` from
  `pull_request` types, cloud activation guard, and research docs. Resolved
  conflicts in `README.md`, `docs/AUTOPILOT.md` (manual dispatch note plus the
  `edited`-omitted rationale), and `docs/JOURNAL.md` (both entries kept
  newest-first). Updated the PR #27 `tests/test_sync.py` assertion to the
  merged trigger list without `edited`; auto-merged YAML/Python/tests kept both
  feature sets.
- Regenerated/verified generated files with `scripts/autopilot sync` (19/19 up
  to date, VERSION untouched from main's 0.5.2). Checks: `scripts/autopilot
  check`, `gh aw validate repo-assist`, and full unittest suite (234 tests OK).

## 2026-12-23 — Manual workflow_dispatch trigger for the self-hosted Version bump workflow

- Added a manual `workflow_dispatch` trigger with one required string input,
  `pr_number`, to `templates/github/workflows/version-bump.yml` (regenerated
  `.github/workflows/version-bump.yml` via `scripts/autopilot sync`; no new
  automatic triggers, existing `pull_request` triggers unchanged).
- New `version-bump-manual` job (workflow_dispatch only, shares the
  `version-bump-pr-<pr_number>` concurrency group) checks out the workflow ref,
  resolves the PR via `gh pr view` and validates it with the new
  `python3 -m autopilot_lane.versioning manual-pr` helper
  (`validate_manual_pr` in `src/autopilot_lane/versioning.py`: open PR,
  same-repository head repo/owner, base `main`, head branch not `main`, draft
  allowed; outputs head branch and labels). Then checks out the validated PR
  head, fetches latest `origin/main`, and reuses the existing `plan` decision
  and label semantics (default `patch`; already-valid/above-main PR or manual
  override finishes as a clear idempotent no-op). The input must be numeric so
  it shares the `version-bump-pr-<number>` concurrency group with auto-bump. On `action == update` it
  writes `VERSION`, runs `scripts/autopilot check`, commits with
  `commit-subject` as `github-actions[bot]`, and pushes to the PR head branch
  with the same fetch/rebase retry loop. On a pushed commit it runs `gate` and
  reports a completed `version-check` check run on the new head SHA via the
  Checks API (`checks: write`), matching auto-bump's pattern.
- Guarded the existing `version-bump` and `version-check` jobs with
  `github.event_name == 'pull_request'` so `version-check` remains the required
  PR merge gate and is skipped on manual dispatch.
- Tests: added `ManualPrTests` and `manual-pr` CLI tests in
  `tests/test_versioning.py` (valid PR/outputs, fork/closed/merged/non-main/
  main-head/missing metadata/invalid number rejections, label defaulting);
  extended `tests/test_sync.py` with workflow_dispatch/manual-job assertions
  and no-new-automatic-trigger checks. Updated `AGENTS.md`,
  `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`, `README.md`.
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v` (230 tests OK),
  workflow YAML parse check.

## 2026-12-23 — Research: automatic branch deletion after PR merge

- Researched GitHub's **Automatically delete head branches**
  (`delete_branch_on_merge`, default `false`, admin-only): deletes head branches
  when PRs are **merged** (not closed-unmerged), is affected by branch
  protection/rules, and for fork PRs uses the fork's setting plus write access
  to the fork. Check with `gh api repos/OWNER/REPO --jq
  .delete_branch_on_merge` / `gh repo view ... --json deleteBranchOnMerge`;
  enable with `gh repo edit OWNER/REPO --delete-branch-on-merge` or REST
  `PATCH repos/OWNER/REPO -F delete_branch_on_merge=true`. GitHub docs also
  state branches associated with open PRs / referenced by other open PRs cannot
  be deleted.
- Read-only repo inspection (2026-12-23, 05:02 UTC): `delete_branch_on_merge=false`;
  `origin` had 11 `local/*` branches — **10 from merged PRs**, 1 closed-unmerged
  (#14), 0 open; stale local merged branches (`issue-5`, `issue-16`, `issue-17`,
  `issue-18`) also present; no stale worktrees. PR #23 merged during the
  research (04:58 UTC) and its branch was also left behind. One merged PR branch
  (#15) advanced with a post-merge VERSION bump commit (`28ab216`), so ancestry
  checks alone are insufficient; PR state must be consulted.
- Current framework: `scripts/autopilot-local merge` already runs
  `gh pr merge ... --merge|--squash --delete-branch`, but lacks stacked-base
  checks for open child PRs based on the head branch and post-merge remote
  branch verification; cloud-lane `repo-assist/*` PRs rely solely on the repo
  setting; local worktree cleanup and TTL pruning cover local branches only.
- Recommendation recorded in `docs/research/2026-12-23-automatic-branch-deletion.md`
  and H-007 in `docs/HYPOTHESES.md`: enable `delete_branch_on_merge` for
  `gfx73/autopilot` and recommend it in `docs/AUTOPILOT.md` setup; keep
  `merge --delete-branch` and add open-PR/stacked-base safeguards; add an
  explicit conservative owner-run cleanup command (not in `sync`/`doctor`) that
  deletes only merged-PR lane branches with no open PR referencing them and no
  extra post-merge commits, reports closed-unmerged branches instead of deleting
  them, protects `main`/`memory/*`/active worktrees; future read-only `doctor`
  warning. No repo settings changed, no branches deleted, no code changes.
- Docs updated: `docs/AUTOPILOT.md` (branch deletion/cleanup guidance + setup
  step), `docs/HYPOTHESES.md` (H-007), this entry, and the research report.
  Checks: `scripts/autopilot check` and full unittest suite.

## 2026-12-23 — Review GitHub Actions workflows: gh-aw triggers and VERSION bumps

- Audited `.github/workflows/` runs/logs and the sources/templates. Confirmed
  Repo Assist was starting the cloud agent on issues already owned by the local
  lane: `approved` label events for issues created with `approved`+`local`
  (`#16`, `#17`, `#18`, `#21`, `#22`) activated the agent even though the
  prompt only returned `noop`/`reported_no_action` (for example runs
  `51247187994` on #22 and `51247188651` on #21, plus duplicate `issues` runs
  for the other labels and skipped `pull_request`/discussion runs). Fixed in
  `workflows/repo-assist.md`: `slash_command.events` is restricted to
  `[issues, issue_comment, pull_request_comment]` (removes `pull_request` body,
  `pull_request_review_comment`, `discussion`, and `discussion_comment` trigger
  noise while keeping issue/PR comments), and a top-level activation `if:`
  skips the `approved` label command when the issue already carries `local`,
  `local-wip`, or `research` (explicit `/repo-assist` commands still pass).
  Recompiled with gh-aw v1.5.4 and synced the lock.
- Found an upstream gh-aw v1.5.4 limitation that could not be fixed from the
  workflow source without hand-editing generated files: the generated
  `push_repo_memory` job uses `if: always() && (!cancelled())` and runs even
  when `pre_activation`/`activation`/`agent` are skipped (seen on every skipped
  `issues`/`issue_comment`/`pull_request` run). Restricting triggers reduces
  its frequency; recommend follow-up upstream/gh-aw change (or a dedicated
  gh-aw report) to gate it on activation/agent. The 7 runs for #21/#22 at
  04:28 were GitHub's per-label `labeled` events; only the `approved` event
  activated the agent and the new `if:` now skips those local-lane issues.
- Root-caused the minor `VERSION` jumps: `0.3.4 → 0.4.0` (`8f531d7`) and
  `0.4.0 → 0.5.0` (`025f9ed`) are manual `Autopilot Local` commits whose
  task bodies explicitly asked agents to bump to the next minor (issues #16
  and #17), not workflow bumps. The first real auto-bump (`run 51251285142`
  on PR #23, labels `local`) correctly computed `0.5.0 → 0.5.1` (`patch`,
  `reason: no-bump-yet`, commit `7c4b2bc`), and the gate passed in
  `51251347457`. `decide_pr_bump` and label parsing already default to
  `patch` and preserve manual overrides by design; added regression tests
  documenting the manual-override history and the bot patch bump, and updated
  docs to tell self-hosted tasks not to hand-bump `VERSION` (use PR ready +
  workflow default `patch`, or `bump:minor`/`bump:major` labels).
- Fixed workflow edge cases in `templates/github/workflows/version-bump.yml`:
  removing a `bump:*` label now triggers auto-bump recomputation
  (`unlabeled` + `startsWith(label, 'bump:')`) back to the default patch
  target, and `edited` was removed from `pull_request` types (title/body edits
  do not change head VERSION/SHA and only caused duplicate runs). Updated
  AGENTS.md/README/docs/FRAMEWORK/AUTOPILOT and tests.
- Verified: `scripts/autopilot sync`, `gh aw compile repo-assist`,
  `scripts/autopilot sync`, `gh aw validate repo-assist`,
  `scripts/autopilot check`, and full unittest suite (224 tests OK).

## 2026-12-23 — Research: consolidate Telegram bot into a TypeScript fork

- Researched upstream `grinev/opencode-telegram-bot` at v0.31.0
  (`3841f745...`, 2026-12-16) from a temp clone, mapped modules/extension
  points, and verified local feasibility: `npm ci` (temp npm cache due
  root-owned `~/.npm`), build, typecheck, lint, and tests pass — 237 test
  files / 3916 passed / 7 skipped at v0.31.0 (239 / 3932 / 7 on upstream
  `main`, two commits ahead with `/opencode_update`), Node v26.15.1.
- Inventoried the Python Telegram stack (`notifications.py` 1692 lines,
  Telegram parts of `opencode_server.py`/`local_runner.py`, setup/launchd,
  tests/docs): classified duplicates vs owner-approved behavior to port.
  Upstream already implements the 1s/2s/5s/10s progressive throttle, rich/
  plain rendering + 4096-safe chunking/fallback, expandable reasoning,
  inline permissions/questions, session attach/background tracking,
  scheduled `/task`, and subagent cards; gaps are job journal/modes
  (`full`/`compact`/`slim`/`off`), `/jobs`/`/job`, native owner-confirmed
  `/merge`, `/ship` (currently rejected as unknown command), multi-project
  job scanning, and child-session journal tracking (Python drops child
  sessions).
- Recommendation: separate public fork repo `gfx73/opencode-telegram-bot`
  (MIT fork, pinned tag/install wrapper, keep app home for settings state),
  not a submodule/vendored copy (H-001/H-002); Python runner becomes
  Telegram-free and writes a durable sanitized job journal
  (`.autopilot/jobs/<id>.json` + `<id>.events.jsonl`) that the fork tails and
  renders; `/merge` confirms inline and invokes `scripts/autopilot-local
  merge` (issue #17) in the current/main project without task-mode markers.
- Deliverables: `docs/research/01-telegram-bot-consolidation.md` (full
  source map, options comparison, schema/UX/config design, PR-sized
  milestones, commands/tests/risks) and `docs/HYPOTHESES.md` H-006
  (`validated`). No code, fork, repo, PR, or Telegram messages created
  (research/planning task only). Verified: `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v`.

## 2026-12-23 — Owner-confirmed merge command (`autopilot-local merge`)

- Added `scripts/autopilot-local merge TARGET` (`LocalRunner.merge` in
  `src/autopilot_lane/local_runner.py`) so the owner can merge a PR from
  Telegram/chat by explicitly asking. `TARGET` accepts a PR number
  (`16`/`#16`), PR URL, branch name (`gh pr list --head ...`, ambiguous open
  matches fail clearly), or detached job id (job JSON PR URL/branch).
- Safety gates: refuses when `AUTOPILOT_TASK_MODE` or `AUTOPILOT_JOB_ID` is set
  (the runner exports `AUTOPILOT_TASK_MODE=1` to task/worktree/queue agent
  processes and detached job children), refuses non-git repos, closed/already-
  merged PRs, fork/cross-repository heads, and bases other than `main` unless
  `--base` explicitly states it. Draft PRs are marked ready (`gh pr ready`) and
  checks are awaited again; checks are polled from
  `gh pr view --json statusCheckRollup` with configurable timeout (default
  25 min) / interval (15 s) and `--no-wait` for a single check. Failing checks,
  pending checks under `--no-wait`, timeouts, and `gh pr merge` failures
  (branch protection) return clear errors.
- Merge uses `gh pr merge <n> --merge --delete-branch` (merge commits per
  repository/stacked-PR convention) with optional `--squash`; never `--admin`
  or force, never bypassing checks/rules. Prints the merge commit and URL.
  `merge` also refuses in `--dry-run` mode, validates `--base`/timeout/poll
  values, and refuses while the runner lock is active (covering server-
  transport task sessions whose shell env cannot inherit the child marker).
  Merge-commit fallback parsing from `gh pr merge` output is covered when the
  final `gh pr view` fails.
- Agent/prompt/docs: `agents/autopilot.md` now allows the interactive
  orchestrator to run `scripts/autopilot-local merge` only on an explicit
  owner request for a specific PR, keeps raw `gh pr merge` denied, adds
  `scripts/autopilot-local merge*` deny permissions to subagents, and the task
  prompt templates + dispatch issue template explicitly forbid merge in task
  mode. Updated `AGENTS.md`, `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`,
  `README.md` including consumer-project `AGENTS.md` guidance for the narrow
  interactive exception. `VERSION` bumped 0.4.0 → 0.5.0 (stacked on the
  issue-16 stacked-task-bases branch).
- Tests: new `MergeCommandTests` with offline fake `gh` covering target
  resolution (number/hash/URL/branch/job id), draft→ready ordering and re-check,
  pending→success polling, `--no-wait`/timeout/failing-check refusals, merge
  args and success output (`--merge`/`--squash`, no `--admin`/`--force`),
  task-mode marker refusal + runner marker export for agents/detached jobs,
  fork/closed/merged/non-default-base refusals, non-git repo, repeat-on-merged,
  multiple open PRs for a branch, job without PR/branch, gh merge failure, and
  CLI non-zero/zero behavior.
- Also hardened `create_worktree` branch naming (`_branch_exists` now also
  checks the `refs/remotes/origin/<branch>` tracking ref) so a second worktree
  with the same day-based branch prefix gets a suffixed name instead of failing
  `git push` against the already-pushed remote branch; surfaced by the
  stacked-base test in the full suite.
- Stacking note: this branch sits on top of the issue-16 stacked-task-bases PR
  branch (`local/issue-16-support-stacked-task-bases-in-local-runn-20261223`)
  as instructed; parent commits are preserved.
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`, full unittest
  suite.

## 2026-12-23 — Stacked task bases (`--base`) in local runner and queue

- Added `--base REF` to `worktree`, `dispatch` (local and queue routes), and
  `task` in `src/autopilot_lane/local_runner.py`. REF can be a PR number
  (`15`, `#15`), PR URL, branch name, or detached job id; resolution reads
  `.autopilot/jobs/<id>.json` for job branch/PR info, calls `gh pr view` for
  PRs (requiring same-repo head, refusing forks, rejecting closed-unmerged,
  basing merged PRs from freshly fetched `origin/main`), or verifies and
  fetches a remote branch with `git ls-remote --heads origin <branch>` +
  `git fetch origin <branch>`. Explicit bases never silently fall back to
  `origin/main` on failure.
- Branch/worktree creation now starts from the resolved base ref
  (`origin/<branch>` or `origin/main` by default); PRs still target `main`.
  Change detection and changed-file reporting use the active base ref so a
  stacked branch with no agent changes stays `noop` (no empty PR). Stacked
  parent PRs must be merged with merge commits (repo convention, no squash),
  which leaves the child diff containing only child changes — covered by a
  git ancestry/merge-diff test.
- `dispatch --route queue --base REF` persists the base in the issue body via
  a machine-readable HTML-comment marker
  (`<!-- autopilot-meta {"base":"..."} -->`, hyphen-escaped JSON). `queue` and
  `worktree --issue` parse it at execution time (base may not exist when the
  issue is created; serial queue resolves parent first), override with explicit
  `--base`, and strip the marker from the prompt/agent issue body. Missing
  bases fail clearly and follow queue failure behavior (claim comment,
  `local-wip` released); cloud route rejects `--base`.
- Tests: extended the fake `gh` with `pr view` and configurable issue body;
  added stacked-base tests (branch/PR/#N/URL/job formats, open PR same-repo,
  merged PR fresh `origin/main`, closed-unmerged failure, fork refusal, missing
  branch no-fallback, worktree + task + queue metadata round-trip, detached
  job passthrough, stacked noop, merge-commit clean diff, metadata parse
  validation). Docs updated (`AGENTS.md`, `docs/AUTOPILOT.md`,
  `docs/FRAMEWORK.md`, `README.md`); `VERSION` bumped 0.3.4 → 0.4.0.
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`, full unittest
  suite.

## 2026-12-23 — Rework VERSION bump to pre-merge bump + merge gate (variant B)

- Replaced the rejected after-merge bump-on-`main` design (PR #14) with the
  owner-approved variant B. `templates/github/workflows/version-bump.yml`
  (self-hosted only, generated into `.github/workflows/version-bump.yml` via
  `scripts/autopilot sync`; consumers never receive it) no longer triggers on
  `pull_request: closed` and never commits to `main`.
- **Auto-bump job** (`version-bump`) runs on `opened`/`reopened`/
  `ready_for_review` and `labeled` (only `bump:*` labels) for non-draft
  same-repository PRs to `main`; it does **not** run on `synchronize` and skips
  fork PRs. It fetches latest `origin/main`, calls the new stdlib helper
  `python3 -m autopilot_lane.versioning plan` (no semver logic in bash), writes
  the target `VERSION`, runs `scripts/autopilot check`, commits as
  `github-actions[bot]` with `chore(version): bump VERSION to X.Y.Z`, and
  pushes to the PR head branch with fetch/rebase retries (per-PR concurrency
  group; `contents: write`; token
  `VERSION_BUMP_TOKEN || AUTOPILOT_VERSION_TOKEN || GITHUB_TOKEN`).
- **Merge gate job** `version-check` (stable required status check, read-only)
  runs on `opened`/`reopened`/`ready_for_review`/`labeled`/`unlabeled`/
  `synchronize`/`edited`; checks out `refs/pull/<N>/head`, fetches latest
  `origin/main`, and requires PR head `VERSION` to be valid strict semver and
  strictly greater than latest main (fails with `VERSION X must be greater
  than main Y; add a bump before merge`). It runs after auto-bump
  (`needs` + `always()`) and, when auto-bump pushed a commit, reports a
  completed `version-check` check run on the new PR head SHA via the Checks
  API (`checks: write`), so branch protection sees the required check even
  when the default `GITHUB_TOKEN` suppresses follow-up `synchronize` runs.
  Documented that the owner must add `version-check` as a required status check
  in branch protection/ruleset (preferably with "Require branches to be up to
  date"), since Actions cannot block merges itself.
- New `src/autopilot_lane/versioning.py` (stdlib only): strict `X.Y.Z`
  parse/bump, labels `bump:patch`/`bump:minor`/`bump:major` with default patch,
  deterministic precedence `major > minor > patch`, unknown `bump:*` fails
  clearly, bot commit recognition (subject prefix or `github-actions[bot]`
  author), pre-merge decision (`no-bump-yet`, idempotent bot
  `already-at-target`/recompute on label change, manual override respected
  when > main, manual invalid/<= main fails clearly, unmodified stale branch
  updated to target), strict-greater merge gate, git history probing, and
  `plan`/`gate`/`commit-subject` CLI with `$GITHUB_OUTPUT`.
- Sync: added `workflow_yaml` generated kind; self-hosted includes rendered
  `.github/workflows/version-bump.yml` from the new template while
  `expected_files(..., self_hosted=False)` omits it and consumer lock entries
  never include it. `repo-assist` sources/compiled artifacts untouched.
- Tests: added `tests/test_versioning.py` (parse/bump, labels/precedence/
  unknown, bot commit detection, all decision branches incl. manual conflicts
  and stale branches, gate pass/fail messages, temp-git history probing, CLI
  and module invocation) and self-hosted-only generation/omission/workflow
  content assertions in `tests/test_sync.py`. Updated `AGENTS.md`,
  `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`, `README.md`. `VERSION` bumped
  0.3.3 → 0.3.4 (manual override; future PRs use the new pre-merge flow).
  Note: this supersedes PR #14 (close it after merge).
- Verified: `scripts/autopilot sync`, `scripts/autopilot check`, full unittest
  suite (178 tests), rendered workflow YAML syntax + shell-step checks,
  `gh aw validate repo-assist`.

## 2026-12-23 — Live-streaming Telegram notifications via OpenCode v2 server events

- Replaced the `messages`/`compact`/`off` notification set with feature-preset
  modes `full` (default: live reasoning blocks + live assistant text blocks +
  grouped compact tool-call blocks + final result), `compact` (text blocks +
  final, optional silent heartbeat), `slim` (final message only with the
  agent's final answer/summary + PR/status/error), `off` (silent kill switch).
  `DEFAULT_NOTIFY_MODE = "full"`, config `telegram.notifications: "full"`,
  CLI `--notify full|compact|slim|off`; `messages` and old names are rejected.
- Added `src/autopilot_lane/opencode_server.py` (stdlib only): registered
  service discovery (`$XDG_STATE_HOME/opencode/service.json` →
  `~/.local/state/opencode/service.json` → legacy
  `~/.config/opencode/service.json`; env/config overrides; secrets never
  printed), HTTP client (`/api/info`, session create with worktree location +
  agent/model, prompt, agent/model switch, interrupt, permission reply), SSE
  `/api/event` parser/reconnecting stream, `V2EventTranslator` (text/reasoning
  deltas/snapshots, synthetic-part filtering, delta/snapshot dedupe, compact
  tool lines from inputs/metadata only, steps/errors/idle), and
  `run_server_agent` with timeout interrupt plus deterministic headless
  permission auto-approval (`permission.asked` → reply `once`, equivalent to
  `--auto` without widening deny rules). `opencode.transport` defaults to
  `auto` (server → documented CLI fallback); `server` fails instead of
  falling back. Raw server events are appended to the local run log.
- Rewrote `JobNotifier` streaming: per-job FIFO serialized Telegram operation
  queue, one active reasoning/text block at a time (send on start, progressive
  throttled edits 1s/2s/5s/10s, final flush on end), consecutive tool calls
  grouped into one editable message, reasoning rendered as a sanitized/escaped
  `<blockquote expandable>…</blockquote>` with tail-windowing under 4096
  chars, all interim sends/edits silent (`disable_notification: true`), only
  the single final result message notifies normally; no double final.
- Runner/job artifacts: OpenCode `session_id` stored in job JSON, shown by
  `job <id>` and in the new per-job report `.autopilot/jobs/<id>.md` (phase
  timeline, tools/commands, tests observed, changed files, branch/worktree,
  PR URL, session id, raw log paths); `job <id>` shows session/report; detached
  job JSON carries notify/session/report. Fixed NOOP/failure/timeout reports.
- Docs/prompts: regenerated `.opencode/agents/autopilot.md` via
  `scripts/autopilot sync` (new modes/streaming wording and owner wording
  mapping), updated `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`, `README.md`,
  `docs/HYPOTHESES.md`; VERSION bumped to 0.3.3.
- Tests: rewrote `tests/test_notifications.py` (streaming blocks, throttling,
  tool grouping, HTML reasoning escaping/windowing, silent flags, single
  notifying final, modes, config/CLI validation, CLI fallback integration,
  detached report/session/job state) and added `tests/test_opencode_server.py`
  (discovery/config/secret-safe, SSE/client request shapes, v2 event parsing
  incl. synthetic filtering/tool compaction/dedupe/ordering, run_server_agent
  permission/timeout/failure, runner server integration with fake client).
  Live protocol probe against the local OpenCode v2.2.5 server in a temp
  directory confirmed `session.reasoning.delta`/`session.text.delta`/
  `session.execution.succeeded` parsing and a PONG reply. Review-driven
  hardening: registered server password/credential redaction for streamed
  reasoning/text, final summaries, job JSON/report, and raw local event logs;
  failed send/edit retries throttled; preempted blocks can still receive a
  late end without losing the final answer; reconnect/stream-error catch-up
  via `session.outcome` and stream-open failure handling. Full suite (131
  tests) and `scripts/autopilot check` pass offline.

## 2026-12-23 — Chat-style Telegram notifications redesign (`messages` default)

- Replaced the legacy notification modes (`quiet`, `progress`, `verbose`) with
  a clean-slate set: `NOTIFY_MODES = ("messages", "compact", "off")`,
  `DEFAULT_NOTIFY_MODE = "messages"`. Legacy modes are rejected by config
  validation, `normalize_notify_mode`, and `--notify` CLI choices. Removed
  `telegram.verbose_update_seconds` from config defaults/validation/docs; kept
  `telegram.heartbeat_seconds` (default 45s) only for idle gaps.
- `messages` (default) now behaves like the OpenCode Telegram bot chat: concise
  phase/start status messages, each assistant `text` block, each compact
  tool-call line, idle heartbeats (`⏳ still working… <elapsed>`, only after
  `heartbeat_seconds` without messages) and a separate final result message are
  all sent promptly via `send_message` (never `edit_message`), with duplicate
  identical consecutive messages and double finals suppressed. `compact` edits
  one status card per job (latest safe activity/elapsed) and sends a separate
  final message; `off` stays a silent/kill switch.
- Extended `AgentOutputParser` for live chat events: assistant `text` events
  (sanitized/redacted, capped to a Telegram-safe length; reasoning/chain-of-
  thought still ignored), and compact `tool_use` lines (`📖 read AGENTS.md`,
  `✏️ edit src/foo.py (+12 -3)`, `🖥 shell: <cmd>`, `🔎 grep <pattern> <path>`,
  `📝 write path (+N lines)`, `🤖 task: <description>`, fallback
  `🔧 <tool> <target>`) with fields capped ~128 chars, edit/write line counts
  computed from metadata patches/content only, and no file contents,
  patches/diffs, tool outputs, raw inputs, provider metadata or prompts.
  Job JSON keeps a safe compact `last_action` (`tool: edit foo.py` or concise
  text). Runner pump loop forwards events as they arrive with no verbose timer.
- Regenerated `.opencode/agents/autopilot.md` via `scripts/autopilot sync`;
  updated `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`, `README.md`, and the
  orchestrator prompt wording mapping (default chat feed; «тихо»/compact →
  `--notify compact`; silence/«выключи» → `--notify off`). VERSION bumped to
  0.3.2.
- Tests: rewrote offline `tests/test_notifications.py` coverage for default
  `messages` mode, legacy-mode rejection (config/CLI/normalize), text event
  parsing/redaction/cap, ignored reasoning, compact tool formatting for
  read/edit/shell/write/grep/subagent/unknown with no contents/outputs/diff,
  prompt immediate messages delivery without edits, duplicate/final guards,
  idle heartbeat reset, `compact` one-card editing + separate final, `off`
  silence, truncation, transport errors, runner default-messages integration,
  compact integration, sanitized failure summary, idle heartbeat during a slow
  run, and detached job `notify`/`last_action` persistence. Full suite and
  `scripts/autopilot check` pass.

## 2026-12-23 — New-message Telegram notification mode

- Added `messages` to `NOTIFY_MODES` (default stays `progress`). In `messages`
  mode `JobNotifier` sends every update via `send_message` and never calls
  `edit_message`: each phase transition, throttled heartbeat tick
  (`heartbeat_seconds`), rate-limited safe action update
  (`verbose_update_seconds`) and `finish` is a new Telegram message. Text
  sanitization/truncation, retry/error handling and `warn`/`_warn_safe` behavior
  are unchanged; `message_id` tracks the most recently sent message id for
  diagnostics only. Existing `off`/`quiet`/`progress`/`verbose` behavior is
  unchanged.
- Wired `messages` through `--notify messages` on `worktree`/`dispatch`
  (persisted as `notify` in job JSON), config validation (`telegram.notifications`)
  and the `TELEGRAM_NOTIFICATIONS` template variable. This repository's
  `autopilot.config.json` now sets `telegram.notifications: "messages"` for
  now; regenerated `.opencode/agents/autopilot.md` via `scripts/autopilot sync`
  and updated the orchestrator prompt source to document the mode.
- Tests: added offline `tests/test_notifications.py` coverage for `messages`
  phase/tick/action/finish new-message delivery (no edits), heartbeat/action
  throttling, sanitized warning/error handling, config validation and
  `TELEGRAM_NOTIFICATIONS=messages` export, CLI parsing (`messages` accepted,
  invalid rejected), worktree/dispatch integration and detached job `notify`
  persistence. Docs (`AUTOPILOT.md`, `FRAMEWORK.md`, `README.md`) updated;
  VERSION bumped to 0.3.1.

## 2026-12-23 — Static generated headers and reviewable update summaries

- Generated non-workflow files now use a static `DO NOT EDIT` marker
  (`GENERATED_HEADER`) with no upstream commit SHA or framework version; the
  exact pin stays in `autopilot.lock.json`, and workflow `.md` headers remain
  static as before. Version-only/framework-commit bumps now leave generated
  file content and lock `generated` hashes unchanged, shrinking consumer
  update PRs; regenerated the framework's own root generated files via
  `scripts/autopilot sync`. `FRAMEWORK_VERSION` remains available as a template
  variable for templates that explicitly need it.
- `scripts/autopilot update` now prints a concise `update summary:` with the
  upstream repo old→new commit/version, a GitHub compare URL
  (`https://github.com/<repo>/compare/<old>...<new>`) when both commits are
  known, vendored vs generated changed-file counts (added/changed/removed), and
  a capped list of changed paths; the raw `git status --short` dump is also
  capped. `--dry-run` prints the same summary fields for vendored changes.
  Existing output lines (`updated framework:`, sync lines, `next steps`, etc.)
  remain compatible.
- Tests: updated sync/update/self-hosted assertions for static headers and added
  regressions for static markers (no commit/version), version-only updates not
  churning generated files/hashes, update summary compare URL/counts/capped
  path list, and no-sync staleness via a template change. Docs
  (`AUTOPILOT.md`, `FRAMEWORK.md`, `README.md`, `HYPOTHESES.md`) updated;
  VERSION bumped to 0.3.0. Consumers already pinned to 0.2.x will see a
  one-time generated header refresh when they update to this commit.

## 2026-12-23 — Telegram progress notifications for local jobs

- Added `src/autopilot_lane/notifications.py` (stdlib only): one editable
  Telegram message per worktree/dispatch job with modes `off`, `quiet`
  (start + final), `progress` (default: phase edits + ~45s heartbeat) and
  `verbose` (rate-limited step/tool detail). Safe progress is parsed from
  `opencode run --format json` (step count, tool name + file basename/first
  simple command token only; reasoning/assistant text/prompts/arguments never
  sent), heartbeat/tool updates are throttled, and messages are sanitized
  (control chars, token/secret redaction) and truncated to Telegram limits.
- Delivery uses the Telegram Bot API via `urllib.request` with `sendMessage`
  + `editMessageText` on the stored message id; 429 `retry_after` is retried
  once and API/network errors are warned safely without failing the job.
  Credentials resolve from env (`AUTOPILOT_TELEGRAM_BOT_TOKEN`,
  `AUTOPILOT_TELEGRAM_CHAT_ID`, with `TELEGRAM_BOT_TOKEN` /
  `TELEGRAM_ALLOWED_USER_ID` fallbacks) or private files
  `~/.config/opencode/telegram-bot-token` / `telegram-user-id` (paths
  configurable via `telegram.token_file` / `telegram.chat_id_file`); tokens and
  chat ids are never printed or stored in job state.
- Runner/job state: `--notify {off,quiet,progress,verbose}` on
  `worktree`/`dispatch` (persisted as `notify` in `.autopilot/jobs/<id>.json`),
  config `telegram.notifications` default `progress` plus
  `heartbeat_seconds`/`verbose_update_seconds` and validation. Job JSON now
  records `phase`, timestamps, `elapsed_seconds`, `last_action`, `step`,
  `events_file`, and optional `<id>.events.jsonl` phase events; `job <id>`
  prints phase/elapsed/last action/notify/events. Failure notifications include
  a concise error summary plus up to 3 sanitized log lines (never raw
  reasoning/text). Generated orchestrator prompt documents `--notify` and maps
  «тихо»/«следи»/«подробно» chat wording to quiet/progress/verbose; docs
  (`AUTOPILOT.md`, `FRAMEWORK.md`, `README.md`) updated.
- Tests: new offline `tests/test_notifications.py` (mode/config/CLI parsing,
  sanitization/truncation, safe event parser, fake send/edit transport with
  retry/errors, credential resolution/missing credentials, quiet/progress/
  verbose behavior, heartbeat throttling, final PR URL/failure summary,
  foreground integration and detached job phase/events state); existing
  runner/sync/telegram tests pass unchanged (their env helper isolates HOME and
  Telegram env vars so tests never hit real credentials).

## 2026-12-23 — Fix update running sync with stale framework code

- `scripts/autopilot update` now runs `sync` in a fresh Python subprocess with
  the just-vendored `autopilot/src` first on `PYTHONPATH`, instead of reusing
  config/rendering modules imported from the old vendored copy in the same
  process. Updating a consumer whose new templates add placeholders (e.g.
  `{{DISPATCH_INTENT_PREFIX}}` in v0.2.0) now regenerates all files in one
  command; `--dry-run`, `--no-sync`, lock handling, and output are preserved.
- Sync failures after vendoring raise a clear error stating that `autopilot/`
  and `autopilot.lock.json` were already updated, with recovery guidance: fix
  the cause and run `scripts/autopilot sync`, or restore both from git and
  re-run `update`.
- Added regression tests: an upstream update adding a new template variable
  and generated template succeeds without manual sync (fresh
  `scripts/autopilot check` passes), `--no-sync` defers generation to the new
  CLI, sync failure reports recovery guidance, and already-up-to-date updates
  repair drift with fresh-process sync. VERSION bumped to 0.2.1. Consumers
  pinned to an older snapshot run that snapshot's old updater; updates where
  new templates need new framework code (e.g. v0.1.0 → v0.2.x) still need one
  manual `sync` (or an update run from a 0.2.1+ checkout) before the fixed
  updater is in their vendor tree.

## 2026-12-23 — Telegram-first dispatch with isolated worktree runner

- Local runner (`local_runner.py`): added `worktree` mode that fetches
  `origin/main`, creates a temporary linked worktree under
  `.autopilot/worktrees/` on a fresh `local/*` branch, runs the normal
  agent/result/commit/push/draft-PR pipeline there, and removes it on
  success/no-op/blocked (keeps it on failure/timeout for inspection). The main
  checkout is never touched, so a dirty interactive checkout no longer blocks
  tasks; optional `--issue N` keeps `approved` check, `local-wip` claim/comments
  and `Closes #N` semantics.
- Added `dispatch` routes: `local` (default isolated worktree), `queue`
  (auto-create GitHub issue with `approved`+`local`, optional `research`) and
  `cloud` (auto-create issue with `approved` only) using the new
  `prompts/dispatch_issue.md` template; `--detach` runs a background job with
  JSON status/log files under `.autopilot/jobs/` and `job <id> [--json]` reads
  it (no Telegram tokens exposed to repo scripts).
- Config: new `dispatch.*` block (route, command, intent_prefix `/ship`,
  worktree_root, job_root, worktree_ttl_hours, auto_issue) with validation and
  `DISPATCH_*` template variables; generated orchestrator agent now documents
  read-only interactive sessions and the explicit `/ship` dispatch convention.
- Tests: offline coverage for worktree success (origin/main base), no-op,
  blocked, failure, timeout, dirty main checkout, issue claim/close, detach job
  status, all dispatch routes, auto-issue disabled, missing job, plus sync
  template/config validation. VERSION bumped to 0.2.0.

## 2026-12-23 — Canonical framework extracted; game-trader migrated

- Created upstream `gfx73/autopilot` (initially private, made public the same
  day at the owner's request) and local checkout
  `/Users/khuzinja/opencode/autopilot` as the canonical source of the hybrid
  agentic-development framework, extracted from the public `autopilot-lab`
  reference implementation and the `game-trader` copy.
- Layout: generic sources in `workflows/` (Repo Assist on OpenCode Go, shared
  OpenCode engine; project names removed, framework rule added to hybrid
  coordination), `agents/`, `prompts/`, `templates/{scripts,launchd,github}`;
  Python package renamed `src/autopilot_lane/` (`config`, `local_runner`,
  `sync`); framework docs + own overlay docs.
- Vendored pinned model: consumer projects commit `autopilot/` (plain files, no
  submodule), `autopilot.config.json` overlay, and `autopilot.lock.json`
  (upstream repo/version/commit, vendored tree hash, per-file generated
  hashes). Root workflow/agent/prompt/script/launchd/issue-template files are
  generated and marked `DO NOT EDIT`.
- Added stdlib CLI `scripts/autopilot` → `sync`, `check`, `update`
  (`--ref`, `--upstream`, `--source`, `--dry-run`, `--no-sync`). `check` fails
  on missing/stale generated files, tampered `autopilot/`, or lock mismatches.
- Config-driven rendering with `{{UPPER_CASE}}` sync variables and lowercase
  runtime prompt placeholders; runner reads config for model/agent/timeout/
  branch prefix/labels and resolves prompts from the framework directory.
- Compiled `repo-assist.lock.yml` + `actions-lock.json` with gh-aw v1.5.4;
  workflow markdown uses a static generated marker and an explicit daily cron
  (04:23 UTC) instead of fuzzy `schedule: daily` (whose scattered per-repo cron
  made consumer recompiles differ) so the compiled lock is byte-identical across
  projects.
- Added tests: `tests/test_sync.py` (temp-dir vendor/update/dry-run/remote via
  fake `gh`, self-hosted sync, drift detection, config validation, runner
  config/render, wrapper CLI) alongside adapted runner/telegram/text tests.
- Migrated `/Users/khuzinja/opencode/game-trader`: vendored `autopilot/`,
  added config + lock, regenerated root files, removed duplicate `src/`/`tests/`
  copies, added `autopilot-upstream` label + issue template, updated
  `AGENTS.md`, README and docs. Product vision/roadmap/issues #1–#9 untouched.
- Upstream repo configured: labels, `OPENCODE_API_KEY` secret, Actions PR
  creation, compiled workflow, initial framework improvement issues
  (`proposal`, not `approved`). `autopilot-lab` remains unchanged as the public
  demo/testbed.
