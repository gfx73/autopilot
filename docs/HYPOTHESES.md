# Hypotheses and research board

This file is the shared research backlog for both lanes. The local research
agent updates it; the cloud agent may add ideas via issues and pick up small
items. Keep entries short and evidence-based.

Status values: `proposed` → `running` → `validated` | `rejected` |
`inconclusive`.

## Template

```markdown
### H-000 — Short question
- **Status:** proposed
- **Why it matters:** one sentence
- **Hypothesis:** falsifiable statement
- **Method:** experiment, benchmark, docs/source check, or prototype branch
- **Result:** measured observation and links (PR, log, commit)
- **Decision:** adopt / iterate / drop
```

### H-001 — A vendored pinned framework with hash checks beats a git submodule
- **Status:** validated
- **Why it matters:** cloud agents must inspect framework sources with only the
  project repository token, and drift must be detectable.
- **Hypothesis:** copying the framework into `autopilot/`, pinning its tree
  hash and generated file hashes in `autopilot.lock.json`, and failing `check`
  on any mismatch gives cloud-agent visibility and deterministic drift checks
  without nested submodule auth.
- **Method:** implemented in `src/autopilot_lane/sync.py`; tested in
  `tests/test_sync.py` (vendor/update, tampered `autopilot/` tree fails check
  and sync, stale/missing generated files fail check, missing lock entry fails
  check).
- **Result:** validated. `check` returns non-zero for stale/missing generated
  files, tampered vendored files, version/commit/lock-entry mismatches, and
  passes after `sync`/`update`; the full suite runs offline in a few seconds.
- **Decision:** adopt vendored pinned model; no submodule.

### H-002 — A static generated marker keeps the compiled gh-aw lock portable
- **Status:** validated
- **Why it matters:** consumers should receive a ready compiled workflow without
  running gh-aw or drifting on per-project hashes.
- **Hypothesis:** a fixed `DO NOT EDIT` comment inside workflow frontmatter
  (no project/SHA interpolation) yields identical frontmatter/body hashes and
  therefore a byte-identical `.github/workflows/repo-assist.lock.yml` for every
  project; per-file SHA/version headers can still mark agents, prompts, and
  scripts.
- **Method:** compiled `repo-assist.md` with gh-aw v1.5.4 in the framework repo
  (`gh aw compile repo-assist`), copied the lock + `actions-lock.json` via
  `sync` to `game-trader`, and ran `gh aw validate repo-assist` there.
- **Result:** validated (2026-12-23): `gh aw validate repo-assist` passes in
  `game-trader` with the upstream-compiled lock; `scripts/autopilot check`
  passes in both repos. Finding: with gh-aw's fuzzy `schedule: daily`, the
  generated cron is scattered per repository (`6 23` in autopilot-lab,
  `20 3` in autopilot, `49 3` in game-trader), so recompiling in a consumer
  differed from the upstream lock by the cron line. Fixed by pinning an
  explicit daily cron (`23 4 * * *`) in the workflow source; recompiling in the
  framework and in `game-trader` now yields byte-identical locks.
- **Decision:** adopt static workflow marker + explicit cron; recompile
  upstream on any workflow template change.

### H-003 — Cloud Repo Assist can route framework improvements via project issues
- **Status:** running
- **Why it matters:** cloud agents have a single-repository token and cannot
  open issues/PRs in the upstream `gfx73/autopilot` (publicly readable, but
  write access requires auth/permission).
- **Hypothesis:** an `AGENTS.md` rule plus a structured issue template labelled
  `autopilot-upstream` and prompt-level coordination rules let cloud agents file
  actionable framework proposals in the project without editing `autopilot/` or
  generated files; local agents/owner forward them upstream, and the loop closes
  with `scripts/autopilot update`.
- **Method:** implementation in workflow source, `AGENTS.md`, issue template,
  labels script, and docs; first live cloud run in `game-trader` to be observed
  after the next scheduled/label-triggered run; end-to-end forwarding to be
  exercised on the initial upstream `proposal` issues.
- **Result:** tooling and documentation in place; live cloud-agent behaviour
  still to be confirmed.
- **Decision:** pending live verification.

