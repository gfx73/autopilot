# Research 02 — Audit of the `gfx73/opencode-telegram-bot` fork against upstream

- **Date:** 2026-12-24
- **Task:** issue #44 (research audit of the Telegram bot fork changes and
  necessity; no code changes to this framework or to the bot)
- **Status:** complete; findings and recommendations documented
- **Author:** local Autopilot researcher
- **Bot clone inspected:** `~/opencode/opencode-telegram-bot` (read-only)
- **Sources accessed:** 2026-12-24 (local git refs of the fork clone; no web
  sources were needed)
- **Safety:** no pushes, fetches, tags, branches, PRs, issues, or file changes
  in the bot repository; no secrets/token/settings files read; tests/merge
  checks ran in disposable clones outside both repositories.

## 0. Executive summary

The current fork `main` (`bea301d`, tag `v0.31.0-autopilot.8`) is derived from
upstream `v0.31.0` (`3841f74`) and contains **no remaining Autopilot
job/merge/ship code paths** in the tracked tree: `src/autopilot/` is gone,
there are no `/jobs`, `/job`, `/ship`, or `/merge` command definitions/routes,
no `AUTOPILOT_*` environment parsing, no job config, and no settings toggle or
status line. What survives is a **generic session layer**:

1. `sessionUi` metadata parsing/validation and caching;
2. propagation of OpenCode session metadata through the V2 adapter/mappers/events;
3. unified `/sessions` + `/recent` browser with origin-chat task grouping,
   tags, statuses and project-filtered listing;
4. read-only handling for sessions whose folders no longer exist;
5. noninteractive-session suppression of permission/question prompts and
   background notices;
6. owner-confirmed session deletion;
7. fork metadata/provenance, CI matrix, and a fork-only GitHub Release
   workflow (no npm publishing);
8. i18n and tests for the above.

Net size vs `v0.31.0`: **120 files changed, +8,044 / −798** (25 added, 95
modified, 0 deleted; source 69 files +2,963/−454, tests 40 files +4,509/−209).
The current tree passes all fork checks in a disposable clone: **247 test
files / 4,026 passed / 7 skipped**, plus clean typecheck, lint, and build.

However, the fork is **2 upstream commits behind `upstream/main`** (`8425fb7`,
which adds `/opencode_update` and upgrade locking). A disposable merge of
`upstream/main` into the fork produced **zero conflicts** and passed all checks
(**249 test files / 4,042 passed / 7 skipped**), so the immediate sync is
cheap. The main risks are instead:

- the audit found one real correctness bug in session deletion (a failed delete
  of the *current* session leaves it detached/cleared) and a cold-cache
  suppression gap for background notices after reconnect/restart;
- `docs/fork.md` overstates the fork's scope ("limited to generic session
  features ... keep upstream behavior intact") and documents an impossible
  `git merge --ff-only upstream/main` sync command;
- leftover upstream-facing artifacts (`README.md` npm/ghcr instructions and
  badges, unchanged `.github/workflows/container-image.yml`) are misleading for
  the fork;
- substantial behavior changes and formatting churn in core upstream files
  (`session-list-service`, `recent-sessions-service`, menus/callbacks,
  `attach-service`, `messages-command`, etc.) create future upstream merge
  surface, even though today's merge is clean.

Most generic pieces (metadata propagation, `sessionUi` handling, noninteractive
suppression, browser grouping) are good upstream PR candidates; the deletion UI
and read-only missing-folder behavior are optional product features not needed
for the Autopilot runner/agent contract.

---

## 1. Baseline, refs, and drift measurements

All commands were read-only `git` queries in the existing fork clone; the only
writes were in disposable clones under the temp directory.

