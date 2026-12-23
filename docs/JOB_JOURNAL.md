# Job journal contract (runner ↔ Telegram bot fork)

The local runner writes a durable, sanitized **job journal** under each
project's `dispatch.job_root` (default `.autopilot/jobs/`). All Telegram
transport, credentials, rendering, throttling and message delivery live in the
separate TypeScript fork of [`grinev/opencode-telegram-bot`](https://github.com/grinev/opencode-telegram-bot);
the Python runner never reads `TELEGRAM_*` credentials or calls the Bot API.
Research and rationale: [`docs/research/01-telegram-bot-consolidation.md`](research/01-telegram-bot-consolidation.md)
(H-006 in `docs/HYPOTHESES.md`).

## Files and ownership

Per project job under `<project_root>/.autopilot/jobs/`:

| File | Writer | Purpose |
|---|---|---|
| `<job_id>.json` | runner (atomic temp+rename) | status/phase snapshot, notify preset, session id, URLs/report path, `final_answer`, `journal_final_written`/`final_seq` |
| `<job_id>.events.jsonl` | runner (append-only, locked) | normalized safe event journal (single writer; detached parent writes initial `queued` event before spawning the child, child resumes `seq`) |
| `<job_id>.md` | runner | local human-readable report (phase timeline, tools, subagents, tests/checks, changed files, result); bot only shows the path, never uploads it |
| `<job_id>.log`, run logs | runner | local only; final `log_lines` are max 3 sanitized lines of 160 chars |

Bot state lives outside project repositories in its own app home
(`autopilot-jobs-state.json`, mode 600, atomic write + `.bak`, separate from
upstream `settings.json`): per `(canonical_project_path, job_id)` delivery
cursor (`lastSeq`, `eventOffset`), Telegram `messageIds`/`sentHashes`,
`finalDelivered`, `synthesizedFinal`, `notify`, timestamps; prune entries older
than 14 days.

## Job JSON (`<job_id>.json`)

Existing fields are kept (`job_id`, `kind`, `status`, `phase`, `created_*`,
`started_*`, `finished_at`, `updated_at`, `elapsed_seconds`, `notify`,
`session_id`, `branch`, `worktree`, `url`, `message`, `issue_number`,
`base_ref`, `report`, `events_file`, `log`, `run_log`, `instructions`,
`last_action`, `step`, `detail`). Additions/changes (schema 1):

- `schema`: `1` (journal protocol).
- `repo`: canonical absolute project root.
- `final_answer`: sanitized/redacted final root assistant text (needed by
  `slim`; capped at 4096 chars).
- `journal_final_written`: `true` once the terminal `final` event is appended;
  `final_seq`: its `seq`.
- `notify_finalized` is no longer written (legacy files with it are tolerated;
  the runner cannot know Telegram delivery).

Job IDs match `^[A-Za-z0-9][A-Za-z0-9._-]*$` with no `..`.

## Event schema (`<job_id>.events.jsonl`)

One JSON object per line, UTF-8, newline-terminated, lines comfortably below
64 KiB, `seq` monotonically increasing per job starting at `1` (resumed from
the last complete line), stable `id = "<job_id>:<seq>"`:

```json
{
  "schema": 1,
  "seq": 12,
  "id": "20261223-120000-fix:12",
  "time": "2026-12-23T12:04:05.123Z",
  "ts": 1766491445.123,
  "job_id": "20261223-120000-fix",
  "kind": "block_delta",
  "session_id": "ses_root",
  "data": { "block_kind": "text", "block_id": "…", "delta": "…" }
}
```

`session_id` and `subagent_id` are also present inside `data` for block/tool
selectors and on the envelope when applicable. `phase` events additionally
keep legacy top-level `phase`, `status`, `elapsed_seconds`, `detail`, `action`,
`url`; a legacy line with `phase` and no `kind` is treated as `kind: "phase"`.
Text deltas longer than 4096 chars are split into multiple `block_delta`
events (concatenate by `block_id`). Sanitization preserves whitespace inside
block text/deltas for faithful streaming.

| `kind` | `data` fields | Notes |
|---|---|---|
| `phase` | `phase`, `status?`, `elapsed_seconds?`, `action?`, `detail?`, `url?` | lifecycle (`queued`, `worktree_created`, `agent_running`, `agent_finished`, `pr_opened`, `noop`, `blocked`, `failed`, `timeout`, `dry_run`, `issue_created`); never rendered as intermediate Telegram messages |
| `block_start` | `block_kind: "text"\|"reasoning"`, `block_id` | one active block per stream; child blocks carry `session_id`/`subagent_id` |
| `block_delta` | `block_kind`, `block_id`, `delta` | sanitized/redacted delta; append |
| `block_snapshot` | `block_kind`, `block_id`, `text` | full replacement (V1 snapshots) |
| `block_end` | `block_kind`, `block_id`, `text` | final content flush |
| `tool` | `call_id`, `line`, `action`, `state: "running"\|"completed"\|"error"`, `step?` | compact safe line only; same `call_id` updates line/state; grouped in `full` |
| `step` | `step` | step counter |
| `subagent_start` | `subagent_id`, `parent_session_id`, `root_session_id`, `description`, `agent?`, `model?`, `depth?` | child linked from `session.created.parentID` or task tool metadata `sessionID`; nested children carry root/parent/depth |
| `subagent_end` | `subagent_id`, `status: "completed"\|"error"\|"interrupted"`, `error?`, `elapsed_seconds?` | child `session.execution.*`/`idle`; never finalizes the root job |
| `error` | `message`, optional `session_id`/`subagent_id` | sanitized, capped 400 chars; child errors do not fail the root job |
| `final` | `status`, `phase`, `elapsed_seconds`, `summary?`, `answer?`, `url?`, `error?`, `log_lines?: string[]`, `branch?`, `worktree?`, `report?`, `issue_number?`, `session_id?` | exactly once per job; triggers the single notifying bot final (unless `notify: off`); terminal phase is also recorded as a `phase` event |

`AgentOutputParser` (CLI fallback, no reasoning deltas) emits `step`, `tool`
(state `completed`), `block_start`+`block_end` text pairs and `error` events.
The OpenCode v2 server translator emits reasoning/text deltas, tool running/
completed/error updates, steps, child/subagent events and root idle.

## Notification presets (`notify`)

`full | compact | slim | off` are persisted in job JSON and rendered by the bot
fork; the runner writes the same journal regardless of `notify` (job state,
reports and events remain useful for CLI/launchd/offline work):

- `full` (default): live assistant text blocks and expandable reasoning quote
  (native `expandable_blockquote` entity, tail-windowed under 4096), grouped
  compact tool lines (subagent cards/labels), single notifying final with
  status/elapsed/job id/summary/PR URL/error/log tail.
- `compact`: assistant text blocks only; silent `⏳ still working… <elapsed>`
  heartbeat after `heartbeat_seconds` (default 45s) of silence; final includes
  summary/PR/error/log tail but not the separate final answer.
- `slim`: no streaming; single notifying final including `final_answer`.
- `off`: nothing sent; journal still written.

All intermediate bot sends/edits are silent (`disable_notification: true`);
exactly one final message per job notifies. The bot keeps per-job serialized
Telegram operation queues, progressive edit throttle 1s/2s/5s/10s, 429 retry
and rich→plain fallback using upstream primitives. Bot session suppression:
job root/child session IDs from the journal are ignored by interactive
permission/question handlers and background notices (the runner auto-approves
job permissions `once`).

## Safety and validation

- Credentials never appear in the runner/journal; tokens/chat ids/passwords
  are redacted by the shared sanitizer (BotFather tokens, GitHub tokens,
  `sk-…`, `Bearer …`, key/value secrets like `TOKEN`/`SECRET`/`PASSWORD`/
  `API_KEY`/`CHAT_ID`/`authorization`, registered secrets).
- Control characters/ANSI stripped; tool lines include only safe short fields
  and line counts (no file contents, outputs, diffs, prompts or raw provider
  metadata); log tail capped at 3 lines × 160 chars; errors without secrets.
- Bot side must reject path traversal/symlinks escaping allowed project roots,
  validate job-id filename regex and size caps (job JSON 1 MiB, event line
  64 KiB, bounded tail reads), ignore `.tmp*`, validate `notify`, and only
  send to `TELEGRAM_ALLOWED_USER_ID`. Multi-project discovery uses
  `AUTOPILOT_PROJECT_ROOTS` (fallback `PROJECT_FOLDERS_INCLUDE`) and scans
  allowed roots/child projects only.

## Python implementation status (this repository)

Implemented (M2):

- `src/autopilot_lane/job_events.py`: safe formatting/sanitization, CLI
  fallback parser, `JobJournal` append writer (schema/seq/id, locking, resume
  after torn lines, delta splitting, caps, redaction), `read_events`.
- `src/autopilot_lane/local_runner.py`: emits the full journal + `final`
  (including `notify`-independent events, `final_answer`,
  `journal_final_written`/`final_seq`, subagents in report); no Bot API,
  credentials, transport, HTML formatting or notifier remain; orchestration,
  OpenCode server/CLI control, queue, dispatch, locks and owner-confirmed
  `merge` unchanged.
- `src/autopilot_lane/opencode_server.py`: translator records child sessions
  (`session.created.parentID`, task tool `metadata.sessionID`, pending buffer
  for late links, nested depth), labels child events, emits
  `subagent_start`/`subagent_end`, auto-approves child permissions `once`,
  and ignores child errors for root failure.
- `src/autopilot_lane/config.py`: removed `telegram.token_file`/
  `chat_id_file` (legacy keys tolerated/ignored); added fork settings
  (`bot_repo`, `bot_ref`, `job_catchup_minutes`, `merge_confirmation`,
  `merge_timeout_minutes`, `merge_poll_seconds`) and template variables.
- Tests: `tests/test_job_events.py` (journal/config/CLI/no-Telegram regression)
  and updated `tests/test_opencode_server.py` (subagent/translator/runner
  journal integration).

## Remaining fork-side work (M0, M1, M3/M5)

M4 (framework setup/launchd/migration pin) is implemented: `setup-telegram-bot.sh`
installs/builds `telegram.bot_repo@telegram.bot_ref` (default
`gfx73/opencode-telegram-bot@v0.31.0-autopilot.1`) into the per-user install
dir with wrapper/`.installed-ref`/`.prev`, merges the app-home `.env`
preserving unknown keys/state, and the launchd plist points at the wrapper
(see `docs/AUTOPILOT.md` setup/migration/rollback runbooks).

Blocked in this repository — the fork repository does not exist yet and task
mode is forbidden from creating repositories/branches or pushing elsewhere:

1. **M0 — create fork `gfx73/opencode-telegram-bot`** (public MIT fork of
   `grinev/opencode-telegram-bot`), branch `main` from tag `v0.31.0`
   (`3841f74546898cbc2968809b02810dd96f6ccec3`), add `upstream` remote, keep
   CI (build/typecheck/lint/test, Node 22.14/24/26), replace upstream npm
   publish with GitHub Release tarball + sha256, package
   `@gfx73/opencode-telegram-bot`/bin `opencode-telegram-autopilot`, keep app
   home `opencode-telegram-bot`, preserve MIT attribution. Exact commands are
   in `docs/research/01-telegram-bot-consolidation.md` §5 M0. Tag
   `v0.31.0-autopilot.1` when green.
2. **M1 — fork modules/tests**: `src/autopilot/{types,config,job-journal,
   job-store,job-renderer,sanitize}.ts`, `AutopilotJobsStateStore`,
   `JobMonitorService` (fs.watch + 1s reconcile, legacy tolerance, catch-up
   window, final synthesis), modes renderer reusing upstream
   throttle/streaming/render/entity/rate-limit primitives, job session
   registry suppression; Vitest fixtures covering the modes, throttle,
   truncation/redaction, offline/restart/catch-up, path containment,
   subagents, no chat interference. Acceptance against real Python journal
   fixtures generated by this repo's tests.
3. **M3/M5** (later): `/jobs`, `/job`, `/merge` (native owner-confirmed
   inline-button command invoking `scripts/autopilot-local merge` without
   task-mode markers, no raw `gh`), `/ship` forwarding, `/settings` toggle;
   final docs/prompts cleanup. While the fork is absent/not yet released,
   setup still targets the pinned fork ref and fails clearly at clone/tag
   resolution; override `--bot-repo`/`--bot-ref` or roll back to the legacy
   npm bot per `docs/AUTOPILOT.md` (runner journals remain usable offline).
