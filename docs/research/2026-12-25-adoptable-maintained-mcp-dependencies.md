# Research: adoptable maintained >10★ MCP servers/components as local-lane MCP dependencies — coverage, leftovers, overkill

- **Date:** 2026-12-25
- **Repository:** `gfx73/autopilot` (worktree branch
  `local/issue-52-local-research-adoptable-maintained-mcp-20261225`)
- **Proposal reviewed:** `docs/plans/2026-12-25-local-lane-mcp-server.md`
  (owner proposal in the main checkout; not present in this worktree).
- **Builds on:** [`2026-12-25-existing-mcp-worktree-orchestrators.md`](2026-12-25-existing-mcp-worktree-orchestrators.md)
  and `docs/HYPOTHESES.md` **H-010**. This report does not repeat the broad
  survey; it answers the narrower adoption/composition question under a hard
  maturity floor.
- **Hypothesis:** `docs/HYPOTHESES.md` **H-011** (follow-up to H-010).
- **Status:** research complete; documentation only; no tools installed or run
  against external services; no code changes.

## 1. Question and hard constraint

Can the planned globally installed Autopilot local-lane MCP server be built
largely as a thin layer **on top of** existing, more-or-less maintained MCP
servers/components with **more than 10 GitHub stars** instead of reimplementing
the pipeline pieces?

Constraint from the owner:

- Consider only maintained components with **stars > 10** (strict floor).
  Mention <10★ tools only as explicitly excluded context.
- Note stars, last push, license, releases.
- Look for maintained >10★ candidates the first survey missed, including both
  MCP servers and the libraries/CLIs behind them.
- Do **not** build a meta-MCP server whose main purpose is exposing other MCP
  servers. Depending on another MCP server/component/library is acceptable if
  coherent.
- Evaluate composition patterns honestly:
  - **(a)** our MCP server is an MCP client calling other MCP servers;
  - **(b)** our MCP server uses the other project as a library/package/CLI;
  - **(c)** our server stays thin and the OpenCode agent itself is configured
    with other MCP servers, while ours only adds Autopilot-specific tools.
- For each shortlisted >10★ component: map what it closes against the plan's
  task list, what it does not cover, integration cost/risks, and an explicit
  **overkill** verdict (web UI/DB/auth/cloud/own orchestrator loop/own state,
  extra tools the owner will not use, conflict with LocalRunner guarantees,
  proxy/meta-MCP risk).
- Recommend a minimal dependency set, the exact remaining scope WE must write,
  and a clear alternative if adopting is more trouble than writing the thin
  adapter.
- Say honestly which pieces the first survey called commoditized actually have
  mature >10★ adoptable options and which do not.

### Plan tasks used for the mapping

From the proposal and the issue prompt:

1. worktree lifecycle (isolated branch/worktree from fresh `origin/main` or
   stacked base, lock, TTL/prune, cleanup);
2. headless OpenCode/other-agent dispatch + streaming/permissions/interrupt;
3. GitHub issue queue/labels, no-DB state (`approved`+`local` → `local-wip` →
   issue/PR/comment);
4. draft PR creation and issue comments;
5. project resolution (session cwd/workspace default, explicit switch/alias,
   `session_move`, registry only for listing/aliases) and `list_projects()`;
6. merge gating / owner confirmation (task-mode refusal, fork/closed/non-default
   base, draft→ready, stale/fresh `version-check`, no `--admin`/bypass);
7. runner state/logs/result/locks;
8. global install / no per-project vendoring, global profiles/config/queue;
9. `doctor` / issue status.
10. (transverse) MCP server protocol/transport layer.

## 2. Method and evidence limits

- **Primary sources only**, accessed **2026-12-25**:
  - GitHub REST API metadata (`gh api repos/<owner>/<repo>`) for stars, forks,
    created/pushed timestamps, license, archive flag, open issues, language;
  - GitHub Releases API for latest stable/prerelease tags and dates;
  - repository READMEs, docs, source/docs files fetched through the GitHub
    contents API (exact raw content, not blog summaries);
  - GitHub repository search (`gh search repos`) for candidates the first
    survey missed;
  - existing framework code in `src/autopilot_lane/` to measure what is already
    implemented locally.
- **Maturity reading of the floor:** >10★ by API snapshot, `archived: false`,
  and a push/release recent relative to 2026-12-25 (I considered roughly the
  last ~6–11 months; borderline cases are called out individually). Stars/push
  dates are a snapshot, not a quality score; `pushed_at` is the last push, not
  release quality.
- **No third-party tool was installed, built, or executed**; no runtime probe
  of MCP stdio behavior, OpenCode session context, or third-party servers was
  performed. Runtime-dependent points are marked as unverified / follow-up
  probes.
- Stars and dates in tables are GitHub API values from 2026-12-25 (UTC
  2026-12-24/25). Where the first survey and this snapshot differ by ±1–2★, the
  table uses this snapshot.
- <10★ tools from the first survey (`issue-runner` 0★, `HarflowMCP` 0★,
  `Agent-Harness` 0★, `proxenos` 3★, `agent-supervisor-mcp` 6★, the small
  worktree MCP servers) are **out of scope** and are not candidates here.
- No project-specific or secret data is included.

## 3. Bottom line

**Yes, mature >10★ building blocks exist for several commoditized parts; no,
they do not add up to the Autopilot local-lane MCP server, and composing them
into our server would mostly add runtimes, foreign state, or a proxy layer
rather than remove work.**

1. **Already-required mature >10★ dependencies cover the heaviest lifting.**
   OpenCode itself (`anomalyco/opencode`, 235,996★, MIT, active, v2.6.7) owns
   headless execution, SSE streaming, permissions/interrupt, session control
   and native worktree/session APIs; the GitHub CLI (`cli/cli`, 47,777★, MIT,
   active, v2.108.0) owns issues, labels, comments, draft PRs, checks; system
   `git` owns worktrees. The framework already wraps OpenCode in a 1,776-LOC
   stdlib client (`src/autopilot_lane/opencode_server.py`) and uses `gh`/`git`
   in `LocalRunner` (2,189 LOC). These are the only runtime dependencies the
   recommendation keeps; **no new third-party runtime dependency is needed**.
2. **The best new candidate is the official MCP protocol SDK**
   (`modelcontextprotocol/python-sdk`, 25,244★, MIT, active, v2.4.1) — but it
   brings Python 3.11+ and a large dependency tree (direct dependencies include
   pydantic, starlette, uvicorn, httpx2, pyjwt[crypto], opentelemetry,
   jsonschema, anyio, …), which conflicts with this repo's stdlib-only
   convention. A minimal stdio MCP
   server for 6 tools is roughly 250–450 LOC of stdlib JSON-RPC. Adopt the SDK
   **only if** the owner decides protocol-layer dependency weight is
   acceptable; otherwise write the small stdlib transport. `PrefectHQ/fastmcp`
   (29,111★) is a full MCP application framework and is overkill for 6 local
   stdio tools.
3. **No mature >10★ component covers the label-queue → runner → draft PR →
   owner merge flow** without replacing Autopilot state or importing a foreign
   orchestrator:
   - `loope` (14★, MIT) is conceptually closest (label-as-only-state + worktree
     + headless Claude + PR) but is a single-repo, Claude-only Go daemon with
     no MCP, no merge, custom `ai-*` labels, and last push Aug 2026.
   - `ework` (29★) is multi-project OpenCode + worktrees but is a Bun web board
     + message-bus daemon and has **no license file**.
   - `mergeloop` (11★, early) is a GitHub-App merge queue/build lane with
     auto-merge and async claim/heartbeat MCP, not an owner-confirmed local
     runner.
   - `ccpm` (8,521★), `clara` (1,393★), `spec-kitty` (1,796★), `shift`
     (1,418★), `beads` (29,838★), `Backlog.md` (7,888★) are skills, boards,
     trackers or harnesses with their own state/UI/workflow.
   - `worktrunk` (13,123★) is a genuinely mature worktree CLI, but the runner's
     worktree needs are ~100 LOC of existing git subprocess calls; worktrunk's
     hooks/picker/merge work flow conflicts with fresh-worktree + owner-merge
     guarantees and adds a Rust runtime.
   - `github-mcp-server` (35,520★, official) covers GitHub primitives, but our
     Python runner already uses authenticated `gh`; calling GitHub MCP from our
     server would be a slower, separately-authenticated proxy, and exposing it
     to the agent adds dozens of write tools that need deny/ask rules.
   - `AlaeddineMessadi/opencode-mcp` (179★) duplicates the in-house OpenCode
     client, adds Node ≥22 and its own persisted job store, and does not know
     Autopilot workers/prompts/result/session metadata.
4. **Recommended minimal set (>10★):** keep the existing dependencies
   (**OpenCode**, **`gh`**, **git**); add **zero** new third-party packages by
   default; optional conditional add is
   `modelcontextprotocol/python-sdk` for the protocol layer only. Do **not**
   make our server a client/proxy of other MCP servers, do not import a queue
   board/tracker, and do not adopt a worktree CLI as a runner dependency.
5. **Remaining scope WE write** (engineering estimate, ~1.2–2.2k production LOC
   + ~0.6–1.2k test LOC): stdio MCP protocol server (`list_projects`,
   `dispatch`, `worktree`, `merge`, `issue_status`, `doctor`), project/session
   resolver + aliases/registry, global config/defaults + project config
   fallback, thin adapter to `LocalRunner` returning structured outcomes,
   `session_move` client method, global CLI/install + global agent profiles,
   one global queue scanner/launchd wrapper preserving per-project locks, and
   tests/docs/migration. The core pipeline code (6,459 LOC currently in
   `src/autopilot_lane/`) is reused unchanged in meaning.