| Item | Verified value |
|---|---|
| Fork repo | `gfx73/opencode-telegram-bot` (`origin`), upstream `grinev/opencode-telegram-bot` |
| Fork `main` / HEAD inspected | `bea301d66f6bf83f9de2f2ba587d653521ead1e5` (`v0.31.0-autopilot.8`; tag object `4623154`) |
| Upstream baseline tag | `v0.31.0` = `3841f74546898cbc2968809b02810dd96f6ccec3` (merge-base of fork and upstream/main) |
| Upstream `main` ref | `8425fb7ecbd414d23048380f872bbbb210be744a` |
| Upstream commits not in fork | 2: `02eb4da feat(bot): add /opencode_update to run opencode upgrade (#328)`, `8425fb7 fix(bot): verify OpenCode upgrades and guard against incompatible or concurrent updates` |
| Fork commits since `v0.31.0` | 31 total, 19 non-merge |
| Fork vs `upstream/main` | 31 commits ahead, 2 behind |
| Diff `v0.31.0..HEAD` | 120 files, +8,044/−798; 25 A, 95 M, 0 D |
| Diff `upstream/main..HEAD` | 129 files, +8,046/−1,361 (includes the 2 missing upstream commits) |
| Breakdown vs `v0.31.0` | `src/`: 69 files +2,963/−454; `tests/`: 40 files +4,509/−209; `docs/`: 4 files +327; other (workflows/package/NOTICE/README/PRODUCT): 7 files +245/−135 |
| Existing fork tags | `v0.31.0-autopilot.1` … `v0.31.0-autopilot.8` |
| Old integration refs still present in clone | remote branches `origin/local/task-*` (including `local/task-issue-m1...`, `local/task-implement-task-b1..b5...`) from M1–M3b/B4/B5; old tags `.1`–`.7` also predate the B5 removal |
| Package metadata | `@gfx73/opencode-telegram-bot@0.31.0-autopilot.8`; bins `opencode-telegram` and `opencode-telegram-autopilot` |
| Framework pin | `DEFAULT_TELEGRAM_BOT_REF = "v0.31.0-autopilot.8"`; `autopilot.config.json` matches |

### 1.1 Fork commit sequence

| Commit | Subject | Status in current HEAD |
|---|---|---|
| `164a1d7` | chore(fork): bootstrap Autopilot fork metadata, CI, and release workflow | Fork identity/CI/release survive; `src/autopilot/` placeholder and hooks later removed |
| `eebfde3`, `6595ebb`, `5ba82ed`, `5bc7063` | M1–M3b: job journal monitor/renderer/commands, `/jobs`/`/job`/`/ship`, native `/merge` | **Removed by `daf6991`**; only history remains |
| `4c8e5bb` | feat(autopilot): add owner-confirmed session deletion to session menus | Survives as generic `session-delete*` modules after `daf6991` |
| `ebd9a0d`, `67482f7`, `daecf63` | release prep/auto-release workflow/`.3` bump | Release workflow survives |
| `4d3c4ce` | feat: add generic session metadata and project-filtered session listing | Survives (core) |
| `f74f34e` | release `.4` | Chore |
| `91f371e` | Unify `/sessions` and `/recent` session browser with `sessionUi` grouping and statuses | Survives (core) |
| `92e1fc6` | release `.5` | Chore |
| `2b0614f` | feat: show missing-folder sessions read-only and block continuation | Survives |
| `715ea52` | release `.6` | Chore |
| `db1d388` | Replace Autopilot job-session registry with generic noninteractive session metadata suppression | Survives (core) |
| `f45eeba` | release `.7` | Chore |
| `daf6991` | Remove Autopilot job, merge, and ship integration from the bot | 106 files, +270/−16,267; removed all `src/autopilot/*`, job/merge/ship commands/callbacks/tests/fixtures, settings toggle, status job line, and moved session deletion out of `src/autopilot/` |
| `bea301d` | chore(release): v0.31.0-autopilot.8 | Current release bump |

---

## 2. Necessity matrix by change group

Labels: **Necessary** (required for the documented fork/framework contract),
**Useful** (good improvement, upstreamable), **Optional** (owner-requested UX,
not needed for runner/agent integration), **Risky** (needs care/bug fix),
**Cleanup** (historical/technical debt).

