# Job journal contract (runner ↔ Telegram bot fork)

The local runner writes a durable, sanitized **job journal** under each
project's `dispatch.job_root` (default `.autopilot/jobs/`). All Telegram
transport, credentials, rendering, throttling and message delivery live in the
separate TypeScript fork [`gfx73/opencode-telegram-bot`](https://github.com/gfx73/opencode-telegram-bot),
a fork of [`grinev/opencode-telegram-bot`](https://github.com/grinev/opencode-telegram-bot)
(released tag `v0.31.0-autopilot.3`); the Python runner never reads `TELEGRAM_*`
credentials or calls the Bot API. Research and rationale:
[`docs/research/01-telegram-bot-consolidation.md`](research/01-telegram-bot-consolidation.md)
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

## Implementation status (M0–M5 complete)

- **Fork (M0–M3b, `gfx73/opencode-telegram-bot` PRs #2–#5):** job journal
  reader/renderer per-job monitor and state store, notification modes
  `full`/`compact`/`slim`/`off`, reasoning/tool/subagent rendering using
  upstream primitives, job session suppression; commitment to the V1 contract
  fixtures (PR #3); commands `/jobs`, `/job`, owner-confirmed native `/merge`
  (inline buttons invoking `scripts/autopilot-local merge` without task-mode
  markers, never raw `gh`), `/ship` forwarding, `/settings` job-updates toggle,
  `/status`; i18n across upstream locales and Vitest suites. Release tag
  `v0.31.0-autopilot.3` is published with a source/built tarball + sha256 and
  is the framework's default `telegram.bot_ref`.
- **Python M2 (framework PRs #32/#33):**
  - `src/autopilot_lane/job_events.py`: safe formatting/sanitization, CLI
    fallback parser, `JobJournal` append writer (schema/seq/id, locking,
    resume after torn lines, delta splitting, caps, redaction), `read_events`.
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
  - Tests: `tests/test_job_events.py` (journal/config/CLI/no-Telegram
    regression) and updated `tests/test_opencode_server.py`
    (subagent/translator/runner journal integration).
- **M4 (framework PR #34):** `setup-telegram-bot.sh` installs/builds
  `telegram.bot_repo@telegram.bot_ref` (default
  `gfx73/opencode-telegram-bot@v0.31.0-autopilot.3`) into the per-user install
  dir with wrapper/`.installed-ref`/`.prev`, merges the app-home `.env`
  preserving unknown keys/state, and the launchd plist points at the wrapper
  (`KeepAlive`/`RunAtLoad`); see `docs/AUTOPILOT.md` setup/migration/consumer/
  rollback runbooks.
- **M5:** final docs/prompts/AGENTS/README/config-example cleanup and the
  consumer migration runbook.
- **Owner cutover (2026-12-23):** legacy npm bot stopped; fork installed at
  `~/.local/share/autopilot/opencode-telegram-bot`; app-home `.env` merged
  with `AUTOPILOT_*` keys; launchd label
  `com.autopilot.framework.telegram-bot` running; journal contract verified
  end-to-end with existing jobs/commands. No remaining fork-side milestones.