## 4. Candidate landscape (maintained, >10★)

### 4.1 Per-component evaluation (shortlist)

#### A. `anomalyco/opencode` — the OpenCode agent/CLI/server itself

- **URL:** <https://github.com/anomalyco/opencode> (accessed 2026-12-25)
- **Metadata:** 235,996★, 32,602 forks, MIT, created 2025-04-30, last push
  2026-12-24, open issues 4,001; latest stable **v2.6.7** (2026-12-22), plus
  preview `cli-rs` prereleases. Already installed/used by the local lane.
- **Closes/owns:** headless OpenCode execution, server HTTP/SSE API
  (session create/prompt/interrupt), permission replies, child/subagent
  session tracking, native `session_move`/session location (verified for
  v2.2.5 in the proposal), native host worktree tools observed in-session
  (`worktree_create`, `worktree_list`, `worktree_remove`), CLI transport.
  `packages/sdk` is a TypeScript in-process host (`@opencode/sdk`); no
  maintained official Python SDK was found in the `anomalyco` org
  (`opencode-sdk-go` is archived; community Python SDKs are 17★/3★ and stale).
- **Does NOT cover:** GitHub issue queue/labels/PR/comments, Autopilot agent
  profiles/prompts/`autopilot.config.json`, task-mode/worker guardrails,
  label claims, stacked-base metadata, owner-confirmed merge checks,
  `list_projects`/registry, runner state/logs.
- **Integration cost/risks:** already integrated in
  `src/autopilot_lane/opencode_server.py`; only the small
  `session_move`/project-context additions are needed. Risks are version
  coupling and runtime behavior (session cwd/roots/`_meta`/blocking timeout)
  already listed in proposal §12; these need the empirical probe.
- **Overkill verdict:** **not overkill** — this is the worker runtime and the
  right base dependency. Its native worktree tools are optional for the agent;
  the runner should still own its canonical `.autopilot/worktrees` isolation.

#### B. `cli/cli` (`gh`) — already used GitHub CLI

- **URL:** <https://github.com/cli/cli> (accessed 2026-12-25)
- **Metadata:** 47,777★, 9,490 forks, MIT, created 2019-10-03, last push
  2026-12-24; latest **v2.108.0** (2026-12-16).
- **Closes/owns:** GitHub auth, issue create/edit/labels/comments,
  `gh issue view/list`, draft PR create/edit/ready, PR checks/status JSON,
  merge commands, repo metadata. Already the runner's GitHub transport
  (`_gh`, `_dispatch_issue`, `_issue_view`, finalize, merge checks).
- **Does NOT cover:** MCP surface, label/queue orchestration policy, worktree or
  agent execution.
- **Integration cost/risks:** none new; auth already present in owner's `gh`
  keyring. Keep `gh` commands allowed/denied per profile and `AUTOPILOT_TASK_MODE`
  guards.
- **Overkill verdict:** **not overkill**; existing required dependency.

#### C. `github/github-mcp-server` (+ `shuymn/gh-mcp` auth wrapper)

- **URLs:** <https://github.com/github/github-mcp-server>,
  <https://github.com/shuymn/gh-mcp> (accessed 2026-12-25)
- **Metadata:** `github/github-mcp-server`: 35,520★, 5,623 forks, MIT, created
  2025-03-04, last push 2026-12-24, latest **v2.4.2** (2026-12-22), 551 open
  issues; Go binary / Docker / remote hosted; toolset allow-lists
  (`--toolsets`/`--tools`), `--read-only` mode. `shuymn/gh-mcp`: 55★, 4 forks,
  MIT, last push 2026-12-22; `gh` extension that bundles the server and reuses
  `gh` auth (`gh mcp`, supports `--toolsets=... --read-only`).
- **Closes:** issue creation/update (`issue_write`), labels, comments
  (`add_issue_comment`), issue read/search, draft PR creation
  (`create_pull_request` has `draft: true`), PR update/draft→ready
  (`update_pull_request`), PR checks/reviews read, and `merge_pull_request`
  (does **not** implement our stale-`version-check`/fork/owner-confirmation
  policy, only the raw GitHub merge API).
- **Does NOT cover:** label queue state machine, worktree lifecycle, headless
  agent dispatch, project resolution/session_move, runner logs/locks/result,
  Autopilot worker profiles/task mode, owner-confirm semantics, `list_projects`
  or `doctor`.
- **Integration cost/risks:**
  - as pattern (a) inside our Python server: we would spawn/own an MCP client
    session and authenticate separately (OAuth browser flow or PAT/GitHub App;
    remote server hosted) or use the `gh` extension; every call becomes a
    nested MCP request converted from text/structured content, while `gh` is
    already authenticated and JSON-capable. Maintenance/version skew across
    OAuth/protocol revisions; extra failure layer in merge/PR paths already
    covered by tested `gh` code.
  - as pattern (c) directly in OpenCode: adds a large tool surface (dozens of
    tools/toolsets across repos/issues/PRs/actions/security/etc.). Read-only
    mode is safer but still duplicates `gh` read-only commands already allowed;
    write tools (`issue_write`, `create_pull_request`, `merge_pull_request`)
    would need explicit `ask`/`deny` permission rules and must never be in the
    strict headless `autopilot-worker` config, else they bypass runner
    metadata/ownership/merge guards.
- **Overkill verdict:** **overkill as a core dependency**; **optional,
  read-only agent-side convenience only** if the owner wants structured GitHub
  context in chat (e.g., `gh mcp --toolsets=issues,pull_requests --read-only`).
  It cannot replace runner-side `gh` logic without losing guarantees and
  adding an auth/protocol layer.

#### D. `modelcontextprotocol/python-sdk` — official MCP Python SDK

- **URL:** <https://github.com/modelcontextprotocol/python-sdk> (accessed
  2026-12-25)
- **Metadata:** 25,244★, 4,312 forks, MIT, created 2024-09-24, last push
  2026-12-23; latest **v2.4.1** (2026-12-21); 207 open issues; requires
  **Python ≥3.11** (matches framework 3.11+ compatibility/3.13). 10M+ downloads/
  day per README; builds servers/clients over stdio, Streamable HTTP, SSE with
  typed tool/resource/prompt schemas and in-memory tests.
- **Closes:** transverse MCP protocol/transport layer for our 6-tool stdio
  server (and MCP client plumbing if we ever needed pattern (a)); schema
  generation/validation; protocol-version compatibility; test harness.
- **Does NOT cover:** any Autopilot project resolution, runner, GitHub, queue,
  merge or safety semantics — those stay ours.
- **Integration cost/risks:** MIT, active, official; but `pyproject.toml`
  dependencies pull `anyio`, `httpx2`, `mcp-types`, `pydantic`,
  `starlette`, `python-multipart`, `sse-starlette`, `uvicorn`, `jsonschema`,
  `pyjwt[crypto]`, `typing-extensions`, `typing-inspection`,
  `opentelemetry-api` (optional CLI adds `typer`/`python-dotenv`). That is a
  large dependency footprint for a global tool whose framework convention is
  **Python standard library only** and no third-party runtime dependencies;
  requires an isolated global install (venv/pipx/`uv tool`) and pinned version.
  HTTP/OAuth/OpenTelemetry features are unused for local stdio tools.
- **Overkill verdict:** **moderate / conditional** — not architecturally
  overkill (it is the protocol layer we actually need), but dependency-heavy
  versus a ~250–450-LOC stdlib JSON-RPC server. Recommended only if owner
  prioritizes protocol breadth/maintenance over zero-dependency simplicity;
  never vendor into projects.

#### E. `PrefectHQ/fastmcp` — full MCP application framework

- **URL:** <https://github.com/PrefectHQ/fastmcp> (accessed 2026-12-25)
- **Metadata:** 29,111★, 2,809 forks, Apache-2.0, created 2024-11-30, last push
  2026-12-24; latest Python **v4.2.11** (2026-12-22), also TypeScript package
  `@prefecthq/fastmcp-ts@1.21.0` (2026-12-23); 152 open issues.
- **Closes:** everything D closes plus server/client framework, auth,
  OpenAPI/FastAPI integration, apps, mounting/proxying/composing MCP servers,
  deployment.
- **Does NOT cover:** Autopilot semantics.
- **Integration cost/risks:** larger dependency/API surface than the official
  SDK, production framework features (auth, HTTP, proxies, apps) irrelevant for
  6 local stdio tools; still third-party dependency conflicting with the
  stdlib-only rule.
- **Overkill verdict:** **overkill**. Its proxy/mount feature is exactly the
  meta-MCP pattern the owner does not want; not needed for a thin stdio tool
  server.

#### F. `max-sixty/worktrunk` — worktree CLI for parallel agents

- **URL:** <https://github.com/max-sixty/worktrunk> (accessed 2026-12-25)
- **Metadata:** 13,123★, 541 forks, Apache-2.0 per API (README badge: MIT OR
  Apache-2.0), created 2025-10-17, last push 2026-12-24; 100+ releases, latest
  **v0.85.1** (2026-12-13); Rust CLI, install via Homebrew/Cargo/PyPI
  (experimental); 24 open issues.