| # | Group / commits | What was actually changed | Necessity | Risks / alternatives / notes |
|---|---|---|---|---|
| 1 | Fork metadata, provenance, package identity (`164a1d7`, release bumps) | `package.json` name `@gfx73/...`, version `-autopilot.N`, bin `opencode-telegram-autopilot` (kept `opencode-telegram`), repo/homepage/bugs, `files` adds `NOTICE`/`docs/fork.md`; `NOTICE`, README banner, `docs/fork.md`, release notes; unchanged MIT `LICENSE` | **Necessary** for fork identity/attribution; additive, low risk | Upstream README still carries npm badges, `npx @grinev/...`, global npm install and `ghcr.io/grinev` instructions — misleading for fork; author field remains `grinev` (acceptable attribution). |
| 2 | CI matrix (`164a1d7`) | `.github/workflows/ci.yml`: Node matrix `["22.14","24","26"]` | **Useful** (native `better-sqlite3`/engine compatibility); upstreamable | Low risk; adds CI time. |
| 3 | Release workflow (`164a1d7`, `67482f7`) | `.github/workflows/publish.yml` rewritten to never publish to npm/`@grinev`; guard `github.repository == gfx73/...`, package identity/version checks, auto-bump `-autopilot.N` commit/tag on `main` + atomic push, tarball + sha256 + GitHub Release; `workflow_dispatch` existing tag; `[skip release]` marker | **Necessary** because upstream workflow would publish to `@grinev` npm; release artifact is how framework pins the fork | Auto-commit/tag on `main` needs branch-protection exemption/`contents:write` (documented); auto-release runs on every `main` push unless skipped; only tested by static string assertions (`tests/autopilot/fork-bootstrap.test.ts:73-85`), not executed. `container-image.yml` was **not** updated and remains an upstream leftover (see §3.1). |
| 4 | V2 client/mappers/events metadata + project filter (`4d3c4ce`) | `src/opencode/v2/mappers.ts`: preserve `session.metadata`; `src/opencode/v2/events.ts`: keep `metadata` in state and emit in `session.created`; `src/opencode/v2/client.ts`: `SessionListParams.project`; `session-list-service.ts`: query real projects by `project` id, fallback to `directory` for virtual `dir_*` ids; new `session-project-id.ts` (moved hash helper) | **Necessary** for `sessionUi` to reach the bot from V2 and for grouped/task sessions across project locations; **Useful/upstreamable** (metadata propagation and project filter are generic) | Additive and typechecked; `client.session.list` generated API accepts `project`. Behavior change: `/sessions` for real projects now lists by project id (all locations) instead of current directory — broader than upstream; intentional per `docs/fork.md` but needs awareness. |
| 5 | `sessionUi` contract parser/cache + noninteractive suppression (`4d3c4ce`, `db1d388`) | New `session-ui-metadata.ts` (strict plain-object parsing, origin `ses_...` 1–64, boolean interactive, max 8 unique tags ≤32 chars, no control chars; plain object even `{}` marks task), `session-metadata-cache.ts` (remember/forget by id, parent chain inheritance, ancestor noninteractive precedence); hooks in `session-list`, `recent-sessions`, `global-project-sessions`, `session-browser`, `event-router`, `background-session-manager`, `background-notice-delivery`, `summary-aggregation-manager`, `interaction-handler`, `attach-service`, `session-metrics`, `message-history` | **Necessary** for headless runner task sessions (`interactive:false`, tags, origin) and suppressing duplicate permission/question/background noise; **Useful/upstreamable** generic contract | Cold-cache risk: after restart/reconnect, if no list/read/event for a noninteractive session happened yet, cache misses and background delivery can still send a notice (it remembers metadata but does not re-check `isSessionNonInteractive` after `session.get`); ancestor inheritance needs the ancestor cached (`isSessionNonInteractive` returns `false` on first missing ancestor). No live OpenCode round-trip test. |
| 6 | Unified `/sessions` + `/recent` browser, grouping, statuses (`4d3c4ce`, `91f371e`) | New `session-browser-service.ts` (299 lines), `session-browser-menu.ts` (261), `session-status-service.ts` (142); rewrites in `session-list-service.ts` (+80/−26), `recent-sessions-service.ts` (+50/−94), `session-selection-menu.ts`/`recent-selection-menu.ts`, `sessions-command.ts`/`recent-command.ts`, `session-callback-handler.ts`, `recent-callback-handler.ts`, `global-project-sessions-service.ts`; `session-cache-service.ts` refactor | **Necessary** for the documented `sessionUi` grouping/tag/read-only/delete UI contract; **Optional** in the sense that raw metadata could have been exposed without unifying menus; **Useful/upstreamable** as generic features | Largest rewrite surface of upstream code: task rows grouped under origin chat, orphan tag for unresolved origin, origin chat fetched via `session.get`, status glyphs, pagination, search statuses. Risks: extra API calls per search/listing (`loadSessionStatuses` + per-folder status/question/permission + parent-chain probes); behavior/markup change vs upstream; future upstream conflict hotspot. Tests extensive (`session-browser-service` 443 lines, `session-list-service` 283, menus 251, commands tests expanded). |
| 7 | Read-only missing-folder sessions (`2b0614f`) | `folder-presence-service.ts`: stop filtering missing folders in collectors, add `getFolderPresence`/`isReadOnlyDirectory`/`isSessionReadOnly` with per-listing cache; `readOnly` in list/recent/browser types; `attach-manager` readOnly flag; `attach-service` skips directory-scoped loads/event subscription/context refresh and marks idle; `project-switch-service` skips subscription; `event-router` ignores events for read-only attached session; `event-subscription-service` skips inbox/title reconcile; new `read-only-guard.ts`; guards across commands (`abort`, `goal`, `messages`), callbacks (`command-catalog`, `skills`, `context-control`, `goal`, `message-history`, `permission`, `question`), prompts (`prompt`, `prompt-queue-dispatch`, `prompt-handover`, `message-router`) | **Optional** product feature (not required for runner/agent task flow; owner-requested contract in fork.md/PRODUCT.md/framework docs); **if kept**, substantial guard surface | 72 files changed in the commit. Removing missing-folder filtering reverses an upstream intentional behavior (upstream hides sessions in filtered/missing folders; `PRODUCT.md`/README updated). Guards are scattered; audit found coverage broad and tests pass, but a centralized middleware/guard would reduce missed-path risk. `/messages` now works from `session.directory` even when it differs from current project and no longer emits `messages.session_project_mismatch` (deliberate per fork.md, broader than upstream). No live missing-folder test. |
| 8 | Session deletion (`4c8e5bb`, rehomed by `daf6991`) | New `session-delete-service.ts` (270 lines: `sdel:ask:<revision>:<index>`, UUID confirm/cancel, 120s TTL, chat/user/message scoped store), `session-delete-menu.ts` (82), `session-delete-callback-handler.ts` (607); delete buttons in session/recent/search rows; 10 new i18n keys ×14 locales; 735-line callback test | **Optional** UX feature, not needed for runner/agent contract; generic/upstreamable | **Risky bug:** `handleDeleteConfirm` calls `cleanupCurrentSession` (detach + clear current session + keyboard reset) **before** calling `session.delete`; if deletion fails with a non-404 error, only `restoreInteractionSnapshot` runs — the current session/attachment/keyboard are not restored. Also duplicate active/busy checks in the same handler (`~lines 524-544`), in-memory tokens lost on restart (unknown callback after reboot), large complex handler. Otherwise matches documented flow. |
| 9 | Removal of old Autopilot job/merge/ship integration (`daf6991` after M1–M3b; `db1d388` registry removal) | Deleted `src/autopilot/**` (job journal/store/renderer/monitor/config/sanitize/merge-flow/merge-service/types), job/merge/ship commands and callbacks, settings toggle, status active-jobs line, `AUTOPILOT_*` config/env parsing, job fixtures/tests; renamed deletion modules out of `src/autopilot/`; kept legacy settings cleanup | **Necessary cleanup** given the simplified architecture (runner/agent owns dispatch/worktrees/PRs/merge); no reason to keep 16k lines of dead integration in a generic bot | History still contains the old code in commits/tags `.1`–`.7` and remote `local/task-*` branches; current tree clean. Old release notes `.1`/`.2` still describe removed features (historical). No leftover runtime paths found; only deliberate `showAutopilotJobs` migration in `settings-store.ts`. |
| 10 | i18n (`91f371e`, `2b0614f`, `4c8e5bb`/`daf6991`) | 12 new keys ×14 locales (`sessions.read_only_badge`, `readonly.session_blocked`, 10 `sessions.delete.*`); 182 insertions | **Necessary** for localized UI/tests | All 14 dictionaries complete and placeholder tests pass; translations were not reviewed by native speakers. |
| 11 | Tests | +4,509/−209 across 40 test files; 10 new files; fork-bootstrap guard asserting removal of old layers; browser/list/metadata/delete/read-only/suppression suites | **Necessary**; good coverage of new behavior | Tests are offline mocks; no live OpenCode v2.2.5 or Telegram check; some tests are huge (delete callback 735, browser 443); gap for failed-delete-of-current-session and cold-cache/reconnect suppression. |
| 12 | Settings migration, comments, formatting churn | `settings-store.ts` deletes legacy `showAutopilotJobs` and rewrites `settings.json`; comment-only additions (`project-service.ts`, `types/session.ts`); Prettier rewraps in many touched upstream files (attach/event-subscription/project-switch/callbacks/etc.) | **Cleanup / mostly unnecessary** | One legacy-key migration is justified (avoid carrying old setting); unrelated formatting increases diff/future conflict surface with no behavior benefit. |