### H-004 — Static generated headers eliminate mechanical update churn
- **Status:** validated
- **Why it matters:** embedding the upstream commit/version in every generated
  file's `DO NOT EDIT` header made consumer `scripts/autopilot update` PRs
  touch dozens of files even when generated content was unchanged.
- **Hypothesis:** moving the pin exclusively to `autopilot.lock.json` and using
  a static marker (no commit/version) for all generated files keeps lock
  hashing deterministic and makes version-only or framework-commit-only
  updates leave generated files untouched, while template changes still
  regenerate only affected files.
- **Method:** `GENERATED_HEADER` static marker in `src/autopilot_lane/sync.py`;
  regression tests in `tests/test_sync.py`
  (`test_generated_headers_are_static_and_contain_no_commit_or_version`,
  `test_version_only_bump_does_not_churn_generated_files`, update summary
  compare URL/counts/capped-list tests, self-hosted static header check).
- **Result:** validated (2026-12-23): a version-only upstream bump reports
  `generated files changed: 0` and identical generated files/hashes; a template
  edit updates only that generated file; `sync`/`check`/`update` remain
  deterministic and all tests pass offline.
- **Decision:** adopt static headers for all generated files; compile the
  upstream pin only in `autopilot.lock.json`.

### H-005 — OpenCode v2 server SSE is the right live-progress source for local jobs
- **Status:** validated
- **Why it matters:** the interactive Telegram bot shows live reasoning and
  streaming assistant text; `opencode run --format json` does not emit
  reasoning deltas and only emits completed `text` at step end, so CLI
  parsing cannot reproduce the bot chat experience.
- **Hypothesis:** a small stdlib client for the local OpenCode v2 HTTP/SSE
  API (service-registry discovery, `POST /api/session` in the worktree dir,
  `POST /api/session/{id}/prompt`, `GET /api/event` SSE, `permission.asked`
  auto-reply `once`) yields live `session.reasoning.delta` /
  `session.text.delta` / `session.tool.*` / `session.execution.*` events and
  can replace CLI parsing as the default progress source while keeping a CLI
  fallback for environments without the server.
- **Method:** inspected the installed bot's protocol reference and local
  server OpenAPI schema; implemented `src/autopilot_lane/opencode_server.py`
  with offline fake-server/fake-event tests; ran a live tiny synthetic probe
  (temp directory, `build` agent, prompt `Think briefly, then reply with the
  single word PONG. Do not use any tools.`) against OpenCode v2.2.5.
- **Result:** validated (2026-12-23): the live SSE stream delivered
  `server.connected`, `session.reasoning.started/delta/ended`,
  `session.text.started/delta/ended`, `session.step.*`,
  `session.execution.succeeded`; parser produced safe `reasoning_*`, `text_*`,
  `idle` events and `final_text = "PONG"` with exit 0. Unit/integration tests
  cover discovery, auth, session/prompt/interrupt/permission calls, event
  translation/dedupe/redaction, timeout abort and runner job/report state.
- **Decision:** adopt v2 server event streaming as the default live-progress
  source; keep the documented CLI fallback (`opencode.transport=auto`).

### H-006 — A TypeScript fork of opencode-telegram-bot + file job journal replaces Python Telegram
- **Status:** validated
- **Why it matters:** the local lane currently duplicates the upstream bot's
  Telegram transport, streaming, formatting, throttle, and permission handling in
  Python, while the owner's primary chat interface is the TypeScript
  `@grinev/opencode-telegram-bot`; duplicated layers drift and split behavior.
- **Hypothesis:** all Telegram functionality can live in one TypeScript fork of
  `grinev/opencode-telegram-bot` (separate public repo, pinned install) and the
  Python runner can stop calling the Bot API, emitting a durable sanitized job
  journal (`.autopilot/jobs/<id>.json` + `<id>.events.jsonl`) that the fork
  renders with its existing streaming/formatting primitives, including
  `full`/`compact`/`slim`/`off` modes, subagent child sessions, `/jobs`/`/job`,
  and owner-confirmed `/merge`.