- **What it does:** `wt switch --create --base <ref> --path <path>` creates a
  branch/worktree; `wt list` (status, `--format=json`, CI/LLM columns,
  `--full`); `wt remove` (safe branch deletion heuristics, backup refs
  `refs/wt-backup/<branch>`, `--foreground`, `--format=json`, `-y`, `-C`,
  `--config`/`--config-set`); hooks per lifecycle (`pre/post-switch`,
  `pre/post-start`, `pre/post-commit`, `pre/post-merge`, `pre/post-remove`;
  project hooks require approval unless `--no-hooks`/`-y`); `wt step copy-ignored`
  (copy-on-write cache sharing); LLM commit messages; local `wt merge`
  (squash/rebase/fast-forward into default branch); interactive picker.
- **Closes:** worktree create/list/remove/prune and cache/hook conveniences;
  branch cleanup heuristics.
- **Does NOT cover:** MCP server; GitHub issues/labels/PR/comments/checks;
  headless OpenCode/agent dispatch/streaming/permissions/interrupt; project
  registry/session_move; runner lock, claim metadata, stacked base, TTL
  prune semantics, structured result/logs, task mode; owner-confirmed merge.
- **Integration cost/risks:** adds a Rust binary dependency for what the runner
  already does in ~100 LOC (`create_worktree` ~35, `_prune_stale_worktrees`
  ~40, `cleanup_branch` ~19). `--path` is marked **experimental**; worktrunk
  has its own default-path template, config (`~/.config/worktrunk`,
  `.config/wt.toml`), hook approval prompts, `.git/wt/logs`/backup-ref state,
  branch-collision behavior, and interactive prompts unless `-y`/`--no-hooks`.
  Its `wt merge` merges locally into the default branch (rebase/fast-forward/
  squash + worktree removal) — not a GitHub PR merge with draft/fork/stale
  `version-check`/owner confirmation; a global `wt` on PATH could tempt the
  agent to bypass owner-confirmed merge/draft-PR flow. No Python library API.
- **Overkill verdict:** **overkill for the runner core** (large CLI with
  hooks/picker/LLM/local-merge/cache features we would not use; adds runtime
  and side-state for minimal savings). Fine as an optional human/developer tool
  outside the runner; not a recommended dependency.

#### G. `cyanheads/git-mcp-server` — git/worktree MCP server

- **URL:** <https://github.com/cyanheads/git-mcp-server> (accessed 2026-12-25)
- **Metadata:** 249★, 57 forks, Apache-2.0, created 2024-12-16, last push
  2026-12-22, latest **v3.0.4** (2026-12-22), 11 open issues; TypeScript/Bun
  (Node/npm package, stdio or Streamable HTTP).
- **What it does:** 30 tools / 1 resource / 1 prompt: status/diff/log/commit/
  branch/merge/rebase/cherry-pick/stash/tag/remote/pull/clean and
  `git_worktree` add/remove/move/prune (annotated `destructive`);
  `git_set_working_dir` and resolution precedence `path` arg → session repo →
  unique MCP `roots` → stdio launch directory, reporting `resolvedRepo`. Ships
  a `git-guide` skill.
- **Closes:** worktree lifecycle operations and broad git operations over MCP;
  provides a concrete project-resolution precedence worth mirroring.
- **Does NOT cover:** agent dispatch, GitHub issue/label queue, PR/comments,
  merge gating/owner confirmation, runner lock/base/result/logs, project
  registry/session_move, `list_projects`/`doctor`.
- **Integration cost/risks:** Node/Bun runtime + npm package resolution; as
  pattern (a), our server would spawn an MCP client subprocess just to run
  worktree commands with less control over exact branch/path/stacked-base
  semantics and runner lock/TTL than existing `git` calls; as pattern (c), it
  would expose destructive `git_worktree` to the agent, duplicating runner
  ownership and risking bypass of `.autopilot/worktrees` conventions. No
  Python library.
- **Overkill verdict:** **overkill for our dependency**; useful only if the
  owner wants a general git MCP server for interactive/other clients. Borrow
  the resolution precedence, not the runtime dependency.

#### H. `AlaeddineMessadi/opencode-mcp` — community OpenCode MCP bridge

- **URL:** <https://github.com/AlaeddineMessadi/opencode-mcp> (accessed
  2026-12-25)
- **Metadata:** 179★, 30 forks, MIT, created 2026-02-08, last push 2026-12-08;
  latest **v4.0.0** (2026-12-08); Node.js ≥22, requires an OpenCode 2.x server
  (tested 2.4.6) with HTTP Basic auth; 70 tools/10 resources/5 prompts per
  first survey.
- **What it covers:** delegating to OpenCode headless API: `opencode_run`
  (start+wait), `opencode_fire`/`check`/`wait`, job list/get/cancel/input,
  permission/question replies, `opencode_review_changes`,
  `opencode_conversation`, model/provider selection, `directory` per
  project-scoped tool; optional MCP Tasks extension for `opencode_run`;
  persisted job records under `OPENCODE_TASK_STORE`.
- **Does NOT cover:** worktree lifecycle, GitHub issue queue/labels/PR/comments,
  owner-confirmed merge, Autopilot worker agent/profile selection, prompts
  from templates, `.autopilot/result.json`, `sessionUi` metadata, child
  permission auto-approval, task-mode guards, project registry/session_move,
  `list_projects`/`doctor`.
- **Integration cost/risks:** Node ≥22 runtime plus a separately started
  OpenCode server/password; own persisted job store (`OPENCODE_TASK_STORE`)
  and async job model (`fire`/`wait`) conflicting with the proposal's no-job-
  store + blocking `worktree` design; duplicates the existing 1,776-LOC
  `opencode_server.py` and would sit between the runner and the session that
  needs Autopilot-specific metadata/agent/env/synthetic notifications. As
  pattern (c) in the agent config it is redundant (the agent is already
  OpenCode).
- **Overkill verdict:** **overkill / wrong layer**; do not depend on it. It is
  a useful reference for permission/question bridging and MCP Tasks, already
  noted in H-010.

#### I. `nosolosoft/opencode-mcp` — small Python OpenCode jobs MCP

- **URL:** <https://github.com/nosolosoft/opencode-mcp> (accessed 2026-12-25)
- **Metadata:** 16★, 4 forks, MIT, created 2025-12-03, last push 2026-12-18;
  Python ≥3.10; SQLite job store.
- **Closes:** non-blocking OpenCode CLI jobs (`job_id`, persisted SQLite
  state, polling/resume).
- **Does NOT cover:** worktrees, GitHub, PRs, merge gating, Autopilot worker
  profiles/result, blocking pipeline, project resolution/registry.
- **Integration cost/risks:** adds a second MCP server + SQLite DB + async job
  protocol; requires `opencode models`/provider setup; small project.
- **Overkill verdict:** **overkill/conflicting** (job store explicitly
  rejected; tiny surface). Rejected.

#### J. `ngthluu/loope` — label-driven issue→PR daemon (no MCP)

- **URL:** <https://github.com/ngthluu/loope> (accessed 2026-12-25)
- **Metadata:** 14★, 2 forks, MIT, created 2026-07-16, last push/release
  2026-08-23 (v0.2.3); Go 1.25+ single binary; docs archive
  `docs/superpowers`; small independent project.