### 2.1 “Necessary vs optional” summary

- **Truly necessary for the Autopilot architecture / documented simplified fork:**
  fork identity + release guard, `sessionUi` metadata contract and propagation,
  noninteractive suppression, generic browser/grouping, removal of job/merge/ship
  integration, i18n/tests for those.
- **Useful, upstreamable, and lower maintenance if accepted upstream:**
  V2 metadata propagation (`mappers.ts`/`events.ts`), `sessionUi` parser/cache,
  noninteractive suppression, V2 project-filtered listing, shared status/browser
  service, CI matrix.
- **Optional product features (not required for runner/agent dispatch/merge):**
  read-only missing-folder sessions and session deletion UI (both are owner
  requests and are documented, so keep only if the owner still wants them);
  they account for the majority of the fork's added code and guard surface.
- **Harmful/misleading if left as-is:** `docs/fork.md` sync instruction
  (`--ff-only`), README upstream npm/ghcr guidance, dead upstream
  `container-image.yml`, deletion failure bug, cold-cache suppression gap,
  formatting churn.

---

## 3. Required deep checks

### 3.1 Leftover traces of old Autopilot job/merge/ship integration

Search of the current tree (excluding `.git`, `.autopilot` worklog, release
notes, docs history):

- `git grep -nE 'autopilot|AUTOPILOT|/jobs|/job|/ship|/merge' -- src .env.example package.json README.md PRODUCT.md docs/fork.md`
  found:
  - `docs/fork.md` references only "removed", "no `/jobs`...", release/version
    strings;
  - `package.json` version/bin; `README` fork banner;
  - **no matches in `src/` for `AUTOPILOT_*` or job/merge/ship command names**.