- **Method:** cloned upstream at tag `v0.31.0`
  (`3841f74546898cbc2968809b02810dd96f6ccec3`) and inspected source; ran
  `npm ci`, `npm run build`, `npm run typecheck`, `npm run lint`, and `npm test`
  in a temp clone (temp npm cache; Node v26.15.1/npm 11.21.3); inventoried the
  Python Telegram stack and mapped each feature; compared separate fork,
  submodule/vendoring, and patch/upstream options against H-001/H-002
  precedent. Full report:
  [`docs/research/01-telegram-bot-consolidation.md`](research/01-telegram-bot-consolidation.md).
- **Result:** validated (2026-12-23). Upstream v0.31.0 already has the exact
  1s/2s/5s/10s progressive throttle, rich/plain rendering and 4096-safe
  chunking/fallback, expandable reasoning entities, inline permission/question
  menus, session attach/background tracking, scheduled `/task` tasks, and
  subagent cards (including child completion/error). Its suite passes locally:
  237 test files / 3916 passed / 7 skipped (upstream `main`, two commits ahead,
  adds `/opencode_update`: 239 files / 3932 passed / 7 skipped); build,
  typecheck, and lint pass. Gaps are framework-specific: job journal/modes,
  `/jobs`/`/job`, native `/merge`, `/ship` (currently rejected as an unknown
  command), multi-project job scanning, and child-session journal tracking
  (Python `V2EventTranslator._belongs` drops child sessions). The Python side
  has ~4.4k lines of Telegram/streaming coupling (`notifications.py` 1692
  lines, `test_notifications.py` 1530 lines). Separate fork beats
  submodule/vendoring (H-001/H-002: no nested git/cloud-agent auth barrier and
  no Node source bloat in every consumer `autopilot/` snapshot); file journal
  beats local IPC because it is durable, auth-free, and covers CLI/launchd/
  queue/offline jobs.
- **Decision:** adopt a public separate fork (`gfx73/opencode-telegram-bot`,
  MIT/attribution preserved, pinned tag/install wrapper, app home kept for
  settings state) and the file job journal contract; Python keeps
  runner/OpenCode control but loses all Bot API/credential/formatting code.
  Implementation plan and milestones are in the report.