- **Closes:** eligible-label issue daemon, oldest-first claim, confidence gate
  (`ai-needs-info`), headless `claude -p`, dedicated worktree on
  `ai/issue-<N>`, push + PR with `Closes #N`, review/UAT comments, failure
  parking (`ai-rework`), **issue labels as the only shared state** ("no queue,
  no database, no coordinator"), multi-machine via worker labels.
- **Does NOT cover:** MCP; OpenCode (Claude only); one repo per daemon
  (`repoPath`/`repoSlug` config); merge automation/owner confirmation; stacked
  base; `approved`/`local`/`local-wip` labels; global multi-project queue/
  session-cwd selection or registry; draft-PR-specific policy; Autopilot
  profiles/task-mode/result.
- **Integration cost/risks:** adopting requires replacing its Claude runner
  and repo model with the Autopilot `LocalRunner` — effectively a rewrite in
  another language/runtime; otherwise it is a competing daemon with custom
  `ai-*` labels. Last push ~4 months before snapshot; small single-maintainer
  risk.
- **Overkill verdict:** **not a drop-in component**; its label-as-state design
  is already independently echoed by our runner. Borrow design only (already
  noted in H-010); do not depend.

#### K. `agent-labs-dev/mergeloop` — merge queue + build lane + MCP

- **URL:** <https://github.com/agent-labs-dev/mergeloop> (accessed 2026-12-25)
- **Metadata:** 11★, 2 forks, Apache-2.0, created 2026-10-28, last push
  2026-12-24; early; visible releases are prerelease tags (`cli-latest`
  2026-11-05, `tray-latest` 2026-10-30); 17 open issues; TypeScript; hosted at
  mergeloop.ai or self-hosted; GitHub App.
- **Closes:** PR merge queue (conflict resolution, failing checks fix, review,
  batching, merge only when GitHub rules allow), repo config `.mergeloop/
  mergeloop.yml`, and build lane: repo-labeled issue → claim/lease → clone +
  worktree → Claude Code/Codex → verify/tests → review rounds → push/PR
  (non-draft, `Closes #N`) → merge queue; MCP streamable HTTP server with
  queue/build tools (`list_queue`, `claim_build`, `heartbeat_build`,
  `open_build_pr`, `report_build`, …) and structured refusal codes.
- **Does NOT cover:** local owner Mac/MCP stdio; Autopilot `LocalRunner`/
  `autopilot-worker`/task-mode; owner-confirmed merge (it auto-merges when
  rules allow, "dark merge"); blocking worktree call (claim/heartbeat async);
  session-cwd project selection/registry; OpenCode workers; no per-project
  vendoring/optional hosted service.
- **Integration cost/risks:** requires GitHub App installation, repo config
  file, daemon/hosted service, short-lived repo-scoped tokens; non-draft PR
  behavior and auto-merge conflict with our draft-PR/owner-merge contract;
  early project with 11★.
- **Overkill verdict:** **overkill and contract conflict**; do not adopt.
  Useful only as reference for structured refusal codes/claim-lease-gating.

#### L. `ranxianglei/ework` — multi-project issue board + daemon (OpenCode)

- **URL:** <https://github.com/ranxianglei/ework> (accessed 2026-12-25)
- **Metadata:** 29★, 2 forks, **no license file** (`license: none`), created
  2026-09-11, last push 2026-12-14, 39 open issues; TypeScript/Bun monorepo
  (web, daemon, router, mirror, QQ bridge, chat).
- **Closes:** self-hosted issue-driven fleet: GitHub mirror board + config
  center, daemon spawning one OpenCode agent per issue in isolated worktree
  (npm-isolated `node_modules`, 7-day GC, per-daemon concurrency, per-issue
  serialization, replies/badges/wake-up recovery), agents reply in issue
  threads and open PRs; optional router across daemons; multi-project issue
  feed and per-project settings.
- **Does NOT cover:** MCP server; global CLI/session-cwd; Autopilot runner
  safety contract/agent profiles/result/stacked-base/owner-confirm merge;
  no-DB state (uses SQLite/MySQL + web/config center); draft-PR/merge
  behavior not verified.
- **Integration cost/risks:** **legal blocker: no license file** (cannot adopt
  without author permission); heavy web board/message bus/mirror/router
  architecture vs local stdlib runner; Chinese-first docs; tiny project.
- **Overkill verdict:** **overkill + unlicensed**; do not adopt (worth
  borrowing multi-project queue/GC ideas only). Explicitly excluded from
  dependency candidates.

#### M. `automazeio/ccpm` — GitHub Issues + worktrees project-management skill

- **URL:** <https://github.com/automazeio/ccpm> (accessed 2026-12-25)
- **Metadata:** 8,521★, 835 forks, MIT, created 2025-08-18, last push
  2026-11-04; Shell skill bundle (`skill/ccpm/SKILL.md`, reference markdown,
  bash scripts); no GitHub Releases; 3 open issues.
- **Closes:** PRD → epic → GitHub issues/sub-issues sync, task breakdown,
  worktree-based parallel execution, deterministic bash status/standup/
  validate scripts; AGENTS.md-compatible agent skill for Claude Code, Codex,
  OpenCode, etc.
- **Does NOT cover:** MCP server, daemon/worker supervisor, headless session
  streaming/permissions/interrupt, draft PR/check gating/merge automation,
  labels (`approved`/`local-wip`) state machine, Autopilot profiles/task mode,
  project registry/session_move.
- **Integration cost/risks:** it is a methodology/skill with its own project
  files (PRD/epic/task structure) and scripts; multiple parallel agents share
  one worktree; no runtime/library interface; adopting would replace the
  owner's issue-label workflow with CCPM's PM conventions.
- **Overkill verdict:** **overkill for our dependency**; borrow organizational
  conventions if useful, do not install as a component.

#### N. `sherwinvishesh/clara` — MCP board/tickets + worktrees

- **URL:** <https://github.com/sherwinvishesh/clara> (accessed 2026-12-25)
- **Metadata:** 1,393★, 167 forks, Apache-2.0, created 2026-11-26, last push
  2026-12-18; latest **v1.1.0** (2026-12-13); 5 open issues; TypeScript/
  Node ≥22; npm `clara-ipm`; 19 MCP tools (plus 1 in-run), 102 registry
  operations, CLI/web board/TS library; no server/DB/telemetry; board is
  `.clara/` Markdown in the repo.
- **Closes:** MCP stdio tools for finding ready tickets, claiming, reading
  context, asking questions, handing in work; agent identity boundaries
  (agents cannot act as humans or approve own work); own git worktrees;
  review/hand-in; 7 agent adapters (incl. OpenCode); importers from GitHub
  issues/Jira/Linear/Trello/etc.; web board on 127.0.0.1.
- **Does NOT cover:** GitHub issues/labels as state (`approved`+`local` →
  `local-wip`), Autopilot LocalRunner/worktree-from-`origin/main`/stacked
  base/task mode/worker profiles, owner-confirmed merge gates, global queue
  process (it relies on agents calling MCP to claim), existing GitHub issue
  workflow/cloud visibility, `version-check` merging; would replace queue state
  with `.clara/` files and markdown tickets.
- **Integration cost/risks:** Node 22+ runtime + own second brain/wiki/sprints/
  web board/importers; TypeScript library not Python; adopting its board
  duplicates state and breaks the "labels only, no job store" requirement;
  running two board systems is worse than one.
- **Overkill verdict:** **overkill / wrong state model**; closest >10★
  MCP+worktree ticket board found, but not compatible with the proposal's
  GitHub-label queue. Not adopted.

#### O. `chen9965/shift` — new coding-agent harness with MCP

- **URL:** <https://github.com/chen9965/shift> (accessed 2026-12-25)
- **Metadata:** 1,418★, 203 forks, MIT, created 2026-11-30 (**~25 days old**),
  last push 2026-12-24; latest **v0.4.0** (2026-12-22); JS/TS, Node 24+ for
  CLI/web; desktop/web/CLI/MCP; 5 open issues.
- **Closes:** competing patches in separate worktrees (Arena), independent
  tests/judge/diff review, MCP server (`shift_run_status`,
  `shift_parallel_run`, `arena`, etc.), approval/deny rules, skill market,
  280+ providers, own local web/desktop UI.
- **Does NOT cover:** GitHub issue queue/labels, draft PR/comments/checks,
  owner-confirmed merge, OpenCode worker profiles/Autopilot runner, fresh
  `origin/main`/stacked base per issue, label claims/no job store, project
  registry/session switch; uses its own SQLite session/event DB
  (`shift.sqlite`) and single-process data-dir lock.
- **Integration cost/risks:** very new, own agent loop/provider stack/UI/DB;
  MCP is async run-ID based and single data dir; adopting would replace
  OpenCode/LocalRunner rather than plug into it.
- **Overkill verdict:** **overkill + immature**; reject as dependency. Worth
  borrowing independent-test/judge ideas if ever extending worker prompts.

#### P. `open-kitty/spec-kitty` — spec-driven development CLI with worktrees

- **URL:** <https://github.com/open-kitty/spec-kitty> (accessed 2026-12-25)
- **Metadata:** 1,796★, 214 forks, MIT, created 2025-10-09, last push
  2026-12-24; releases are **v4.0.0rc9 prerelease** (2026-12-16), 669 open
  issues; Python 3.11+; install via custom release index/pipx/uv with
  `spec-kitty-events`/`spec-kitty-tracker` deps.
- **Closes:** spec→plan→tasks→next→review→accept→merge workflow, isolated
  worktrees under `.worktrees/`, work-package lifecycle lanes, acceptance/
  review/merge gates, agent integrations (incl. OpenCode), repo-native
  `kitty-specs/` artifacts, governance/Charter opt-in.
- **Does NOT cover:** GitHub issue-label queue, MCP server, headless OpenCode
  dispatch, draft PR via `gh`, Autopilot LocalRunner safety contract/task mode
  /worker profiles, owner-confirmed merge/version-check; introduces its own
  repo state and workflow.
- **Integration cost/risks:** pre-release RC, large workflow/process surface,
  own repo-native state (`kitty-specs/`, event/tracker dependencies), 669 open
  issues, doesn't match labels-as-state/no-DB.
- **Overkill verdict:** **overkill / wrong workflow**; do not adopt.

#### Q. `kunchenguid/treehouse`, `satococoa/wtp`, `k1LoW/git-wt` — worktree CLIs

- **URLs:** <https://github.com/kunchenguid/treehouse>,
  <https://github.com/satococoa/wtp>, <https://github.com/k1LoW/git-wt>
  (accessed 2026-12-25)
- **Metadata:**
  - treehouse: 2,026★, 232 forks, MIT, Go, created 2026-03-14, last push
    2026-12-24, v3.1.8 (2026-10-30), 32 open issues.
  - wtp: 640★, 27 forks, MIT, Go, created 2025-06-26, last push 2026-12-21,
    v2.11.2 (2026-12-11), 27 open issues.
  - git-wt: 571★, 27 forks, MIT, Go, created 2025-12-26, last push
    2026-11-26, v0.30.0 (2026-10-08), 15 open issues.
- **Closes:** worktree creation/cleanup/pooling/cache seeding/navigation.
  Treehouse pools warm worktrees (`treehouse get --lease`/`return`,
  `.worktreeinclude`) so deps/caches persist; wtp/git-wt are simpler worktree
  CLIs with setup/navigation.
- **Does NOT cover:** MCP, GitHub queue/PR/merge, agent dispatch, runner
  lock/base/metadata/result/task mode.
- **Integration cost/risks:** treehouse's pooled recycled worktree model
  conflicts with fresh-from-`origin/main`/stacked-base/TTL-isolated runs;
  adds Go binary/runtime and its own state (`~/.treehouse`); wtp/git-wt add
  little over existing ~100 LOC git subprocess code. Not needed.
- **Overkill verdict:** **overkill for runner**; useful only as optional
  developer tools. Borrow `.worktreeinclude` copy idea only if needed.

#### R. `gastownhall/beads`, `MrLesk/Backlog.md` — alternative agent trackers

- **URLs:** <https://github.com/gastownhall/beads>,
  <https://github.com/MrLesk/Backlog.md> (accessed 2026-12-25)
- **Metadata:** beads: 29,838★, 2,010 forks, MIT, Go, last push 2026-12-22,
  v1.4.2 (2026-12-21); Dolt-backed distributed graph issue tracker for AI
  agents (`bd` CLI, `bd ready`/`--claim`/`bd close`, PyPI `beads-mcp`, `bd
  init` writes AGENTS.md/integrations). Backlog.md: 7,888★, 539 forks, MIT,
  TypeScript, last push 2026-12-24, v2.0.6 (2026-12-23); Markdown-native task
  manager/Kanban/web UI/CLI for git repos.
- **Closes:** dependency-aware local task graph/claim/status memory (beads) or
  Markdown task/kanban management (Backlog.md), with agent integrations/MCP.
- **Does NOT cover:** GitHub issue queue/labels visibility, Autopilot runner
  guards, worktrees (beads/Backlog own state only), draft PR/merge gating,
  session project resolution.
- **Integration cost/risks:** introduces a second issue tracker/state store
  (Dolt DB/remote or Markdown tasks) alongside GitHub issues, contradicting
  "GitHub issue + labels is the only state, no job store" and cloud/owner
  visibility; `bd init` mutates project files; extra runtime/services.
- **Overkill verdict:** **overkill / wrong state model**; do not adopt. Useful
  only as inspiration for dependency-aware issue ordering.

### 4.2 Other >10★ candidates considered and rejected/grouped

- **Desktop/UI orchestration apps** — prior survey already found them to be
  whole apps, not thin components: `BloopAI/vibe-kanban` (29,080★,
  Apache-2.0, sunsetting/community-maintained, MCP requires app backend),
  `ParadevAI/Paradev` (17,689★, MIT, desktop app/paid automations),
  `imbue-ai/sculptor` (289★, experimental desktop), `smtg-ai/claude-squad`
  (9,015★, AGPL-3.0 terminal UI), `stravu/crystal` (3,133★, pushed
  2026-02-26, desktop sessions), `generalaction/emdash` (6,405★, desktop),
  `NanmiCoder/cc-haha` (15,921★, desktop workbench),
  `NeuralNomadsAI/CodeNomad` (2,729★, native OpenCode client), and similar.
  **Overkill verdict:** apps replace UI/runtime instead of providing a
  library/MCP dependency; not adoptable for our thin server.
- **Whole agent/swarm platforms** — `aaif-goose/goose` (58,185★,
  Apache-2.0, active), `ruvnet/ruflo` (85,136★, MIT, active),
  `humanlayer/humanlayer` (13,080★, Apache-2.0, Bun monorepo with daemon,
  cloud, Postgres/Electric, web/desktop apps). **Overkill:** own agent loop/
  state/cloud/UI; replacing Autopilot runner/OpenCode would contradict the
  proposal and safety contract.
- **Alternative worker runtimes/SDKs** —
  `anthropics/claude-agent-sdk-python` (8,858★, MIT, v0.2.205, active) is a
  maintained >10★ headless Claude SDK; `openai/codex` (139,921★,
  Apache-2.0, active, built-in worktrees) is a maintained CLI. Neither is
  needed for the OpenCode-only local lane; relevant only if the owner later
  adds a non-OpenCode worker backend (the runner would then have to preserve
  the same task-mode/profile/result contract).
- **MCP client/agent frameworks** — `mcp-use/mcp-use` (11,096★, MIT, last
  push 2026-12-23) is a client/agent framework; not needed for a
  6-tool stdio server and could turn us into a proxy/agent framework.
  `lastmile-ai/mcp-agent` (8,612★, Apache-2.0) last push 2026-01-25 (~11
  months stale) — excluded as not actively maintained; also a workflow/
  Temporal-style framework (overkill).
- **OpenCode Python SDKs** — `xike110/OpenCode-Python-SDK` (17★, MIT, last
  push 2026-02-27, stale) and tiny/community SDKs; no maintained official
  Python SDK. Existing `opencode_server.py` is the maintained-in-repo client.
- **Small OpenCode MCP wrappers** — `gilby125/opencode-mcp-tool` (12★,
  `NOASSERTION`, last push 2025-12-02, ~13 months stale) excluded. The first
  survey's `shivrajansingh/opencode-mcp-server` remains unverified (GitHub
  404). Tiny/unofficial GitHub MCP copies (e.g., 10–31★ variants) were not
  adopted because official `github/github-mcp-server`/`gh` dominate and
  add no benefit.