- `src/bot/commands/definitions.ts` contains no `jobs/job/ship/merge`; only
  upstream commands plus versioned ones (`usage`, `reload`, `goal`).
- `src/bot/routers/command-router.ts`, `callback-router.ts`,
  `menus/settings-menu.ts`, `status-command.ts`, `src/config.ts`,
  `.env.example`, `src/bot/middleware/interaction-guard-decision.ts` have no
  job/merge/ship routes/toggles/env parsing.
- Intentional legacy trace: `src/app/stores/settings-store.ts:542-545` removes
  a stored `showAutopilotJobs` key from old `settings.json` (and triggers
  rewrite); tested in `tests/app/stores/settings-store.test.ts:111-123`. This
  is safe cleanup, not a live feature.
- Removed layers are explicitly guarded by
  `tests/autopilot/fork-bootstrap.test.ts:97-154` (asserts `src/autopilot`
  absent, removed command/callback files absent, `AUTOPILOT_` prefix and
  `.autopilot/jobs` absent from source, no removed env names, `autopilot.`
  i18n keys gone, callback router rejects `autopilot:` and accepts `sdel`).
- Historical artifacts still present (not runtime leftovers):
  - old release notes `docs/release-notes/v0.31.0-autopilot.1.md` (mentions
    `src/autopilot/` placeholder) and `.2.md` (mentions "active Autopilot jobs
    referencing the session block deletion") — historical, now stale versus
    current code;
  - `docs/JOURNAL.md` and `docs/fork.md` descriptions of removed features;
  - fork git history/tags `.1`–`.7` and remote `local/task-*` branches still
    contain the old `src/autopilot/` modules. Only tag `.8` (and current
    `main`) is the slimmed generic bot; framework pin is `.8`.
- Old job-related config keys in framework were already removed in this repo
  (framework `tests/test_sync.py` asserts generated setup script has no
  `AUTOPILOT_*` job env; current setup template writes only upstream/generic
  bot env keys).
- Dead upstream artifact: `.github/workflows/container-image.yml` is unchanged
  from `v0.31.0`; it still accepts `vX.Y.Z`/`vX.Y.Z-rc.N` tags (fork tags are
  `vX.Y.Z-autopilot.N`), can be triggered manually, and is not called by the
  new `publish.yml`. Low risk automatically (no push trigger), but it is a
  leftover that can fail or publish a fork image unexpectedly on manual
  dispatch; document/disable or adapt it.

### 3.2 Generic upstream functions rewritten or altered

`git diff --name-status v0.31.0..HEAD` shows **0 deleted files** and 95
modified files; the fork is additive vs its baseline, but not “only generic
session features” either:

- **Necessary behavior hooks (small/minimal):**
  - `src/opencode/v2/{mappers,events,client}.ts` — metadata propagation + project filter;
  - `src/app/managers/{background-session-manager,summary-aggregation-manager,attach-manager,session-metrics-manager}.ts` — cache/suppression/readOnly state;
  - `src/app/services/event-router.ts`, `event-subscription-service.ts`, `attach-service.ts`, `project-switch-service.ts`, `message-history-service.ts` — metadata/readOnly hooks.
- **Largest conscious rewrites / behavior changes:**
  - `src/app/services/session-list-service.ts` (+80/−26): projectID listing vs directory, missing-folders kept, `sessionUi` mapping;
  - `src/app/services/recent-sessions-service.ts` (+50/−94): status logic split into `session-status-service.ts`, missing-folders kept, metadata attached, `RecentSessionInfo` extended;
  - `src/app/services/global-project-sessions-service.ts`: no longer filters missing folders; remembers metadata;
  - `src/bot/menus/{session-selection-menu,recent-selection-menu,session-browser-menu}.ts` + commands/callbacks: unified renderer and menu revisions, search statuses, delete buttons;
  - `src/bot/commands/messages-command.ts`: removed `session_project_mismatch` block; loads by `session.directory` and allows `/messages` when no project selected if session read-only;
  - `src/bot/callbacks/session-delete-callback-handler.ts` (new, 607 lines) and related generic modules; deletion moved out of `src/autopilot` in `daf6991`;
  - `src/app/services/folder-presence-service.ts`: `collectFromPresentFolders` → `collectFromFolders` (no longer drops missing folders), cache helpers;
  - `src/app/stores/settings-store.ts`: legacy `showAutopilotJobs` removal.
- **No-op/refactor/formatting churn (avoid where possible):**
  - `project-service.ts`/`types/session.ts` comment-only edits;
  - Prettier rewraps in many modified files (e.g. `attach-service`, `event-subscription-service`, `project-switch-service`, callbacks, `prompt.ts`); these don't affect behavior but enlarge upstream conflict surface.

### 3.3 Drift and future upstream sync effort

- Current drift: **2 upstream commits behind** (`opencode_update` feature and
  upgrade verification); fork is 31 commits ahead/31 total including merges.
- Measured disposable merge experiment:
  - cloned fork `main` into a temp directory; fetched `upstream/main` from a
    temp mirror and ran `git merge --no-commit --no-ff refs/remotes/upstream/main`;
  - **0 conflicts**; auto-merged `PRODUCT.md`, `README.md`, all 14 i18n files
    and adopted upstream `src/bot/commands/opencode-update-command.ts`,
    `src/opencode/upgrade-lock.ts`, `src/opencode/process.ts`,
    `tests/...opencode-update*`/`process-upgrade*`;
  - on the merged tree: `npm ci`, `npm run typecheck`, `npm run lint`,
    `npm run build`, `npm test` all exit 0; **249 test files, 4,042 passed,
    7 skipped** (versus 247/4,026/7 on fork HEAD).
- So the immediate upstream sync is low-effort, but:
  - `docs/fork.md:63-70` tells maintainers `git merge --ff-only upstream/main`,
    which **cannot work** once both histories have commits (already true now:
    fork is not a fast-forward of upstream/main and upstream/main is not a
    fast-forward of fork). Replace with a regular merge (or documented
    rebase/cherry-pick policy) and update baseline metadata after merging.
  - Future sync risk is concentrated in the files the fork rewrote
    (`session-list-service`, `recent-sessions-service`, menus, callbacks,
    `messages-command`, `attach-service`, `settings-store`, all 14 i18n
    dictionaries, `opencode/v2/*`). Any upstream change touching those files
    can conflict; keeping additions modular, avoiding formatting churn, and
    upstreaming generic pieces reduces this.
- Old release tags/branches are not a merge problem for `upstream/main`; they
  are only confusion surface for users who pin `.1`–`.7`.

### 3.4 Contract conformity

Reference contracts: framework `AGENTS.md:180-239`, `README.md:45-70,180-210`,
`docs/AUTOPILOT.md:260-340,724-757,860-880`,
`docs/FRAMEWORK.md:42,370-431`; bot `docs/fork.md` and `docs/JOURNAL.md`.

| Contract claim | Implementation check | Verdict |
|---|---|---|
| Framework: fork is generic client; sessionUi `origin`/`interactive`/`tags`; grouped `/sessions`/`/recent`; read-only missing folders; suppression for `interactive === false`; owner-confirmed deletion; no job/merge/ship/native commands; no `AUTOPILOT_*` env | Code matches the simplified architecture: no old commands/env/job store; new generic modules implement features; framework setup pin `.8`; setup template has no `AUTOPILOT_*` keys; current framework docs have no stale native `/merge` claims | **Conforms** at high level. `sessionUi` validation matches framework `sanitize_session_metadata` limits (`ses_` 1–64, bool, ≤8 unique tags ≤32, no control chars); framework omits empty cleaned metadata, bot treats `{}` as task only if sent by another client (documented in `docs/fork.md:41-43`). |
| `docs/fork.md`: “fork changes limited to generic session features ... keep upstream behavior intact” | Fork also changes `/sessions` scope (projectID vs directory), `/messages` mismatch behavior, missing-folder filtering, README/PRODUCT, menus; formatting churn | **Overstated**; doc needs update or scope reduced. |
| `docs/fork.md`: sessionUi parsing/validation, grouping, orphan tag, status, readOnly derivation, delete UX, legacy settings | Code largely matches; tests cover parser limits, browser rows/grouping/orphan, read-only guards, delete tokens/stale/menu refresh | **Mostly conforms**, with two caveats below. |
| `docs/fork.md`: permission/question prompts + background notifications suppressed for `sessionUi.interactive === false` | `summary-aggregation-manager` ignores question/permission for noninteractive session/root; `background-session-manager` `shouldIgnoreSession`; `interaction-handler` guards; metadata cached from events/lists/get | **Conforms while cache is warm**; cold-cache/restart edge (below) can still leak a background notice. |
| `docs/fork.md`: read-only sessions viewable; continuation blocked paths enumerated; `/abort` local success; `/messages` works from session dir; `/new` still refuses missing project | Guard checks present in prompt/router/queue/handover, commands (`abort`,`goal`,`messages`), callbacks (`command/skills/context-control/goal/message-history/permission/question`), attach/event subscription; tests pass | **Conforms** for inspected paths; broad guard surface is maintenance risk. Attachment confirmations are blocked via prompt/message paths; `/messages` broadening is intentional per docs. |
| `docs/fork.md`: deletion confirmation, single-use tokens, busy guard, current-session cleanup, menu refresh; cancel leaves menu/selection untouched | Tokens/revisions/TTL/scoping/refresh implemented and tested; cancel deletes only confirmation message (`cancelMenu`), original menu stays; current cleanup matches | **Bug found:** failed delete of current session after cleanup does not restore session/attachment (only interaction snapshot). Also duplicate checks in handler. |
| `docs/fork.md` upstream sync: `git merge --ff-only upstream/main` | Fails logically with diverged history; current fork is 2 commits behind upstream/main | **Incorrect instruction**; needs regular merge + baseline update. |
| `README.md` fork usage / `docs/fork.md`: fork never publishes to npm, pinned tarball install | `publish.yml` guards against `@grinev`/npm; README still has upstream npm/ghcr install badges/instructions | Release workflow **conforms**; README docs **misleading**. |
| `docs/fork.md`: old Autopilot job/merge/ship removed in full; no env parsed/stored | No source/env/commands remain; only historical docs/tags/branches and `showAutopilotJobs` settings migration (documented in JOURNAL, not fork.md) | **Conforms**; add legacy-setting note / historical tag note if desired. |

---

## 4. Findings and prioritized recommendations

### P1 — correctness / operational

1. **Fix delete-current-session failure path:** move
   `cleanupCurrentSession` after successful `session.delete`, or snapshot and
   restore current session/attachment/keyboard on non-404 error; remove
   duplicated active/busy checks around
   `src/bot/callbacks/session-delete-callback-handler.ts:~524-544`. Add a test
   where `session.delete` rejects and the current session remains attached.
2. **Harden noninteractive suppression on cold cache/reconnect:**
   `background-notice-delivery.ts` should re-check
   `isSessionNonInteractive(notification.sessionId)` after
   `resolveNoticeSession` (which already calls `rememberSessionMetadata`), and
   warm metadata cache on reconnect/startup (for example via
   `loadEligibleGlobalSessions`/recent list) or fetch session metadata before
   presenting pending prompts. Add a test for an unknown noninteractive
   session receiving a background notice without prior list/event cache.
3. **Sync upstream/main and fix docs/fork.md sync instructions:** merge the 2
   upstream commits (clean today), then update baseline/version references
   (`NOTICE`, `docs/fork.md`, `README.md`, `package.json`) and replace
   `--ff-only` with a regular `git merge upstream/main` (or documented rebase
   policy). Re-pin framework only after a new fork release tag.
4. **Fix fork docs/leftover upstream artifacts:** update README npm/ghcr
   install references to fork tarball/source instructions or label them
   upstream-only; adapt or remove the dead upstream
   `.github/workflows/container-image.yml`; document that old fork tags
   `.1`–`.7` contain removed integration and only `.8+` is the generic bot;
   optionally mark old releases/notes or clean obsolete `local/task-*` remote
   branches (tags should stay immutable).

### P2 — reduce future maintenance

5. **Reduce upstream conflict surface:** revert formatting-only churn in
   touched upstream files; keep `sessionUi`/metadata/suppression additions in
   small modules; avoid reworking upstream menus where a thin adapter suffices.
   Prefer `project` listing change / metadata propagation / noninteractive
   suppression as upstream PRs.
6. **Consider upstream PRs for generic features:** V2 `metadata`
   preservation (`mappers.ts`/`events.ts`), `sessionUi` parser + noninteractive
   suppression, shared session status/browser, and `project` list filter are
   generic and likely acceptable upstream; keeping read-only/deletion fork-only
   (or upstreaming them later) shrinks the fork.
7. **Add a live/synthetic integration check** (not just mocks) on OpenCode
   v2.2.5: create a session with `metadata.sessionUi` in a fake folder, verify
   it appears in list/events with metadata, is grouped under origin, and its
   permission/question/background notice is suppressed; this validates the
   external OpenCode contract assumption behind the fork. No live test was
   performed in this audit.

### P3 — optional simplifications (owner decision)

8. **Read-only missing-folder feature** is large and touches 72 files with
   guards scattered across commands/callbacks/prompts; if the owner does not
   need it, reverting `2b0614f` (plus related parts of `folder-presence`/
   `messages-command`) would remove the largest behavior/merge surface. If
   kept, centralize the read-only guard to reduce missed-path risk.
9. **Session deletion UI** is a generic nice-to-have; if kept, simplify the
   607-line handler/service structure and fix P1.1; if not needed, reverting it
   removes ~960 source lines + 735 test lines + 10 i18n keys ×14 locales.
10. **Legacy `showAutopilotJobs` migration** in `settings-store.ts` can stay
    for one migration window; remove after consumers have started clean, or
    document it in `docs/fork.md` if kept.

---

## 5. Verification commands and outputs (appendix)

Read-only inspection in `/Users/khuzinja/opencode/opencode-telegram-bot`:

```bash
git rev-list --count v0.31.0..HEAD                       # 31
git rev-list --count --no-merges v0.31.0..HEAD           # 19
git rev-list --left-right --count upstream/main...HEAD   # 2  31
git diff --shortstat v0.31.0..HEAD                       # 120 files changed, 8044 insertions(+), 798 deletions(-)
git diff --shortstat upstream/main..HEAD                 # 129 files changed, 8046 insertions(+), 1361 deletions(-)
git diff --name-status v0.31.0..HEAD | awk ...           # 25 A, 95 M, 0 D
git diff --numstat v0.31.0..HEAD | awk ...               # src 69/+2963/-454; tests 40/+4509/-209; docs 4/+327; other 7/+245/-135
git show-ref --tags | grep autopilot                     # v0.31.0-autopilot.1 .. .8 present
```

Disposable clone verification (outside the bot repo, temp npm cache, Node
v26.15.1 / npm 11.21.3):

| Tree | `npm ci` | `typecheck` | `lint` | `build` | `npm test -- --reporter=dot` |
|---|---|---|---|---|---|
| Fork `main` (`bea301d`) | exit 0 | exit 0 | exit 0 | exit 0 | exit 0 — 247 files, 4,026 passed, 7 skipped |
| Fork + merge `upstream/main` (`8425fb7`) | exit 0 | exit 0 | exit 0 | exit 0 | exit 0 — 249 files, 4,042 passed, 7 skipped; merge had 0 conflicts |

Limitations: all fork tests are offline/mocked; no live Telegram Bot API, no
live OpenCode v2.2.5 metadata round-trip, and workflow shell steps were
reviewed statically, not executed on GitHub Actions. The merge experiment
covers only the current two upstream commits.
