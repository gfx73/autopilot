# Research 01 — Consolidating all Telegram functionality into a TypeScript fork

- **Date:** 2026-12-23
- **Task:** issue #18 (research + implementation planning only; no fork/repo/PR/code changes made)
- **Status:** complete; recommendation and implementation plan ready for owner approval
- **Author:** local Autopilot researcher
- **Sources accessed:** 2026-12-23
- **Scope/safety:** source inspection and a temp clone outside the repository; no Telegram
  messages sent; no secret/token/settings files read; no GitHub mutations, forks, issues,
  or PRs created.

## Pinned baseline and environment

| Item | Verified value |
|---|---|
| Upstream repo | `https://github.com/grinev/opencode-telegram-bot` |
| Installed npm package | `@grinev/opencode-telegram-bot@0.31.0` at `/opt/homebrew/lib/node_modules/@grinev/opencode-telegram-bot` |
| Upstream tag used as baseline | `v0.31.0` = `3841f74546898cbc2968809b02810dd96f6ccec3` (tag date 2026-12-16) |
| Latest npm release (verified via `npm view`) | `0.31.0` (published 2026-12-16T17:05:40Z) |
| Upstream `main` at access date | `8425fb7ecbd414d23048380f872bbbb210be744a` (2026-12-22), 2 commits ahead of `v0.31.0` (`feat(bot): add /opencode_update`, `fix(bot): verify OpenCode upgrades…`) |
| Upstream license | MIT, “Copyright (c) 2026 Ruslan Grinev” |
| Local Node / npm | `v26.15.1` / `11.21.3` (satisfies package engines `^22.14.0 \|\| ^23.6.0 \|\| >=24`) |
| Local OpenCode | `v2.2.5` |
| Installed package layout | `dist/` (compiled ESM JS), `LICENSE`, `README.md`, `.env.example`, `node_modules/`; no TypeScript sources shipped |
| Upstream lock dependency notes | `@opencode/client` 2.0.16, `@opencode-ai/sdk` 1.19.6 (package range `^1.18.8`), `grammy` 1.45.1, `better-sqlite3` 13.0.1, `ws` 8.23.3 |

Source links below use the pinned tag `v0.31.0`; paths/line numbers were read from the
temp clone at that commit unless noted. Raw upstream links:
`https://github.com/grinev/opencode-telegram-bot/blob/3841f74546898cbc2968809b02810dd96f6ccec3/<path>`.

## 0. Executive summary and recommendation

**Recommendation: create a separate public fork repository `gfx73/opencode-telegram-bot`
(MIT fork of `grinev/opencode-telegram-bot`) and pin its install in the Autopilot
framework. Do not use a git submodule and do not vendor the Node sources into
`gfx73/autopilot`.**

1. The upstream bot already implements nearly all of the hard Telegram/OpenCode work:
   grammY single-user bot, OpenCode V1/V2 clients and SSE reconnect, session tracking and
   attachment, streaming assistant/reasoning/tool messages with the exact 1s/2s/5s/10s
   progressive throttle, rich HTML/block rendering and 4096-safe chunking/fallback,
   inline permission/question menus, scheduled tasks (`/task`), worktrees, and **subagent
   cards** (including child session tracking and completion/error states). It runs a
   build/test/lint/typecheck suite that passes locally (details in §1.11).
2. What upstream does **not** have is framework-specific behavior: a runner-job journal
   and notification presets (`full`/`compact`/`slim`/`off`), job status/detail commands
   (`/jobs`, `/job`), an owner-confirmed native `/merge`, multi-project Autopilot job
   scanning, and `/ship` handling. Those are additive modules in the fork.
3. All Telegram formatting, streaming, commands, and Bot API work lives in the fork. The
   Python local runner stops touching the Bot API and credentials entirely; it stays the
   owner of git/worktree/PR/locks/queue/merge orchestration and OpenCode headless session
   control, and writes a durable, sanitized **job journal** (`.autopilot/jobs/<id>.json`
   + `<id>.events.jsonl` + `<id>.md`).
4. The bot discovers and tails job journals under configured project roots, renders them
   with the fork’s existing streaming/formatting primitives, persists per-job delivery
   cursors/message IDs in its own app-home state, and therefore works when the bot is
   offline (no Telegram calls from runner) and catches up safely on restart.