- **Archived despite >10★ (maintenance floor excludes):**
  `coderabbitai/git-worktree-runner` (1,823★, Apache-2.0, Shell, archived,
  last push 2026-12-20), `kdcokenny/opencode-worktree` (719★, MIT, archived,
  last push 2026-09-16), `anomalyco/opencode-sdk-go` (166★, MIT, archived,
  last push 2026-01-17), `steipete/claude-code-mcp` (1,317★, MIT, archived,
  last push 2026-05-15).
- **Other worktree-adjacent CLIs:** `pierre-borckmans/clove` (203★, MIT,
  copy-on-write worktrees), `k1LoW/git-wt`, `wtp`, etc. — same conclusion as
  4.1 Q; not MCP, not needed.

## 5. Composition patterns compared

| Pattern | What it would look like | Work / complexity | Failure modes | Permission/ask gating | Global install | Stdlib-Python fit | Verdict |
|---|---|---|---|---|---|---|---|
| **(a) Our MCP server is an MCP client of other MCP servers** | `mcp_server.py` spawns `git-mcp-server`/`github-mcp-server`/`opencode-mcp` (or `gh mcp`), runs `initialize`/`tools/call`, translates results | Need MCP client lifecycle + per-call subprocess/session management, extra runtimes (Node/Go), auth duplication, schema parsing; likely meta-MCP layer | Nested process/timeout/crash handling; text vs structured content ambiguity; auth/OAuth or password setup; version/protocol skew; nested OpenCode job store/session model; harder deterministic tests; side effects hidden behind our tool; risk of proxy architecture owner rejects | Only our Autopilot tool is visible to OpenCode; nested tools are not separately ask-gated unless our server enforces them. Our server still must enforce owner-confirmation/task-mode rules itself | More moving parts: our server + spawn configs/runtimes/tokens; global install must provision Node/Go/OpenCode server creds | Poor for `github-mcp-server` (Go binary) / `git-mcp-server` (Node) / `opencode-mcp` (Node); only Python SDK itself is Python | **Reject**: no unique capability gained; `gh`/`git`/OpenCode direct calls are simpler/faster/authenticated; OpenCode MCP duplicates in-house client; git MCP loses runner guarantees; GitHub MCP duplicates gh; this is meta-MCP |
| **(b) Use other project as library/package/CLI directly** | Import a Python library (e.g., official `mcp` SDK for protocol); invoke CLI (`opencode`, `gh`, `git`, optional `worktrunk`) | Best fit where a CLI/library does a real subsystem; Python stdlib or a single well-chosen dependency | Runtime versions/behaviors (worktrunk config/hooks/merge; SDK transitive deps); CLI flag drift | Our MCP server is the only tool surface; OpenCode's `ask`/`deny` applies to our Autopilot tools; runner refuses merge in task mode independent of tool | Proven for existing `opencode`/`gh`/`git`; new Python deps need isolated global venv and pin | `opencode`/`gh`/`git` via subprocess/HTTP are stdlib-friendly; `mcp` SDK adds a large dependency tree; FastMCP more | **Adopt for existing deps; optional `mcp` SDK only**; do not add worktrunk/other CLI as runner dependency |
| **(c) Our server stays thin; OpenCode agent configured with other MCP servers; ours adds Autopilot tools** | Global OpenCode config adds e.g. `github` (`gh mcp --read-only --toolsets=issues,pull_requests`) and/or `git` MCP; our server only exposes `list_projects`/`dispatch`/`worktree`/`merge`/`issue_status`/`doctor` | Low for us; user manages extra servers in global config; tool definitions consume context; permission rules per server/tool | Tool bloat/context cost; duplicate GitHub paths; write-capable GitHub MCP could bypass runner label/metadata/merge guards if not denied; worker profile must not receive those servers; auth/extra runtime setup; version drift | Client-side `ask`/`deny` per normalized `<server>_<tool>`; must explicitly deny mutations to `autopilot-worker` and ideally keep read-only for interactive; still our MCP mutation tools need ask | Each extra MCP server globally installed/configured; auth tokens/OAuth separate from gh unless using `gh-mcp` | Not Python-dependent (separate server); avoids proxy code | **Optional only**: read-only GitHub context via `gh mcp --read-only` is reasonable if owner wants it; not required for core flow; do not configure git/OpenCode/queue-board MCPs |

**Conclusion:** pattern (b) around the **already-existing OpenCode + `gh` +
`git` dependencies** is the right architecture. Pattern (a) is either
redundant or harmful (proxy, duplicate client, foreign state). Pattern (c) is a
possible optional read-only convenience, not a dependency and not part of the
minimal build. No composition yields a mature >10★ component for the core
label-queue/worktree/runner/owner-merge flow.

## 6. Coverage matrix: commoditized parts vs mature >10★ adoptable options