- **Implementation note (2026-12-23, issue #30):** M2 implemented in this
  framework repo — `src/autopilot_lane/job_events.py` (schema-1 sanitized
  journal writer + safe formatting/parser), runner journal/final emission with
  `final_answer`/`journal_final_written`, child/subagent tracking and child
  permission auto-approval in `opencode_server.py`, removal of
  `notifications.py`/Bot API/credentials/HTML/throttle/notifier code, config
  cleanup + fork pin/merge variables, tests (`tests/test_job_events.py`,
  updated `tests/test_opencode_server.py`).
- **Validation note (2026-12-23, M0–M5 complete):** fork
  `gfx73/opencode-telegram-bot` was created from upstream `v0.31.0`; M1–M3b
  (journal monitor/renderer/modes, V1 contract fixtures in PR #3, `/jobs`,
  `/job`, owner-confirmed native `/merge`, `/ship`, `/settings`, i18n/tests)
  shipped in fork PRs #2–#5. Release tag `v0.31.0-autopilot.1` is published
  with a source/built tarball + sha256. Framework M2 (PRs #32/#33) removed
  Python Telegram delivery and added the journal emitter; M4 (PR #34) added
  the setup/launchd pin, discovery, and migration runbook; M5 (this change)
  finished docs/prompts/AGENTS/README cleanup and the consumer migration
  guidance. Owner cutover completed on the Mac: legacy npm bot stopped, fork
  installed at `~/.local/share/autopilot/opencode-telegram-bot`, app-home
  `.env` merged with `AUTOPILOT_*` keys, launchd label
  `com.autopilot.framework.telegram-bot` running. The job-journal contract is
  verified end-to-end across the Python fixtures/tests and the fork's suites
  and commands; no fork-side milestones remain open.

### H-007 — GitHub auto-delete head branches plus conservative cleanup removes merged branches safely
- **Status:** validated
- **Why it matters:** repository setting `delete_branch_on_merge` is `false` in
  `gfx73/autopilot`; 10 merged-PR `local/*` branches and 4 stale local merged
  branches had accumulated by 2026-12-23 05:02 UTC, and cloud-lane PRs rely
  entirely on this setting because they have no post-merge deletion logic.
- **Hypothesis:** enabling GitHub's `delete_branch_on_merge` (UI/`gh repo edit
  --delete-branch-on-merge`/REST `PATCH` `delete_branch_on_merge=true`) is the
  correct baseline for all merge paths, while an explicit, conservative
  owner-run cleanup command (PR-state + ancestry checks, prefix scoping,
  open-PR/stacked-base protection, no automatic closed-unmerged deletion) is the
  right complement for stale local/remote branches left by closed PRs, failures,
  or UI merges performed with deletion off.
- **Method:** primary-source review (GitHub Docs automatic branch deletion,
  deleting/restoring PR branches, REST update-repository docs, `gh repo edit`
  manual/help) plus read-only inspection of the repo (`gh api
  repos/gfx73/autopilot`, branch/PR lists, `git merge-base` ancestry, worktrees)
  and `LocalRunner.merge`/cleanup code; full analysis and design in
  `docs/research/2026-12-23-automatic-branch-deletion.md`.
- **Result:** validated (2026-12-23, 05:02 UTC): `delete_branch_on_merge=false`;
  11 remote `local/*` branches remained (10 from merged PRs, 1
  closed-unmerged); 4 stale local merged branches existed; one merged PR branch
  (#15) advanced by a post-merge VERSION bump commit so ancestry alone is
  insufficient and PR state must be checked. PR #23 merged during the research
  and its branch was also left behind. GitHub docs confirm the setting deletes
  head branches only on merged PRs, is subject to branch protection/rules, uses
  the fork's setting for fork PRs, and branches referenced by open PRs cannot be
  deleted. The `merge` command already passes `--delete-branch` but lacks
  open-child/base-PR and remote-deleted verification guards; `sync`/`doctor` are
  not appropriate mutation points.
- **Decision:** adopt the documented recommendation (enable setting for framework
  and consumers; keep `merge --delete-branch` with stacked-base safeguards;
  follow-up explicit cleanup command, read-only `doctor` warning, and setup
  docs); no settings/branches changed in the research task.

### H-008 — OpenCode v2 `ask` permissions let one interactive orchestrator be permissive while the headless worker stays strict
- **Status:** validated
- **Why it matters:** the local lane needs an owner-chat orchestrator that can
  act on direct explicit requests (merge via runner, push/tags, issues/labels,
  workflow/protected-doc edits, direct edits) without weakening task-mode
  headless runs, which must stay hard-restricted.
- **Hypothesis:** OpenCode v2 agent frontmatter supports `effect: ask`
  (`Permission.Effect` = allow/deny/ask) rendered as an approval prompt (inline
  approve/deny in the Telegram bot fork) and evaluated by rule order, so we can
  split `autopilot` (secrets/sudo deny, risky actions ask) from a generated
  `autopilot-worker` (all previous denies, no ask) selected by `agent.task_agent`.
- **Method:** inspected the local OpenCode v2.2.5 binary schema
  (`Permission.Effect` union `allow|deny|ask`, `Permission.Rule`
  `{action, resource, effect}`), generated both agents and ran
  `opencode debug agents` to confirm the frontmatter parses (`autopilot` rules
  as `ask`, `autopilot-worker` as `deny`); added offline tests parsing generated
  frontmatter, config validation, runner agent selection/CLI precedence, and
  prompt rules.
- **Result:** validated (2026-12-23): both profiles parse and select as
  designed; runner defaults to `autopilot-worker` for headless modes while
  `--agent`/`AUTOPILOT_AGENT` override for non-interactive agents; the runner
  refuses selecting the interactive profile for headless runs (its `ask` rules
  would otherwise be auto-approved under `--auto`) and config validation
  requires `task_agent != default_agent`; task-mode/merge guards and suite pass.
- **Decision:** adopt variant C (interactive `ask` orchestrator + strict
  `autopilot-worker`).

### H-009 — The generic sessionUi bot fork stays syncable with upstream and has no runtime job/merge/ship traces
- **Status:** validated (scope: current fork HEAD `v0.31.0-autopilot.8` and
  current `upstream/main` `8425fb7`; future upstream changes may need recheck)
- **Why it matters:** the fork adds generic session features to a fast-moving
  upstream TypeScript bot; unreviewed drift or leftover old integration would
  make upstream sync expensive and could reintroduce duplicate/racy Telegram
  behavior.
- **Hypothesis:** after removing the earlier Autopilot job/merge/ship layer
  and keeping only generic `sessionUi`/browser/read-only/suppression/deletion
  features, the fork has no runtime job/merge/ship traces, its checks pass, and
  the current `upstream/main` merges without conflicts with the suite still
  green.
- **Method:** read-only `git log/diff` and grep audit of
  `~/opencode/opencode-telegram-bot`; disposable clone checks
  (`npm ci`, `typecheck`, `lint`, `build`, `npm test -- --reporter=dot`); a
  disposable `git merge --no-commit --no-ff upstream/main` and re-run of the
  same checks. Full report:
  [`docs/research/02-telegram-bot-fork-audit.md`](research/02-telegram-bot-fork-audit.md).
- **Result:** validated (2026-12-24). Fork HEAD `bea301d` vs `v0.31.0`:
  120 files, +8,044/−798 (69 src files, 40 test files); no `src/autopilot/`,
  no `/jobs`/`/job`/`/ship`/`/merge` definitions/routes, no `AUTOPILOT_*`
  parsing in source; only legacy `showAutopilotJobs` settings migration and
  historical docs/tags/branches remain. Fork HEAD checks pass: 247 test files,
  4,026 passed, 7 skipped. It is 2 upstream commits behind `upstream/main`;
  merging those into a disposable clone produced 0 conflicts and passed after
  merge: 249 test files, 4,042 passed, 7 skipped. Findings: `docs/fork.md`
  sync uses impossible `--ff-only`; README/`container-image.yml` have upstream
  leftovers; deletion of current session does not restore selection on a
  non-404 delete error; background-notice delivery lacks a post-fetch
  noninteractive recheck on a cold metadata cache; read-only and deletion
  features are optional product scope with large guard/diff surfaces.
- **Decision:** keep generic metadata/suppression/browser core (consider
  upstream PRs), fix the P1 bugs/docs, sync `upstream/main` via regular merge
  and update the baseline pin; consider reverting or simplifying read-only and
  deletion features if the owner does not require them.

### H-010 — Existing MCP/OSS tools cover the local-lane pieces but not the proposed global MCP adapter over LocalRunner
- **Status:** validated (survey scope: 2026-12-25, revised 2026-12-25 per owner
  clarification; stars/activity are a GitHub API snapshot, no tools installed or
  benchmarked)
- **Why it matters:** the proposal is a single globally installed local-lane MCP
  server over `LocalRunner`, available in any project session (default project
  = session workspace/cwd; explicit project argument/alias to switch), with an
  issue-label queue, blocking worktree execution, and owner-confirmed merge;
  before building it we need to know whether this already exists off the shelf.
- **Hypothesis:** git worktree isolation, headless coding-agent dispatch,
  issue-label → worktree → PR automation, per-session/per-call project selection
  (session workspace/cwd + explicit project path/alias), MCP wrappers,
  permission/publish grants, and merge gating all exist in existing OSS/hosted
  tools, but no single surveyed tool provides one globally installed MCP
  adapter over the Autopilot `LocalRunner` (worker profile/task mode, claim
  labels, stacked bases, owner-confirmed merge) with a blocking full-pipeline
  `worktree` call returning a structured result, no job store, and no
  per-project vendoring.
- **Method:** primary-source survey (GitHub REST metadata + READMEs/source/docs
  fetched via GitHub API; official OpenCode/MCP/Claude Code/OpenAI Codex/GitHub
  Copilot/OpenHands/Jules docs; Vibe Kanban shutdown notice; Conductor site)
  on 2026-12-25; report revised 2026-12-25 per owner clarification of the
  proposal goal (no new web research; survey facts/sources/star counts/access
  dates preserved). Full report:
  [`docs/research/2026-12-25-existing-mcp-worktree-orchestrators.md`](research/2026-12-25-existing-mcp-worktree-orchestrators.md).
- **Result:** validated (survey, 2026-12-25). Commoditized: worktrees (Claude
  Code `--worktree`, Codex worktrees, OpenCode host tools; `cyanheads/git-mcp-server`
  249★; many tiny worktree MCP servers), MCP dispatch to coding CLIs
  (`HarflowMCP` pre-release, `Agent-Harness`, `proxenos`, `agent-supervisor-mcp`),
  label/issue → worktree → PR (`loope` 14★ with label-only state and no DB;
  `issue-runner` 0★ MCP+per-issue worktrees+AI-review merge gate; `ework` 29★
  no-license multi-project web/daemon/OpenCode; MergeLoop build lane + MCP),
  and cloud issue→PR (GitHub Copilot cloud agent via issue assign and GitHub
  MCP `assign_copilot_to_issue`, Jules `jules` label, OpenHands resolver,
  Claude Code cloud/Actions, Codex Cloud). Project selection itself is
  standard/non-novel: session workspace/cwd default + explicit project
  path/alias override, with a `projects_root` registry only for `list_projects()`
  and alias hints (no silent guessing); comparable to `cyanheads/git-mcp-server`
  (`path` arg → session dir → roots → launch dir) and OpenCode per-directory
  local MCP servers. No surveyed tool covers: one global MCP adapter over the
  Autopilot runner's worker/task-mode/claim-label/stacked-base/owner-merge
  guarantees, blocking full-pipeline MCP execution with no job store (existing
  tools use async run IDs/Tasks/polling; MCP 2025-11-25 Tasks exist), or
  single-install/no vendoring. Closest description-matching repo
  `TNwkrk/claude-codex-bridge` is empty; `shivrajansingh/opencode-mcp-server`
  is unverified (Glama listing, GitHub API 404). OpenCode docs confirm local
  MCP servers default `cwd` to the workspace and run per-directory unless
  `pool: true` (so do not pool across workspaces when relying on cwd/roots;
  pooled connections have no roots), tool calls carry
  `_meta["ai.opencode/sessionID"]`, elicitation forms and per-tool permission
  rules exist, and default execution timeout is 12h (version-dependent).
- **Decision:** build the thin MCP adapter over `LocalRunner` (no wholesale
  adoption, no job store); select the project from the session workspace/cwd by
  default with explicit project argument/alias switching in the current
  session and clear errors for missing/unconfigured/ambiguous projects
  (`projects_root` only for `list_projects()`/aliases); borrow patterns from
  `issue-runner`, `loope`, `ework`, `HarflowMCP`/`Agent-Harness`,
  `cyanheads/git-mcp-server`, and `AlaeddineMessadi/opencode-mcp`; first run an
  empirical OpenCode probe for per-workspace cwd/roots/sessionID/permission/
  timeout behavior without pooling across workspaces (proposal §12 open
  questions) before implementation.

### H-012 — Adoption-first: official MCP Python SDK is the one clear new maintained dependency; no >10★ component replaces the LocalRunner label-queue/owner-merge contract
- **Status:** validated (research scope: GitHub API/release/docs snapshot
  2026-12-25; no third-party tools installed or executed, no runtime probe)
- **Why it matters:** the owner asked for a fresh adoption-first pass on the
  local-lane MCP server, explicitly **not** constrained by the current
  repository's stdlib-only convention: prefer using maintained >10★
  components/libraries/CLIs/MCP servers over reinventing the wheel, while
  preserving the proposed global single-install, session-cwd project default,
  issue-label-only queue, blocking `worktree`, and owner-confirmed merge.
  This follows H-010 and critically supersedes the recommendation of the
  earlier unmerged H-011 attempt (issue #52 / PR #53, not on `main`).
- **Hypothesis:** maintained >10★ options exist for the MCP protocol layer, git/
  worktree lifecycle, GitHub primitives, OpenCode control and full agent
  platforms, but none implements the Autopilot label-queue → LocalRunner →
  draft-PR → owner-confirm-merge contract; adopting the mature official MCP
  Python SDK for the protocol layer and keeping existing OpenCode/`gh`/`git`
  beats composing foreign MCP servers or orchestrators.
- **Method:** primary-source survey accessed 2026-12-25: GitHub REST
  metadata/releases/search, raw READMEs/docs/source and repository trees via
  `gh api`; current OpenCode MCP docs and MCP Python SDK v2 docs fetched
  directly; read-only review of `src/autopilot_lane/` (6,459 LOC) and prior
  H-010/H-011 reports. Full report:
  [`docs/research/2026-12-25-adoption-first-maintained-mcp-components.md`](research/2026-12-25-adoption-first-maintained-mcp-components.md).
- **Result:** validated (2026-12-25). **Adopt:** official
  `modelcontextprotocol/python-sdk` (25,245★, MIT, v2.4.1, Python ≥3.11;
  `MCPServer` typed tools, first-class `Client`, in-memory tests, stdio/HTTP,
  serves 2026-07-28 and legacy 2025 clients — matching OpenCode `auto`
  protocol probing) in the global isolated install, never vendored into
  projects; core `autopilot_lane` stays stdlib-only. Cost: large direct/
  transitive tree (`pydantic`, `starlette`, `uvicorn`, `httpx2`,
  `sse-starlette`, `jsonschema`, `pyjwt[crypto]`, `opentelemetry-api`, ...);
  startup/memory for per-workspace stdio spawns is unmeasured. Keep existing
  mature **OpenCode** 236,004★, **`gh`** 47,777★, **system git**; optional
  read-only **`github-mcp-server`** 35,522★ v2.4.2 via `gh-mcp` 55★ for the
  interactive agent only, never in the worker profile. **No drop-in >10★:** new
  candidates evaluated and rejected as dependencies — `OrchestratorInc/agent-orchestrator`
  16,176★ Apache-2.0 full Go/Electron/SQLite/cloud app with `ao mcp` session
  tools (strong whole-product alternative, not a component), `awslabs/cli-agent-orchestrator`
  2,034★ Python/FastAPI/FastMCP/tmux/SQLAlchemy platform (no label queue/draft
  PR/owner merge), `chippingway/chipping-orchestrator` 19★ Python GitHub
  issue→worktree→reviewed PR with never-auto-merge (closest >10★ label daemon;
  no MCP/OpenCode/draft/owner-merge tool), `keli-wen/cospan` 338★ Node stdio
  MCP cross-harness dispatcher (no OpenCode/GitHub/worktree/merge),
  `slashman413/cowork` 12★ MCP task queue with own JSON inbox/job store,
  `automagik-si/genie` 352★ SQLite/skills harness (default base `dev`,
  refuses `main`), `mikeyobrien/ralph-orchestrator` 3,237★ per-workspace MCP
  control plane. Worktree CLIs (worktrunk 13,123★, workmux 3,137★, treehouse
  2,026★, dmux 1,835★, wtp 640★, git-wt 571★, git-twig 459★) and boards/
  trackers (clara 1,399★, shift 1,418★, spec-kitty 1,796★, beads 29,838★,
  Backlog.md 7,888★) add runtime/own state; `loope` 14★, `ework` 29★ (no
  license), `mergeloop` 11★ early auto-merge, `FastMCP` 29,111★ overkill,
  OpenCode MCP bridges 180★/16★ duplicate `opencode_server.py`. OpenCode
  current docs confirm local MCP `cwd` workspace default, per-directory unless
  `pool: true`, 12h default execution timeout, Code Mode default true,
  permission matching `<server>_<tool>`, `_meta["ai.opencode/sessionID"]`;
  MCP docs deprecate roots on every protocol version and 2026-07-28 removes
  server-to-client `roots/list`, so project selection must not depend on
  roots (cwd → explicit project arg/alias → clear error; `session_move` for
  explicit switch). Remaining estimated scope: ~850–1,750 production LOC +
  ~500–1,000 test LOC, reusing 6,459-LOC core.
- **Decision:** adopt the official MCP Python SDK for the protocol layer in a
  pinned global isolated install; pattern (b) thin adapter over existing
  `LocalRunner`/`opencode_server.py` + OpenCode/`gh`/`git`; no pattern (a)
  proxy/meta-MCP core; optional pattern (c) read-only GitHub MCP for
  interactive context only; adopt no foreign orchestrator/queue/worktree CLI/
  board/tracker/bridge as dependency; keep no job store/DB. Run the updated
  empirical OpenCode + SDK probe (cwd/pool, Code Mode/permission `ask`/`deny`,
  `_meta` sessionID, `session_move` + Telegram cache, blocking-call timeout/
  cancel, SDK startup/memory) before implementation. Fallback to a
  hand-written stdlib stdio JSON-RPC server only if measured startup/dependency
  constraints justify it.

## Active hypotheses

(none beyond the above)