5. `/merge` is a native owner-only bot command with an inline confirmation button that
   invokes the already-approved `scripts/autopilot-local merge` (issue #17) in the right
   project repository, deliberately without `AUTOPILOT_TASK_MODE`/`AUTOPILOT_JOB_ID`.
   Natural-language merge requests still flow through the interactive OpenCode agent,
   which runs the same command. Existing `/task` scheduled prompts remain unchanged and
   are explicitly documented as separate from the GitHub `approved+local` queue.

**Why not a submodule / vendored copy:** `docs/HYPOTHESES.md` H-001/H-002 established the
vendored pinned model for the plain-file Python framework because cloud agents must read
it with a single-repo token and hashes must detect drift. The Node bot is a separate
long-running user service with its own npm dependency tree, build step, native addon
(`better-sqlite3`), and upstream release cadence; embedding it in `gfx73/autopilot`
would copy it into every consumer’s `autopilot/` snapshot, bloat lock/tree hashes, create a
nested `.git` (submodule) barrier exactly as H-001 rejects, and force Node build tooling
on consumers that never run Telegram. A separate fork with a **pinned install artifact**
(tag/commit + built app directory, recorded by a stamp file) is the analogous
pinned-artifact approach for a service binary; the framework still pins the fork ref in
`autopilot.config.json`/templates. See §3 for the full comparison and fallback.

---

## 1. Upstream bot map (verified from source at `v0.31.0`)

### 1.1 Repository layout and scripts

- TypeScript 5.x, ESM (`"type": "module"`), Node `>=22.14`/`>=23.6`/`>=24`, npm.
- Main dirs: `src/bot/` (grammY commands, callbacks, menus, handlers, streaming, render,
  messages, middleware, keyboards, events), `src/app/` (bootstrap, managers, services,
  formatters, stores, types), `src/opencode/` (V1/V2 client adapters, process/health,
  events), `src/runtime/` (paths, mode, bootstrap wizard, service manager, container,
  node-version), `src/i18n/` (14 locales), `src/utils/`, `tests/` (mirrors `src/`),
  `scripts/` (release note/prepare helpers), `e2e/`, `.github/workflows/{ci,publish,container-image}.yml`.
- `package.json` scripts (`package.json:17-27`):
  - `npm run build` → `tsc` (outputs `dist/`, strict TS with `noUncheckedIndexedAccess`,
    `exactOptionalPropertyTypes`, `noUnusedLocals/Parameters`)
  - `npm start` → `node dist/index.js`
  - `npm run lint` → `eslint src tests --max-warnings=0`
  - `npm run typecheck` → `tsc -p tsconfig.test.json --noEmit`
  - `npm run test` → `vitest run`
  - `npm run format` → Prettier; `release:*` helpers in `scripts/`.
- CI (`.github/workflows/ci.yml:19-47`) runs `npm ci`, lint, typecheck, build, test on
  Ubuntu with Node 22.14. Upstream `publish.yml` publishes to the upstream npm scope and
  tags releases; the fork must **not** reuse the upstream npm publish workflow/namespace.

### 1.2 Entrypoint, CLI, daemon/service and runtime modes

- `src/cli.ts:14-24` usage:
  `opencode-telegram [start] [--daemon] [--mode installed]`, `status`, `stop`, `config`.
  No command defaults to `start`; `start` foreground by default; `--daemon` only for
  installed runtime (`src/cli.ts:95-157`).
- `src/index.ts` re-exports app/container entry; runtime mode is `sources` or `installed`
  (`src/runtime/mode.ts`); installed mode app home is OS-specific
  (`src/runtime/paths.ts:15-30`):
  macOS `~/Library/Application Support/opencode-telegram-bot`, Linux
  `$XDG_CONFIG_HOME/opencode-telegram-bot` (default `~/.config/opencode-telegram-bot`),
  Windows `%APPDATA%\opencode-telegram-bot`.
- Runtime paths (`src/runtime/paths.ts:44-57`): `.env`, `settings.json` (+ `.bak`),
  `logs/`, `run/`, `local-commands/`. `OPENCODE_TELEGRAM_HOME` overrides app home;
  `OPENCODE_TELEGRAM_RUNTIME_MODE` can force mode.
- Built-in daemon manager (`src/runtime/service/manager.ts`, state file
  `run/bot-service.json` with pid/startedAt/log/mode, `bot-service-*.log`) writes a
  service-child env; `status` only reports `--daemon` instances (our launchd runs
  foreground, hence the existing docs caveat that `status` can say stopped while launchd
  runs it).
- `startBotApp` (`src/app/bootstrap/start-bot-app.ts:131-260`) initializes logger,
  loads settings, warms model catalog, creates `AppContainer`, starts health server,
  loads local commands, creates grammY bot, initializes scheduled task runtime, starts
  OpenCode auto-restart/ready notices, handles startup retries/backoff, signal/exception
  shutdown and settings/log flush.
- Health server (`src/app/services/health-server-service.ts`): loopback HTTP
  `127.0.0.1:$BOT_HEALTH_PORT` (`0`/unset disabled; Docker default 3100) with
  `/health`, `/health/live`, `/health/ready`. **Potential extension point:** loopback
  HTTP already exists, but we recommend file journaling rather than adding an HTTP job
  API (see §4.2).

### 1.3 Configuration, environment and state storage

- `src/config.ts:240-381` loads `.env` via `dotenv` from runtime app home, then reads
  env; process env wins. Required: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_ID`
  (numeric), `OPENCODE_MODEL_PROVIDER`, `OPENCODE_MODEL_ID`. Optional verified keys:
  proxy/API root (`TELEGRAM_PROXY_URL`, `TELEGRAM_API_ROOT`, `TELEGRAM_PROXY_SECRET`,
  `TELEGRAM_FORCE_IPV4`), server (`OPENCODE_SERVER_VERSION`, `OPENCODE_SERVER_MODE`,
  `OPENCODE_API_URL`, `OPENCODE_SERVER_USERNAME`, `OPENCODE_SERVER_PASSWORD`,
  `OPENCODE_BIN_PATH`, `OPENCODE_AUTO_RESTART_ENABLED`, `OPENCODE_MONITOR_INTERVAL_SEC`),
  UI/behavior (`BOT_LOCALE`, limits, `PROJECT_FOLDERS_INCLUDE/EXCLUDE`,
  `PROJECTS_EXCLUDED_PATHS`, `OPEN_BROWSER_ROOTS`, `TASK_LIMIT`,
  `SCHEDULED_TASK_EXECUTION_TIMEOUT_MINUTES`, `SCHEDULED_TASK_DISABLE_NOTIFICATION`,
  `BASH_TOOL_DISPLAY_MAX_LENGTH`, `TRACK_BACKGROUND_SESSIONS`, `MESSAGE_FORMAT_MODE`,
  `MESSAGE_MERGE_WINDOW_MS`, `INITIAL_SETTINGS_PRESET`, file limits/inbox, open roots,
  STT/TTS/doc extractor, `LOG_LEVEL`, `LOG_RETENTION`, `BOT_HEALTH_PORT`). Full table in
  upstream `README.md:263-376`.
- Project-folder filtering (`src/runtime/project-folder-config.ts`,
  `src/app/services/project-folder-filter.ts`): `PROJECT_FOLDERS_INCLUDE/EXCLUDE`
  accept absolute paths or `~`, relative entries throw at startup; exclusions win.
  `projects_root` in our setup already maps to `PROJECT_FOLDERS_INCLUDE`.
- Browser wizard (`src/runtime/bootstrap.ts:48-720`): prompts hidden token/password
  (`askHidden` at line 374), validates missing env (`validateRuntimeEnvValues` line 92),
  writes `.env` atomically preserving existing assignments/custom keys
  (`buildEnvFileContent` line 243), `ensureRuntimeConfigForStart` line 701,
  `runConfigWizardCommand` line 717. Our setup script can keep owning `.env` creation
  (non-interactive) while keeping the same keys.
- **Persistent state:** `settings.json` under app home, atomic temp+rename with
  `settings.json.bak` recovery (`src/app/stores/settings-store.ts:44-155`); stores
  current project/session/agent/model, output mode, thinking content, background
  notifications, response streaming mode, prompt queue mode, scheduled tasks, session
  read/ignore state, todo snapshot, session directory cache. No SQLite database for bot
  state. `better-sqlite3` is used only as a **read-only fallback** to OpenCode’s session
  database for session-directory cache warmup (`src/app/services/session-cache-service.ts:3,
  303-388,470-482`) and requires Node-API v10 (Node guard `src/runtime/node-version.ts:1-45`).
- **Migration implication:** keeping `APP_DIR_NAME = "opencode-telegram-bot"` in the fork
  preserves `.env`, `settings.json`, logs, `run/bot-service.json`, `local-commands/` for
  free. Fork-specific job cursor state should live in a **separate** file (e.g.
  `autopilot-jobs-state.json`) to avoid perturbing upstream settings shape/backup logic.

### 1.4 OpenCode V1/V2 client adapters and server discovery/credentials

- `src/opencode/client.ts:1-114`: `opencodeServerVersion` from
  `OPENCODE_SERVER_VERSION` (`v1` default, `v2`); V1 uses `@opencode-ai/sdk/v2`
  `createOpencodeClient` at `config.opencode.apiUrl`; V2 uses
  `createV2OpencodeClient` with dynamic `baseUrl`/auth headers from
  `getActiveOpencodeServer()`. Basic auth is `username:password` base64; default
  username `opencode`; V2 password required by convention (`opencode service get password`).
- V2 defaults: service mode `http://127.0.0.1:49374`, standalone mode requires explicit
  `OPENCODE_API_URL` (`src/config.ts:93-137`); `OPENCODE_SERVER_MODE` only
  `service`/`standalone`, unknown value refuses startup.
- V2 adapter (`src/opencode/v2/client.ts:229-1017`) wraps `@opencode/client` and maps V2
  API/events into the V1-shaped surface the bot consumes (`global.event`, `event.subscribe`,
  `project/list`, `session.*`, `permission.*`, `question.*`, goal/usage/file/manual
  compaction/command, etc.). Registered V2 server discovery is delegated to
  `Service.discover()` from `@opencode/client` (`findRegisteredV2Server`,
  `src/opencode/v2/client.ts:994-1017`), not a hand-written `service.json` parser; our
  Python runner independently parses `$XDG_STATE_HOME/opencode/service.json` /
  `~/.local/state/opencode/service.json` / legacy `~/.config/opencode/service.json`
  (`src/autopilot_lane/opencode_server.py:128-213`). Both resolve the same registered
  service; keep Python discovery for headless jobs, no need to reimplement it in TS.
- V1/V2 probes (`src/opencode/client.ts:55-110`) check `global/health` (v1) or `api/info`
  (v2), with 5s timeout and 401 → unauthorized; server health used by `/status`, startup
  notices, auto-restart.
- V2 event translation in TS lives in `src/opencode/v2/events.ts:124-852`
  (`createV2EventTranslator`): maps `session.created` (including `parentID`),
  `session.execution.*`, text/reasoning deltas/ended, tool input/called/progress/
  success/failed (including background `task` child session and shell exit), permission
  events, inbox, compaction, goal; produces V1-shaped events (`message.part.updated/delta`,
  `session.idle`, `permission.asked`, etc.).
- Server process control/auto-restart (`src/opencode/process.ts`, `server-health.ts`,
  `local-start.ts`, `ready-lifecycle.ts`, `opencode-update-command.ts`) supports
  `/opencode_start`, `/opencode_stop`, `/opencode_update`. The fork should leave these
  intact.

### 1.5 SSE ingestion, reconnect, event router, background sessions

- `src/opencode/events.ts`:
  - `subscribeToEvents(directory, callback, onReconnect)` line 224 (global stream first,
    legacy project stream fallback for V1), exponential reconnect 1s→15s (`getReconnectDelayMs`
    line 59), 30s SSE idle timeout (`readStreamWithIdleTimeout` line 106; `sseIdleTimeoutMs`
    line 52), `server.connected` reconnect detection and `restarted` flag for V2
    (`getReconnectInfo` line 189), yields to event loop between events, server-target switch
    re-subscription via `onOpencodeServerTargetChange` (lines 216-217). `stopEventListening`
    line 494. Missed events are **not replayed**; consumers reconcile on reconnect.
- `src/bot/services/event-subscription-service.ts`:
  - `createEventSubscriptionService` line 93, `ensureEventSubscription` line 191;
    wires `SummaryAggregator`, `SessionRuntimeState`, background notice delivery,
    `subscribeToEvents`, reconnect restore (`restoreAfterReconnect`, line ~325), pending
    interaction restore, title/session inbox reconciliation, scheduled-task ignore.
  - `SessionTargetPolicy` routes every session to the single chat; foreground is
    `getCurrentSession()?.id`; background notice delivery keyed by session.
- `src/app/services/event-router.ts:68-161` (`createEventRouter`): server heartbeat busy
  reconciliation, session identity read from event, session created/updated cache/title,
  goal changes, background tracker forwarding (serialized tail per session), then
  `summaryAggregator.processEvent(event)` for foreground/non-background-only events.
- Background tracking (`src/app/managers/background-session-manager.ts`): observes
  session created/updated, assistant completion + idle, question/permission asked; ignores
  child sessions and scheduled-task sessions (`shouldIgnoreSession` lines ~206-211); emits
  `assistant_response`/`question_asked`/`permission_asked`/`context_compacted`;
  delivery builds a compact notice with an open keyboard
  (`src/bot/events/background-notice-delivery.ts`). It does **not** stream full
  reasoning/tool cards for background sessions. This matters for job sessions: we either
  add job-session suppression or extend the fork to follow them explicitly.
- `SummaryAggregator` (`src/app/managers/summary-aggregation-manager.ts:420+`) aggregates
  text/reasoning/tool/status events into callbacks (`onPartial`, `onComplete`,
  `onThinking`, `onTool`, `onSubagent`, errors/idle/session boundaries), tracks
  `trackedSessionParents` and child sessions via `session.created.parentID` and task
  metadata (`session.tool.success` metadata.sessionID), and supports background subagent
  cards.
- Scheduled task sessions are registered in ignore list
  (`scheduled-task-session-ignore-service.ts`); scheduler executor rejects pending
  permissions/questions rather than blocking (`scheduled-task-executor-service.ts:279-399`).

### 1.6 Session/chat attachment model

- Single-user by design: `authMiddleware` (`src/bot/middleware/auth.ts:5-38`) allows only
  `TELEGRAM_ALLOWED_USER_ID`; others silently ignored (and their chat commands cleared).
- State: `currentProject` and `currentSession` in `settings.json`
  (`settings-store.ts:167-204`); `AttachManager` (`src/app/managers/attach-manager.ts`)
  tracks attached session id/directory/busy; `attach-service.ts` restores attached session
  and pending interactions after reconnect; `session-service.ts` (77 lines) wraps
  current-session selection/title fetch/clear; `/sessions`, `/recent`, `/messages`,
  `/projects`, `/open`, `/ls`, `/worktree` switch/attach sessions.
- `prompt.ts` (processUserPrompt ~line 172): creates session in current project worktree
  if needed, resolves agent/model/variant, uses `session.promptAsync` (V2 inbox
  `queue`/`steer`) and start-only prompt run; attachments/photos handled.
- `src/bot/handlers/prompt-queue-dispatch.ts` + `prompt-inbox-service.ts` queue/steer
  busy prompts; `max queued prompts` 5 on V1/V2 behavior differs.
- `/detach` keeps the session running unattached; background notices cover replies.
- **Extension implication for jobs:** runner creates its own session in a linked worktree
  (`POST /api/session` in worktree directory) and owns the prompt/auto-permission loop.
  The bot should not treat it as the chat’s foreground session; job journal stream is
  independent and avoids token/prompt interference with interactive chat. If the bot also
  observes the job session globally, suppress duplicate background notices/prompts for
  known job session IDs (registry from job journal).

### 1.7 Streaming pipeline and Telegram rendering

- **Progressive throttle:** `src/bot/streaming/stream-throttle.ts:4-76` exactly matches
  the owner-approved schedule: 1s base, 2s after 1 min, 5s after 5 min, 10s after 15 min
  (`resolveProgressiveThrottleMs` line 15; per-session start map).
- **Response streamer:** `src/bot/streaming/response-streamer.ts:177-669`
  (`ResponseStreamer`): per-session/message state, enqueue latest payload, throttled
  flush, signature dedupe, 429 retry (`getRetryAfterMs`), rich→plain degradation on first
  failure, broken-stream cleanup/delete; final completion with optional draft completion
  and `notifyFirstCompletePart`. Handles multi-part messages and deletes excess old parts.
- **Tool call streamer:** `src/bot/streaming/tool-call-streamer.ts:127-868`
  (`ToolCallStreamer`): per-session serialized Telegram operation queue, one message per
  stream key (`default` or `subagent:<id>`), append/replace/remove prefix lines, pin/freeze
  entries across turn breaks, document boundaries, flush/sendStandalone/editStandalone,
  throttled updates, 4096 splitting.
- **Progress modes:** `CompactProgressStreamer` (`src/bot/streaming/compact-progress-streamer.ts`,
  596 lines: one editable card, background operations, delete-on-finish, finalize) and
  `MinimalProgress` (`minimal-progress.ts`, 223 lines: one static silent `⏳ Working`
  marker removed before reply/end; no edits). Chat `/settings` output mode is
  `full|compact|minimal` (`src/app/types/settings.ts:5-7`), default `full`;
  `responseStreamingMode` is `edit|draft|off` (edit default). This is **chat UI mode**,
  distinct from our per-job `notify` presets.
- **Reasoning/thinking:** `src/bot/messages/thinking-rendering.ts:33-75`
  (`prepareThinkingPayload`): plain text message with Telegram `MessageEntity`
  `expandable_blockquote` (collapsed at final; `blockquote` while streaming), header
  `Thinking`/localized with optional title; chunked to `PLAIN_MAX_PART_CHARS` (3800) with
  fallback text. Upstream uses native entities/rich blocks, **not** HTML
  `<blockquote expandable>` like the Python notifier. `showThinkingContent` defaults true
  (`settings-store.ts:246-251`), setting toggle used in assistant handler line 736.
- **Assistant rendering:** `src/bot/messages/assistant-rendering.ts` builds streaming
  blocks up to last blank line and final parts; rich blocks via
  `src/bot/render/pipeline.ts` (`parseTelegramBlocks`/`renderTelegramParts`),
  `block-parser.ts` (unified/remark GFM), `block-splitter.ts`, `chunker.ts` (rich budget
  32,000 chars/480 blocks/50 media vs plain 3,800 chars/4096 hard limit in
  `render/limits.ts:7-15`), `markdown-normalizer.ts`, `rich-blocks.ts`,
  `markdown-to-telegram-v2.ts` (MarkdownV2 fallback); markdown images/documents/file
  links supported.
- **Sending/fallback:** `src/bot/messages/telegram-text.ts`:
  `sendBotText` line 143 (MarkdownV2/plain fallback), `sendRenderedBotPart` line 161
  (`sendRichMessage` for blocks, plain `sendMessage` with entities for reasoning,
  `allowPlainFallback` → chunk plain text), `editRenderedBotPart` line 250, draft send/
  complete lines 339/364, `editBotText` line 399. `send-with-markdown-fallback.ts:179,238`
  catches Telegram parse/entity URL 400s and retries escaped/raw; `isTelegramBadRequestError`
  line 158. Bot API middleware (`src/bot/index.ts:155-225`) applies retry: safe methods
  `editMessageText`, `editMessageReplyMarkup`, `sendChatAction`, drafts retry 5xx;
  `withTelegramRateLimitRetry` (`src/utils/telegram-rate-limit-retry.ts:215-270`) handles
  429 `retry_after` and transient network/5xx with backoff. Outage notices service
  queues undelivered notices when Telegram unreachable.
- **Notifications/silence:** intermediate streaming parts generally use
  `disable_notification: true` (`assistant-response-handler.ts:400,570`, finalize line 54);
  final message notifies only where `notifyFirstFinalPart` is true (e.g. non-edit response
  without footer, `assistant-response-handler.ts:609`); scheduled task delivery honors
  `SCHEDULED_TASK_DISABLE_NOTIFICATION`; `[SILENT]` marker suppresses scheduled task
  delivery entirely (`scheduled-task-delivery.ts`/executor, README:196-211). New job
  renderer should enforce our stricter rule: all streaming/intermediate silent, exactly
  one final notifying message.
- **Chunking edge:** plain messages capped at 4096 (`TELEGRAM_TEXT_MESSAGE_LIMIT`);
  `PLAIN_MAX_PART_CHARS=3800` leaves room for entities/headers; rich messages use Telegram
  rich blocks limits. Our owner requirement (4096-safe truncation/escaping/sanitization,
  tail-windowed reasoning) is preserved by job renderer applying explicit tail-window/
  truncation before sending, reusing upstream chunker as safety net.

### 1.8 Permissions and questions (inline handling)

- `PermissionManager` (`src/app/managers/permission-manager.ts:27-513`): tracks active
  premium requests, message IDs, equivalent request IDs, in-flight sends, settle outcomes
  (Telegram vs outside), stale/resolved drop reasons; supports multiple inline buttons.
- `QuestionManager` (`src/app/managers/question-manager.ts:22-505`): multi-question polls,
  option selection, custom text answers, multi-select answers, dismissal, in-flight/
  settle synchronization.
- Menus/callbacks: `src/bot/menus/permission-menu.ts` (show/apply/delivery warnings),
  `question-menu.ts` (show/update/next/submit/cancel/settled-outside/not-answered),
  `callbacks/permission-callback-handler.ts` (reply values `once|always|reject`, V2
  reject settles session, optimistic updates/errors), `question-callback-handler.ts`
  (callbacks + text answers). V2 adapter calls `permission.reply` / `session.form.reply`
  (`src/opencode/v2/client.ts:877-989`), mapping request IDs to session IDs.
- Interaction guard (`src/bot/middleware/interaction-guard.ts` + decision module) blocks
  conflicting input while a prompt is active, queues busy prompts, allows commands list;
  `InteractionHandler` (`src/bot/events/handlers/interaction-handler.ts:243`) routes
  `permission.asked`/`question.asked` for root and child sessions (child requests map to
  followed root), replaces active poll, flushes drafts/tool streams first, restores pending
  interactions after reconnect (`attach-service.ts`).
- **For headless runner jobs:** existing Python runner auto-replies `once` to
  `permission.asked` (`opencode_server.py:989-1140`; `run_server_agent`). Keep that
  deterministic auto-approval for jobs (avoid blocking queue/launchd jobs on chat); fork
  must suppress showing duplicate inline job permissions/questions if it sees those job
  session IDs (or skip them in event subscription/background tracker) to avoid races.

### 1.9 Commands / UX (existing)

Central list: `src/bot/commands/definitions.ts:24-70` (single source for
`setMyCommands` + `/help`; server-version-gated `usage`, `reload`, `goal` for V2).
Verified commands from upstream `README.md:142-174` and source:

| Command | Source | Notes |
|---|---|---|
| `/status` | `commands/status-command.ts` | bot/server version, agent/model, project/worktree/branch, session, context; localizes via i18n |
| `/usage` (V2) | `usage-command.ts` | OpenCode Go limits |
| `/new` | `new-command.ts` | new session |
| `/abort` | `abort-command.ts` | abort current / interrupt |
| `/detach` | `detach-command.ts` | detach without stopping |
| `/sessions`, `/recent`, `/messages` | `sessions-command.ts`, `recent-command.ts`, `messages-command.ts` | browse/switch; messages revert/fork |
| `/projects`, `/open`, `/ls` | project/file commands | project switch, folder browser/open, list/download |
| `/worktree` | `worktree-command.ts` | lists/switches existing git worktrees only (no create/merge) |
| `/settings` | `settings-command.ts` + `menus/settings-menu.ts` | output mode, thinking, footer, background notices, connection notices, streaming mode, TTS, prompt queue, diff attachments, delete progress |
| `/rename` | `rename-command.ts` | rename session |
| `/commands`, `/skills`, `/mcps` | catalog commands | custom commands, skills, MCP toggle |
| `/task`, `/tasklist` | `task-command.ts`, `tasklist-command.ts` | scheduled cron/once prompts (stored in `settings.json`, min interval 5 min, timeout env, `[SILENT]` support) |
| `/opencode_start`, `/opencode_stop`, `/opencode_update`, `/reload` (V2) | process/reload commands | local server lifecycle/update/config reload |
| `/goal` (V2) | goal command | session goal entry/pause/continue/delete |
| `/help`, `/start` | help/start commands | help lists commands; start resets project/session |
| local commands | `app/services/local-command-registry.ts` | JSON files in app-home `local-commands/`, 30s shell timeout, collisions skipped |

Unknown slash commands: `src/bot/middleware/unknown-command.ts` replies
`Unknown command`; message router returns early for text starting `/`
(`src/bot/routers/message-router.ts` final text handler). **Important reconciliation
finding:** `/ship ...` is currently a slash command that is *not registered*, so sending
`/ship ...` to the upstream bot would be rejected as unknown and never reach the OpenCode
prompt handler. The fork should register `/ship` (forwards the rest as a normal prompt to
the interactive agent) or document a non-slash intent; see §4.5.

### 1.10 Subagent / child-session handling (upstream already present)

- `V2EventTranslator` tracks child sessions (`session.created` with `parentID`, task tool
  metadata `sessionID`, background calls `endBackgroundCall`), `SummaryAggregator` tracks
  `trackedSessionParents`, follows child sessions for prompts/tool activity, and creates
  `SubagentInfo` cards (`summary-aggregation-manager.ts:146-175,1000-1600+`).
- `src/app/formatters/subagent-formatter.ts:152-195` (`renderSubagentCard(s)`):
  `🧩 <task>`, agent/model lines, activity lines (`✅ completed`, `⏹ interrupted`,
  `❌ error`, current tool compact line, `⚙️ working`), elapsed durations; cards can
  outlive parent turn for background subagents; nested subagents tracked.
- `tool-activity-handler.ts` renders subagent cards into chat and stream keys
  `subagent:<id>`; interaction handler maps child permission/question to root; background
  tracker ignores child sessions (prevents duplicate notices).
- **Our Python runner gap:** `V2EventTranslator._belongs` (`src/autopilot_lane/opencode_server.py:640-644`)
  accepts only events whose `sessionID == root` (or no session ID); child session text/
  reasoning/tool events are dropped. `run_server_agent` only waits for root idle. The job
  journal plan adds child tracking in Python and labeled subagent rendering in the fork.

### 1.11 i18n, logging, tests, local build feasibility

- i18n: 14 locales (`ar,de,en,es,fr,id,it,ja,ko,pl,pt,ru,tr,zh`) under `src/i18n/`;
  `en.ts` defines `I18nKey`/`I18nDictionary = Record<I18nKey,string>` (lines 873-874)
  so every new key must be added to **all** dictionaries; tests enforce placeholder consistency
  (`tests/i18n/placeholders.test.ts`) and callback answer lengths. Plan new keys in all
  14 locales (English text acceptable for non-English locales initially, but all keys and
  placeholders must exist).
- Logging (`src/utils/logger.ts`): levels debug/info/warn/error, `LOG_LEVEL`,
  `LOG_RETENTION` (default 10); sources mode writes per-launch `logs/bot-<ts>_<pid>.log`,
  installed mode daily `logs/bot-YYYY-MM-DD.log`; EPIPE guard; no structured secret
  redaction in logger — fork additions must avoid logging job text/secrets and can add
  targeted redaction for job diagnostics.
- Tests: 237 test files on `v0.31.0` (239 on upstream `main`); Vitest config
  `environment: node`, setup file, v8 coverage; broad coverage of commands, callbacks,
  menus, render pipeline, streaming, event subscription, OpenCode V1/V2, runtime, config,
  i18n; e2e proxy tests; fake Telegram/proxy helpers.
- **Verified local commands/results** (temp clone
  `/private/var/folders/d5/lqx92rfx4tg_dv0f3hgfbdkw0000gn/T/opencode/otb-upstream`,
  disposed outside repo; Node v26.15.1 / npm 11.21.3):

  | Command | Result at `v0.31.0` | Result at upstream `main` (2 commits ahead) |
  |---|---|---|
  | `npm ci --no-audit --no-fund` | exit 0 (~6s, 354 packages) | same |
  | `npm run build` | exit 0 | exit 0 |
  | `npm run typecheck` | exit 0 | exit 0 |
  | `npm run lint` | exit 0 (`--max-warnings=0`) | exit 0 |
  | `npm test -- --reporter=dot` | exit 0: **237 files, 3916 passed, 7 skipped** (~22s) | exit 0: 239 files, 3932 passed, 7 skipped (~22s) |

  Limitations/notes:
  - The default npm cache `~/.npm` is root-owned on this Mac (`EACCES` on `npm ci` /
    `npm view`); we used a temp cache via `npm_config_cache=.../npm-cache`. No user files
    changed. The fork setup script should use an isolated cache or honor user cache.
  - npm 11.21.3 warned that install scripts for native packages (`better-sqlite3`
    node-gyp rebuild, esbuild postinstall, etc.) were “not yet covered by allowScripts”;
    build/tests still passed in this environment. This is an inference about the test
    coverage of the native SQLite fallback, not a production guarantee: production
    setup must verify `better-sqlite3` (and esbuild) load on the installed Node version
    (or approve/run install scripts / use a prebuilt release).
  - `npm run build` writes `dist/` (matches installed package layout). Verified installed
    package reports `@grinev/opencode-telegram-bot 0.31.0` with Node engine range above.

### 1.12 Reusable modules and extension points for the fork

| Need | Upstream module/symbol (path:lines) | Extension approach |
|---|---|---|
| Bot lifecycle/startup | `src/app/bootstrap/start-bot-app.ts:131`; `src/app/bootstrap/app-container.ts:40` | add `AutopilotJobMonitorService` to `AppContainer`, start after `createBot`/event subscription, flush/stop on shutdown |
| Commands | `src/bot/commands/definitions.ts:24`; `src/bot/routers/command-router.ts:80` | add `/jobs`, `/job`, `/merge`, `/ship` definitions + handlers; callback router prefix `autopilot:` |
| Config/env | `src/config.ts:240-381`; `src/runtime/bootstrap.ts:92`; `.env.example` | add `autopilot` config block read from `AUTOPILOT_*` env; keep integration disabled when no roots config; optional wizard validation |
| Project discovery/paths | `project-service.ts`, `project-folder-filter.ts`, `worktree-service.ts:167-302` | reuse allowed-root checks, `getGitWorktreeDisplayContext`/`mainProjectPath`, `resolveProjectName`; add job-root scanner |
| Job rendering/streaming | `render/*`, `streaming/stream-throttle.ts`, `ResponseStreamer`, `ToolCallStreamer`, `thinking-rendering.ts`, `telegram-text.ts`, `send-with-markdown-fallback.ts`, `telegram-rate-limit-retry.ts` | build `job-renderer.ts` on these primitives; job modes are feature flags, independent of chat output mode |
| Telegram transport | grammY bot + `src/bot/index.ts:155-225` middleware | `bot.api` inside monitor; no new transport code |
| OpenCode live events | `SummaryAggregator`/`event-router`/`event-subscription-service` | avoid duplicating for jobs (journal gives normalized events); reuse patterns for subagents; suppress job sessions in background tracker/interaction handling |
| Subagent cards | `subagent-formatter.ts`, `summary-aggregation-manager.ts`, `tool-call-streamer.ts` stream keys | job journal has subagent events; job renderer can reuse `formatCompactToolInfo`/subagent card strings or prefix blocks |
| Worktree/project context for merge | `worktree-service.ts`, `project-service.ts` | resolve current/main project, then spawn `scripts/autopilot-local merge` |
| Settings UI | `settings-store.ts`, `menus/settings-menu.ts`, callbacks | add `showAutopilotJobUpdates` toggle; job-specific env config stays in `.env` |
| Auth | `src/bot/middleware/auth.ts:5` | applies to commands/callbacks automatically; still validate merge target/project args |
| i18n | `src/i18n/*.ts` | add keys to all 14 dictionaries + placeholder tests |
| Tests | `tests/...` mirroring src, `tests/helpers/*` | add `tests/autopilot/*` Vitest suites and fixtures |

### 1.13 Upstream gaps relative to owner requirements

1. No runner job concept, journal reader, job commands, or job notification presets
   (`full/compact/slim/off` are our presets; upstream chat output mode is
   `full/compact/minimal` plus streaming mode `edit/draft/off`).
2. Upstream streams live session events only for the followed foreground session; background
   sessions get compact notices only. Runner jobs are independent headless sessions.
3. No `/jobs`, `/job`, `/merge`, `/ship` (and `/ship` currently fails unknown-command).
4. No multi-project Autopilot job discovery or job delivery state; `PROJECT_FOLDERS_INCLUDE`
   exists for projects.
5. Upstream reasoning uses native `expandable_blockquote` entity; our existing behavior
   used HTML `<blockquote expandable>`; the unified fork should implement the owner’s
   tail-windowed expandable reasoning with native entity (or plain fallback) via new job
   renderer.
6. No job auto-permission suppression: runner auto-approves `once`; fork must ignore job
   sessions for interactive prompts/background notices to prevent duplicate/racy UI.
7. No native merge command; upstream `/worktree` only lists/switches worktrees.
8. Upstream `/task` scheduled prompts and our framework GitHub issue queue are separate
   systems; no integration needed, only documentation against double scheduling.

---

## 2. Python Telegram implementation inventory (our repo, current branch)

All line numbers are current framework source (`src/autopilot_lane/...`, `tests/...`).

### 2.1 Files and sizes

| File | Lines | Telegram role and classification |
|---|---|---|
| `src/autopilot_lane/notifications.py` | 1692 | **Mostly duplicate + owner-specific streaming.** Constants/modes/throttle (duplicate of upstream chat-stream logic); sanitization (port/keep for journal safety); HTML reasoning, tool grouping, progress/final/phase formatting (duplicate/Telegram-specific → remove); credential resolution + HTTP Bot API transport (duplicate/remove); safe tool formatting + `AgentOutputParser` (needed for job report/journal/CLI fallback → keep in slim module); `SerializedOperationQueue` + `JobNotifier` (move logic to TS fork/remove) |
| `src/autopilot_lane/opencode_server.py` | 1254 | **Keep core stdlib OpenCode client + slim translator.** Discovery/HTTP/SSE/permission auto-approve needed for headless Python runner; `V2EventTranslator` outputs safe events consumed by notifier/report → repurpose to job journal events + child-session tracking; no Bot API import |
| `src/autopilot_lane/local_runner.py` | 3294 | **Keep orchestration; strip Telegram delivery.** Uses `JobNotifier`, transport, credentials, event formatting; job JSON/events/report writing needed → extended journal writer; merge (#17), queue, worktree, dispatch all stay |
| `src/autopilot_lane/config.py` | 409 | Telegram defaults/validation/template variables; remove token/chat paths + notifier imports; add fork/job/merge config vars |
| `templates/scripts/setup-telegram-bot.sh` | 123 | Writes upstream bot `.env` from private files + launchd; rewrite for fork install/build + extra `AUTOPILOT_*` env, preserve existing `.env`/state |
| `templates/launchd/telegram-bot.plist.template` | 34 | Hardcodes `/opt/homebrew/bin/opencode-telegram start`; point to fork wrapper under home install dir |
| `templates/scripts/install-launchd.sh` | 75 | Checks app-home `.env`, installs plist; update for new wrapper path/copy; keep labels |
| `templates/scripts/uninstall-launchd.sh` | 14 | Unchanged semantics |
| `tests/test_notifications.py` | 1530, 44 tests | **Split/delete/rewrite** (see §4.7) |
| `tests/test_opencode_server.py` | 1407, 29 tests | Keep client/translator/server tests; rewrite notifier integration into journal assertions; add child-session tests |
| `tests/test_local_runner.py` | 1457, 69 tests | Mostly unchanged; update notify/job evidence |
| `tests/test_sync.py` | 817, 23 tests | Update expected generated files/template vars/config validation; add fork pin vars |
| `tests/test_telegram_setup.py` | 96, 4 tests | Rewrite for new setup script (fork install, merge `.env`, no secret echo, Node check) |
| Docs | many | `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`, `README.md`, `AGENTS.md`, `agents/autopilot.md` prompt source lines 129-152, config example; update |

Total current Python Telegram/streaming surface is large (~4,400 source lines
including runner/open server coupling; `notifications.py` alone 1,692 lines and
`tests/test_notifications.py` 1,530 lines). Upstream bot provides the same transport/
render/stream machinery plus much more in TypeScript with 3,916 passing tests.

### 2.2 Classification of current behavior

**(a) Pure duplicate of upstream bot capabilities (delete from Python, keep/use TS):**

- HTTP Bot API `sendMessage`/`editMessageText` with 429 retry
  (`notifications.py:515-659`), credentials resolution from env/private files
  (`471-509`), token/chat redaction only exists to protect this transport.
- Progressive edit throttle 1s/2s/5s/10s (`notifications.py:57-62,114-128`) — exact same
  schedule already in `src/bot/streaming/stream-throttle.ts`.
- Streaming block lifecycle, serialized per-job operation queue, tool grouping
  (`notifications.py:966-1692`) — upstream `ResponseStreamer`/`ToolCallStreamer`/
  `ToolBatch`/`SessionRuntimeState`.
- Telegram HTML reasoning blockquote, final/progress/phase message layouts
  (`226-417`), truncation/escaping/windowing (keep only safety rules in shared job
  renderer).
- Telegram credentials paths/env resolution (`471-509`) — bot owns `.env`; runner must
  not read tokens.
- Event formatting/translation duplication between Python and upstream TS for text/
  reasoning/tool/step/idle; Python keeps only headless control/normalized journal output.
- Inline permissions/questions in interactive chat already upstream; job headless
  auto-approve remains Python runner control.

**(b) Owner-approved / framework-specific behavior to port to TS fork:**

1. `--notify` modes `full` (default), `compact`, `slim`, `off` as job presets
   (`notifications.py:45-46,97-111`; `local_runner.py` CLI `--notify` lines 3080-3107,
   config/env resolution 358-374, detached job persistence 2663-2722).
2. Live reasoning + assistant text blocks edited in place with progressive throttle
   (same schedule; final flush on block end; one active block per job).
3. Compact grouped tool lines from safe metadata only: `📖 read`, `✏️ edit (+N -M)`,
   `📝 write (+N lines)`, `🖥 shell: <cmd>`, `🔎 grep <pattern> <path>`,
   `🤖 task: <description>`, safe fallback `🔧 <tool> <target>`, no contents/outputs/
   diffs/prompts (`notifications.py:664-853`).
4. Expandable reasoning quote (owner formatting requirement; adapt to Telegram native
   `expandable_blockquote` entity like upstream, with tail-window under 4096; see §4.3).
5. All intermediate sends/edits silent (`disable_notification: true`), exactly one
   notifying final result per job (`notifications.py:1081-1167,1640-1692`).
6. Per-job serialized event queue (`notifications.py:966-986`) → fork job monitor.
7. 4096-safe truncation/escaped/sanitized messages and redaction (owner safety; port
   patterns to TS sanitizer + keep Python journal sanitization).
8. Final status/PR link/error/log tail; slim final includes agent final answer
   (`notifications.py:376-417,1640-1692`; runner final assembly around 2570-2628).
9. Job artifacts/state: `.autopilot/jobs/<id>.json`, `.events.jsonl`, `<id>.md`,
   `session_id`, report, phase timeline, tool/test/changed-file summary
   (`local_runner.py:901-1248,2609-2645`; `_write_job_report` 1105-1246).
10. Queue/launchd/dispatch/job integration (`local_runner.py:2663-2945`, queue/merge/
    dispatch methods) — remains Python; emits jobs; no Telegram calls.
11. Subagent/child-session logs (currently dropped by root filter,
    `opencode_server.py:640-644`; add tracking/events and labels/completion/error).
12. Owner-confirmed PR merge (interactive wording or `/merge`) via existing
    `LocalRunner.merge` (`local_runner.py:709-828`) and `scripts/autopilot-local merge`.
13. Multi-project `projects_root` / allowed project roots (`config.py:87-95`,
    `setup-telegram-bot.sh:85-91`), job scanning across projects, project labels routing.
14. Install/setup/launchd/docs/config keys (`setup-telegram-bot.sh`, plist, config
    template vars, docs).
15. `/ship` intent handling reconciliation (see §4.5).

### 2.3 Exact Python cleanup targets (summary; detailed plan §4.7)

- **Remove/replace module:** `notifications.py` split into `job_events.py` (or
  `text.py` + `job_events.py`) containing only:
  `NOTIFY_MODES`, `DEFAULT_NOTIFY_MODE`, `normalize_notify_mode`, `sanitize_text`,
  `short_title`, `format_elapsed`, `phase_label`, `phase_emoji`, `format_tool_info`,
  `safe_tool_action`, `safe_log_tail`, `AgentOutputParser` (producing normalized journal
  events, not Telegram messages), constants for field limits. Delete
  `HttpTelegramTransport`, `resolve_telegram_credentials`, `TelegramCredentials`,
  `SerializedOperationQueue`, `JobNotifier`, `ProgressState`, `format_progress_message`,
  `format_phase_message`, `format_final_message`, `format_reasoning_html`,
  `format_tool_group`, `edit_throttle_seconds`/throttle schedule (moves to bot; unless
  kept solely for journal report timing? no), token/secret path helpers, file secret
  readers. Update all imports (`config.py:22-28`, `local_runner.py:46-60`,
  `opencode_server.py:37-41`, `tests/*`).
- **`opencode_server.py`:** no Telegram import after split; rename/reshape
  `V2EventTranslator` (or add `JobEventTranslator`) to emit journal-ready events with
  seq/kind and child-session data; keep `permission` auto-approve handling in
  `run_server_agent`; add `on_journal_event`/`on_final` callback or return events;
  `run_server_agent` no `notifier` (never had); `_belongs` replaced by root/child session
  membership; record child session map from `session.created` / task metadata; keep
  secret redaction in events/logs.
- **`local_runner.py`:** remove `telegram_transport` constructor arg/field (or keep
  deprecated ignored? prefer remove + update tests), `_build_notifier` (857-900),
  notifier params through `_run_agent_server`/`_run_agent_cli`/`_run_worktree`/
  `_handle_*` (1614-1880, 2298+), `_notify_phase` Telegram branch (1007-1032),
  `_mark_job_failed` Telegram final (1049-1103), finally-block notifier finish
  (2570-2600), dispatch issue Telegram final (2842-2851), `safe_log_tail` usage, config
  token file fields; add `_JobJournal` writer + seq; emit events from server/CLI event
  handlers; persist `final_answer`; replace `notify_finalized` with
  `journal_final_written` (or reuse status); keep `--notify` CLI choices/default and job
  JSON `notify` field; `job` CLI output keeps phase/elapsed/notify/session/report/events,
  no Telegram mention; import sanitization/format helpers from new module.
  `merge()` (709-828) untouched semantically; ensure docs/bot call it.
- **`config.py`:** remove imports/defaults/validation for `token_file`/`chat_id_file`;
  import mode constants from new module; keep `telegram.projects_root`, `locale`,
  `task_limit`, `scheduled_timeout_minutes`, `notifications`, `heartbeat_seconds`; add
  `bot_repo`, `bot_ref`, `job_catchup_minutes`, `merge_confirmation`,
  `merge_timeout_minutes`, `merge_poll_seconds`; add template vars
  `TELEGRAM_BOT_REPO`, `TELEGRAM_BOT_REF`, `TELEGRAM_HEARTBEAT_SECONDS`,
  `TELEGRAM_JOB_CATCHUP_MINUTES`, `TELEGRAM_MERGE_*`. Old consumer configs with
  `token_file`/`chat_id_file` keys must still load (unknown keys currently tolerated by
  deep merge) but those keys are ignored; document deprecation.
- **Tests:** split/delete `test_notifications.py`; keep/adapt `SanitizeAndFormatTests`
  for remaining `job_events` helpers; delete `CredentialsAndTransportTests` and
  `JobNotifierTests` (replace with Vitest fork tests + new Python journal writer tests);
  convert `RunnerNotificationIntegrationTests` to assert journal JSONL/seq/final/no
  network rather than `RecordingTransport`; update `test_opencode_server.py`
  translator expectations/child sessions/run_server; update
  `test_telegram_setup.py`; update `test_sync.py` expected vars/config; add
  `test_job_journal.py` for schema/seq/atomic/redaction/report compat and no Bot API
  imports/network.
- **Docs/config examples:** update `docs/AUTOPILOT.md` (Telegram sections replaced with
  new setup + job contract/modes/commands), `docs/FRAMEWORK.md` (layout/tests/runner
  integration), `README.md`, `AGENTS.md` local lane rules (merge/setup/notification
  wording), `agents/autopilot.md` (lines ~129-152), config example in
  `docs/FRAMEWORK.md`; don't touch `docs/VISION.md`/`docs/ROADMAP.md`; add new
  `docs/HYPOTHESES.md` H-006 and `docs/JOURNAL.md` entry; this report stays in
  `docs/research/`.

---

## 3. Repository and distribution options

### 3.1 Options compared

| Criterion | A. Separate fork repo `gfx73/opencode-telegram-bot` (recommended) | B. Submodule inside `gfx73/autopilot` | C. Vendoring source / npm patch / upstream PRs |
|---|---|---|---|
| Upstream reuse / sync | `upstream` remote + merges/rebase; additive modules minimize conflicts; tags per upstream release | Same git complexity plus nested `.git` | Patch-package/patches break on every upstream update; pure upstream PRs can't carry framework-specific features |
| H-001/H-002 precedent | Pinned **artifact** (tag/commit/built app dir + stamp) analogous to pinned framework, without putting Node source in consumer snapshots | **Contradicts H-001**: submodule auth/checkout issues for cloud agents and nested git; H-002 lock portability unaffected but tree hash bloats if embedded | Vendoring sources inside `autopilot/` bloats every consumer snapshot/lock hash (every JS/TS file hashed), forces Node build in projects that don't use Telegram; npm patch fragile |
| Consumer `autopilot update`/sync | Framework only ships setup/launchd templates + pin config; no Node source copied; `check` stays small | Submodule pointer in framework would need consumer submodule init; updates sync complexity | Vendored Node tree changes every fork commit; huge update PRs; lock tree hash churn |
| Cloud agents/offline | Cloud lane never needs bot; fork public readable; no tokens | Cloud agents can't init submodule with single-repo token (H-001) | Cloud agents would inspect Node sources needlessly |
| Runtime/launchd | Installed once per Mac outside projects at pinned dir + wrapper; launchd points to wrapper; works for all projects | Consumer checkout path varies; worktrees/cleanup can disturb nested repo | Project-local Node modules per consumer; duplicate installs, disk/build cost |
| Multi-project | One bot instance scans configured roots / projects; shared app-home/settings/state | Same if installed separately, submodule adds nothing | Same but install path tied to one project |
| Tests/CI | Fork gets upstream 3.9k Vitest suite in its own repo; framework tests check setup/sync only | Framework CI would need Node toolchain for submodule; nested CI complexity | Node tests/build either run in framework CI or skipped |
| Secrets/state | Keep app home `opencode-telegram-bot`, `.env`/`settings.json` preserved; no Node secrets in framework repo | Same | Same; patch files in framework public repo must stay secret-free |
| Maintenance | Two repos; bump one config pin + tag; straightforward rollback to upstream npm | Submodule pointer bumps + consumer git handling | Low initial cost, high long-term drift/merge burden; upstream won't accept Autopilot-specific `/merge`/job journal |
| Release/pinning | Releases/tags/artifacts in fork; framework pins `telegram.bot_repo`/`bot_ref` (default `gfx73/opencode-telegram-bot@<tag>`), setup stamp `installed-ref` | Pin commit in submodule | Pin framework version; patches versioned with it |
| Rollback | Stop fork launchd, start upstream npm binary/old plist; `.env` extra keys ignored by upstream; `settings.json` backup | Worse (submodule rollback + delete) | Revert framework version/patches; apply/revert patch-package |

### 3.2 Recommendation details (Option A)

- **Repo:** public fork `gfx73/opencode-telegram-bot` (GitHub fork of
  `grinev/opencode-telegram-bot`, or independent public repo with `upstream` remote; a
  real GitHub fork gives upstream PR network/visibility). Public is safe: bot source has
  no secrets; keeps clone/install unauthenticated on the Mac and inspectable; matches
  public framework model. (If owner prefers private, setup can use `gh repo clone` /
  authenticated git; no design change.)
- **License/attribution:** preserve upstream `LICENSE` MIT copyright Ruslan Grinev; add a
  `NOTICE` or README “Fork” section stating derived from
  `grinev/opencode-telegram-bot@v0.31.0`, MIT, modifications by the owner; package
  `license: MIT`, repository URL pointing to fork, author/credits retained.
- **Base:** branch `main` from tag `v0.31.0` (`3841f745...`) for parity with installed
  bot, then `git remote add upstream https://github.com/grinev/opencode-telegram-bot.git`
  and merge upstream `main` (2 commits, adds `/opencode_update`) as a reviewed first sync
  PR or immediately. Keep our changes additive (`src/autopilot/**`, new commands/config
  hooks, i18n keys) to minimize future merge conflicts; mark hook lines with comments.
- **Package/bin naming:** package `@gfx73/opencode-telegram-bot` (or npm scope owner’s)
  and bin `opencode-telegram-autopilot` to avoid clobbering the existing global
  `@grinev` package; keep `APP_DIR_NAME = "opencode-telegram-bot"` in
  `src/runtime/paths.ts` so app home `.env`/`settings.json`/logs remain identical.
  Optionally add a small wrapper bin `opencode-telegram` inside the fork install dir only
  (not global).
- **Versioning/tags:** tag fork releases `v0.31.0-autopilot.1`,
  `v0.31.0-autopilot.2`, then `v0.31.x-autopilot.1` after upstream sync; package version
  same string (valid semver prerelease). Framework default pin
  `telegram.bot_ref: "v0.31.0-autopilot.1"` and `telegram.bot_repo:
  "gfx73/opencode-telegram-bot"`; setup resolves tag to commit, records resolved commit +
  tag in install stamp (and optional SHA256 of `dist/cli.js`/tarball for integrity).
- **Release/CI:** keep upstream CI (lint/typecheck/build/test on Node 22.14; optionally add
  Node 24/26 matrix), replace upstream npm publish workflow with GitHub Release workflow
  that attaches a source/built tarball + `sha256sum` (and optionally publishes only under
  `@gfx73` if owner wants; not required for local install). Tick version/tag via release
  script or manual owner; framework setup script installs pinned tag and builds locally or
  downloads release tarball with checksum. For simplicity and offline resilience:
  `git clone --depth 1 --branch <ref>` + `npm ci` + `npm run build`; optionally support
  release tarball later. Setup stamp `installed-ref` makes re-run idempotent and avoids
  rebuilding unchanged ref.
- **Upstream sync cadence:** on upstream release (or monthly): `git fetch upstream --tags`,
  create sync branch, `git merge upstream/main` (or rebase our additive commits), resolve
  hooks, run full checks, tag new fork version, bump framework pin in a PR. Automated
  dependency/upstream check can be a fork issue/reminder, not auto-merge.
- **Fallback:** if a fork repo cannot be created/maintained, fallback is a **private local
  fork install artifact**: clone upstream + apply our patch series/modules from a tarball
  stored under `~/.local/share/autopilot/` (or a private fork repo), pinned by commit and
  checksum; do **not** fall back to submodule or in-framework vendoring. If fork sync
  stalls, owner can roll back to upstream npm bot and keep Python runner job files (journal
  would not be delivered to Telegram; runner has no Telegram dependency). Another fallback
  for minimal scope is upstream PRs for generic pieces (e.g., none of our framework job
  modes are generic), but not the primary plan.

---

## 4. Unified architecture design

### 4.1 Single source of truth and boundaries

```text
Owner / Telegram chat
        │
        ▼
TypeScript bot fork (gfx73/opencode-telegram-bot)
  ├─ interactive OpenCode chat (existing upstream pipeline)
  ├─ job monitor: scans .autopilot/jobs/*.json + *.events.jsonl under allowed projects
  ├─ job renderer: full/compact/slim/off using fork render/streaming primitives
  ├─ /jobs, /job, /merge, /ship  (new commands)
  ├─ merge runner: spawns scripts/autopilot-local merge in project (owner-only)
  └─ all Telegram Bot API sends/edits/rate limiting/formatting/credentials
        ▲
        │ durable files (no network IPC)
Python local runner (src/autopilot_lane)
  ├─ git/worktree/branch/PR/issues/queue/locks/merge implementation
  ├─ OpenCode v2 server client (session create/prompt/SSE/interrupt/permission once)
  │   + CLI fallback; headless job execution
  ├─ writes .autopilot/jobs/<id>.json (atomic), <id>.events.jsonl (append-only safe events),
  │   <id>.md report, logs (sanitized/redacted)
  └─ NO Telegram credentials, NO Bot API calls, NO Telegram formatting/streaming
```

**What remains in Python and why:**

- Process-level runner concerns with existing broad offline tests and stdlib-only
  contract: lock, git fetch/worktree/branch/base resolution (#16), commit/push/draft PR
  via `gh`, issue claim/labels/queue, detached job lifecycle, report generation, merge
  command (#17). Keeping these avoids a risky rewrite and leaves the cloud/local lanes
  unchanged.
- OpenCode headless execution: Python must create sessions in the active worktree, send
  prompts, stream control events to auto-approve `permission.asked` (`once`), enforce
  timeouts/interrupts, use CLI fallback when server unavailable (`opencode_server.py` +
  `AgentOutputParser`). This is protocol control, not Telegram; `V2EventTranslator` is
  slimmed to normalized safe job events (no HTML/throttle/Telegram concepts).
- Job artifacts/journal/report were already Python and are needed for CLI `job`,
  launchd/queue/offline operation; extending them is lower risk than moving job
  orchestration into the bot (bot may be stopped; jobs must run independently).

**What moves fully to TypeScript (fork):** credentials resolution (`.env`/allowed user),
all Bot API transport/retry/edit/delete/rate-limit handling, markdown/rich/entity rendering,
reasoning quotes, tool line grouping, mode presets (`full/compact/slim/off`), message
scheduling/throttle/heartbeat, final status/PR/error message layout, Telegram commands
(`/jobs`, `/job`, `/merge`, `/ship`, existing commands), inline confirmation buttons,
multi-project job routing/state, `/settings` toggle, i18n. Python no longer reads
`telegram-bot-token`, `telegram-user-id`, or `TELEGRAM_*` env; setup script writes them
only into the bot app-home `.env` (mode 600).

### 4.2 Runner-job ↔ bot contract

Option comparison (per task prompt):

| Option | Pros | Cons | Verdict |
|---|---|---|---|
| **A. File journal** — bot watches/tails `<project>/.autopilot/jobs/<id>.json`, `<id>.events.jsonl`, `<id>.md` under configured project roots | Durable/offline; no server/port/auth; works when bot restarts or absent; covers CLI/launchd/queue/detached/foreground jobs equally; easy tests with fixtures; existing job files already present; one-way data avoids runner knowing bot | Polling latency (mitigated `fs.watch` + 1s reconcile); filesystem validation/security needed; event volume/line caps; no synchronous ack | **Recommended** |
| B. Local IPC (Unix socket / loopback HTTP / stdio / CLI `notify`) | Low latency; bidirectional ack/progress commands | Bot must be running or runner needs retry queue; auth/token/discovery/port lifecycle; still needs durable fallback → doubles mechanism; more attack surface | Reject as primary; can add optional wake signal later |
| C. Bot spawns/tracks `scripts/autopilot-local dispatch --detach` | Natural for bot-initiated `/ship`; bot knows job id/session immediately | Cannot cover terminal/launchd/queue jobs; duplicates scheduling control/lock logic; bot needs framework project resolution; still needs file state for restarts | Optional convenience only, not contract |
| D. Bot attaches to runner’s OpenCode session via v2 global SSE | Reuses upstream event pipeline/subagent cards; live chat-like rendering | Runner still needs minimal SSE control; bot must discover session IDs and filter; misses CLI fallback and job lifecycle/PR/report; risks duplicate permission prompts/background notices; bot offline loses live stream and needs replay anyway | Complementary only; journal is canonical |

**Recommended mechanism: durable file journal (A)** with normalized safe events; bot
does rendering. The runner writes all events regardless of bot presence or `notify: off`
(job logs/reports still useful), and the bot consumes/derives messages respecting `notify`.
No runner-to-bot network calls, no tokens in runner, no Bot API in Python.

#### 4.2.1 File locations and ownership

- Per project: `<project_root>/.autopilot/jobs/` (config `dispatch.job_root`, default
  `.autopilot/jobs`):
  - `<job_id>.json` — existing status/lifecycle snapshot, atomic temp+rename
    (`_write_job` already does this, `local_runner.py:2860-2865`); extend fields.
  - `<job_id>.events.jsonl` — append-only event journal; single writer (job process;
    detach parent only writes initial queued/spawn-failure events before/without child),
    one JSON object per line, newline-terminated, UTF-8, sanitized/redacted. Use
    `O_APPEND`/flock optional; each line <64 KiB; strip/refuse non-JSON; newline inside
    strings escaped by JSON serializer.
  - `<job_id>.md` — existing local report (bot only shows path text, never auto-uploads).
  - `<job_id>.log` + run logs — local only, not sent to bot except sanitized final
    `log_lines` (max 3 lines, 160 chars).
- Bot state (never in project repos): `autopilot-jobs-state.json` under runtime app home
  (`~/.config/opencode`-style app home, macOS `~/Library/Application Support/opencode-telegram-bot/`),
  mode 600, atomic write + `.bak`, separate from upstream `settings.json`; prune entries
  older than 14 days. Contains per `(canonical_project_path, job_id)`:
  ```json
  {
    "schema": 1,
    "jobs": {
      "/Users/me/opencode/game-trader|20261223-120000-fix": {
        "lastSeq": 42,
        "eventOffset": 18342,
        "messageIds": { "text:m1:0": 1234, "reasoning:m1:0": 1235, "tools": 1236 },
        "sentHashes": { "text:m1:0": "sha256:..." },
        "finalDelivered": false,
        "finalMessageId": null,
        "synthesizedFinal": false,
        "inflight": false,
        "createdTs": 1766480000,
        "updatedTs": 1766480100,
        "notify": "full"
      }
    }
  }
  ```
- Runner writes `schema: 1` in job JSON and events; bot tolerates legacy job files
  without `schema`/seq (derive seq by line order, final from terminal job JSON) so mixed
  versions during migration don't break.

#### 4.2.2 Job JSON extensions

Keep all existing fields (`_detach_worktree` 2679-2692, `_run_worktree` final updates
2614-2628, `_mark_job_failed` 1069-1084) and add/change:

| Field | Type | Meaning |
|---|---|---|
| `schema` | int | `1` for journal protocol |
| `job_id` | string | existing regex-safe id (`^[A-Za-z0-9][A-Za-z0-9._-]*$`, no `..`) |
| `repo` | string | canonical absolute project root (bot validates containment) |
| `kind` | string | `worktree` (future queue/issue creation may add) |
| `status` | string | `queued\|running\|changed\|noop\|blocked\|failed\|timeout\|dry-run\|detached\|...` (existing) |
| `phase` | string | existing phase labels (`queued`, `worktree_created`, `agent_running`, `agent_finished`, `pr_opened`, `noop`, `blocked`, `failed`, `timeout`, `dry_run`, `issue_created`) |
| `notify` | string | `full\|compact\|slim\|off`; validated; persisted from CLI/config |
| `created_at`/`created_ts`/`started_at`/`finished_at`/`updated_at`/`elapsed_seconds` | existing | timing |
| `session_id` | string | OpenCode root session id (existing) |
| `final_answer` | string? | sanitized final assistant text (new; replaces notifier `_final_text`; capped/redacted; needed for `slim`) |
| `branch`, `worktree`, `url`, `message`, `issue_number`, `base_ref` | existing/optional | final/PR/issue info |
| `report` | string | `<id>.md` path (existing; bot shows text path only, validates under project) |
| `events_file` | string | keep existing absolute path for CLI/report; bot computes sibling path from job file and ignores untrusted value |
| `log`, `run_log` | string | local paths, not streamed raw |
| `journal_final_written` | bool | replaces `notify_finalized`; true once final event appended (idempotency, `_mark_job_failed` guard) |
| `final_seq` | int? | seq of final event |

Remove `notify_finalized` semantics (runner cannot know Telegram delivery); during
migration accept/ignore if present. Job JSON remains useful to CLI `job` and reports.

#### 4.2.3 Event schema (`.events.jsonl`)

Common envelope on every line (backwards-compatible fields kept):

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
  "data": { ... }
}
```

Existing phase events can keep top-level `phase`, `status`, `elapsed_seconds`,
`detail`, `action`, `url` (current code writes those) plus `kind: "phase"`, `schema`,
`seq`, `id`; bot treats a legacy line with `phase` and no `kind` as `kind:"phase"`.
`seq` is monotonic per job starting 1 (journal writer initializes from last complete line
when resuming), `id` is `${job_id}:${seq}` (stable; bot dedupes by seq/id). Each event line
≤64 KiB; text deltas larger are split into multiple delta events by runner; snapshot/end
texts bounded to e.g. 32 KiB tail (bot also bounds).

Event kinds and `data`:

| `kind` | `data` fields | Notes |
|---|---|---|
| `phase` | `phase`, `status?`, `elapsed_seconds?`, `action?`, `detail?`, `url?` | existing lifecycle; bot updates state/still working; phases never produce intermediate Telegram messages (unless final event) |
| `block_start` | `block_kind: "text"\|"reasoning"`, `block_id`, `message_id?`, `part_id?`, `session_id` (root or child), `subagent_id?` | one active block per stream; block id unique per job/session |
| `block_delta` | `block_kind`, `block_id`, `delta`, `session_id`, `subagent_id?` | sanitized/redacted delta; bot appends |
| `block_snapshot` | `block_kind`, `block_id`, `text` (full replacement), `session_id`, `subagent_id?` | for V1 snapshots / dedupe |
| `block_end` | `block_kind`, `block_id`, `text` (final content), `session_id`, `subagent_id?` | flush final content |
| `tool` | `call_id`, `session_id`, `subagent_id?`, `line` (compact safe line), `action`, `state: "running\|completed\|error"`, `step?` | tool line from safe formatter only (no outputs/content/diffs/raw inputs); same `call_id` updates line/state; bot groups consecutive calls; child sessions labeled |
| `step` | `step`, `session_id` | step count progress |
| `subagent_start` | `subagent_id` (child session id or synthetic card id), `parent_session_id`, `root_session_id`, `description`, `agent?`, `model?` | emitted when child session linked via `session.created.parentID` or task metadata `sessionID`; bot creates labeled card/prefix |
| `subagent_end` | `subagent_id`, `status: "completed\|error\|interrupted"`, `error?`, `elapsed_seconds?` | child `session.execution.succeeded/failed/interrupted` / idle |
| `error` | `message`, `session_id?` | sanitized, capped 240 chars; sets error state/context |
| `final` | `status`, `phase`, `elapsed_seconds`, `summary?`, `answer?`, `url?`, `error?`, `log_lines?: string[]`, `branch?`, `worktree?`, `report?`, `issue_number?` | exactly once per job; triggers notifying final (if `notify != off`); runner also writes terminal job JSON |

Runner journal writer behavior:
- `_JobJournal(job_id, path, secrets)` wraps append with `json.dumps(..., ensure_ascii=False)`
  + newline, seq increment, string sanitization (`sanitize_text` max field limits,
  secrets redacted), never writes token/chat credentials (none known), caps log lines.
- Writes initial queued event for detached job (existing `_detach_worktree` does before
  child spawn) and spawn-failure failure event via `_mark_job_failed`; child appends from
  `seq` (parent should include initial seq in job JSON / child scans last seq to continue;
  single writer after spawn; handle rare concurrent append with file lock).
- Server path: `V2EventTranslator` emits normalized events to `_handle_server_event`,
  which writes journal events + updates job progress/report. CLI fallback: `AgentOutputParser`
  emits text/tool/step/error events (no reasoning; documented) and writes journal too.
- Final event written in `_run_worktree` finally block after outcome/phase/report; then
  job JSON updated (`journal_final_written: true`, `final_seq`); if report write fails,
  still finalize event/job.
- `_mark_job_failed` (detached spawn/queued timeout) writes failure final once based on
  `journal_final_written`; no Telegram calls.
- Issue-creation routes (`dispatch --route queue/cloud`): response URL returned to
  caller/chat; no runner Telegram message. If a job notification for created issue is
  desired, caller (interactive agent) reports it; not required.

#### 4.2.4 Bot job monitor loop

1. **Discovery:** resolve allowed roots from `AUTOPILOT_PROJECT_ROOTS` (comma-separated
   absolute/`~` paths; default fallback `PROJECT_FOLDERS_INCLUDE` if unset). Scan each root
   as a project if it contains `autopilot.config.json`/`.autopilot/`, plus immediate child
   directories (depth 1, optional `AUTOPILOT_PROJECT_SCAN_DEPTH` default 2) that contain
   `autopilot.config.json` or `.autopilot/jobs`; never descend into `node_modules`, `.git`,
   symlinks, or outside realpath of root. Cache project list and refresh on `fs.watch`
   events + every 10s; read `project.name` from config if valid JSON (fallback basename).
2. **Watch/tail:** use `fs.watch` (recursive where supported; on macOS watch root and
   discovered project `.autopilot/jobs`) debounced 250ms + periodic reconciliation every
   1000ms (`AUTOPILOT_POLL_MS`, clamp 250–5000ms) to catch missed watch events/atomic
   renames. For each project: read `*.json` excluding `*.tmp*`; validate filename/job id,
   size cap, JSON shape; track new/updated job files; open/tail `<id>.events.jsonl` from
   saved byte offset (if absent, wait for file). Handle partial last line (buffer until
   newline); if file shrinks/inode changes/seq resets → reset cursor for that job and
   recover from in-memory/job JSON state; malformed/oversized lines skipped safely without
   logging content at info level.
3. **Startup/catch-up:** load persisted state. For each discovered job:
   - If `notify: off`, record cursor to EOF, no messages.
   - New active job (no state, status queued/running): fold all existing events up to
     current EOF into in-memory renderer state silently, send at most one snapshot for
     each currently active block/tool group (silent) if job still running, then follow
     from EOF (avoids replaying old intermediate edits). If job already terminal and
     within catch-up window and not finalDelivered: deliver only the final message
     (normal notification) once; if older than window mark ignored/no final.
   - Known job state exists: read lines with `seq > lastSeq` from saved offset, apply
     normally; for blocks that ended while bot was down and have a message id, final edit
     flush once (silent); if no message id and block was missed, optionally send final
     block once silent (if not final delivered and still relevant) or skip if job ended
     (final carries summary/answer). Never re-send already-finalized jobs.
   - Persist state after each successful operation (debounced 500ms + on shutdown/final).
4. **Per-job rendering queue:** one FIFO async queue per job serializes all Telegram
   operations for that job (equivalent to Python `SerializedOperationQueue`); use a global
   semaphore (e.g. max 3 concurrent job streams/sends) to avoid Telegram bursts; job
   monitor uses grammY `bot.api` (already has rate-limit/retry middleware + Safe methods).
   Throttle edits via `resolveProgressiveThrottleMs`/streaming schedule (1s/2s/5s/10s)
   tracked from job `created_ts`/first event; final flush immediate. Heartbeat in compact
   mode after `heartbeat_seconds` of no activity: send silent `⏳ still working… <elapsed>`
   (do not edit blocks).
5. **Idempotency/ordering:** seq strictly increasing; ignore `seq <= lastSeq` and duplicate
   `id`; `final` only once per job (`finalDelivered` persisted after successful send; if
   crash between send and persist, at-least-once could duplicate final on restart—document
   caveat, minimize window by persisting `finalPending` before send and checking Telegram
   message id if update succeeds; no way to fully dedupe Telegram sends without a
   stateful transaction). If job JSON is terminal but no `final` event exists (crash/old
   runner), synthesize final from job JSON once (field `synthesizedFinal`) after EOF/quiet
   grace (e.g. 5s), provided status terminal and not notify off.
6. **Reconnect/recovery:** if bot restarts, state persists; if OpenCode chat subscription
   reconnects, job monitor is independent of OpenCode SSE. If event file temporarily
   unavailable (permissions/truncated), log warning metadata only and retry next poll.
7. **No Telegram when bot absent:** runner has no Telegram transport/credentials; it
   writes files and exits normally. If bot is stopped, no messages; catch-up on restart as
   above. If `notify: off` in job, bot sends nothing even if running.
8. **Retention:** job files may be pruned by runner/worktree TTL; bot prunes state entries
   after 14 days or missing job file older than 14 days; no automatic deletion of job
   files by bot.

#### 4.2.5 Security, sanitization, multi-project routing

- Auth: single allowed Telegram user (`TELEGRAM_ALLOWED_USER_ID`) enforced by upstream
  `authMiddleware` on all messages/callbacks; job data can never choose chat id; bot sends
  only to configured allowed chat.
- Filesystem containment: canonicalize project root and job file paths with
  `fs.realpath`/`path.resolve`, reject symlinks escaping allowed roots, require regular
  files, filename regex / job id regex, max sizes (job JSON 1 MiB, event line 64 KiB,
  event file tail read bounded), ignore `.tmp`; validate `notify` enum; ignore unknown
  `schema` > supported (log once); never execute any path/content from job data.
- Content: defense-in-depth TS sanitizer (port Python token patterns: BotFather tokens,
  GitHub `ghp_/gho_/ghu_/ghs_/ghr_`, `github_pat_`, `sk-...`, `Bearer ...`, key/value
  secrets like TOKEN/SECRET/PASSWORD/API_KEY/CHAT_ID/authorization, plus known bot
  secrets from config/env registered at startup); strip ANSI/control chars; normalize
  whitespace; HTML/Markdown escape via upstream renderer/entities; never include raw tool
  outputs/file contents/patches (runner already strips; bot re-sanitizes/truncates lines);
  final log tail max 3 lines/160 chars; no automatic file/report uploads; message length
  caps (4096 plain hard limit, rich blocks limits); errors shown without stack traces or
  secrets.
- Logging: bot logger logs job id/project/status/seq metadata only, never body/delta/
  prompt/secret values; token/password never included in errors (grammY may error message
  but keep safe wrapper similar to existing `sanitize_text`).
- Multi-project routing: each job tied to canonical project path + `repo` field; display
  project label; `/jobs` defaults current project or all with `all`; `/job <id>` searches
  all allowed projects, disambiguates duplicate ids via inline buttons; replies identify
  project. Job ids from different projects never collide in state key.
- Permissions/questions: for active job `session_id`s (and their child session IDs from
  journal), fork suppresses interactive permission/question prompts and background
  notices (register job sessions in a `JobSessionRegistry`; feed to
  `BackgroundSessionTracker.shouldIgnoreSession`/event subscription or drop job-session
  events from foreground handlers). Runner auto-approves `once`; no race/double reply.
  If an interactive owner opens the same job session via `/sessions`, behavior should
  still not conflict—prefer not attaching while job runs; document. (Alternative future:
  switch job permissions to Telegram UI requires opt-in config and runner change; out of
  scope.)

### 4.3 Job renderer: modes and reuse of upstream primitives

Implement `src/autopilot/job-renderer.ts` + `job-monitor-service.ts`; no duplicate
formatting logic beyond mode-specific orchestration. Reuse:
`resolveProgressiveThrottleMs` (`stream-throttle.ts`), `chunkPlainText`/
`chunkTelegramRenderedBlocks` (`render/chunker.ts`), `toRenderedBlocks`/`renderTelegramParts`
(`render/pipeline.ts`), `sendBotText`/`sendRenderedBotPart`/`editRenderedBotPart`
(`messages/telegram-text.ts`), `editMessageWithMarkdownFallback`, `prepareThinkingPayload`
concept (job version with tail-window and expandable entity), `formatCompactToolInfo`/
`formatRunningTaskLine` (`summary-formatter.ts`), `withTelegramRateLimitRetry`.

Mode mapping (job preset is independent of chat `/settings` output mode):

| Job `notify` | Streaming | Reasoning | Tool calls | Heartbeat | Final |
|---|---|---|---|---|---|
| `full` (default) | assistant text blocks sent on start, edited in place on 1s/2s/5s/10s throttle, flushed at end; silent | expandable quote block (`expandable_blockquote` entity, header `Thinking`, sanitized/tail-windowed ≤4096; expanded while streaming/collapsed at end or expandable) silent | consecutive calls grouped in one editable message, one compact line per call, silent; subagent cards/blocks labeled | none | single normal (notifying) message with status/elapsed/job id/summary/PR URL/error/log tail (no duplicate final answer; summary only) |
| `compact` | assistant text blocks only (in-place edits); no reasoning/tools | hidden | hidden | silent `⏳ still working… <elapsed>` after `heartbeat_seconds` of inactivity | single normal message with status/elapsed/job id/summary/PR URL/error/log tail; does **not** include the separate agent final answer (matches current Python `include_answer=False` for compact) |
| `slim` | none; ignore block/tool events (update cursor/state only) | hidden | hidden | none | single normal message including agent's final answer (`final_answer`), status, elapsed, job id, PR/status link or error (existing `format_final_message(..., include_answer=True)`) |
| `off` | none; mark events consumed; local job files/report still written | hidden | hidden | none | none |

Rendering details:
- Per-job one active block at a time: `block_start` sends silent message; `block_delta`/
  `snapshot` schedules throttled edit; `block_end` flushes final content immediately
  (silent). If another block/tool starts, close/pause previous block; late end/snapshot
  updates paused block via stored message id (port Python paused-block semantics or keep
  state per block id; tests cover interleaving/late end).
- Tool group: consecutive `tool` events (no intervening text/reasoning) share one editable
  message; keyed by `call_id` so progress/success updates replace line; group line format
  exactly matches current owner-approved lines (`📖 read path`, `✏️ edit file (+12 -3)`,
  `🖥 shell: cmd`, `🔎 grep pattern path`, `📝 write path (+N lines)`, `🤖 task: desc`,
  `🔧 tool target`; fields ≤128, line ≤160, lines tail/group cap under 4096); for child
  sessions prefix label e.g. `🧩 <subagent label> · ` or use separate tool message per
  `subagent:<id>` stream key (upstream `ToolCallStreamer` supports stream keys). Full mode
  only; compact/slim ignore.
- Reasoning rendering: use plain text message + Telegram `MessageEntity`
  `expandable_blockquote` (upstream `createThinkingPart` pattern) with header `Thinking`
  (or `Thinking — <title>`); content sanitized/escaped by plain entity (no HTML escaping
  needed for entities; still sanitize), tail-windowed to fit `PLAIN_MAX_PART_CHARS`
  (3800) / 4096 hard cap; never exceed; if entity send fails fallback plain truncated text.
  This replaces Python HTML `<blockquote expandable>` while satisfying expandable quote
  requirement; test exact entity/fallback on Telegram limits.
- Text blocks: use `chunkPlainText` or rich renderer? Job event text is plain assistant
  text; to keep predictable 4096-safe behavior and preserve existing style, send as
  MarkdownV2/rich blocks via upstream `renderTelegramBlocks`/`sendRenderedBotPart` (handles
  markdown formatting, code fences), with plain fallback; cap/truncate sanitized text under
  limits. Simpler alternative: plain text with `sanitize_text` max `TEXT_EVENT_MAX_LENGTH`
  (3896) matching existing; but reuse upstream renderer for markdown quality. Specify:
  use `renderTelegramParts`/`sendRenderedBotPart` with plain fallback; when editing,
  `editRenderedBotPart`; timeout/catch-up/flush uses same payload; tests ensure no message
  >4096 in plain fallback.
- Final message: format similar to existing `format_final_message` with i18n/localized
  phase labels/emoji, title/job id/project, elapsed, summary, answer for slim, PR URL,
  error, safe log tail; send via `sendBotText`/plain text with `disable_notification`
  false (default notify); ensure final is single message (chunk if >4096? Requirement
  "single final result message"; keep concise under 4096 with truncation, optionally
  split only if unavoidable; sanitize/truncate summary/answer/log to fit).
- Intermediate ops always `disable_notification: true`; final/default notification only;
  tests assert exactly one notifying send per job and no double final.
- 429/5xx/network: grammY middleware handles Bot API retries; renderer catches per-op
  errors, warns safely (no secrets), retries throttle, degrades rich→plain, never fails
  job; if Telegram unreachable, upstream outage notices? Job monitor can keep cursor state
  unadvanced on failed send to retry, bounded retry; do not let one failed job block
  others (per-job queue + retry timer).

### 4.4 Subagent / child-session streaming design

Owner gap: Python `V2EventTranslator._belongs` drops child session events
(`opencode_server.py:640-644`); live bot upstream already has subagent cards for
interactive sessions. Unified job journal design:

1. **Python tracking:** in `JobEventTranslator`, maintain `sessions: dict[child_id ->
   {parent_id, root_id, description, agent, model, status, created_at, ended_at}]`:
   - `session.created` data with `parentID`: link child to parent; walk parent chain to
     root session; if parent is root/known child, register and emit `subagent_start`
     (fields above; `subagent_id = child_session_id`). Also link from `session.tool.called/
     success` for `task` tool metadata `sessionID`/input description if events arrive
     before/after session.created (upstream V2 translator does this; mirror key cases with
     tests; retain pending mapping like upstream).
   - `_belongs` becomes `belongs_to_job(session_id)` = root or known child (including
     events for parent with info/parentID); unknown session events ignored as before.
   - Child `session.text.*`, `session.reasoning.*`, `tool`, `step`, `error` events are
     emitted as journal events with `session_id=child`, `subagent_id=child`,
     `subagent_label` (description/agent fallback `task`). Child `session.execution.
     succeeded/failed/interrupted` emits `subagent_end` with status/error/elapsed (do not
     finalize job); root execution end emits final `idle`/final job outcome. If child
     session ends without start event, synthesize start/end minimal.
   - Nested subagents: parent_id may be child; root_id maps to job root; include
     `parent_session_id`; render indented/nested label (e.g. `🧩 ↳ <desc>`), avoid
     unbounded prefixes (max depth label).
   - Tool lines for `task` still emitted as compact parent tool line; child events add
     labeled blocks; `permission.asked` for any known session auto-approve `once` via
     `reply_permission(session_id, request_id, "once")` (run_server_agent currently passes
     event session id; ensure child accepted).
   - Job report (`<id>.md`): include `## Subagents` section listing child sessions,
     agent/description/status/error and child tool lines (sanitized, capped), in addition
     to existing tools/tests sections; no raw prompts/outputs.
   - Job JSON progress may record `subagents` compact counts/status optionally (bot uses
     journal events; CLI job could show).
2. **Fork rendering:**
   - Maintain subagent cards keyed by `subagent_id`; `subagent_start` creates card/state
     with label `🧩 <description>` + agent/model line; `subagent_end` updates:
     `✅ completed · <elapsed>`, `❌ <error>`, `⏹ interrupted`; include card even if
     subagent produced no text (e.g. reviewer fast completion) so completion/error is
     visible.
   - Full mode: child text/reasoning blocks streamed/edited with prefix
     `🧩 <label> · ` and separate message per child stream/block (so root chat text stays
     readable); child tool lines use same grouped message or separate group per
     `subagent:<id>`; completion/error line appended to card / sent as own line. Reasoning
     in child uses same expandable quote with header `Thinking — <label>`.
   - Compact mode: include child assistant text blocks with `🧩 <label>` prefix (no
     reasoning/tools) and subagent completion/error one-line summary; no card churn.
   - Slim mode: final root message only; optionally append concise `🤖 subagents: N
     completed, M failed` line if any failed (define; recommend include failures in
     final summary if error, otherwise not).
   - No duplicate upstream background notices for these job child sessions: job session
     registry suppresses job root+child IDs from BackgroundSessionTracker/interactive
     prompt handlers.
   - Tests: translator unit tests for child link via parentID and task metadata, late
     parent/child events, nested agents, completion/error/interrupted, ignored foreign
     sessions; renderer tests for labels, full/compact/slim/off, completion/error lines,
     secret redaction, child permissions auto-approved once on correct session.

### 4.5 Interactive merge flow

**Native `/merge` (new, primary for Telegram):**

- Command definition in `src/bot/commands/definitions.ts` (`{command:"merge",
  descriptionKey:"cmd.description.merge"}`) + handler `src/autopilot/merge-command.ts`,
  registered in `command-router.ts`, allowed by interaction guard/blocked only while a
  blocking prompt is active (similar to status/other commands; inspect
  `resolveInteractionGuardDecision` command allowlist and add `merge`/`jobs`/`job`/`ship`
  as appropriate).
- Auth: existing `authMiddleware` ensures only `TELEGRAM_ALLOWED_USER_ID`; never reachable
  from job/queue/cloud; handler does not set `AUTOPILOT_TASK_MODE`/`AUTOPILOT_JOB_ID`
  (and strips them from inherited env if somehow present) so runner #17 precondition
  passes. It never calls raw `gh pr merge`.
- Target/project:
  - Syntax `/merge <target> [--base BRANCH] [--squash] [--no-wait] [--timeout-minutes N]
    [--poll-seconds S]` (flags same as issue #17; allow only owner-explicit flags; default
    merge commit, no `--admin`/force).
  - Project resolution: current bot-selected OpenCode project (`getCurrentProject()`);
    if selected path is a linked worktree, resolve main project path via
    `getGitWorktreeDisplayContext`/`git worktree` helper and verify under allowed roots;
    if no project selected or folder disappears, reply clear error with `/projects`
    hint. Optionally `/merge <project> <target>`? Keep target only; `/projects` selects
    project (or accept `--project <name>` later; not required).
  - Target validation: pass as single argv (no shell); reject empty/newlines/control
    chars/>200 chars; runner itself validates PR number/`#N`/URL/branch/job-id and
    same-repo/fork/base/closed checks.
- Confirmation (owner-only safety): default config `autopilot.mergeConfirmation=true`.
  `/merge 17` replies with a confirmation message:
  - project name/path, raw target, flags, warning “marks drafts ready, waits for checks,
    merges with merge commit + deletes branch; cannot be undone”.
  - Inline buttons `✅ Confirm merge` (callback data `autopilot:merge:confirm:<token>`) and
    `✖ Cancel` (`autopilot:merge:cancel:<token>`); token random UUID stored in memory
    map with `{chatId, projectRoot, args, expiresAt: now+120s, state:"pending"}`; only
    chat allowed; one pending token per owner/project maybe; callback answer + edit
    message removing buttons; expired/reused → clear error.
  - Optional owner preference `autopilot.mergeConfirmation=false` allows direct merge on
    command (still owner-command explicit). Default true recommended.
- Execution:
  - If `scripts/autopilot-local` is executable in project root, command:
    `scripts/autopilot-local merge <target> [flags...]` with `cwd=projectRoot`; else
    `python3 -m autopilot_lane.local_runner --repo <projectRoot> merge ...` with
    `PYTHONPATH=<projectRoot>/autopilot/src` (or framework `src` if self-hosted detected)
    matching wrapper logic; environment inherits launchd/user env (PATH including
    `/opt/homebrew/bin` for `gh`/`git`/`python3`), delete
    `AUTOPILOT_TASK_MODE`/`AUTOPILOT_JOB_ID`; `stdin` ignore, capture output bounded.
  - Per-project in-flight lock in memory; if `mergeService.isRunning(project)` reply
    “merge already in progress in <project>”; runner itself also refuses if runner lock
    active.
  - Reply/edit progress message “⏳ Merging <target> in <project>… (waiting for checks)”
    with elapsed edit every ~10s (silent edits? final result normal notification; keep
    progress silent `disable_notification:true`); spawn timeout =
    `merge_timeout_minutes*60 + 60s` (env/default 25m; poll 15s) to let runner finish
    cleanly; on timeout kill process tree and report clear timeout (warning: child `gh`
    may still be polling? runner has timeout; killing could leave branch state unchanged
    before merge).
  - Parse runner output (stdout+stderr) sanitize/truncate 4096; on exit 0 send success
    message containing merge commit/PR URL/result (or edit progress message to final and
    notify? Requirement single final notification for merge? Owner didn't specify; make
    final result a normal message or edit progress silent + final notifying; simplest:
    delete/edit progress silently then send final normal reply; tests assert).
  - On non-zero exit or refusal: clear error message with runner message (task-mode lock,
    fork/closed/merged/non-main base/failing/pending checks/timeout/gh failure) and
    `gh` auth hint if needed; never expose tokens/stacks; never merge on failure.
  - Callback handler in `src/bot/callbacks/merge-callback-handler.ts` registered in
    `callback-router.ts`; parse token safely; ignore unknown/expired; answer callback
    query; route through `autopilot/merge-service.ts` methods tested with fake spawn.
- Interaction with natural language: owner phrase «мержи PR #16» in interactive chat still
  reaches OpenCode agent, whose generated prompt (`agents/autopilot.md` lines 143-152)
  instructs it to run `scripts/autopilot-local merge ...`; that remains valid and uses
  the same runner path. Update prompt/docs to mention `/merge <target>` is the
  deterministic Telegram command and to use `scripts/autopilot-local merge` from CLI;
  no double execution because `/merge` is intercepted as a bot command and not sent as
  prompt. In task mode/cloud/dispatched agents, merge remains forbidden by existing
  `AUTOPILOT_TASK_MODE`/`AUTOPILOT_JOB_ID` and lock checks (issue #17); bot merge never
  runs in those contexts because auth owner command only interactive chat.

### 4.6 Command / UX reconciliation

- **Keep all upstream commands unchanged** (table §1.9), including `/task` `/tasklist`
  scheduled prompts (upstream own scheduler; stored in `settings.json`; min 5-min cron;
  timeout env; `[SILENT]` support; rejects interactive permission requests). Do not
  replace `/task` with framework queue. Document clearly: `/task` runs a prompt on a
  schedule in a temporary OpenCode session; `scripts/autopilot-local queue`/launchd
  processes GitHub issues labeled `approved+local`; never schedule the same work in both
  (avoids double execution).
- **New `/ship` command:** register builtin `ship` (description “ship a formal task
  through the local runner”); handler extracts text after `/ship` (and optional bot
  mention), if non-empty forwards it into the normal prompt ingestion path
  (`processUserPrompt` or message-router text pipeline) as if typed (preserving
  attachments where feasible; if empty reply usage). This fixes the verified gap where
  `/ship ...` currently hits `unknownCommandMiddleware` and is rejected; generated
  orchestrator agent then sees the `/ship ...` prompt and calls `scripts/autopilot-local
  dispatch ...` as documented (or we can pass text without `/ship`? Keep prefix so agent
  recognizes intent; document). If `dispatch.intent_prefix` is customized away from
  `/ship`, `/ship` still works for default; docs note only default prefix is registered.
- **New `/jobs [all|project]`:** list recent jobs (default current project; `all` across
  allowed roots; cap 10 per page with refresh button or `/jobs all`); each row: status
  emoji/phase, job id short, title/instructions snippet, elapsed, PR/issue link if any;
  inline buttons `Details`/`Open PR` (URL) maybe; safe escaped.
- **New `/job <id>`:** resolve exact/unique prefix id across allowed projects; if
  ambiguous show project buttons; display title, status/phase, elapsed, notify mode,
  project, branch, worktree (relative), PR URL, session id (and `Attach session` button
  invoking existing attach/session open callback if practical; minimum text), report path
  relative to project (not uploaded), last action, final summary/error (sanitized).
  `--json` only for CLI, not chat.
- **New `/merge`** as §4.5.
- **`/settings` additions:** `Autopilot job updates: on/off` (new settings key
  `showAutopilotJobs` default true; global kill switch without editing env; per-job
  `notify` from job file remains authoritative; `off` in file always silent). Optionally
  show autopilot integration enabled/project roots read-only or `/status` line
  “Autopilot jobs: N active”; keep minimal. Add keys to all 14 i18n locales + tests.
- **Multi-project commands:** `/projects` already switches projects; `/jobs`/`/job`
  span allowed roots; `/merge` uses current project (or resolves main from worktree);
  `/ship` uses current project (OpenCode agent picks project).
- **Interactive chat** continues using the same upstream OpenCode session engine and
  formatting/streaming components; job monitor shares renderer primitives but keeps
  separate state/queues so job notifications never interfere with chat foreground
  session/prompt/draft state. Job `full` mode reasoning default on (forced per preset;
  independent of chat `showThinkingContent` setting, or mapped? Set job `full` always
  shows reasoning since job itself is opt-in; chat setting remains for chat).
- **Callback/router guard:** add new commands to `BUILT_IN_COMMAND_NAMES` via
  `definitions.ts`; ensure interaction guard allows status-like read commands
  (`jobs`/`job`) and merge/ship commands while no blocking prompt is active; add callback
  prefixes to `callback-router.ts`; unknown-command middleware then recognizes them.

### 4.7 Configuration, installation, migration, rollback, cleanup

#### Fork config additions (`src/config.ts` + `.env.example`)

| Env | Default | Purpose |
|---|---|---|
| `AUTOPILOT_PROJECT_ROOTS` | fallback `PROJECT_FOLDERS_INCLUDE` | comma-separated project roots to scan for `.autopilot/jobs`; empty + no include → integration inactive (upstream behavior) |
| `AUTOPILOT_NOTIFY_MODE` | `full` | default when job file lacks `notify`/invalid |
| `AUTOPILOT_HEARTBEAT_SECONDS` | `45` | compact heartbeat silence threshold |
| `AUTOPILOT_POLL_MS` | `1000` | job scan/tail reconcile interval (clamp 250–5000) |
| `AUTOPILOT_JOB_CATCHUP_MINUTES` | `60` | on startup, deliver final-only for jobs finished within window; `0` disables catch-up |
| `AUTOPILOT_MERGE_TIMEOUT_MINUTES` | `25` | passed/default merge wait; spawn timeout +60s |
| `AUTOPILOT_MERGE_POLL_SECONDS` | `15` | passed to runner merge |
| `AUTOPILOT_MERGE_CONFIRMATION` | `true` | inline confirm button before merge |
| `AUTOPILOT_STATE_PRUNE_DAYS` | `14` | prune bot job state entries |

Keep all existing upstream `.env` keys unchanged; setup script sets
`OPENCODE_SERVER_VERSION=v2`, `OPENCODE_SERVER_MODE=service`,
`OPENCODE_API_URL=http://127.0.0.1:49374`, username/password, model provider/id,
`BOT_LOCALE`, `PROJECT_FOLDERS_INCLUDE=<projects_root>`, `TASK_LIMIT`,
`SCHEDULED_TASK_EXECUTION_TIMEOUT_MINUTES`, auto-restart/monitor as today, plus
`AUTOPILOT_*` above. Do **not** write tokens into repo/state beyond `.env` mode 600.
`setup-telegram-bot.sh` still reads `TELEGRAM_BOT_TOKEN`/`TELEGRAM_ALLOWED_USER_ID` from
env or `~/.config/opencode/telegram-bot-token` / `telegram-user-id` (existing documented
paths), never echoes secrets; preserve existing `.env` custom keys/unchanged keys (merge
atomically with backup; if script overwrites, keep same format and permissions; better
implement env merge in a tiny Node snippet in the fork/setup or awk so unknown upstream
options survive). Keep reading server password via `opencode service get password` (or
use existing app-home `.env` password if unchanged? current script always reads fresh;
keep behavior, fallback to existing `.env` only if command fails? safer fail clear as
today).

#### Setup script algorithm (`templates/scripts/setup-telegram-bot.sh`)

1. Parse flags `--no-install`, `--bot-ref REF` (default `{{TELEGRAM_BOT_REF}}`),
   `--bot-repo OWNER/REPO` (default `{{TELEGRAM_BOT_REPO}}`), `--skip-build`/`--reinstall`
   optional, `--restart` optional (default not auto-restart, matching current script).
2. Validate token format and numeric user id as today; check `opencode` binary; read
   server password; resolve `PROJECTS_ROOT` from `{{TELEGRAM_PROJECTS_ROOT}}` and expand
   `~/`.
3. Validate Node (`command -v node`, absolute path; version check matching fork
   `node-version.ts` rules `22.14+`, `23.6+`, `24+`; local v26.15.1 passes); validate
   `git` and `npm`.
4. Install dir `BOT_HOME="${OPENCODE_TELEGRAM_INSTALL_DIR:-$HOME/.local/share/autopilot/opencode-telegram-bot}"`.
   If `$BOT_HOME/.installed-ref` equals resolved ref/commit and `dist/cli.js` exists, skip
   build (idempotent/offline). Otherwise create temp dir under `$BOT_HOME` parent; clone
   pinned tag/commit from `https://github.com/$BOT_REPO.git` (or `gh repo clone` if
   private/auth needed; fallback `git fetch` tag/commit; verify resolved commit recorded;
   for full SHA use checkout); run `npm ci --no-audit --no-fund --cache <tmp cache>` in
   clone; run `npm run build`; optional `npm prune --omit=dev` after build; atomically swap
   into `$BOT_HOME` keeping previous dir as `.prev` for rollback; write wrapper
   `$BOT_HOME/bin/opencode-telegram-autopilot` (mode 755) execing absolute node path with
   `dist/cli.js "$@"`; write `.installed-ref` with repo/ref/commit/date; cleanup temp.
   Note: npm 11 allowScripts warning/native `better-sqlite3` — after install run a quick
   `node -e "require('better-sqlite3')"`? Package ESM; run `node dist/cli.js --help` or
   import check; if native module fails, fail setup with clear hint (`npm rebuild
   better-sqlite3` / approve install scripts) rather than silently broken bot. Tests use
   fake git/npm/node to avoid network/build.
5. Write app-home `.env` at `~/Library/Application Support/opencode-telegram-bot/.env`
   (same path; `OPENCODE_TELEGRAM_HOME` override respected if set); backup existing to
   `.env.bak` mode 600; merge known keys preserving unknown lines; ensure mode 600;
   never print secrets. Keep `settings.json`/state untouched. Print installed ref/path
   and secrets-not-shown notice.
6. If `--no-install` not set, run `scripts/install-launchd.sh bot`; warn if another
   `opencode-telegram` process is detected (`pgrep -fl` carefully without secrets) to
   avoid dual polling conflict; optionally `--restart` kickstarts launchd after setup.

#### Launchd templates

- `templates/launchd/telegram-bot.plist.template`:
  ProgramArguments:
  `__HOME__/.local/share/autopilot/opencode-telegram-bot/bin/opencode-telegram-autopilot`
  `start`; keep label `{{LABEL_PREFIX}}.telegram-bot`, WorkingDirectory repo,
  PATH/HOME/PWD, KeepAlive/RunAtLoad/ThrottleInterval/log paths. `install-launchd.sh`
  already replaces `__HOME__`/`__REPO__`; update BOT_ENV check same app home; maybe also
  verify wrapper exists in `install_one telegram-bot` with clear error “run
  setup-telegram-bot.sh”. `uninstall-launchd.sh` unchanged names.
- Framework template variables/config (`config.py`):
  `telegram.bot_repo` default `gfx73/opencode-telegram-bot`,
  `telegram.bot_ref` default `v0.31.0-autopilot.1` (placeholder tag until fork release),
  validate non-empty strings with allowed chars (`OWNER/REPO`, ref no whitespace);
  render `TELEGRAM_BOT_REPO`, `TELEGRAM_BOT_REF`, `TELEGRAM_HEARTBEAT_SECONDS`,
  `TELEGRAM_JOB_CATCHUP_MINUTES`, `TELEGRAM_MERGE_TIMEOUT_MINUTES`,
  `TELEGRAM_MERGE_POLL_SECONDS`, `TELEGRAM_MERGE_CONFIRMATION`; update
  `docs/FRAMEWORK.md` variable table; `sync` generates updated setup script/plist into
  repo and consumers. `test_sync` verifies rendered values/no unknown placeholders.
- Config migration: remove `telegram.token_file`/`chat_id_file` from defaults/validation/
  docs; old config files keep keys but runner ignores; setup script still reads default
  private file paths `~/.config/opencode/telegram-bot-*` (could optionally read legacy
  config paths? config is gone before setup run; docs state fixed paths; owner already
  uses those files). `telegram.heartbeat_seconds` kept as config -> env; `notifications`
  kept as runner default -> job notify + env `AUTOPILOT_NOTIFY_MODE`.

#### Switching from npm global to fork / preserving state / rollback

- Stop any running old bot/daemon first (`launchctl bootout gui/$(id -u)/<prefix>.telegram-bot`
  or `scripts/install-launchd.sh` bootout+bootstrap will replace; ensure no manual
  `opencode-telegram start --daemon` running; Telegram allows one getUpdates consumer).
- Both upstream and fork use app home `~/Library/Application Support/opencode-telegram-bot`
  so `.env`, `settings.json`, `local-commands`, logs preserved. `settings.json` unknown
  new keys (e.g. `showAutopilotJobs`) ignored by upstream if rolled back; `.env` extra
  `AUTOPILOT_*` ignored by upstream dotenv config. Back up `.env`/`settings.json` (setup
  backs up `.env`; upstream settings already keeps `.bak`; optional manual copy).
- Rollback steps: bootout `<prefix>.telegram-bot`; restore old launchd plist or point
  ProgramArguments back to `/opt/homebrew/bin/opencode-telegram start` (old generated
  plist from pre-update framework/backup), keep or restore `.env`/settings; run
  `launchctl bootstrap`; optionally rerun old `scripts/setup-telegram-bot.sh` from previous
  framework checkout/snapshot. Keep global `@grinev/opencode-telegram-bot@0.31.0` installed
  until fork verified; no need to uninstall. Fork built install dir remains for
  re-attempt/rollback.
- `scripts/autopilot update`/consumers: update pulls new framework snapshot/templates/config
  defaults; `check` validates generated files (setup script/plist hash changes once);
  consumers don't automatically reinstall bot; docs instruct rerun `scripts/setup-telegram-bot.sh`
  after update if `telegram.bot_ref` changed. Cloud workflow unaffected; no Node needed in
  CI/cloud. Framework `VERSION` bump via normal PR flow; this breaking removal of Python
  Telegram layer may warrant `bump:minor` label (currently 0.5.0 → 0.6.0) per owner/repo
  convention.

#### Python cleanup order (exact)

1. Add `src/autopilot_lane/job_events.py` (or `job_journal.py`) with safe utilities moved
   from `notifications.py` + journal writer + schema constants; tests `tests/test_job_events.py`.
2. Extend `opencode_server.py` translator/child tracking to emit journal events; add
   unit tests; keep `run_server_agent` control behavior and permission once.
3. Refactor `local_runner.py` to remove notifier/transport/credential code, use journal
   writer everywhere (`_run_worktree`, `_detach_worktree`, `_mark_job_failed`,
   `_handle_server_event`, `_handle_agent_progress_event`, `_run_agent_server`,
   `_run_agent_cli`, `_dispatch_issue`, report); add `final_answer`, seq/journal final;
   update CLI `job` display; remove `telegram_transport` injection/test plumbing.
4. Update `config.py` constants/config/template vars and `templates/scripts/setup-telegram-bot.sh`,
   `templates/launchd/telegram-bot.plist.template`, `install-launchd.sh`.
5. Update/delete Python tests (`test_notifications.py`, `test_opencode_server.py`,
   `test_local_runner.py`, `test_telegram_setup.py`, `test_sync.py`), add no-Bot-API
   regression test (e.g., verify runner module source/imports or run with `urllib.request`
   patched to fail on `api.telegram.org` and no `TELEGRAM_*` env/private files).
6. Update docs/prompts/config examples; run `scripts/autopilot sync`, `scripts/autopilot
   check`, full unittest; optionally remove `docs/FRAMEWORK.md` old notification detail.
   Because framework repo self-hosted `prompts/` is template source, edit
   `agents/autopilot.md` + `prompts/*.md` sources and `sync`; don't edit generated files
   by hand.

---

## 5. Concrete implementation plan (PR-sized milestones)

Estimated effort assumes an experienced engineer/agent with tests; split across the fork
repo and `gfx73/autopilot`. Dependencies: M0 → M1; M0/M1 schema contract can be developed
in parallel with M2 if schema frozen first; M3 depends on M1 (job store/commands); M4
depends on M0+M1+M2 (cutover) and M3 for merge command; M5 depends on M2–M4. Each repo PR:
run all checks, keep draft PR, never auto-merge.

### M0 — Fork bootstrap, CI, release/pinning (fork repo; ~0.5 day)

- **Owner action required first:** create fork `gfx73/opencode-telegram-bot` (public,
  MIT) of `grinev/opencode-telegram-bot` or independent repo; this research task
  deliberately does not create it. Example commands for owner/implementation session:
  ```bash
  # GitHub UI: Fork grinev/opencode-telegram-bot to gfx73
  gh repo fork grinev/opencode-telegram-bot --clone=false --remote=false
  # or, if independent copy preferred:
  # gh repo create gfx73/opencode-telegram-bot --public --description "Autopilot fork of ..."
  git clone https://github.com/gfx73/opencode-telegram-bot.git
  cd opencode-telegram-bot
  git remote add upstream https://github.com/grinev/opencode-telegram-bot.git
  git fetch upstream --tags
  git checkout -B main v0.31.0
  # (optional first sync)
  git merge --ff-only upstream/main   # adds 2 commits (/opencode_update)
  ```
- Add `NOTICE`/README fork attribution (MIT license unchanged), package metadata
  (`@gfx73/opencode-telegram-bot`, bin `opencode-telegram-autopilot`, repository URL),
  `.github/workflows/ci.yml` keep lint/typecheck/build/test (matrix Node 22.14/24/26 if
  practical); replace upstream `publish.yml` npm publish with GitHub Release/tarball
  workflow or disable; `docs/` fork notes. Add empty `src/autopilot/` scaffold and one
  smoke test; mark `// autopilot hook` points in `config.ts`, `app-container.ts`,
  `start-bot-app.ts`, `bot/index.ts`, `commands/definitions.ts`, `command-router.ts`,
  `callback-router.ts`, `background-session-manager.ts`, `settings-store.ts`,
  `settings-menu.ts`.
- **Acceptance:** `npm ci && npm run build && npm run typecheck && npm run lint && npm test`
  passes; tag `v0.31.0-autopilot.1`; GitHub Release with source/built tarball + sha256;
  upstream remote documented; no npm publish to `@grinev`.
- **Risks:** upstream HEAD drift; keep additive hooks; verify `better-sqlite3` native
  load under Node 26; lockfile audit.

### M1 — Fork job journal reader, modes renderer, monitor (fork repo; ~2–3 days)

- Files: `src/autopilot/{types,config,job-journal,job-store,job-renderer,job-monitor-service,sanitize}.ts`,
  hooks in config/app-container/start-bot-app/bot-index/background tracker; tests under
  `tests/autopilot/*`.
- Features:
  - Config/env parsing (`AUTOPILOT_*`); disabled when no roots.
  - `JobStore`: root discovery/containment/watch/reconcile; job JSON validation; event
    JSONL tailing with offset/partial-line/truncation handling; legacy phase events.
  - `AutopilotJobsStateStore`: atomic app-home state, cursors/message IDs/final flags,
    pruning, backup/recovery.
  - `JobRenderer`: full/compact/slim/off using upstream render/streaming primitives,
    reasoning expandable entity with tail-window ≤4096, text blocks, tool grouping safe
    lines, heartbeat, silent intermediate + one notifying final, final answer for slim,
    rate limiting/retry/fallback, sanitizer/secret redaction.
  - `JobMonitorService`: startup/catch-up policy, per-job FIFO queues, throttle timers,
    final synthesis, job session registry suppression.
  - Fixture-based Vitest tests: all modes, throttle, block lifecycle/paused/late end,
    tool grouping/updates/limits, reasoning window/entity/fallback, truncation/escaping/
    secret redaction, silent vs notifying final/single final, catch-up/offline/restart
    cursor/resume, duplicate seq/id/partial line/corrupt file, path traversal/symlink/
    outside root rejection, notify off, state persistence/pruning, child/subagent events
    rendering/completion/error, no interference with chat events.
- **Commands:** `npm run build && npm run typecheck && npm run lint && npm test`.
- **Acceptance:** synthetic job fixtures produce expected Telegram API calls via fake
  GrammY API in tests; no job text/secrets in logs; upstream tests all pass.
- **Risks:** rich/entity vs HTML behavior; edit rate limit; event volume; large payloads.

### M2 — Python journal emitter + removal of Telegram delivery (framework repo + fork-polish; ~2–3 days)

- Files: `src/autopilot_lane/job_events.py` (new; safe utils + journal writer), rewrite
  `notifications.py` away/delete, update `opencode_server.py`, `local_runner.py`,
  `config.py`, tests (`test_job_events.py` new; rewrite/split `test_notifications.py`,
  update `test_opencode_server.py`, `test_local_runner.py`, `test_sync.py` config).
- Changes:
  - Journal schema v1 (common envelope/seq/id/schema; phase/block/tool/step/subagent/
    error/final events); atomic job JSON; `final_answer`, `journal_final_written`,
    `final_seq`; backward-compatible phase fields; single-writer/seq resume/locking.
  - Python translator child session tracking/linking, auto-approve `permission.asked`
    for root/child; sanitize/redact all event/string fields, enforce caps.
  - Remove Bot API/credentials/notifier/transport/throttle/HTML/formatting from
    `notifications.py`; keep only job/report/CLI safety helpers; no `TELEGRAM_*` env or
    token file reads in runner; `LocalRunner` drops transport/notifier; job/report/CLI
    behavior preserved (`notify` mode persisted, events/report/session/review files);
    `merge` untouched.
  - Tests cover: journal writer schema/seq/append/atomic/final idempotency; sanitization/
    redaction; child sessions/subagent events/completion/errors; CLI fallback journal;
    runner no Bot API/credentials (assert no token file read/network; patch urlopen to
    reject `api.telegram.org`); existing runner/merge/queue tests pass; report includes
    subagents.
- **Commands:** `scripts/autopilot sync` (if config/template changes), `scripts/autopilot
  check`, `PYTHONPATH=src python3 -m unittest discover -s tests -v`; fork fixture contract
  tests against real Python journal output (copy fixture or shared JSON schema test).
- **Acceptance:** Python full suite passes offline with no Telegram transport code/
  credentials paths; real runner job files replay correctly through fork M1 tests.
- **Risks:** breaking existing consumers/tests expecting `notify_finalized` or
  `notifications` imports; schema drift with fork; event ordering; keeping report/CLI
  compatibility; breaking framework API may need minor version bump.

### M3 — Fork interactive commands: `/jobs`, `/job`, `/merge`, `/ship`, settings/i18n (fork repo; ~2 days)

- Files: `src/autopilot/{merge-service,job-command-helpers}.ts`,
  `src/bot/commands/{jobs-command,job-command,merge-command,ship-command?}.ts`
  (or under `src/autopilot/commands`), `src/bot/callbacks/merge-callback-handler.ts`,
  hooks in `definitions.ts`, `command-router.ts`, `callback-router.ts`,
  `settings-store.ts`, `settings-menu.ts`, `settings-callback-handler.ts`; i18n all 14
  locales; README; tests mirrored.
- Features:
  - `/jobs`/`/job` using `JobStore`; current/all projects, disambiguation, buttons,
    sanitized/truncated output, session attach link optional.
  - `/merge` confirm token/inline buttons; project/worktree resolution; spawn runner
    `scripts/autopilot-local merge` with env sanitization; per-project lock/timeout/
    progress/final/errors; callback handling; never task mode/raw gh.
  - `/ship` forwarding remainder to prompt pipeline (fix current unknown-command gap).
  - `/settings` `Autopilot job updates` toggle; `/status` optional job count line.
  - Interaction guard/routers allow new commands/callbacks; auth middleware covers all.
  - Tests: command parsing/flags/target validation; confirmation accept/cancel/expiry/
    reuse; fake child process success/refusal/failure/timeout; project resolution/main
    worktree; env marker stripping; concurrent merge refusal; job list/detail/disambiguation;
    `/ship` forwarding; settings toggle; i18n placeholder/callback length tests; full
    suite.
- **Acceptance:** all tests/build/lint/typecheck pass; manual fake-bot/handlers tests show
  no secrets, owner-only; `/merge` works with issue #17 runner on a scratch repo (manual
  test not automated external mutation).
- **Risks:** long-running child process blocking/shutdown; interaction guard behavior;
  Telegram callback token expiry; command conflict with future upstream commands.

### M4 — Setup/launchd/migration pin (framework repo; ~1–2 days)

- Files: `templates/scripts/setup-telegram-bot.sh`,
  `templates/launchd/telegram-bot.plist.template`, `templates/scripts/install-launchd.sh`,
  `templates/scripts/uninstall-launchd.sh` (if needed), `src/autopilot_lane/config.py`
  (`bot_repo`, `bot_ref`, new telegram keys/vars), `tests/test_telegram_setup.py`,
  `tests/test_sync.py`, docs/AUTOPILOT.md setup section, README.
- Changes:
  - Install/build pinned fork into `~/.local/share/autopilot/opencode-telegram-bot` with
    wrapper, stamp, idempotent re-run, Node check, private `.env` merge preserving state,
    `AUTOPILOT_*` keys, optional restart/warning dual-run, never echo secrets.
  - Launchd plist to wrapper; install/uninstall checks; keep label/app home.
  - Config template vars/validation/defaults; sync renders consumers; check expected
    files unaffected except changed content/hash; tests fake git/npm/node and assert no
    secrets output/mode 600/env keys/template vars/label/app home preserved, failure
    messages (missing node/token/password, clone/build failure, old bot warning).
  - Migration runbook in docs: stop old, run setup, verify `/status` `/jobs` `/merge`,
    rollback steps; consumer update instructions.
- **Commands:** `scripts/autopilot sync`, `scripts/autopilot check`,
  `PYTHONPATH=src python3 -m unittest discover -s tests -v`; fork `npm test`.
- **Acceptance:** sync/check pass; setup tests pass offline; generated plist valid
  (`plutil -lint`); consumers can update and rerun setup; old behavior rollback documented.
- **Risks:** build toolchain/npm cache/native sqlite; `.env` merge parsing; launchd
  permissions; dual-poll conflict; install path permissions; offline install.

### M5 — Final cleanup, docs, prompts, consumer migration guidance (framework repo; ~1–2 days)

- Files: delete/replace `notifications.py` remnants; update `docs/AUTOPILOT.md`,
  `docs/FRAMEWORK.md`, `README.md`, `AGENTS.md`, `agents/autopilot.md`,
  `prompts/*.md` (greeting/notification/merge wording), `autopilot.config.json` example
  keys, `docs/HYPOTHESES.md` (implementation follow-up if any), `docs/JOURNAL.md`,
  `VERSION` via PR bump flow/label (`bump:minor` likely).
- Run all framework checks/tests + fork checks; verify no generated file hand edits;
  `gh aw validate` not needed unless workflows changed (none expected; check still).
- **Acceptance:** framework tests/check pass; docs reflect single TS bot + job journal,
  no stale Python Telegram claims or secrets instructions; consumer notes clear.
- **Effort total:** ~8–12 engineering days (multiple agent runs); M0/M1 fork work can
  proceed independently once owner approves fork creation.

### Risks and mitigations (cross-cutting)

| Risk | Mitigation |
|---|---|
| Upstream fork drift/merge conflicts | additive `src/autopilot/**` modules + thin documented hooks; periodic upstream sync PRs + CI; pin tags |
| Python→journal schema drift | shared JSON schema doc + fixture tests in both suites; schema version; legacy tolerance |
| Duplicate/lost final on crash | persist cursor/final flags atomically; read-after-write; at-least-once caveat documented; runner writes final event/job JSON idempotently |
| Secret leakage in Telegram/log/report | keep Python redaction before writing journal; TS defense-in-depth sanitizer + bot credential redaction; never log bodies; tests with fake secrets |
| Path traversal/symlink/multi-project injection | realpath containment under allowed roots; regex/size validation; no execution of job content; single allowed chat |
| Permission race (runner auto-approve vs bot UI) | suppress job root/child sessions in bot interactive/background handlers; test registry; document not attaching concurrently |
| Requested reasoning/format mismatch | job renderer explicitly uses tail-window expandable entity + tests; reuse upstream rich/plain fallback |
| Native SQLite/Node/npm install failures | Node version guard; verify `better-sqlite3` in setup; isolated npm cache; release tarball option; run tests on Node 22/24/26 |
| Long merge child process/timeout | spawn timeout + per-project lock; edit progress; clear refusal messages; runner #17 own timeout/lock; `--no-wait` option |
| Dual bot polling conflict (old npm + fork) | setup detects running `opencode-telegram`, docs stop old launchd/daemon first; rollback instructions |
| Consumer breakage after Python removal | keep config old keys tolerated; generated file update PR; docs; framework minor version bump |
| `/ship` treated as unknown command | register `ship` builtin + test; docs for custom prefix limitation |

---

## 6. Open questions for the owner (defaults recommended)

1. **Fork repo/visibility/name:** recommend public `gfx73/opencode-telegram-bot` (MIT fork)
   with package `@gfx73/opencode-telegram-bot`, bin `opencode-telegram-autopilot`; owner
   must approve creating it (outside this task). Alternative: private fork/independent
   repo, install via authenticated `gh repo clone`.
2. **Fork base:** recommend `v0.31.0` for exact installed parity, then merge upstream
   `main` (2 commits, adds `/opencode_update`); alternative start directly from upstream
   `main` `8425fb7`.
3. **Merge confirmation:** recommend inline Confirm/Cancel every `/merge` by default
   (`autopilot.mergeConfirmation=true`), with opt-out config; alternative direct execute
   on explicit `/merge <target>` only.
4. **Offline catch-up policy:** recommend 60-minute final-only catch-up for jobs finished
   while bot was offline (`AUTOPILOT_JOB_CATCHUP_MINUTES=60`); owner may prefer 0 (never
   replay) or longer; active jobs always resume.
5. **Python CLI fallback:** recommend keeping headless OpenCode server control +
   `opencode run --format json` fallback in Python (no Telegram), so jobs run without bot
   and without Node; alternative remove CLI fallback and require server/Node? Keeping is
   lower risk.
6. **App home/state:** recommend keeping upstream app-home path
   `~/Library/Application Support/opencode-telegram-bot` (preserves settings/state) and
   separate `autopilot-jobs-state.json`; no owner decision needed unless renaming wanted.

---

## 7. References (accessed 2026-12-23)

- Upstream repo `https://github.com/grinev/opencode-telegram-bot`; pinned tag
  [`v0.31.0`](https://github.com/grinev/opencode-telegram-bot/tree/3841f74546898cbc2968809b02810dd96f6ccec3)
  (`3841f74546898cbc2968809b02810dd96f6ccec3`, 2026-12-16); upstream `main`
  `8425fb7ecbd414d23048380f872bbbb210be744a` (2026-12-22); npm latest 0.31.0.
- Upstream source files cited above under pinned commit: `package.json`, `.env.example`,
  `README.md`, `AGENTS.md`, `PRODUCT.md`, `LICENSE`, `.github/workflows/ci.yml`,
  `src/cli.ts`, `src/config.ts`, `src/index.ts`, `src/runtime/{paths,mode,bootstrap,node-version,project-folder-config,service/manager}.ts`,
  `src/opencode/{client,events,server-target,process}.ts`, `src/opencode/v2/{client,events,mappers}.ts`,
  `src/app/bootstrap/{app-container,start-bot-app}.ts`, `src/app/services/{event-router,worktree-service,scheduled-task-*,session-cache-service,project-service,project-folder-filter,local-command-registry,health-server-service}.ts`,
  `src/bot/services/event-subscription-service.ts`,
  `src/app/managers/{summary-aggregation-manager,background-session-manager,permission-manager,question-manager,attach-manager}.ts`,
  `src/app/stores/{settings-store,scheduled-task-store}.ts`, `src/app/formatters/*`,
  `src/app/types/settings.ts`, `src/bot/index.ts`, `src/bot/routers/{command-router,message-router}.ts`,
  `src/bot/commands/definitions.ts`, `src/bot/middleware/{auth,unknown-command,interaction-guard}.ts`,
  `src/bot/streaming/{stream-throttle,response-streamer,tool-call-streamer,compact-progress-streamer,minimal-progress}.ts`,
  `src/bot/render/{pipeline,chunker,limits,block-parser,block-splitter,rich-blocks,markdown-normalizer,markdown-to-telegram-v2}.ts`,
  `src/bot/messages/{telegram-text,send-with-markdown-fallback,thinking-rendering,assistant-rendering,summary-message-formatter,scheduled-task-delivery}.ts`,
  `src/bot/events/handlers/{interaction-handler,assistant-response-handler,tool-activity-handler}.ts`,
  `src/bot/events/session-runtime-state.ts`, `src/bot/menus/{settings-menu,permission-menu,question-menu}.ts`,
  `src/bot/callbacks/{permission-callback-handler,question-callback-handler}.ts`,
  `src/utils/{logger,telegram-rate-limit-retry}.ts`, `src/i18n/*.ts`, `tests/**`.
- Local source references: `src/autopilot_lane/{notifications,opencode_server,local_runner,config,sync,versioning}.py`,
  `templates/scripts/{setup-telegram-bot.sh,install-launchd.sh,uninstall-launchd.sh,autopilot-local}`,
  `templates/launchd/telegram-bot.plist.template`, `tests/*.py`, `docs/{AUTOPILOT,FRAMEWORK,HYPOTHESES,JOURNAL}.md`,
  `AGENTS.md`, `agents/autopilot.md`, `README.md`.
- Local verification environment: Node v26.15.1, npm 11.21.3, OpenCode v2.2.5; temp clone
  `/private/var/folders/d5/lqx92rfx4tg_dv0f3hgfbdkw0000gn/T/opencode/otb-upstream`
  (outside repo, not committed); results §1.11.
- Related tasks: issue #16 stacked bases (`--base`), issue #17 owner-confirmed
  `scripts/autopilot-local merge` and interactive merge rules (source/docs current
  branch).