| Plan task | Existing in-house implementation | Best maintained >10★ option(s) | Mature adoptable? | Decision |
|---|---|---|---|---|
| 1. Worktree lifecycle | `LocalRunner.create_worktree`, `_prune_stale_worktrees`, `cleanup_branch` (~100 LOC) on system `git` | `worktrunk` (13,123★ CLI); `cyanheads/git-mcp-server` (249★ MCP `git_worktree`); `treehouse`/`wtp`/`git-wt` CLIs | **Yes, components exist**, but integrating adds runtime/state and does not cover runner base/lock/metadata/TTL | Keep runner's git calls; no dependency (optional dev tool) |
| 2. Headless OpenCode dispatch + streaming/permissions/interrupt | `opencode_server.py` (1,776 LOC, stdlib HTTP/SSE client) + `LocalRunner._run_agent_server/_run_agent_cli`; OpenCode native server/CLI | OpenCode itself (235,996★, already required); `AlaeddineMessadi/opencode-mcp` (179★, Node≥22, own job store); `nosolosoft/opencode-mcp` (16★, SQLite jobs) | OpenCode **yes** (already dependency); MCP bridges are duplicates/wrong layer | Keep OpenCode directly; in-house client; no bridge |
| 3. GitHub issue queue/labels, no-DB state | `LocalRunner.dispatch/_dispatch_issue`, `_validate_queue_target`, `queue` claim labels/comments + `gh` | `gh` (47,777★, already used); `github-mcp-server` (35,520★, raw tools only); `loope` (14★ daemon, Claude-only, no MCP); `ework` (29★, **no license**, web/bus); `mergeloop` (11★, early GitHub App auto-merge); `ccpm` (8,521★ skill); `clara` (1,393★ own `.clara/` board); `beads` (29,838★ own Dolt DB); `Backlog.md` (7,888★ own Markdown board) | Primitives **yes** via `gh`; **no** adoptable drop-in queue component satisfying GitHub-labels/no-DB/OpenCode/owner-merge | Keep `gh` + runner label state machine; write thin global queue scanner |
| 4. Draft PR creation / issue comments | `_run_worktree`/`finalize`/`_dispatch_issue` via `gh pr create --draft`, `gh issue comment` etc. | `gh` (already); `github-mcp-server` (`create_pull_request draft:true`, `add_issue_comment`) | **Yes** via existing `gh`; GitHub MCP optional/redundant | Keep `gh` |
| 5. Project resolution / `session_move` / `list_projects` | Proposal design; `opencode_server.py` has session/prompt/interrupt/permission/event methods, no `move` method yet; `LocalRunner` works on one repo | OpenCode native session move/workspace APIs (already dependency; 235,996★); MCP Roots/`path` precedence pattern (`cyanheads`, 249★); no dedicated registry component found | Session move **yes** via OpenCode; **no** mature >10★ registry/resolver component (and it is small stdlib code) | Add `session_move` method + write project resolver/alias scan |
| 6. Merge gating / owner confirmation | `LocalRunner.merge` (~L766–894) + task-mode refusal, fork/closed/base/draft/stale-`version-check` checks + `gh` | `gh`/GitHub rules & checks primitives (mature); `mergeloop` (11★ early auto-merge/GitHub App, conflicts); `humanlayer` (13k★ huge platform/overkill); OpenCode `ask` permission gate | Primitives **yes**; **no** adoptable owner-confirm gate component | Keep runner merge + interactive ask; no dependency |
| 7. Runner state/logs/result/locks | `RunLog`, `result.json`, `.autopilot` logs, `run_lock`, `TaskOutcome`; no job store | None needed; `loope` validates labels-only; `beads`/`Backlog`/`clara`/`shift` are foreign state stores | **Not needed / no compatible component** | Keep in-house; no job store/DB |
| 8. Global install / no per-project vendoring | Existing framework checkout + scripts/templates; proposal changes to global config/profiles/CLI | No special MCP component; existing OpenCode + `gh` already global; MCP SDK/FastMCP are packaging consumers if chosen | **No component needed**; packaging is our install script/venv | Write global install/config/profiles; no per-project vendoring |
| 9. `doctor` / issue status | `LocalRunner.doctor` (L1991) checks git/gh/OpenCode/config; `_issue_view` for issue status | None (no mature component); `gh` read calls | **No adoptable component**; already mostly implemented | Wrap `doctor`/`_issue_view` in MCP tools |
| 10. MCP protocol/transport | None at present | `modelcontextprotocol/python-sdk` (25,244★, MIT, v2.4.1, Python ≥3.11); `PrefectHQ/fastmcp` (29,111★, overkill); `mcp-use` (11k★, agent framework) | **Yes**, official SDK is mature and adoptable **if** dependency weight is acceptable | Stdlib JSON-RPC by default; optional SDK; no FastMCP |

### First-survey commoditized list — mature >10★ reality check

1. **Worktrees:** **Yes**, mature >10★ options (`worktrunk` 13,123★; other
   worktree CLIs; `cyanheads/git-mcp-server` 249★). But they are not better than
   the runner's existing isolated-worktree guarantees; only optional dev tools.
2. **Headless coding-agent dispatch / session control over MCP:** **Yes** for
   OpenCode itself (`anomalyco/opencode` 235,996★ server API/CLI/SDK) and a
   maintained community MCP bridge (`opencode-mcp` 179★); Claude/Codex have
   mature agent SDKs/CLIs. None replaces an Autopilot runner worker contract;
   the real dependency (OpenCode) is already used.
3. **Issue-label → worktree → PR automation:** **No mature >10★ adoptable
   drop-in component.** GitHub primitives (`gh`, `github-mcp-server`) are
   mature, and `loope` (14★), `ework` (29★, unlicensed), `mergeloop` (11★,
   early) exist, but each fails on runtime/license/state/auto-merge/no-MCP/
   Claude-only; large-star trackers (`ccpm`, `clara`, `beads`, `Backlog.md`,
   `spec-kitty`, `shift`) replace the state/workflow instead of providing a
   component.
4. **Merge/review/check/approval gating:** **Partial.** GitHub rules/checks +
   `gh` are mature >10★ primitives and OpenCode `ask/deny` is native, but no
   maintained >10★ component implements owner-confirmed local merge with
   draft/fork/stale-`version-check` guards; `mergeloop` is early auto-merge and
   `humanlayer` is an overkill platform. Keep runner logic.
5. **Per-session/per-call project selection + registry/list_projects:**
   **No dedicated mature >10★ component.** OpenCode per-directory local MCP
   `cwd`/session move and MCP Roots are protocol/client features of existing
   OpenCode/MCP; `cyanheads` provides a useful precedence pattern only. Write
   the resolver in ~150–300 LOC stdlib.
6. **No-job-store / labels-as-state:** **Design pattern confirmed (`loope`)
   but no adoptable library/component** — `loope` is a standalone Go daemon
   for Claude, and other trackers (`beads`, `Backlog.md`, `clara`) introduce
   their own state, contradicting the proposal. Use GitHub labels via `gh`.
7. **MCP server framework/transport:** **Yes, newly identified as mature >10★**
   — official `modelcontextprotocol/python-sdk` 25,244★ and `PrefectHQ/fastmcp`
   29,111★; the official SDK is the only defensible new dependency (optional);
   FastMCP is overkill; stdlib JSON-RPC is the zero-dependency alternative.
8. **Global install/no vendoring:** no special component; packaging choice is
   ours (single global checkout/venv, no per-project vendoring).
9. **Runner state/logs:** no component needed; runner already has it; job
   stores explicitly rejected.

## 7. Recommended minimal dependency set (>10★) and remaining scope

### 7.1 Dependencies to adopt/keep

**Required runtime dependencies (already present, all maintained >10★):**

1. **OpenCode** — `anomalyco/opencode` (235,996★, MIT, v2.6.7, active):
   headless worker runtime, server HTTP/SSE API, permissions/interrupt,
   session move/location, native worktree tools. Keep using through the
   existing in-house stdlib client (`opencode_server.py`) and CLI transport.
2. **GitHub CLI (`gh`)** — `cli/cli` (47,777★, MIT, v2.108.0, active):
   GitHub issue/label/comment/PR/check operations with the owner's existing
   `gh` auth. Keep in `LocalRunner`.
3. **System `git`** — worktree/branch/fetch operations already in
   `LocalRunner`.
4. **MCP stdlib protocol implementation (we write)** — minimal JSON-RPC 2.0
   over stdio:
   - `initialize`, `notifications/initialized`, `ping`, `tools/list`,
     `tools/call` (+ error handling), protocol version negotiation with
     graceful unknown-version/error behavior;
   - tool input schemas for the 6 tools, arg validation, JSON result content and
     optional `structuredContent` (if supported by installed OpenCode
     protocol version);
   - no auth/HTTP/SSE/OAuth/resources/prompts/sampling/elicitation required
     initially (stdio-only local server; if OpenCode needs specific protocol
     negotiated version, handle in initialize).
   - **Conditional alternative:** adopt
     **`modelcontextprotocol/python-sdk`** (25,244★, MIT, v2.4.1, Python ≥3.11)
     for this layer and install it in an isolated global environment if the
     owner prefers official protocol coverage over the stdlib-only rule.
     Do **not** vendor it into projects; pin version; accept its large
     transitive dependency tree. `FastMCP` is not recommended.

**Explicitly NOT adopted as dependencies:** `github/github-mcp-server` (unless
optional read-only agent-side via `gh-mcp` extension),
`AlaeddineMessadi/opencode-mcp`, `nosolosoft/opencode-mcp`,
`cyanheads/git-mcp-server`, `max-sixty/worktrunk`, `treehouse`, `wtp`,
`git-wt`, `loope`, `ework`, `mergeloop`, `ccpm`, `clara`, `shift`,
`spec-kitty`, `beads`, `Backlog.md`, `humanlayer`, `goose`, `ruflo`,
`mcp-use`, `claude-agent-sdk-python`, `openai/codex` (unless later adding
other worker runtimes), archived tools.

**Optional, outside minimal set:** read-only GitHub MCP for interactive chat
via `gh extension install shuymn/gh-mcp` and
`gh mcp --toolsets=issues,pull_requests --read-only`; never installed in the
headless worker profile and never a substitute for runner-side `gh`.

### 7.2 Exact remaining scope WE must write

Rough engineering estimates (not measured; based on existing module sizes and
the proposal):

| Module / change | Responsibility | Rough size | Main risks / notes |
|---|---|---|---|
| `src/autopilot_lane/mcp_server.py` (new) | stdio JSON-RPC MCP server; tool schemas/handlers for `list_projects`, `dispatch`, `worktree`, `merge`, `issue_status`, `doctor`; validate args; structured error/result mapping; optional progress while blocking `worktree`; no job store | ~250–450 LOC + tests (~300–600) | Protocol version nuances, long blocking call client timeout/interrupt (proposal §12 Q5), error content format; stdlib vs SDK choice |
| `src/autopilot_lane/project_resolver.py` (new) | Default project from session cwd/MCP roots/session `_meta` (after probe); explicit `project` arg/alias/slug/path; `projects_root` scan for `list_projects()` and alias hints only; no silent guessing; clear errors; config validity/state | ~150–300 LOC + tests (~200–400) | Whether stdio cwd survives OpenCode `pool: true`; roots availability; sessionID metadata extraction; alias ambiguity/security |
| `src/autopilot_lane/global_config.py` or extend `config.py` | Global config file (model/agent defaults, `projects_root`, state/log paths, transport, labels/timeouts), merge with per-project `autopilot.config.json`, allow minimal/no project config, validate/default slug/name | ~100–200 LOC + tests | Backward compatibility with existing config validation/tests; secret path handling |
| `src/autopilot_lane/mcp_tools.py` (or methods on adapter) | Thin adapter over `LocalRunner`: instantiate per resolved repo, call `dispatch`, `worktree`, `merge`, `_issue_view`/doctor, return structured outcome/log path; preserve `AUTOPILOT_TASK_MODE` and merge refusal; no new state | ~150–300 LOC + tests | Mapping each `TaskOutcome`/`MergeOutcome` into MCP result; lock behavior; task-mode propagation; error messages |
| `opencode_server.py` extension | Add `session_move` (POST `/api/session/{id}/move` / native equivalent) and any session-location/session-context lookup needed; pass `_meta["ai.opencode/sessionID"]` from MCP tool call if available | ~40–80 LOC + tests | API version stability vs installed OpenCode v2.2.5+/v2.6.7; session must be idle; Telegram cache update outside Python |
| Global CLI / install / profiles | Replace per-project `scripts/autopilot-local` with global CLI accepting `--repo/--project`; single install path/venv; global OpenCode agent profiles/config with project path defaults; migration removing vendored artifacts; state/log location decision | ~150–300 LOC + scripts/templates (~100–200 lines) | OpenCode global config format/tool permission `ask` rules; protected docs/paths per target project; roll back single install |
| Global queue | One launchd agent scanning onboarded projects from registry; per-project lock preserved; invokes existing `queue`/`queue --issue N`; no global job store | ~100–200 LOC + launchd template | Avoid double runs per project; error reporting; migration from per-project plists |
| Tests/docs/doctor updates | Offline tests for MCP protocol framing, resolver precedence/errors, adapter result mapping, permissions/task mode, global config; update `docs/AUTOPILOT.md`/`docs/FRAMEWORK.md`/`AGENTS.md`/`README.md` when user-facing behaviour changes | ~600–1,200 test LOC + docs | Existing test suite must stay green; runtime probe outcomes may change details |
| **Total** | | **~1,200–2,200 production LOC + ~600–1,200 test LOC** (excluding unchanged 6,459 LOC core) | Reuses `LocalRunner` 2,189 + `opencode_server.py` 1,776 + config/sync/versioning/agent_output unchanged in meaning |

**Pre-implementation probe (must stay first):** verify on the installed
OpenCode version (proposal §12 Q1/Q3–Q5; the "Empirical OpenCode probe" in
H-010's Decision/§8 follow-up #1) — does a globally
configured **unpooled** local stdio MCP server receive the session workspace as
its launch cwd? Are `roots/list` and
`_meta["ai.opencode/sessionID"]` available? Does `session_move` behave after
`location-switched` (and in the Telegram fork cache)? Does a blocking
`worktree` tool call up to the runner timeout survive OpenCode/chat tool-call
timeouts and can it be interrupted cleanly? Does per-tool permission `ask`/
`deny` match normalized `<server>_<tool>` names for our Autopilot tools?

## 8. Alternative if adopting is more trouble than writing the thin adapter

**Preferred alternative: write the thin MCP adapter with zero new third-party
runtime dependencies** (pattern (b) only over already-required OpenCode, `gh`,
and `git`), as scoped in §7.2. Reasons:

- The pipeline, safety contract, queue claim, stacked-base metadata, worker
  profile enforcement, merge checks, result/log handling already exist in
  `LocalRunner` + `opencode_server.py` (6,459 LOC) with tests. Every foreign
  orchestrator/queue/board component evaluated lacks at least four of the nine
  plan capabilities and would require rewriting its runner/worker/state layer
  anyway.
- Adopting `worktrunk`/`treehouse`/git MCP saves ~100 LOC but adds a
  Rust/Go/Node runtime, config/hook/approval/backup state, and conflicts with
  fresh `origin/main`/stacked-base/owner-merge semantics.
- Adopting `github-mcp-server`/`opencode-mcp` as dependencies adds extra
  runtimes/auth/job stores/nested MCP layers while duplicating `gh` and the
  in-house OpenCode SSE client.
- Adopting boards/trackers (`clara`, `beads`, `Backlog.md`, `ccpm`,
  `spec-kitty`, `shift`) replaces GitHub labels/no-DB state, duplicates
  project-management/board surfaces, and violates the proposal's global-install,
  owner-confirmed, LocalRunner-guarantee boundaries (and `ework` has no
  license).
- The remaining "own" code is small enough (~1.2–2.2k LOC production) that
  adoption integration would likely cost more than writing it, while keeping
  the framework's stdlib-only/no-vendoring invariants and deterministic
  tests.

**When to reconsider adoption:**

- If the owner relaxes the stdlib-only rule and wants official protocol
  coverage: add `modelcontextprotocol/python-sdk` (pinned, isolated global
  install), not FastMCP.
- If the owner wants the owner-chat agent to inspect GitHub context via MCP:
  add read-only `github-mcp-server` through the `gh-mcp` extension
  (`--read-only`, limited toolsets), not inside our server.
- Only if requirements change to a full PM/board/web UI (not this proposal)
  would `clara`/`ccpm`/`spec-kitty` be worth evaluating as a product rather
  than dependency; they still would not preserve Autopilot's runner contract.
- If a future task adds non-OpenCode worker runtimes, evaluate
  `anthropics/claude-agent-sdk-python`/Codex CLI then, behind the same
  LocalRunner contract.

## 9. Source index (all accessed 2026-12-25)

Primary GitHub repositories/docs (metadata, releases and raw README/docs files
queried via GitHub REST API on 2026-12-25):

- Proposal: `docs/plans/2026-12-25-local-lane-mcp-server.md` (main checkout;
  not in this worktree)
- Prior survey: `docs/research/2026-12-25-existing-mcp-worktree-orchestrators.md`
  and `docs/HYPOTHESES.md` H-010
- OpenCode: <https://github.com/anomalyco/opencode> (README,
  `packages/sdk/README.md`, releases API)
- GitHub CLI: <https://github.com/cli/cli>
- GitHub MCP Server: <https://github.com/github/github-mcp-server> (README tool
  list/toolsets/auth/install sections, releases)
- `gh-mcp`: <https://github.com/shuymn/gh-mcp> (README)
- MCP Python SDK: <https://github.com/modelcontextprotocol/python-sdk>
  (README, `pyproject.toml`, releases)
- FastMCP: <https://github.com/PrefectHQ/fastmcp> (README, releases)
- Worktrunk: <https://github.com/max-sixty/worktrunk> (README,
  `docs/src/content/docs/{switch,remove,merge,hook,list,config}.md`,
  `Cargo.toml`, releases)
- `cyanheads/git-mcp-server`: <https://github.com/cyanheads/git-mcp-server>
  (README tool list/path resolution, releases)
- `AlaeddineMessadi/opencode-mcp`:
  <https://github.com/AlaeddineMessadi/opencode-mcp> (README, releases)
- `nosolosoft/opencode-mcp`: <https://github.com/nosolosoft/opencode-mcp>
- `ngthluu/loope`: <https://github.com/ngthluu/loope> (README, releases)
- `agent-labs-dev/mergeloop`: <https://github.com/agent-labs-dev/mergeloop>
  (README, releases)
- `ranxianglei/ework`: <https://github.com/ranxianglei/ework> (README)
- `automazeio/ccpm`: <https://github.com/automazeio/ccpm> (README, tree,
  `skill/ccpm/...`)
- `sherwinvishesh/clara`: <https://github.com/sherwinvishesh/clara> (README,
  `docs/MCP.md`, releases)
- `chen9965/shift`: <https://github.com/chen9965/shift> (README, releases)
- `open-kitty/spec-kitty`: <https://github.com/open-kitty/spec-kitty> (README,
  releases)
- `kunchenguid/treehouse`: <https://github.com/kunchenguid/treehouse> (README,
  releases)
- `satococoa/wtp`: <https://github.com/satococoa/wtp>
- `k1LoW/git-wt`: <https://github.com/k1LoW/git-wt>
- `gastownhall/beads`: <https://github.com/gastownhall/beads> (README,
  releases)
- `MrLesk/Backlog.md`: <https://github.com/MrLesk/Backlog.md> (README,
  releases)
- `humanlayer/humanlayer`: <https://github.com/humanlayer/humanlayer>
- `anthropics/claude-agent-sdk-python`:
  <https://github.com/anthropics/claude-agent-sdk-python>
- `openai/codex`: <https://github.com/openai/codex>
- `aaif-goose/goose`: <https://github.com/aaif-goose/goose>
- `ruvnet/ruflo`: <https://github.com/ruvnet/ruflo>
- `mcp-use/mcp-use`: <https://github.com/mcp-use/mcp-use>
- `lastmile-ai/mcp-agent`: <https://github.com/lastmile-ai/mcp-agent>
- Archived/excluded: <https://github.com/coderabbitai/git-worktree-runner>,
  <https://github.com/kdcokenny/opencode-worktree>,
  <https://github.com/anomalyco/opencode-sdk-go>,
  <https://github.com/steipete/claude-code-mcp>
- Community OpenCode SDK/MCP variants:
  <https://github.com/xike110/OpenCode-Python-SDK>,
  <https://github.com/gilby125/opencode-mcp-tool>
- Protocol/OpenCode docs cited by prior survey (re-read for context, not
  re-fetched): OpenCode MCP servers <https://opencode.ai/docs/mcp-servers/>,
  MCP Roots <https://modelcontextprotocol.io/specification/2025-06-18/client/roots>,
  MCP Tools <https://modelcontextprotocol.io/specification/2025-06-18/server/tools>,
  MCP Tasks <https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks>.

Local framework code inspected (read-only): `src/autopilot_lane/local_runner.py`
(`create_worktree` L1148, `_prune_stale_worktrees` L1106, `cleanup_branch`
L1072, `merge` L766, `worktree` L1560, `dispatch` L1829, `_dispatch_issue`
L1864, `queue` L1955, `doctor` L1991), `src/autopilot_lane/opencode_server.py`
(`OpenCodeV2Client`, `run_server_agent`, `V2EventTranslator`),
`src/autopilot_lane/config.py` (`DEFAULT_CONFIG`, `validate_config`), and
module sizes (`wc -l`).

## Appendix: GitHub metadata snapshot (queried 2026-12-25)

| Repo | Stars | Forks | Created | Last push | License | Latest release (date) | Note |
|---|---:|---:|---|---|---|---|---|
| anomalyco/opencode | 235,996 | 32,602 | 2025-04-30 | 2026-12-24 | MIT | v2.6.7 (2026-12-22) | OpenCode; already required |
| cli/cli | 47,777 | 9,490 | 2019-10-03 | 2026-12-24 | MIT | v2.108.0 (2026-12-16) | `gh`; already required |
| github/github-mcp-server | 35,520 | 5,623 | 2025-03-04 | 2026-12-24 | MIT | v2.4.2 (2026-12-22) | official GitHub MCP |
| modelcontextprotocol/python-sdk | 25,244 | 4,312 | 2024-09-24 | 2026-12-23 | MIT | v2.4.1 (2026-12-21) | official MCP Python SDK; Python ≥3.11 |
| PrefectHQ/fastmcp | 29,111 | 2,809 | 2024-11-30 | 2026-12-24 | Apache-2.0 | v4.2.11 (2026-12-22) | full MCP framework; overkill |
| max-sixty/worktrunk | 13,123 | 541 | 2025-10-17 | 2026-12-24 | Apache-2.0 | v0.85.1 (2026-12-13) | Rust worktree CLI; README MIT OR Apache-2.0 |
| coderabbitai/git-worktree-runner | 1,823 | 128 | 2025-08-07 | 2026-12-20 | Apache-2.0 | — | **archived**; excluded |
| kdcokenny/opencode-worktree | 719 | 39 | 2026-01-07 | 2026-09-16 | MIT | — | **archived**; excluded |
| cyanheads/git-mcp-server | 249 | 57 | 2024-12-16 | 2026-12-22 | Apache-2.0 | v3.0.4 (2026-12-22) | git/worktree MCP; Node/Bun |
| AlaeddineMessadi/opencode-mcp | 179 | 30 | 2026-02-08 | 2026-12-08 | MIT | v4.0.0 (2026-12-08) | OpenCode MCP bridge; Node ≥22 |
| nosolosoft/opencode-mcp | 16 | 4 | 2025-12-03 | 2026-12-18 | MIT | — | small Python OpenCode jobs MCP; SQLite |
| shuymn/gh-mcp | 55 | 4 | — | 2026-12-22 | MIT | — | `gh` extension bundling github-mcp-server |
| ngthluu/loope | 14 | 2 | 2026-07-16 | 2026-08-23 | MIT | v0.2.3 (2026-08-23) | Go label daemon; Claude-only |
| ranxianglei/ework | 29 | 2 | 2026-09-11 | 2026-12-14 | **none** | — | web+daemon OpenCode fleet; unlicensed |
| agent-labs-dev/mergeloop | 11 | 2 | 2026-10-28 | 2026-12-24 | Apache-2.0 | prerelease `cli-latest` (2026-11-05) | early merge queue/build lane/MCP |
| automazeio/ccpm | 8,521 | 835 | 2025-08-18 | 2026-11-04 | MIT | — | shell/Markdown agent skill; GitHub issues+worktrees |
| sherwinvishesh/clara | 1,393 | 167 | 2026-11-26 | 2026-12-18 | Apache-2.0 | v1.1.0 (2026-12-13) | MCP board/tickets/worktrees; Node ≥22; own `.clara/` |
| chen9965/shift | 1,418 | 203 | 2026-11-30 | 2026-12-24 | MIT | v0.4.0 (2026-12-22) | new harness/MCP/SQLite/UI; Node 24+ |
| open-kitty/spec-kitty | 1,796 | 214 | 2025-10-09 | 2026-12-24 | MIT | v4.0.0rc9 (2026-12-16, prerelease) | spec-driven CLI/worktrees/Python 3.11+ |
| kunchenguid/treehouse | 2,026 | 232 | 2026-03-14 | 2026-12-24 | MIT | v3.1.8 (2026-10-30) | Go pooled worktree CLI |
| satococoa/wtp | 640 | 27 | 2025-06-26 | 2026-12-21 | MIT | v2.11.2 (2026-12-11) | Go worktree CLI |
| k1LoW/git-wt | 571 | 27 | 2025-12-26 | 2026-11-26 | MIT | v0.30.0 (2026-10-08) | Go worktree CLI |
| gastownhall/beads | 29,838 | 2,010 | — | 2026-12-22 | MIT | v1.4.2 (2026-12-21) | Dolt graph issue tracker/agent memory |
| MrLesk/Backlog.md | 7,888 | 539 | — | 2026-12-24 | MIT | v2.0.6 (2026-12-23) | Markdown task manager/kanban |
| humanlayer/humanlayer | 13,080 | 1,113 | — | 2026-12-20 | Apache-2.0 | nightly prereleases Feb 2026 | huge agent platform monorepo |
| anthropics/claude-agent-sdk-python | 8,858 | 1,571 | 2025-06-11 | 2026-12-24 | MIT | v0.2.205 (2026-12-24) | Claude worker SDK; not needed for OpenCode lane |
| openai/codex | 139,921 | 22,165 | — | 2026-12-24 | Apache-2.0 | v0.181.0-alpha.19 (2026-12-24, prerelease) | Codex CLI/cloud; alternative runtime |
| aaif-goose/goose | 58,185 | 6,837 | — | 2026-12-24 | Apache-2.0 | — | general agent platform; out of scope |
| ruvnet/ruflo | 85,136 | 9,999 | — | 2026-12-24 | MIT | — | agent harness/swarm; overkill |
| mcp-use/mcp-use | 11,096 | 1,585 | — | 2026-12-23 | MIT | — | MCP client/agent framework |
| lastmile-ai/mcp-agent | 8,612 | 914 | — | 2026-01-25 | Apache-2.0 | — | stale (~11 months); excluded |
| steipete/claude-code-mcp | 1,317 | 170 | — | 2026-05-15 | MIT | — | **archived**; excluded |
| anomalyco/opencode-sdk-go | 166 | 23 | — | 2026-01-17 | MIT | — | **archived**; excluded |
| xike110/OpenCode-Python-SDK | 17 | 4 | — | 2026-02-27 | MIT | — | community Python SDK stale |
| gilby125/opencode-mcp-tool | 12 | 7 | — | 2025-12-02 | NOASSERTION | — | stale; excluded |

Not re-queried here: prior-survey desktop/app comparisons (`vibe-kanban`,
`Paradev`, `sculptor`, `claude-squad`, etc.) remain as recorded in
`2026-12-25-existing-mcp-worktree-orchestrators.md` (accessed 2026-12-25).
`<10★` first-survey candidates are explicitly out of scope for this adoption
floor.
