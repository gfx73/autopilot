# Adoption-first survey: maintained >10★ MCP servers/components for the local-lane MCP server

- **Date:** 2026-12-25
- **Repository:** `gfx73/autopilot` (worktree branch
  `local/issue-54-local-research-adoption-first-survey-of-20261225`)
- **Proposal reviewed:** `docs/plans/2026-12-25-local-lane-mcp-server.md`
  (owner proposal in the main checkout; not modified here).
- **Builds on (does not repeat):**
  - [`2026-12-25-existing-mcp-worktree-orchestrators.md`](2026-12-25-existing-mcp-worktree-orchestrators.md)
    and H-010 (broad survey of the workflow category);
  - the earlier unmerged follow-up attempt on issue #52 / PR #53
    (branch `origin/local/issue-52-local-research-adoptable-maintained-mcp-20261225`,
    `docs/research/2026-12-25-adoptable-maintained-mcp-dependencies.md` and its
    H-011). H-011 is not on `main`; this report critiques it rather than
    copying its recommendation.
- **Hypothesis:** `docs/HYPOTHESES.md` **H-012** (new entry; cross-references
  H-010 and the unmerged H-011 attempt).
- **Status:** research complete; documentation only; **no third-party tools
  installed, built, or executed**, no runtime MCP/OpenCode probe, no code
  changes, no external side effects. GitHub metadata is a **2026-12-25
  snapshot** (API queries ~00:04–00:15 UTC); `pushed_at` is the last push, not
  release quality. All source links and docs were accessed 2026-12-25.

## 1. Question and owner's adoption stance

The owner asked for a **fresh, adoption-first pass** on the question:

> Which maintained GitHub projects with **>10★** (MCP servers, libraries, CLIs,
> components) individually implement pieces of the local-lane plan, and can
> those pieces be stitched/composed into the proposed globally installed
> Autopilot local-lane MCP server instead of writing it ourselves?

Owner constraints, taken seriously rather than as a formality:

- **Do not pre-reject a dependency** because it is Node/Go/Rust, has its own
  runtime, or does not match the current repository's stdlib-only convention.
  Treat stdlib-only as a **cost/risk factor** to report, not a hard exclusion
  rule. The owner explicitly wants to minimize reinventing the wheel for future
  projects.
- Consider only **maintained components with >10★** (strict floor); report
  stars, last push, latest release, license and activity. Mention <10★ tools
  only as explicitly excluded context.
- Do **not** build a meta-MCP proxy whose main feature is merely exposing
  other MCP servers. Depending on another MCP server/component/library is fine
  if coherent.
- Honestly evaluate three composition patterns:
  - **(a)** our MCP server is an MCP client of other MCP servers;
  - **(b)** our MCP server uses another project as a Python library, SDK, or
    CLI directly;
  - **(c)** our server stays thin and OpenCode itself is configured with other
    MCP servers, while ours only adds Autopilot-specific tools.
- For every shortlisted component give an explicit **overkill** verdict: does
  it bring large unused surface (web UI, DB, auth, cloud/hosted service, own
  orchestrator loop, own state/job store, dozens of extra tools), and does it
  conflict with `LocalRunner`'s safety guarantees?
- Say honestly where **no** maintained >10★ option exists for a plan piece.
- Pay particular attention to the **MCP protocol/transport layer** and whether
  a mature library (official MCP Python SDK, FastMCP, etc.) should replace
  hand-written protocol code.

Plan tasks used for the mapping (from the proposal and the issue prompt):

1. worktree lifecycle (isolated branch/worktree from fresh `origin/main` or
   stacked base, lock, TTL/prune, cleanup);
2. headless OpenCode/other-agent dispatch + streaming/permissions/interrupt;
3. GitHub issue queue/labels, no-DB state (`approved`+`local` → `local-wip` →
   issue/PR/comment);
4. draft PR creation and issue comments;
5. project/session selection (session workspace/cwd default, explicit
   switch/alias, `session_move`, registry only for `list_projects`/aliases)
   and `list_projects()`;
6. merge gating / owner confirmation (task-mode refusal, fork/closed/
   non-default-base, draft→ready, fresh non-skipped `version-check`, no
   `--admin`/bypass);
7. runner state/logs/result/locks;
8. global install / no per-project vendoring, global profiles/config/queue;
9. `doctor` / issue status;
10. (transverse) MCP protocol/transport layer.

## 2. Method and evidence limits

Primary sources, all accessed **2026-12-25**:

- GitHub REST metadata via `gh api repos/<owner>/<repo>` for stars, forks,
  license, primary language, archived flag, `created_at`, `pushed_at`;
- GitHub Releases API (`repos/<owner>/<repo>/releases/latest`) for latest
  non-prerelease tag and date;
- GitHub raw contents API for READMEs, docs, source files, `pyproject.toml`
  and repository trees (`git/trees/HEAD?recursive=1`);
- GitHub repository search (`gh search repos`) to find >10★ candidates the
  first survey missed;
- official documentation fetched directly:
  - OpenCode MCP servers: <https://opencode.ai/docs/mcp-servers/> (current V2
    docs, including protocol 2026-07-28, `cwd`, `pool`, `codemode`, timeouts,
    permissions, `_meta["ai.opencode/sessionID"]`);
  - MCP Python SDK v2 “What's new”:
    <https://py.sdk.modelcontextprotocol.io/whats-new/> (protocol 2026-07-28,
    `MCPServer`, `Client`, deprecated roots/sampling/logging, removed
    experimental Tasks API);
- read-only issue/PR inspection: `gh issue view 54`, `gh pr view 53`;
- read-only inspection of this repository: `src/autopilot_lane/local_runner.py`
  (2,189 lines), `opencode_server.py` (1,776), `config.py` (432), total
  `src/autopilot_lane/` 6,459 lines.

Limits:

- **No tool was installed, built, or executed**; no empirical OpenCode/MCP
  runtime probe was run in this task. Claims about runtime behavior (per
  workspace `cwd`, Code Mode, permission matching, blocking-call cancellation,
  SDK startup cost) are documented behavior, not measured here; they are
  follow-up probe items.
- Stars/forks move by small amounts between queries. The appendix is one
  consistent snapshot from the final metadata pass.
- `releases/latest` skips drafts/prereleases and returns nothing for repos with
  no formal GitHub release; “—” means no latest release returned by the API, not
  that the project has no tags.
- Tools from the first survey below 10★ (`issue-runner` 0★, `HarflowMCP` 0★,
  `Agent-Harness` 0★, `proxenos` 3★, `agent-supervisor-mcp` 6★, and the tiny
  worktree MCP servers) are **excluded by the floor** and are mentioned only as
  excluded context. They are not counted as adoptable candidates here.
- `nekokode/agent-worktree` returned 404 when re-queried after initially
  appearing in search; it is not counted.

## 3. Bottom line

**Mature >10★ components exist for the heaviest commoditized pieces — most
importantly the MCP protocol layer itself — but no maintained >10★ component
implements the Autopilot local-lane workflow contract, and stitching the
available pieces together as dependencies would mostly import runtimes,
foreign state, and a proxy layer instead of removing work.**

1. **Adopt the official MCP Python SDK (`modelcontextprotocol/python-sdk`,
   25,245★, MIT, v2.4.1, Python ≥3.11) for the MCP protocol/transport layer.**
   This is the clearest adoption-first win and differs from H-011's
   “optional only if owner accepts dependency weight” framing. The SDK v2
   provides `MCPServer` with type-hinted tools, a first-class `Client`,
   in-memory tests, stdio and HTTP transports, and serves **both** the
   2026-07-28 revision and legacy 2025-era `initialize` clients at once —
   exactly matching OpenCode's `protocol: auto` probing (OpenCode docs,
   2026-12-25). OpenCode itself documents local MCP `cwd` defaulting to the
   workspace, per-directory execution (`pool` default false), a **12-hour**
   default execution timeout, `_meta["ai.opencode/sessionID"]`, and permission
   matching on normalized `<server>_<tool>` names.
   - Dependency cost is real: `mcp` v2.4.1 has a large direct/transitive Python
     tree (`pydantic`, `starlette`, `uvicorn`, `httpx2`, `sse-starlette`,
     `jsonschema`, `pyjwt[crypto]`, `opentelemetry-api`, `anyio`, …). It can
     live in the **single global isolated install/venv** of the global MCP
     server, never vendored into projects; `src/autopilot_lane/` core logic and
     its test suite can stay standard-library-only. Startup/memory of a
     per-workspace stdio server using the SDK is **unmeasured** and must be
     probed before relying on it.
   - `PrefectHQ/fastmcp` (29,111★, Apache-2.0, v4.2.11) is a full MCP
     application framework. It is not needed: the official SDK absorbed the
     high-level decorator API as `MCPServer`, and FastMCP's apps/auth/proxy/
     OpenAPI/deployment surface is unused for six local stdio tools.
2. **Keep the already-required mature dependencies: OpenCode**
   (`anomalyco/opencode`, 236,004★, MIT, v2.6.7) **for headless execution/SSE/
   permissions/interrupt/session_move, `gh`** (`cli/cli`, 47,777★, MIT,
   v2.108.0) **for GitHub**, and **system `git`** for worktrees. No new
   worktree CLI, GitHub client library, or OpenCode MCP bridge is needed.
3. **No maintained >10★ drop-in covers the label-queue → LocalRunner → draft
   PR → owner-confirmed-merge contract.**
   - The strongest **whole-product alternative** found in this fresh pass is
     `OrchestratorInc/agent-orchestrator` (16,176★, Apache-2.0, v0.16.2): a
     full Go daemon + Electron/React desktop + mobile/cloud product with
     SQLite/CDC, worktree-per-session, 45 agent adapters (including OpenCode),
     GitHub/GitLab observers, PR checks and merge actions, and an `ao mcp`
     stdio server. It is **not a component to embed**: `ao mcp` exposes session
     control/catalog/browser/UI tools against a running app daemon, not
     worktree/dispatch/merge; it keeps its own SQLite state, requires the app
     and tokens, and conflicts with the proposal's GitHub-label-only state,
     no-DB, single global MCP server, and Autopilot worker/task-mode guards.
   - The closest maintained >10★ **GitHub-issue → worktree → reviewed PR**
     daemon is `chippingway/chipping-orchestrator` (19★, Apache-2.0, v0.17.0,
     Python 3.12+): state lives on the GitHub issue, per-issue worktree,
     independent reviewer, never merges automatically, human makes the final
     merge decision. But it has **no MCP server**, no OpenCode worker, no
     draft-PR/owner-confirm tool, uses its own `workflow:*` labels and
     per-host systemd config; it is an app, not a library. `ngthluu/loope`
     (14★) is the same category with custom `ai-*` labels and Claude-only
     dispatch.
   - The nearest MCP-native coding-agent dispatchers (`keli-wen/cospan` 338★,
     `mikeyobrien/ralph-orchestrator` 3,237★, `awslabs/cli-agent-orchestrator`
     2,034★) either do not support OpenCode, keep their own control-plane
     state/web UI/server, or lack GitHub issue/PR/owner-merge semantics.
   - MCP task queues/boards/trackers (`slashman413/cowork` 12★,
     `sherwinvishesh/clara` 1,399★, `chen9965/shift` 1,418★,
     `open-kitty/spec-kitty` 1,796★, `gastownhall/beads` 29,838★,
     `MrLesk/Backlog.md` 7,888★) introduce their own state/DB/UI and replace
     GitHub labels rather than fitting the proposal.
   - Worktree CLIs (`worktrunk` 13,123★, `workmux` 3,137★, `treehouse`
     2,026★, `dmux` 1,835★, `wtp` 640★, `git-wt` 571★, `git-twig` 459★) are
     genuinely mature, but the runner's worktree logic is ~100 LOC of existing
     `git` subprocess calls with fresh-`origin/main`/stacked-base/lock/TTL
     semantics; adopting a CLI adds another runtime/config/hooks/state layer
     and its own local merge flow.
   - `github/github-mcp-server` (35,522★, MIT, v2.4.2) is mature and official,
     but the Python runner already calls authenticated `gh`; using it as a
     dependency adds an extra Go runtime/auth path or nested MCP calls, while
     exposing it directly in OpenCode adds dozens of write tools that must be
     denied to `autopilot-worker`. It is **optional read-only context only**
     for the interactive agent, never the runner's GitHub transport.
4. **Recommended minimal dependency set and architecture:** composition
   pattern **(b)** around the existing OpenCode + `gh` + `git` dependencies,
   plus **one new dependency: the official `mcp` Python SDK** in the global
   isolated install. Keep our server a thin 6-tool Autopilot server (plus
   optional read-only GitHub MCP configured directly in OpenCode for the
   interactive agent only, pattern (c)). Do **not** make our server an MCP
   client/proxy of other MCP servers (pattern (a)), do not adopt a foreign
   orchestrator/queue/worktree CLI as a dependency, and do not add a job store
   or SQLite state.
5. **Remaining scope we still write (rough engineering estimate, not measured):
   ~850–1,750 production LOC + ~500–1,000 test LOC**, reusing the existing
   6,459-LOC core unchanged in meaning. The official SDK removes most of the
   prior ~250–450-LOC JSON-RPC framing effort (now roughly 100–250 LOC of
   decorated tool handlers/argument/result mapping), at the cost of a pinned
   global SDK dependency.

## 4. Critical review of the prior H-011 attempt (issue #52 / PR #53)

Checked against the closed PR and its branch report. What holds up:

- **No maintained >10★ project is a drop-in for the Autopilot local-lane
  MCP server.** Re-verified with fresh metadata and new candidates; correct.
- **`ework` has no license**, `mergeloop` is early and auto-merge oriented,
  `claude-squad` is AGPL-3.0, and Vibe Kanban is community-maintained after
  the company shutdown. Correct, still relevant.
- **Worktree CLIs, GitHub MCP, and OpenCode MCP bridges are overkill or
  redundant with existing `git`/`gh`/`opencode_server.py`.** Re-verified; the
  newer worktree CLIs (`workmux`, `git-twig`, etc.) do not change this.
- **Labels-as-only-state is a real design pattern** (`loope`, and now
  `chipping-orchestrator`), not a novel mechanism; no component supplies it
  with our OpenCode/owner-merge semantics.

What this pass changes or corrects:

1. **MCP SDK recommendation is upgraded from “conditional/optional” to the
   default recommended dependency.** H-011 made “zero new third-party runtime
   dependencies by default” the conclusion largely because of this repo's
   stdlib-only convention. The owner explicitly said the convention must not
   constrain this research and wants to avoid reinventing the wheel. Since
   the SDK is a single global protocol-layer dependency, has the exact
   dual-era support OpenCode's `auto` protocol probing needs, and gives
   in-memory client/server tests, the adoption-first recommendation is to use
   it. Keep the core runner stdlib-only and never vendor the SDK into
   projects.
2. **New >10★ candidates the prior attempt missed:**
   `OrchestratorInc/agent-orchestrator` (16,176★; includes `ao mcp`),
   `awslabs/cli-agent-orchestrator` (2,034★; Python/FastMCP control planes and
   worktree service), `keli-wen/cospan` (338★; stdio MCP + CLI + plugins for
   async cross-harness delegation), `chippingway/chipping-orchestrator` (19★;
   GitHub issue → reviewed PR, never auto-merge, Python), and
   `slashman413/cowork` (12★; MCP task queue/control plane). All were evaluated
   and rejected as dependencies for the reasons below.
3. **Do not rely on MCP Roots for project selection.** The current MCP Python
   SDK v2 docs deprecate roots, sampling and MCP-level protocol logging on every
   protocol version, and at **2026-07-28** remove server-to-client requests
   (push elicitation, sampling, `roots/list`), replacing the latter with
   multi-round-trip results. The official reference git server README confirms
   it “never asks a client for Roots in either era” and takes repository paths
   explicitly. Current OpenCode docs also confirm local MCP server `cwd`
   defaults to the workspace and per-directory processes. Project selection
   should therefore be: **session workspace/cwd → explicit `project`
   argument/alias → clear error**; `_meta["ai.opencode/sessionID"]` is opaque
   correlation metadata (not auth); `session_move` is the native project
   switch. Roots can at most be a best-effort legacy hint, never a required
   fallback.
4. **Current OpenCode docs add constraints relevant to the design:** Code Mode
   is on by default (`codemode: true`) and groups tools under the normalized
   server name; per-tool permissions match normalized `<server>_<tool>`;
   local servers run once per directory unless `pool: true`; a pooled server
   needs a fixed `cwd` (e.g. `"~"`) and “a shared connection has no roots”;
   per-server/local execution timeout defaults to 12 hours; protocol `auto`
   probes 2026-07-28 via `server/discover` and falls back to legacy
   `initialize` (through 2025-11-25). These need an empirical probe on the
   installed OpenCode version before implementation.
5. **Closest >10★ label-daemon evidence is broader than H-011 recorded.**
   `chipping-orchestrator` (since April 2026, active, Python, Apache-2.0,
   v0.17.0) is closer to the proposal than `loope` in language, maintained
   activity, no-DB issue-label state, reviewer gate, and “human decides merge”;
   it still fails on MCP, OpenCode, draft-PR/owner-merge tooling, and
   configurability. This strengthens rather than overturns the “write the thin
   adapter” conclusion, while giving a better reference to borrow from.
6. **Remaining LOC estimate decreases** from H-011's 1,200–2,200 production to
   roughly 850–1,750 because the official SDK replaces hand-written protocol
   framing. Tests stay ~500–1,000 LOC; SDK-dependent integration tests need
   either an opt-in environment or a guarded optional import so the normal
   stdlib-only suite stays runnable.

## 5. Plan coverage matrix (maintained >10★ options)

| Plan task | Existing in-repo implementation | Best maintained >10★ options found | Adopt as dependency? | What we still write |
|---|---|---|---|---|
| 1. Worktree lifecycle | `LocalRunner.create_worktree`, `_prune_stale_worktrees`, `cleanup_branch` (~100 LOC on system `git`) | `worktrunk` 13,123★; `workmux` 3,137★; `treehouse` 2,026★; `dmux` 1,835★; `wtp`/`git-wt`/`git-twig`; `cyanheads/git-mcp-server` 249★; OpenCode/Claude/Codex built-in worktrees | **No** — runner needs fresh `origin/main`/stacked base, per-project lock, `.autopilot/worktrees`, TTL; CLIs add runtime/config/state/hooks and local merge flows | Keep existing ~100 LOC git calls; no new dep |
| 2. Headless OpenCode dispatch + streaming/permissions/interrupt | `opencode_server.py` (1,776 LOC) + `LocalRunner` + OpenCode itself | `anomalyco/opencode` 236,004★ (already required); `AlaeddineMessadi/opencode-mcp` 180★ (Node≥22, own job store); `nosolosoft/opencode-mcp` 16★ (SQLite jobs); `cospan` 338★ (different harnesses, no OpenCode) | OpenCode **yes** (already); bridges **no** | Keep existing OpenCode client; add `session_move` (~40–80 LOC) |
| 3. GitHub issue queue/labels, no-DB state | `LocalRunner.dispatch/_dispatch_issue/queue` via `gh` | `gh` 47,777★ (already); `github-mcp-server` 35,522★ (raw tools only); `chipping-orchestrator` 19★ / `loope` 14★ (foreign daemons, no MCP/OpenCode); `ework` 29★ unlicensed; `mergeloop` 11★ early; `hatice` 176★ Claude-SDK app; `baton`/`better-symphony` stale; boards/trackers own state | **No** — no component fits GitHub labels + OpenCode + Autopilot claim semantics | Keep `gh` + runner label state machine; write thin global queue scanner (~100–200 LOC) |
| 4. Draft PR / issue comments | `LocalRunner.finalize/_dispatch_issue` via `gh pr create --draft`, `gh issue comment` | `gh` 47,777★ (already); `github-mcp-server` 35,522★ (`create_pull_request` draft, `add_issue_comment`) | **No** for runner (duplicate); optional read-only GitHub MCP for interactive agent | Keep `gh` |
| 5. Project/session selection + `list_projects` | Proposal design; `opencode_server.py` has session/prompt/interrupt/permission/events | OpenCode local MCP `cwd` + `session_move` + `_meta["ai.opencode/sessionID"]` (already dependency); `cyanheads` resolution pattern; **no dedicated >10★ registry component** | **No component exists**; use OpenCode itself | Write resolver/registry scan (~150–300 LOC); do not rely on deprecated roots |
| 6. Merge gating / owner confirmation | `LocalRunner.merge` (L766+) with task-mode refusal, fork/closed/base/draft/stale-`version-check` checks, `gh` | `gh`/GitHub rules/checks primitives (mature); `mergeloop` 11★ auto-merge; `OrchestratorInc` embedded `ao pr merge`; `Citadel` 945★ agent steward; no standalone owner-confirm gate | **No** adoptable component | Keep runner merge; expose as MCP tool; gate in OpenCode profile (`ask`/`deny`) |
| 7. Runner state/logs/result/locks | `RunLog`, `.autopilot/result.json`, logs, `run_lock`; no job store | No component needed; `loope`/`github labels` validates labels-only; `beads`/`Backlog.md`/`clara`/`shift` are foreign stores | **No** — reject job stores/DBs | Keep existing; decide global vs project state path |
| 8. Global install / profiles / queue | Scripts/templates; proposal globalizes | No special component; OpenCode + `gh` already global; official `mcp` SDK for server packaging; `gh-mcp` optional | **SDK yes**; no app/platform | Write global CLI/install/profiles (~150–300 LOC) + queue (~100–200 LOC) + docs/migration |
| 9. `doctor` / issue status | `LocalRunner.doctor` (L1991), `_issue_view` | None | **No** | Wrap existing ~50–100 LOC |
| 10. MCP protocol/transport | None yet | **`modelcontextprotocol/python-sdk` 25,245★ v2.4.1 MIT**; `PrefectHQ/fastmcp` 29,111★; TS/Go/Rust/Kotlin official SDKs; `mark3labs/mcp-go` 9,300★; `modelcontextprotocol/inspector` 11,559★ (testing) | **Yes: official Python SDK** | Tool decorators/handlers/result mapping (~100–250 LOC) + opt-in SDK tests |

## 6. Shortlisted components: coverage, gaps, integration cost, overkill

### 6.1 MCP protocol/transport

#### A. `modelcontextprotocol/python-sdk` — **recommended adoption**

- **URL/metadata:** <https://github.com/modelcontextprotocol/python-sdk> —
  25,245★, 4,312 forks, MIT, Python, created 2024-09-24, last push
  2026-12-23, latest **v2.4.1** (2026-12-21), archived false.
- **What the primary docs show (accessed 2026-12-25):** v2 provides
  `mcp.server.MCPServer` (renamed high-level FastMCP-style API) with
  `@mcp.tool()`, resources and prompts; type hints generate schemas; a
  first-class `mcp.Client`; tests can call a server in-memory with no
  subprocess/port; all standard transports (stdio, Streamable HTTP, SSE); it
  serves protocol **2026-07-28** and legacy **2025-era** clients from the same
  server (including stdio); `mcp-types` holds wire types; docs state v2
  supports current protocol and earlier versions, and OpenCode auto-probes
  2026-07-28 with fallback to `initialize`.
- **Plan parts closed:** plan item 10 (MCP framing/version negotiation/schema
  generation/stdio transport/validation/client compatibility) and test
  harness for protocol. Nothing else.
- **Does NOT cover:** resolver, LocalRunner adapter, GitHub/worktrees/queue,
  merge gating, global config/profiles, state/logs.
- **Integration cost/risks:** direct dependencies in `pyproject.toml` are
  `anyio`, `httpx2`, `mcp-types`, `pydantic`, `starlette`,
  `python-multipart`, `sse-starlette`, `uvicorn`, `jsonschema`, `pyjwt[crypto]`,
  `typing-extensions`, `typing-inspection`, `opentelemetry-api` (plus their
  transitives). That is a large tree for a local tool server and conflicts
  with the repository's stdlib-only convention if vendored into the core.
  **Recommendation:** install it **once globally** in an isolated venv/`uv
  tool`/pipx environment for the global MCP server, pinned; do **not** vendor
  it into projects or import it from core `autopilot_lane` modules; core tests
  remain stdlib-only and SDK-dependent adapter tests are opt-in (or run in the
  global install environment). Risks to probe: per-workspace stdio startup
  latency and memory of importing the SDK tree, SDK protocol/version upgrades
  (pin exact version), extracting request `_meta` / cancellation semantics in
  a long blocking `worktree` call. No runtime measurement was done here.
- **Overkill verdict:** **not overkill at the protocol layer** (it is the
  canonical SDK for exactly this job and removes hand-written JSON-RPC); its
  HTTP/auth/OAuth/OpenTelemetry surface is unused but comes as part of the
  official protocol package. It does not make our server a meta-MCP proxy
  because we would use its **server** side, not its client, for our tools.

#### B. `PrefectHQ/fastmcp` — **reject (overkill)**

- **URL/metadata:** <https://github.com/PrefectHQ/fastmcp> — 29,111★,
  2,809 forks, Apache-2.0, Python, created 2024-11-30, last push 2026-12-24,
  latest **v4.2.11** (2026-12-22), also `@prefecthq/fastmcp-ts` v1.21.0
  (2026-12-23).
- **Closes:** same protocol layer plus a full MCP application framework
  (server/client, apps/UI, auth, OpenAPI/FastAPI integration, proxying/
  mounting, deployment, tasks/events extras).
- **Does NOT cover:** Autopilot workflow/runner semantics.
- **Cost/risks:** depends on `fastmcp-slim`/official `mcp` and adds another
  abstraction/release cadence; its proxy/app/auth features are the meta-MCP
  and hosted-service patterns the owner explicitly does not want. Official
  `MCPServer` now provides the decorator/schema API.
- **Overkill verdict:** **overkill** for six local stdio tools; reject.

#### C. Other official/third-party MCP SDKs and tools

- `modelcontextprotocol/typescript-sdk` (13,987★, v2.6.0), official Go SDK
  (5,507★, v1.9.1), official Rust SDK (4,277★), official Kotlin SDK (1,510★),
  `mark3labs/mcp-go` (9,300★, v1.10.0) are maintained, but our runner is
  Python and the adapter should call `LocalRunner` in-process; writing the
  server in another language would force a Python subprocess/CLI bridge and a
  second runtime/distribution layer for no gain. **Not coherent here.**
- `modelcontextprotocol/inspector` (11,559★, 2.20.0) is a testing/verification
  tool, not a runtime dependency; optional manual protocol validation.
- `mcp-use/mcp-use` (11,096★, MIT, active, `mcp-use@2.14.0`) is a fullstack
  MCP app framework; `lastmile-ai/mcp-agent` (8,612★, last push 2026-01-25)
  is stale and a workflow framework; both **overkill** for a thin server.
  `mcp-use` would pull an app/client framework; reject.

### 6.2 GitHub / OpenCode / git foundations (already required)

#### D. `anomalyco/opencode` — **already required; keep**

- 236,004★, 32,603 forks, MIT, Rust; created 2025-04-30; pushed 2026-12-24;
  latest **v2.6.7** (2026-12-22).
- Covers plan item 2 (headless sessions, server/SSE, permissions, interrupt,
  subagent/child tracking) and native session move/workspace context; current
  docs (accessed 2026-12-25) confirm local MCP server `cwd` defaults to the
  workspace, per-directory execution unless `pool: true`, execution timeout
  default 12h, per-tool permission matching, `_meta["ai.opencode/sessionID"]`,
  Code Mode default; protocol `auto` handles 2026-07-28/legacy.
- Does not cover GitHub issue queue/PR/merge, Autopilot profiles/guards,
  resolver/registry, runner logs. Integration is already in
  `opencode_server.py` (1,776 LOC); add small `session_move` call (~40–80
  LOC). **Not overkill**; it is the runtime and the right base dependency.
  No maintained official Python SDK found; `anomalyco/opencode-sdk-go` is
  archived (166★), community Python SDKs are tiny/stale.

#### E. `cli/cli` (`gh`) and system `git` — **already required; keep**

- `cli/cli`: 47,777★, MIT, Go, v2.108.0 (2026-12-16), active; already
  authenticated and wrapped by `LocalRunner` for issues/labels/comments/PRs/
  checks/merge. Covers plan items 3, 4 and GitHub primitives of 6.
- `git/git`: 64,918★ mirror, `pushed_at` 2026-12-23; worktrees are a single
  `git worktree add/remove/prune` call already used by the runner. Covers
  item 1 plus branch/cleanup.
- Alternative Python libraries `PyGithub/PyGithub` (7,829★, LGPL-3.0, v2.11.0)
  and `yanyongyu/githubkit` (362★, MIT, v0.18.1) would add a dependency and
  token handling while leaving the queue/PR policy logic ours; `gh` is
  already authenticated via the owner's keyring and covered by tests.
  `GitPython` (5,203★, BSD-3-Clause) / `pygit2` (1,737★, v1.21.1) would add
  git bindings for ~100 LOC of subprocess calls with no policy benefit.
  **Reject library swaps; keep existing CLIs.**

#### F. `github/github-mcp-server` and `shuymn/gh-mcp` — **optional read-only only**

- `github/github-mcp-server`: 35,522★, 5,622 forks, MIT, Go, created
  2025-03-04, pushed 2026-12-24, latest **v2.4.2** (2026-12-22). Official
  GitHub MCP with toolsets (`repos,issues,pull_requests,...`), `--toolsets`,
  `--tools`, `--read-only`; README shows issue/PR/comment write tools and
  `create_pull_request`/`merge` primitives, protocol 2026-07-28 support, and
  bundled skills. `shuymn/gh-mcp`: 55★, MIT, Go, v5.3.0 (2026-11-25), active;
  `gh` extension bundling github-mcp-server with existing `gh` auth
  (`gh mcp --toolsets=... --read-only`).
- **Closes (raw primitives only):** issue write/read, label/comment, PR
  creation/update, checks/reviews; not queue policy/worktrees/dispatch/
  merge gating.
- **Does NOT cover:** label state machine, LocalRunner claim/task-mode/
  stacked-base/owner-confirm merge, worktree lifecycle, OpenCode dispatch,
  project resolution/registry, logs/doctor.
- **Integration cost/risks:** as pattern (a) inside our server it adds nested
  MCP calls + separate auth/runtime and duplicates authenticated `gh`; as
  pattern (c) directly in OpenCode it exposes dozens of tools and write tools
  (`issue_write`, `create_pull_request`, `merge_pull_request`) that could
  bypass runner guards unless strictly denied in `autopilot-worker` and gated
  in the interactive profile. **Overkill as a core dependency; optional
  read-only convenience** (`gh extension install shuymn/gh-mcp`,
  `gh mcp --toolsets=issues,pull_requests --read-only`) for the interactive
  agent only; never in headless worker profile and never a substitute for
  runner-side `gh`.
- `github/gh-aw` (5,891★, MIT, v1.4.8) is the cloud-lane GitHub Actions
  compiler already pinned/used for `repo-assist`; the plan explicitly excludes
  the cloud lane and gh-aw compiles GitHub Actions workflows with safe
  outputs, not a local MCP server. Not a local-lane dependency.

### 6.3 OpenCode / controlling-agent bridges

#### G. `AlaeddineMessadi/opencode-mcp` and `nosolosoft/opencode-mcp` — **reject (duplicate)**

- `AlaeddineMessadi/opencode-mcp`: 180★, 30 forks, MIT, TypeScript, created
  2026-02-08, pushed 2026-12-08, latest **v4.0.0** (2026-12-08); Node ≥22; 70
  tools/10 resources/5 prompts; requires an OpenCode 2.x server; project-scoped
  tools take an absolute `directory`; optional MCP Tasks, permission/question
  replies, job store (`OPENCODE_TASK_STORE`); its README warns sessions do not
  isolate filesystem changes (use worktrees).
- `nosolosoft/opencode-mcp`: 16★, MIT, Python, pushed 2026-12-18; SQLite job
  store.
- **Closes (overlap):** OpenCode session/prompt/job/permission bridge,
  explicit `directory` parameter, long-running task handling.
- **Does NOT cover:** worktree lifecycle, GitHub label queue/PR/comments,
  Autopilot prompt templates/worker profiles/`sessionUi`/task mode/result,
  owner-confirmed merge, registry/`session_move`/doctor.
- **Cost/risks:** both duplicate the in-house `opencode_server.py` (1,776 LOC,
  already handles v2 SSE, permissions, child sessions, interrupts, redaction);
  `opencode-mcp` adds a Node runtime + separate OpenCode server auth + own job
  store; `nosolosoft` adds a second process/DB. **Overkill/wrong layer; reject.**

#### H. `keli-wen/cospan` — **new >10★ MCP-native dispatcher; reject as dependency**

- **URL/metadata:** <https://github.com/keli-wen/cospan> — 338★, 33 forks,
  MIT, JavaScript/Node, created 2026-11-15, last push 2026-12-24, latest
  **v0.2.6** (2026-12-20). Requires Node ≥20.6.
- **What it does:** zero-dependency CLI, native plugins, and **stdio MCP
  server** for background async delegation (`send`/`wait`/`observe`/
  `continue`/`cancel`) and programmable multi-agent flows across Antigravity
  (`agy`), Codex, Claude Code, DeepSeek Harness and Grok Build; writes flows
  under `.cospan/flows/` and trajectory logs under `~/.cospan/trajectories/`;
  no GitHub/PR/worktree lifecycle management (it assumes/mentions sibling
  worktrees but does not provide the runner's lifecycle) and **does not
  support OpenCode** as a target harness.
- **Closes/overlap:** MCP tool surface for async background agent delegation
  and progress/observe (plan item 2's streaming/coordination aspect for other
  harnesses).
- **Does NOT cover:** OpenCode dispatch, worktree creation/cleanup from
  `origin/main`/stacked base, GitHub issue/label queue, draft PR/comments,
  owner-confirmed merge, project resolver/registry, runner safety contract.
- **Cost/risks:** Node runtime and own state (`.cospan`, `~/.cospan`), async
  send/wait model vs proposal's blocking `worktree`; its MCP server uses its
  own job/session model; using it would add a second orchestrator beside
  LocalRunner. **Overkill/wrong harness; reject.** Useful reference for compact
  MCP progress/disclosure tools and multi-round-trip-friendly async design.

### 6.4 Whole-product / full-platform alternatives

#### I. `OrchestratorInc/agent-orchestrator` — **most capable >10★ full alternative; reject as component**

- **URL/metadata:** <https://github.com/OrchestratorInc/agent-orchestrator> —
  16,176★, 2,200 forks, Apache-2.0, Go backend + TypeScript/Electron/React
  desktop (API reports primary TypeScript), created 2026-02-13, last push
  2026-12-25, latest **v0.16.2** (2026-12-19); ~11,917 files in tree.
- **What it is/does:** full commercial-open-source desktop/mobile/cloud
  product (“Orchestrator.inc”): local Go daemon on loopback with SQLite + CDC,
  Electron/React UI, 45 agent adapters (including OpenCode), per-session git
  worktree under `worktrees/<project-id>/<session-id>` (temporary branch then
  rename), GitHub/GitLab SCM observers and trackers, PR lifecycle/checks,
  review actions, merge actions (`ao pr merge --expected-head-sha` with
  optional explicit `--admin`), automations/routines, notifications, browser/
  computer-use, mobile pairing, cloud workers, telemetry opt-out. It has an
  `ao` CLI and **stdio MCP server** `ao mcp` built on the official MCP Go SDK.
- **Which plan parts it closes:** in product form, mostly 1 (worktrees),
  2 (agent sessions incl. OpenCode), 4 (PR/checks), 5/6/7/8/9 at the app level
  (projects, PR merge action, SQLite state, global app install, CLI doctor/
  actions); GitHub tracker reads `in-progress`/`in-review` labels but comments
  in source say it does **not write** those labels in v1.
- **What it does NOT match/cover for our contract:**
  - `ao mcp` exposes session-control tools (`capabilities`, `project_list`,
    `session_list/read/wait/spawn/fork`, `subagent_start`, `pending_*`,
    `report`, generic `actions`/`call`, HTML preview/render, browser/computer
    use, ask-user), not one blocking `worktree`/`merge` Autopilot tool; it talks
    to the running app daemon and needs project setup/possibly tokens. Generic
    `actions`/`call` can reach catalog mutations if granted, which conflicts
    with a strict per-tool owner-confirm surface.
  - Task model is app/service-side sessions, not `approved`+`local` GitHub
    label queue/`local-wip` claim; no `LocalRunner` `AUTOPILOT_TASK_MODE`
    worker profile/stacked-base/comment/result semantics.
  - It has own SQLite/CDC state, daemon, desktop/mobile/cloud surfaces, app
    updates and telemetry; adopting it replaces the local-lane architecture.
- **Overkill verdict:** **massive overkill as a dependency** (hundreds of UI/
  mobile/cloud/telemetry/DB/multi-agent features; own orchestrator loop and
  state; conflicts with no-DB, label-only state, and Autopilot guards). As a
  **whole-product build-vs-buy alternative**, it is the strongest maintained
  >10★ OSS option and should be named as such; choosing it means discarding
  the proposed Autopilot workflow, not depending on it. **Do not depend on it.**

#### J. `awslabs/cli-agent-orchestrator` (CAO) — **overkill platform; reject as dependency**

- **URL/metadata:** <https://github.com/awslabs/cli-agent-orchestrator> —
  2,034★, 429 forks, Apache-2.0, Python, created 2025-07-29, last push
  2026-12-24, latest **v2.6.0** (2026-12-07); PyPI package, classifiers say
  “Development Status :: 4 - Beta”.
- **What it is/does:** local `cao-server` (FastAPI/uvicorn, SQLAlchemy,
  APScheduler, tmux/libTmux, Web UI/tui/AG-UI) coordinating CLI agents
  (Claude Code, Codex, OpenCode CLI experimental, Kiro, Gemini, etc.) in tmux
  sessions; supervisor/worker MCP tools (`cao-mcp-server` in-session plus
  `cao-ops-mcp-server` external, built with FastMCP/`mcp`); opt-in per-worker
  git worktrees (`use_worktree`, `.cao/worktrees/<terminal_id>`, branch
  `cao/<terminal_id>`, from current HEAD; documented as Phase 1, not full
  lifecycle); scheduled flows; “manual backlog” with checks (`git_contains`,
  `person_accepted`, etc.) and separate decision/gate surfaces.
- **Closes:** partial items 2 (TUI CLI coordination incl. OpenCode),
  1 (opt-in worktree), 8/9 (server/CLI profiles), 10 (MCP control planes).
- **Does NOT cover:** headless OpenCode server SSE/permissions/interrupt
  contract, GitHub issue-label queue/claim/`local-wip`, draft PR creation/
  comments, owner-confirmed merge gating/`version-check`, no-DB label-only
  state (uses DB/config/settings, tmux sessions, own backlog), Autopilot
  profiles/prompts/task-mode/result.
- **Integration cost/risks:** ~30 direct Python dependencies (FastAPI,
  FastMCP, `mcp`, SQLAlchemy, pyte, libtmux, cryptography, etc.), requires
  tmux 3.3+ and a resident `cao-server`; its orchestration model is tmux
  session control, not a blocking MCP local-lane tool; importing one internal
  module (e.g. `worktree_service.py`, 259 LOC) would still drag package
  context/conventions. **Overkill and wrong architecture; reject as
  dependency.** Useful patterns: MCP grant/gating separation, worktree path
  isolation, structured decisions.

#### K. `automagik-si/genie` — **competing skill harness; reject**

- 352★, 59 forks, Apache-2.0, TypeScript/single binary, created 2025-08-01,
  pushed 2026-12-25, latest **v6.261223.2** (2026-12-23). Installs 18 skills +
  12 workflows into agent homes; `wish` runs a task in its own worktree, runs
  repo checks, independent reviewer, opens a PR (default base `dev`, refuses
  `main`/`master`), merging stays with the user; task state in per-repo SQLite
  `.genie/genie.db`; `genie init` removes historical MCP entries; current
  README says it ships exactly two surfaces (signed binary + skills/workflows).
- Closes: worktree+review+PR flow and “merging stays with you” in its own
  convention, not our block/queue; does NOT cover MCP server, OpenCode
  (README speaks Claude Code/Codex/other agents by skill home), GitHub label
  queue/`approved`+`local`, `local-wip`, draft-PR/owner-confirm merge tooling,
  LocalRunner contract.
- **Overkill/wrong state model:** own SQLite task store, skills/workflow
  conventions, refuses `main` base by default; reject.

#### L. `mikeyobrien/ralph-orchestrator` — **own control plane; reject**

- 3,237★, 309 forks, MIT, Rust/Node, created 2025-09-07, last push
  2026-12-19, latest **v2.13.0** (2026-12-16). Persistent config/tasks/loops/
  planning sessions in a Rust API + web dashboard; stdio MCP server
  (`ralph mcp serve`) **scoped to a single workspace root per instance**
  (docs explicitly require one instance per repo for multi-repo); supports
  multiple agent backends incl. OpenCode; hat/backpressure loop framework;
  Telegram bot.
- Closes: agent loop/orchestration, workspace-scoped MCP tools, some task
  state; does NOT cover GitHub issue-label queue, draft PR/comments, owner-
  confirmed merge, global single-instance multi-project session-cwd resolver,
  Autopilot worker/task-mode/result contract.
- **Overkill/conflict:** Rust+Node toolchain, own control-plane state and
  per-workspace MCP instance (opposite of one global server); reject.

#### M. Other platform/workbench apps — **reject as dependencies (apps/overkill)**

- `RunMaestro/Maestro` (3,698★, **AGPL-3.0**, v1.0.6): Electron/React
  workspace for Claude Code/Codex/OpenCode/etc., worktree sub-agents, CLI
  headless mode, auto-run queue, one-click PRs; its only MCP server is a
  hosted Mintlify **docs-search** MCP, not orchestration. Overkill app +
  copyleft + no programmatic MCP control plane.
- `coollabsio/jean` (1,494★, Apache-2.0, v1.1.6): self-hosted/web dev
  environment with worktrees, GitHub issues/PRs, magic commands; app/platform
  state, no MCP server found; overkill wrong interface.
- `supabitapp/supacode` (2,405★, license NOASSERTION, v0.11.12): native macOS
  Swift worktree/agent app with CLI and PR tracking/merge actions; not MCP,
  platform-specific app; no queue/labels; reject.
- `mmnavarr/overseer` (132★, MIT, v2.11.0): Tern plugin (macOS) using
  Worktrunk for worktrees, PR badges/tickets via `gh`/Linear; UI plugin, no
  MCP/queue/merge automation; reject.
- `its-ahoh/codey` (19★, MIT, v0.14.5): native macOS multi-agent workbench +
  Telegram/Discord/iMessage gateway, worktree isolation, OpenCode/Claude/
  Codex/pi, external MCP servers; own app/secrets/memory (`~/.codey`,
  co-memo MCP), no GitHub queue/PR/merge/MCP server; overkill app.
- `tofutools/tclaude` (12★, MIT, v0.0.3005): Go CLI+daemon wrapping vendor
  CLIs in tmux with operator tokens/federation; own daemon/auth, no MCP/admin
  issue queue/PR/owner-merge; overkill.
- `alantriesagain/lightcode` (15★, **AGPL-3.0**, v0.1.0): TypeScript native
  app/CLI with ACP agents incl. OpenCode, its own MCP `Task`/`AskUser` tools,
  optional worktree isolation; app/AGPL, no issue queue/PR/merge; reject.
- `Yeachan-Heo/oh-my-claudecode` (41,419★, API license NOASSERTION/README
  MIT): Claude Code plugin; v4.4.0 **removed** Codex/Gemini MCP servers in
  favor of tmux CLI team runtime; no GitHub issue/label/PR/merge workflow, not
  OpenCode; overkill plugin.
- `SethGammon/Citadel` (945★, MIT, v1.4.5): Claude Code/Codex plugin with
  skills/hooks and repository state, “deploy steward” serial-merge research;
  plugin, not a standalone MCP/library merge gate; merging policy/evidence
  model is its own; overkill for our need.
- `yylo-dev/yylo` (69★, MIT, v0.2.17): CLI/web multi-harness (Pi/Antigravity/
  Claude Code/Codex; OpenCode not listed), task worktrees in advanced mode,
  separate Git-native `yylo-ledger` state; own ledger/workflow, no MCP/GitHub
  label queue/PR/owner merge; reject.
- `unhappychoice/kobito` (14★, ISC, v0.3.3): Rust autonomous issue → loop
  orchestrator for Claude/Codex with `gh`; no MCP/OpenCode/owner-merge tool;
  small; reject.

### 6.5 Issue queue / label-driven PR pipelines

#### N. `chippingway/chipping-orchestrator` — **new closest >10★ label daemon; reference only**

- **URL/metadata:** <https://github.com/chippingway/chipping-orchestrator> —
  19★, 5 forks, Apache-2.0, Python, created 2026-04-25, last push 2026-12-24,
  latest **v0.17.0** (2026-12-23); Python 3.12+ (CI 3.12–3.14), pipx/systemd
  self-hosted.
- **Closes:** GitHub issue polling → own labels/state machine on the issue
  (no separate queue DB) → per-issue worktree under `wt-orchestrator/` →
  Codex/Claude/Antigravity CLI implementation → independent reviewer with
  verification evidence → open/update PR; PRs are **never merged
  automatically**, human makes final merge decision; control labels
  (`backlog`, `paused`, `question`, `discussion`); required issue authors/token
  config; optional analytics JSONL + Postgres dashboard (outside workflow
  state).
- **Does NOT cover:** MCP server; OpenCode harness; `approved`+`local`/
  `local-wip` labels (uses its own workflow labels); draft-PR policy;
  `dispatch`/`worktree` structured MCP calls; owner-confirm merge command
  (relies on human merging on GitHub); `version-check`/stacked-base/review
  rules; multi-project session-cwd resolver/`list_projects`/`session_move`;
  Autopilot worker profiles/task-mode/result. No documented public library
  API in the README/release setup reviewed (installed as a systemd/pipx
  service with env `REPOS`).
- **Overkill/integration:** adopting would mean replacing runner labels/daemon
  with its workflow/systemd/own CLI roles; no library interface; 19★ young
  project; no MCP. **Reject as dependency; borrow state-machine design and
  reviewer-evidence ideas.** It is still the best >10★ evidence that a
  no-DB issue-label → worktree → reviewed PR pipeline can be built in Python.

#### O. `ngthluu/loope` — **reference only**

- 14★, 2 forks, MIT, Go, created 2026-07-16, last push/release **v0.2.3**
  (2026-08-23; ~4 months without push at snapshot). Label `ai-agent` →
  oldest-first → `claude -p` → worktree branch `ai/issue-<N>` → push/PR with
  `Closes #N`; labels (`ai-needs-info`, `ai-rework`) as only shared state, no
  DB/queue/coordinator; one `repoPath`/`repoSlug` per daemon; no MCP, no
  OpenCode, Claude-only, custom `ai-*` labels, no owner-merge/MCP tool. **Not
  adoptable; borrow labels-as-state/failure parking design** (consistent with
  H-010/H-011). Activity faded after Aug 2026; treat as low-maintenance.

#### P. Other >10★ queue/tracker candidates (new and prior) — **reject**

- `mksglu/hatice` (176★, MIT, TypeScript/Node, created 2026-03-06, last push
  2026-10-12, no releases): polls Linear/GitHub/GitLab, isolated workspaces,
  Claude Agent SDK, in-agent MCP tools (`linear_graphql`/`github_graphql`),
  own orchestrator maps/API/SSE; no OpenCode, no GitHub label queue/draft
  PR/owner-merge/MCP local-lane server; no releases and ~2.5 months quiet;
  **overkill/own state; reject**.
- `automazeio/ccpm` (8,522★, MIT, shell skill, no releases): PRD/epic/task
  structure + GitHub issues + worktrees skill; methodology/skill, no MCP/
  daemon/merge; **overkill**.
- `sherwinvishesh/clara` (1,399★, Apache-2.0, v1.1.0): project-management
  board `.clara/` Markdown + web board + MCP tickets/worktrees, 7 agent
  adapters incl. OpenCode; own state/board replaces GitHub labels; no
  owner-confirm merge/Autopilot contract; **overkill/wrong state**.
- `chen9965/shift` (1,418★, MIT, v0.4.0, created 2026-11-30): coding-agent
  harness with worktrees/Arena/tests/judge, MCP run tools, own SQLite/
  `shift.sqlite`; no GitHub label queue/PR/merge; very new; **overkill**.
- `open-kitty/spec-kitty` (1,796★, MIT, v3.2.7 stable 2026-09-09; 4.0 RC
  releases per prior survey): spec-driven workflow with worktrees/merge gates
  in `kitty-specs/` repo state; own workflow/state, pre-release line, no MCP/
  GitHub label queue/draft PR/OpenCode Autopilot; **overkill/wrong workflow**.
- `gastownhall/beads` (29,838★, MIT, Go, v1.4.2): Dolt-backed task graph/
  agent memory, `bd claim`/`ready`, `beads-mcp`; own DB/state and `bd init`
  mutates repo files; contradicts GitHub-labels-only/no-DB; **overkill/wrong
  state**.
- `MrLesk/Backlog.md` (7,888★, MIT, v2.0.6): Markdown tasks/Kanban CLI/web;
  own task store, no GitHub queue/draft PR/owner merge; **overkill**.
- `ranxianglei/ework` (29★, **no license file**, TypeScript/Bun, pushed
  2026-12-14): multi-project board + daemon spawning OpenCode per issue in
  worktrees, SQLite/MySQL web/config center; **unlicensed legal blocker +
  heavy wrong architecture; reject**.
- `agent-labs-dev/mergeloop` (11★, Apache-2.0, early, prerelease tags only):
  GitHub App merge queue + build lane + MCP; auto-merges when rules allow
  (“dark merge”), opens non-draft PRs, GitLab/GitHub app/tokens/hosted or
  self-hosted service; conflicts with owner-confirm draft flow; **overkill/
  contract conflict; reject**.
- `mraza007/baton` (34★, MIT, Python, created 2026-03-26, last push
  2026-03-27, no releases): per-project GitHub issue label filter → worktree →
  Claude Code → PR; own JSON state file; no MCP/OpenCode/draft/merge; stale
  (~9 months); **excluded (stale), context only**.
- `SabatinoMasala/better-symphony` (26★, MIT, v1.3.0 2026-04-20): issue/
  PR poller for Linear/GitHub with labels, per-issue worktrees, Claude Code,
  own YAML/JSON state; no MCP/OpenCode/owner merge; stale (~8 months);
  **excluded (stale), context only**.
- `oskarhane/hone-ai` (25★, **no license**, last push 2026-06-30, v0.25.0
  2026-03-09): Claude Code plugin orchestration layer on Claude Code/
  OpenCode; no standalone MCP server, GitHub label queue, draft PR or
  owner-confirm merge; stale + unlicensed; **excluded, context only**.

### 6.6 MCP task queue / control-plane candidate

#### Q. `slashman413/cowork` — **new >10★ MCP task queue; reject (wrong state/job store)**

- **URL/metadata:** <https://github.com/slashman413/cowork> — 12★, 3 forks,
  MIT, TypeScript/Node, created 2026-07-23, last push 2026-12-24, latest
  **v2.0.0** (2026-12-17); Docker/systemd install; Streamable HTTP `/mcp`
  with bearer/API key, dashboard, REST API, dispatcher with fallback chains/
  stale-claim reclaim, recipes/goals/workflows, JSON-file inbox (“zero
  database” = plain JSON/Markdown on disk, `~/.cowork`).
- **Closes/overlap:** MCP task queue/control plane for async agents, remote
  fleet/fallback, model routing, approval-ish dashboard; does not touch git
  worktrees, GitHub issues/labels, draft PR/comments, owner-confirm merge,
  OpenCode headless worker contract/profiles, project resolver/`session_move`.
- **Does NOT cover:** all Autopilot safety/workflow pieces; does bring its own
  task inbox/state files **which are a job store** (explicitly rejected by the
  proposal §8), a resident hub/server + auth/key + systemd/Docker, and an
  async queue model designed to work around MCP timeouts rather than the
  proposal's blocking `worktree` + GitHub labels. 12★ very young.
  **Overkill/wrong state model; reject** as dependency (only inspect for
  JSON-inbox/async fallback ideas if ever needed).

### 6.7 Worktree CLIs / git MCP

#### R. Worktree CLI cluster — **overkill for runner; optional developer tools only**

- `max-sixty/worktrunk`: 13,123★, 541 forks, Apache-2.0 (README MIT OR
  Apache-2.0 badge), Rust, created 2025-10-17, last push 2026-12-24, latest
  **v0.85.1** (2026-12-13). `wt switch/create/list/remove`, hooks, LLM commit
  messages, local `wt merge` into default branch, backup refs/config; no MCP.
- `raine/workmux`: 3,137★, 301 forks, MIT, Rust, created 2025-11-04, pushed
  2026-12-21, latest **v0.1.290** (2026-12-21): worktrees+tmux windows, file
  copy/symlink, hooks, `workmux merge` local merge, PR push workflow; no MCP.
- `kunchenguid/treehouse`: 2,026★, 232 forks, MIT, Go, created 2026-03-14,
  pushed 2026-12-24, latest **v3.1.8** (2026-10-30): pooled/recycled
  worktrees (`treehouse get --lease`/`return`, `.worktreeinclude`), conflicts
  with fresh-`origin/main` isolation.
- `standardagents/dmux`: 1,835★, 140 forks, MIT, Node/tmux, created
  2025-08-20, last push 2026-08-16, latest **v5.11.1** (2026-08-16; ~4 months
  quiet): tmux panes each with a worktree/branch, agents incl. OpenCode,
  local merge/PR creation/hooks; no MCP.
- `satococoa/wtp`: 640★, MIT, Go, v2.11.2 (2026-12-11); `k1LoW/git-wt`:
  571★, MIT, Go, v0.30.0 (2026-10-08); `leostera/git-twig`: 459★, MIT, Rust,
  v0.9.0 (2026-12-09), copy-on-write/shared-file worktrees via `git twig new/
  adopt`; no MCP/queue/PR.
- **Coverage:** worktree create/list/cleanup/setup/file copy/hooks/navigation;
  **not covered:** GitHub labels/PR/merge gating, headless OpenCode profiles/
  task mode, runner lock/stacked-base/owner-confirm merge, project resolver.
- **Cost/risks:** add Rust/Go/Node runtime + global config/hooks/state and
  local merge/cleanup behavior; runner already has ~100 LOC of `git worktree`
  with exact branch/base/lock/TTL semantics and tests; hooks/merge commands
  may tempt bypassing owner-confirm merge; some use different worktree paths
  (`.cao`, sibling dirs, pooled caches). **Overkill for the runner; reject as
  dependency.** Fine as optional human developer tools.
- `cyanheads/git-mcp-server`: 249★, 57 forks, Apache-2.0, TypeScript/Bun,
  created 2024-12-16, pushed 2026-12-22, latest **v3.0.4** (2026-12-22);
  30 git tools incl. `git_worktree` add/remove/move/prune; path resolution
  `path` arg → session repo → unique MCP roots → launch dir (older docs; roots
  deprecated now). **Closes** worktree/git ops over MCP; **does NOT cover**
  queue/agent/PR/merge/owner confirm. **Overkill as dependency** (Node runtime,
  no runner lock/base/stacked metadata; as pattern (a) our server would spawn a
  Node MCP server for what `git` does directly; as pattern (c) exposes
  destructive git/worktree tools to the agent and can bypass runner ownership).
  Borrow the explicit-precedence resolver pattern; use only as optional dev
  tool, not core.

### 6.8 Alternative worker runtimes / general frameworks

- `anthropics/claude-agent-sdk-python` (8,858★, MIT, v0.2.205, active),
  `openai/codex` (139,926★, Apache-2.0, rust-v0.180.0, active),
  `OpenHands/software-agent-sdk` (1,555★, MIT, v1.73.1, active): mature
  worker/agent runtimes, but the local lane is OpenCode-only and replacing its
  headless server/SSE/profile/result contract would require a new runner
  adapter and would not supply GitHub queue/worktree/merge. **Not needed now;
  evaluate only if non-OpenCode workers become a requirement.**
- `google/ax` (15,411★, Apache-2.0, Go, v0.4.0), `conductor-oss/conductor`
  (32,607★, Java, v3.34.12), `aaif-goose/goose` (58,186★), `ruvnet/ruflo`
  (85,138★), `humanlayer/humanlayer` (13,080★), `mcp-use/mcp-use`,
  `lastmile-ai/mcp-agent`: general agent/workflow/dashboard platforms with
  their own loops/state/UI; **massive overkill** and/or wrong layer for a
  6-tool local stdio adapter. Reject.
- Prior-survey desktop/platform projects (`BloopAI/vibe-kanban` 29,080★,
  `ParadevAI/Paradev` 17,692★, `imbue-ai/sculptor` 289★,
  `smtg-ai/claude-squad` 9,016★ AGPL, `manaflow-ai/cmux` 29,316★,
  `terragon-labs/terragon-oss` 267★ dead snapshot, `OpenHands/OpenHands`
  96,293★, `anthropics/claude-code-action` 10,423★) remain as described in
  H-010; fresh metadata confirms their status. They are whole apps/platforms,
  not code we can compose into the thin server.

## 7. Composition patterns compared

| Pattern | Concrete attempt with found components | Verdict | Why |
|---|---|---|---|
| **(a) Our MCP server is an MCP client of other MCP servers** | Our server spawns/calls `github-mcp-server` or `gh mcp`, `cyanheads/git-mcp-server`, `AlaeddineMessadi/opencode-mcp`, `ao mcp`, `cao-ops-mcp`, `cospan`, `ralph mcp serve`, `cowork` | **Reject** | Each adds a nested process/runtime and often auth/job store/DB/app; nested MCP text/structured results add translation/error layers; our server would become a meta-MCP proxy/control plane; direct existing `gh`/`git`/`opencode_server.py` is simpler, faster, authenticated, and preserves LocalRunner guards. Mapping `ao`/`cao`/`ralph` would import a second orchestrator/state and bypass Autopilot label/task-mode/owner-merge rules. No unique capability is gained. |
| **(b) Our server uses another project as a Python library, SDK, or CLI directly** | Official `mcp` Python SDK for protocol; existing `opencode` server API/CLI, `gh`, `git`; (consider worktree CLIs / GitHub libs) | **Recommended (chosen)** | Matches the Python runner: in-process adapter over `LocalRunner`, existing CLIs for git/GitHub/OpenCode; only new library is `mcp` v2.4.1 in global isolated install. Worktree CLIs, `PyGithub`/`githubkit`, `GitPython`/`pygit2`, `AlaeddineMessadi/opencode-mcp` add runtime/deps without removing policy code. |
| **(c) Our server stays thin; OpenCode agent configured with other MCP servers; ours adds Autopilot tools** | Add optional `gh mcp --read-only --toolsets=issues,pull_requests` (via `gh-mcp` extension) for interactive agent; our server exposes `list_projects`/`dispatch`/`worktree`/`merge`/`issue_status`/`doctor`. Never configure `ao mcp`/`cao-ops-mcp`/`cyanheads git`/other orchestrator MCPs in worker profile | **Optional only** | Reasonable for read-only GitHub context in interactive chat; tool bloat/context cost and extra auth/runtime to manage; write tools must be denied and worker profile never gets them. Git MCP would duplicate/bypass runner worktree ownership; other orchestrator MCPs could start sessions/push/merge outside LocalRunner and must be treated as unsafe for task mode. Not part of the minimal build. |

**Why not pattern (a) for GitHub/Git even though owner allows depending on an
MCP server?** Because it is not coherent here: the existing runner already has
authenticated, tested `gh` and `git` calls, and the only maintained servers for
those add another runtime/auth/protocol layer while still requiring our own
queue/merge logic. The owner's objection is to a server whose main feature is
exposing other servers; using the **official MCP SDK** is a protocol library,
not a proxy, and has a clear benefit.

## 8. Recommended architecture and minimal dependency set

### 8.1 Minimal dependency set (>10★)

**Required runtime dependencies (only one new):**

1. **OpenCode** — `anomalyco/opencode` (236,004★, MIT, v2.6.7, active):
   headless worker runtime, server HTTP/SSE, permissions, interrupt, native
   worktree/session APIs, session move; already used via
   `src/autopilot_lane/opencode_server.py` and CLI transport.
2. **GitHub CLI (`gh`)** — `cli/cli` (47,777★, MIT, v2.108.0, active):
   issues/labels/comments/draft PR/checks/merge using existing owner auth;
   already used in `LocalRunner`.
3. **System `git`** — worktrees/branch/fetch/cleanup; already used.
4. **Official MCP Python SDK** — `modelcontextprotocol/python-sdk` (25,245★,
   MIT, v2.4.1, Python ≥3.11, active): protocol/transport/tool schemas/client
   compatibility/in-memory tests. **New**, global isolated install, pinned
   exact version (e.g. `mcp==2.4.1` in a dedicated global venv/`uv tool`),
   never vendored into projects and never imported by core modules that stay
   stdlib-only. If the empirical probe shows its startup/memory cost is
   unacceptable for a per-workspace stdio process, the fallback is the
   hand-written stdlib server (~250–450 LOC) with an explicit protocol choice;
   but that should be a measured decision, not a default convention.

**Explicitly not dependencies:** `FastMCP`, official non-Python SDKs,
`github-mcp-server` (optional read-only agent-side only), `cyanheads/git-mcp-server`,
`AlaeddineMessadi/opencode-mcp`, `nosolosoft/opencode-mcp`, `OrchestratorInc/agent-orchestrator`,
`awslabs/cli-agent-orchestrator`, `automagik-si/genie`, `ralph-orchestrator`,
`cospan`, any worktree CLI, any board/tracker (`clara`, `shift`, `spec-kitty`,
`beads`, `Backlog.md`, `ccpm`, `ework`, `mergeloop`, `loope`,
`chipping-orchestrator`), `cowork`, desktop apps (`Maestro`, `jean`, `supacode`,
`overseer`, `codey`, `tclaude`, `lightcode`, `oh-my-claudecode`, `Citadel`,
`yylo`), and general agent/workflow frameworks (`mcp-use`, `mcp-agent`, `ax`,
`conductor`, `goose`, `ruflo`, `humanlayer`). `github/github-mcp-server` via
`gh-mcp` is **optional, interactive-only, read-only**.

### 8.2 Target architecture

```text
OpenCode interactive session (global `autopilot` profile, ask/deny guards)
  ├─ calls Autopilot MCP tools (dispatch/worktree/merge/list_projects/issue_status/doctor)
  │    ▼
  │  Global Autopilot MCP server (Python; official `mcp` SDK, global isolated install)
  │    ├─ project resolution: session workspace/cwd default → explicit project arg/alias
  │    │  (session `_meta["ai.opencode/sessionID"]` is correlation only; no roots dependency)
  │    ├─ adapter calls existing `LocalRunner` in-process (or same installed code path)
  │    ├─ merge tool checks AUTOPILOT_TASK_MODE and reuses runner merge guards
  │    └─ no job store/DB; state/logs/result stay runner/issue labels
  ├─ optional: global read-only GitHub MCP (`gh mcp --toolsets=issues,pull_requests --read-only`)
  │  for interactive chat context only; never in headless worker profile
  └─ strict `autopilot-worker` headless profile denies Autopilot mutations/merge
LocalRunner (existing stdlib core; reused unchanged in meaning)
  ├─ git worktrees from origin/main or stacked base, locks, TTL cleanup
  ├─ headless OpenCode v2 API/SSE sessions, permissions, interrupt, result/logs
  ├─ gh issue/labels/comments/draft PR/checks + owner-confirmed merge
  └─ global queue scanner/launchd: scans onboarded projects, preserves per-project locks
       (labels approved+local → local-wip → comment/PR; no global DB/job store)
```

Project switching in chat remains native: the interactive agent calls OpenCode
`session_move` (or API) when the owner explicitly says “work in project X”;
otherwise the session workspace/cwd is the target. The registry
(`projects_root`) is only for `list_projects()`/aliases, never silent
routing. `roots/list` is not required (deprecated at 2026-07-28); OpenCode
`codemode: true` default and `<server>_<tool>` permission matching must be
verified in the probe.

### 8.3 Exact remaining scope we write

Rough engineering estimates based on module sizes (not measured):

| Module/change | Responsibility | Rough size | Main risks/notes |
|---|---|---|---|
| `src/autopilot_lane/mcp_server.py` (entrypoint; SDK-dependent) | Global stdio MCP server via `mcp` SDK: `MCPServer` tools for `list_projects`, `dispatch`, `worktree`, `merge`, `issue_status`, `doctor`; typed args/results, structured error mapping; extract `_meta` session ID; blocking handlers run off event loop (SDK sync handler runs on worker thread per docs — verify cancellation) | ~120–250 prod + ~100–250 opt-in SDK tests | SDK import comes only here; keep core modules free of SDK import; pin SDK version; protocol 2026-07-28 + legacy handled by SDK; timed-out/cancelled 180-min call behavior needs probe; no job store |
| `src/autopilot_lane/project_resolver.py` | Default from session cwd; explicit project arg (alias/slug/path); scan `projects_root` for `list_projects()` and alias hints; validate configured repo; no silent guessing; clear errors | ~150–300 prod + ~200–400 stdlib tests | cwd behavior with OpenCode `pool` (do not pool across workspaces); `_meta` sessionID correlation; aliases ambiguity; minimal/no project config fallback |
| `src/autopilot_lane/global_config.py` or extend `config.py` | Global defaults (model/agent, `projects_root`, state/log paths, transport, default labels/timeouts) merged with per-project `autopilot.config.json`; fallback slug/name from folder/remote; validation | ~100–200 prod + tests | backwards compatibility with existing config validation/tests; secret paths never stored/printed |
| `src/autopilot_lane/mcp_tools.py` (or adapter methods) | Thin adapter over `LocalRunner`: dispatch (create issue/labels), worktree (blocking), merge (respect task mode/guards), issue status/doctor; map `TaskOutcome`/`MergeOutcome` to MCP result; no new state | ~150–300 prod + tests | Keep all guards in runner; no duplicate policy; lock/task-mode env propagation; error sanitization |
| `opencode_server.py` extension | Add `session_move` (`POST /api/session/{id}/move` or native equivalent) and any session-location/context lookup needed; pass/record session ID correlation where available | ~40–80 prod + tests | API version stability vs installed OpenCode; move only when idle; Telegram fork cache refresh after `location-switched` |
| Global CLI/install/profiles | Single global framework install (reuse existing code); global `autopilot` CLI with `--repo/--project`; global OpenCode profiles/config (incl. permission rules for Autopilot MCP tools and protected paths); cleanup/migration of per-project vendored artifacts; state/log path decision | ~150–300 prod + scripts/templates/docs | OpenCode global config/permission format; `asks` for mutating MCP tools; protected docs/paths per project; rollback |
| Global queue | One launchd agent scanning onboarded projects from registry; calls existing queue logic per project; preserves per-project lock; no global DB/job store | ~100–200 prod + template | Avoid double-run per project; error reporting; migration from per-project plists |
| Tests/docs/doctor | Offline stdlib tests for resolver/config/adapter mapping/permissions/task mode; opt-in SDK tests (in-memory `Client(server)`), optional Inspector manual check; update `docs/AUTOPILOT.md`, `docs/FRAMEWORK.md`, `AGENTS.md`, `README.md`, migration guidance | ~500–1,000 test LOC + docs | Keep default test suite runnable without SDK; document global SDK install/pin/update; probe outcomes may adjust details |
| **Total** | | **~850–1,750 production LOC + ~500–1,000 test LOC** (excluding unchanged 6,459-LOC core) | Estimates only; official SDK removes JSON-RPC framing |

**Pre-implementation empirical probe (must stay first; not run here):**

1. Installed OpenCode version vs docs: confirm a globally configured
   **unpooled** local stdio MCP server receives the session workspace as `cwd`
   per directory; confirm `pool` default/behavior and whether any shared
   server loses cwd/roots.
2. Confirm `_meta["ai.opencode/sessionID"]` arrives on `tools/call` from the
   actual OpenCode client (and is absent when no session context); treat as
   correlation only, never auth.
3. Confirm `session_move` / `location-switched` behavior on the installed
   version, including idle/busy boundaries and Telegram fork list/cache
   updates.
4. Confirm Code Mode default and per-tool permission matching for
   `<server>_<tool>` with `ask`/`deny`, especially for `dispatch`, `worktree`,
   `merge`; verify Code Mode does not bypass `ask`.
5. Measure a blocking `worktree` tool call near the runner timeout: OpenCode
   client timeout/interrupt/cancel behavior, thread/async cancellation in the
   SDK, and write a clean interrupt path for the nested headless session.
6. Measure `mcp` SDK global-server startup latency/memory vs a minimal
   stdlib stdio server on the owner's Mac, to confirm the SDK dependency is
   acceptable for per-workspace spawns.
7. Decide state/log location (global keyed by project path vs gitignored
   project `.autopilot/`), minimal `autopilot.config.json`, and global queue
   lock semantics.

## 9. Alternatives where adopting is more trouble than writing thin glue

- **Preferred alternative (same as recommendation):** thin Python adapter
  using the official `mcp` SDK over existing OpenCode/`gh`/`git`; no foreign
  orchestrator. Every foreign app evaluated lacks at least several of the nine
  plan capabilities (GitHub labels/no-DB, OpenCode headless contract, owner-
  confirm merge, project resolver, task-mode guards) and would require
  rewriting its runner/state layer anyway.
- **If the SDK's global dependency/startup is unacceptable:** write a minimal
  stdlib stdio JSON-RPC server (~250–450 LOC) and configure OpenCode with an
  explicit protocol mode (`protocol: "legacy"` or implement both eras); this
  is the fallback only if measurement justifies it. It sacrifices SDK
  maintenance/schema/test ergonomics and dual-era support.
- **If owner wants more GitHub context in chat:** install `shuymn/gh-mcp` and
  configure read-only `gh mcp --toolsets=issues,pull_requests --read-only` in
  the interactive profile only; keep runner-side `gh` authoritative and never
  expose it to `autopilot-worker`.
- **If owner wants a full UI/product instead of building the thin MCP
  workflow:** `OrchestratorInc/agent-orchestrator` is the strongest maintained
  >10★ OSS alternative, but it replaces the local-lane architecture (own
  daemon/SQLite/desktop/cloud/mobile, app-based queue/merge) rather than
  providing a dependency; evaluate it as a product choice, not an MCP
  component.
- **If later adding non-OpenCode workers:** evaluate
  `anthropics/claude-agent-sdk-python` or Codex CLI behind the same
  LocalRunner contract then; do not add now.
- **Do not adopt `ework`** without a license/permission from its author
  (no license file); `claude-squad` and `lightcode` are AGPL-3.0;
  `Maestro` is AGPL-3.0; `supacode` license is NOASSERTION; Vibe Kanban is
  community-maintained post-shutdown.

## 10. Suggested follow-ups

1. Run the updated empirical OpenCode + SDK probe in §8.3 on the installed
   OpenCode version (no third-party installs in this research task).
2. Prototype the global MCP server skeleton with `mcp==2.4.1` in an isolated
   global env; verify `MCPServer` tool schemas, `structuredContent`, `_meta`
   access, in-memory `Client(server)` tests, dual-era behavior, and SDK
   startup cost.
3. Decide and document global config schema/defaults, minimal project config,
   and state/log path before migrating projects.
4. Define permission rules for all Autopilot MCP tools in the global profiles:
   mutating tools `ask` (or stronger) in interactive `autopilot`; hard `deny`
   for `dispatch`/`worktree`/`merge` and write MCP tools in `autopilot-worker`;
   deny MCP-composed write tools; test with `opencode debug`/profile parsing.
5. Add offline tests for resolver/aliases/global config/adapter outcome
   mappings (stdlib-only), plus opt-in SDK integration tests; keep `mcp`
   import isolated to the entrypoint.
6. Replace/update the earlier unmerged H-011 report if desired; this report is
   intended to supersede its adoption recommendation while retaining its
   survey facts and evidence that no component is a drop-in.

## 11. Source index (all accessed 2026-12-25)

Official docs:
- OpenCode MCP servers: <https://opencode.ai/docs/mcp-servers/> (fields,
  `cwd`, `pool`, `codemode`, timeouts incl. 12h execution default, protocol
  auto/legacy/2026-07-28, permissions, `_meta`, context/rules)
- MCP Python SDK v2 what's new: <https://py.sdk.modelcontextprotocol.io/whats-new/>
  (`MCPServer`, `Client`, 2026-07-28 changes, deprecated roots/sampling/logging,
  removed experimental Tasks API, v1 maintenance)
- OpenCode project: <https://github.com/anomalyco/opencode>
- GitHub CLI: <https://github.com/cli/cli>
- GitHub MCP Server: <https://github.com/github/github-mcp-server> and
  <https://github.com/shuymn/gh-mcp>
- Official MCP servers repo: <https://github.com/modelcontextprotocol/servers>
  (current `src/git` README uses `MCPServer` 2.x, no worktree tool, serves
  both 2026-07-28 and legacy eras)

Repositories (metadata via GitHub API; READMEs/docs/source via contents API):
- MCP SDKs/frameworks: `modelcontextprotocol/python-sdk`,
  `PrefectHQ/fastmcp`, `modelcontextprotocol/typescript-sdk`,
  `modelcontextprotocol/go-sdk`, `modelcontextprotocol/rust-sdk`,
  `modelcontextprotocol/kotlin-sdk`, `mark3labs/mcp-go`,
  `modelcontextprotocol/inspector`, `mcp-use/mcp-use`,
  `lastmile-ai/mcp-agent`
- OpenCode bridges/dispatchers: `AlaeddineMessadi/opencode-mcp`,
  `nosolosoft/opencode-mcp`, `keli-wen/cospan`
- Whole-product platforms/workbenches:
  `OrchestratorInc/agent-orchestrator`, `awslabs/cli-agent-orchestrator`,
  `automagik-si/genie`, `mikeyobrien/ralph-orchestrator`,
  `RunMaestro/Maestro`, `coollabsio/jean`, `supabitapp/supacode`,
  `mmnavarr/overseer`, `its-ahoh/codey`, `tofutools/tclaude`,
  `alantriesagain/lightcode`, `Yeachan-Heo/oh-my-claudecode`,
  `SethGammon/Citadel`, `yylo-dev/yylo`, `unhappychoice/kobito`
- Issue/queue/boards/trackers: `chippingway/chipping-orchestrator`,
  `ngthluu/loope`, `mksglu/hatice`, `slashman413/cowork`,
  `ranxianglei/ework`, `agent-labs-dev/mergeloop`, `automazeio/ccpm`,
  `sherwinvishesh/clara`, `chen9965/shift`, `open-kitty/spec-kitty`,
  `gastownhall/beads`, `MrLesk/Backlog.md`, `mraza007/baton`,
  `SabatinoMasala/better-symphony`
- Worktree/git: `max-sixty/worktrunk`, `raine/workmux`,
  `standardagents/dmux`, `kunchenguid/treehouse`, `satococoa/wtp`,
  `k1LoW/git-wt`, `leostera/git-twig`, `cyanheads/git-mcp-server`,
  `PyGithub/PyGithub`, `yanyongyu/githubkit`,
  `gitpython-developers/GitPython`, `libgit2/pygit2`
- Alternative runtimes/platforms: `anthropics/claude-agent-sdk-python`,
  `openai/codex`, `OpenHands/software-agent-sdk`, `google/ax`,
  `conductor-oss/conductor`, `aaif-goose/goose`, `ruvnet/ruflo`,
  `humanlayer/humanlayer`, `BloopAI/vibe-kanban`, `ParadevAI/Paradev`,
  `imbue-ai/sculptor`, `smtg-ai/claude-squad`, `manaflow-ai/cmux`,
  `terragon-labs/terragon-oss`, `OpenHands/OpenHands`,
  `anthropics/claude-code-action`, `github/gh-aw`, `oskarhane/hone-ai`
- Existing in-repo sources inspected read-only:
  `src/autopilot_lane/local_runner.py`, `src/autopilot_lane/opencode_server.py`,
  `src/autopilot_lane/config.py`; prior reports
  `docs/research/2026-12-25-existing-mcp-worktree-orchestrators.md`,
  and the PR #53 branch report `docs/research/2026-12-25-adoptable-maintained-mcp-dependencies.md`

## Appendix: GitHub metadata snapshot (final pass, 2026-12-25 ~00:04–00:15 UTC)

| Repo | ★ | Forks | License | Lang | Last push (UTC) | Latest release (UTC) |
|---|---:|---:|---|---|---|---|
| `anomalyco/opencode` | 236004 | 32603 | MIT | Rust | 2026-12-24 | v2.6.7 (2026-12-22) |
| `cli/cli` | 47777 | 9490 | MIT | Go | 2026-12-24 | v2.108.0 (2026-12-16) |
| `git/git` | 64918 | 28774 | NOASSERTION | C | 2026-12-23 | — |
| `modelcontextprotocol/python-sdk` | 25245 | 4312 | MIT | Python | 2026-12-23 | v2.4.1 (2026-12-21) |
| `PrefectHQ/fastmcp` | 29111 | 2809 | Apache-2.0 | Python | 2026-12-24 | v4.2.11 (2026-12-22) |
| `modelcontextprotocol/typescript-sdk` | 13987 | 2555 | NOASSERTION | TypeScript | 2026-12-24 | v2.6.0 (2026-12-17) |
| `modelcontextprotocol/go-sdk` | 5507 | 644 | NOASSERTION | Go | 2026-12-22 | v1.9.1 (2026-12-07) |
| `mark3labs/mcp-go` | 9300 | 999 | MIT | Go | 2026-12-24 | v1.10.0 (2026-12-16) |
| `modelcontextprotocol/inspector` | 11559 | 1622 | NOASSERTION | TypeScript | 2026-12-24 | 2.20.0 (2026-12-18) |
| `modelcontextprotocol/servers` | 93152 | 12087 | NOASSERTION | TypeScript | 2026-12-21 | v2.9.0 (2026-12-18) |
| `github/github-mcp-server` | 35522 | 5622 | MIT | Go | 2026-12-24 | v2.4.2 (2026-12-22) |
| `shuymn/gh-mcp` | 55 | 4 | MIT | Go | 2026-12-22 | v5.3.0 (2026-11-25) |
| `github/gh-aw` | 5891 | 688 | MIT | Go | 2026-12-25 | v1.4.8 (2026-12-05) |
| `cyanheads/git-mcp-server` | 249 | 57 | Apache-2.0 | TypeScript | 2026-12-22 | v3.0.4 (2026-12-22) |
| `max-sixty/worktrunk` | 13123 | 541 | Apache-2.0 | Rust | 2026-12-24 | v0.85.1 (2026-12-13) |
| `raine/workmux` | 3137 | 301 | MIT | Rust | 2026-12-21 | v0.1.290 (2026-12-21) |
| `standardagents/dmux` | 1835 | 140 | MIT | HTML | 2026-08-16 | v5.11.1 (2026-08-16) |
| `kunchenguid/treehouse` | 2026 | 232 | MIT | Go | 2026-12-24 | v3.1.8 (2026-10-30) |
| `satococoa/wtp` | 640 | 27 | MIT | Go | 2026-12-21 | v2.11.2 (2026-12-11) |
| `k1LoW/git-wt` | 571 | 27 | MIT | Go | 2026-11-26 | v0.30.0 (2026-10-08) |
| `leostera/git-twig` | 459 | 20 | MIT | Rust | 2026-12-10 | v0.9.0 (2026-12-09) |
| `OrchestratorInc/agent-orchestrator` | 16176 | 2200 | Apache-2.0 | TypeScript | 2026-12-25 | v0.16.2 (2026-12-19) |
| `awslabs/cli-agent-orchestrator` | 2034 | 429 | Apache-2.0 | Python | 2026-12-24 | v2.6.0 (2026-12-07) |
| `automagik-si/genie` | 352 | 59 | Apache-2.0 | TypeScript | 2026-12-25 | v6.261223.2 (2026-12-23) |
| `mikeyobrien/ralph-orchestrator` | 3237 | 309 | MIT | Rust | 2026-12-19 | v2.13.0 (2026-12-16) |
| `RunMaestro/Maestro` | 3698 | 400 | AGPL-3.0 | TypeScript | 2026-12-25 | v1.0.6 (2026-12-17) |
| `coollabsio/jean` | 1494 | 183 | Apache-2.0 | TypeScript | 2026-12-24 | v1.1.6 (2026-12-17) |
| `mmnavarr/overseer` | 132 | 21 | MIT | Luau | 2026-12-14 | v2.11.0 (2026-12-02) |
| `supabitapp/supacode` | 2405 | 275 | NOASSERTION | Swift | 2026-12-24 | v0.11.12 (2026-12-21) |
| `Yeachan-Heo/oh-my-claudecode` | 41419 | 3686 | NOASSERTION | TypeScript | 2026-12-24 | v5.29.0 (2026-12-21) |
| `SethGammon/Citadel` | 945 | 86 | MIT | JavaScript | 2026-12-24 | v1.4.5 (2026-11-04) |
| `keli-wen/cospan` | 338 | 33 | MIT | JavaScript | 2026-12-24 | v0.2.6 (2026-12-20) |
| `chippingway/chipping-orchestrator` | 19 | 5 | Apache-2.0 | Python | 2026-12-24 | v0.17.0 (2026-12-23) |
| `mksglu/hatice` | 176 | 31 | MIT | TypeScript | 2026-10-12 | — |
| `slashman413/cowork` | 12 | 3 | MIT | TypeScript | 2026-12-24 | v2.0.0 (2026-12-17) |
| `ngthluu/loope` | 14 | 2 | MIT | Go | 2026-08-23 | v0.2.3 (2026-08-23) |
| `ranxianglei/ework` | 29 | 2 | none | TypeScript | 2026-12-14 | — |
| `agent-labs-dev/mergeloop` | 11 | 2 | Apache-2.0 | TypeScript | 2026-12-24 | — |
| `automazeio/ccpm` | 8522 | 835 | MIT | Shell | 2026-11-04 | — |
| `sherwinvishesh/clara` | 1399 | 167 | Apache-2.0 | TypeScript | 2026-12-18 | v1.1.0 (2026-12-13) |
| `chen9965/shift` | 1418 | 203 | MIT | JavaScript | 2026-12-24 | v0.4.0 (2026-12-22) |
| `open-kitty/spec-kitty` | 1796 | 214 | MIT | Python | 2026-12-24 | v3.2.7 (2026-09-09) |
| `gastownhall/beads` | 29838 | 2011 | MIT | Go | 2026-12-22 | v1.4.2 (2026-12-21) |
| `MrLesk/Backlog.md` | 7888 | 539 | MIT | TypeScript | 2026-12-24 | v2.0.6 (2026-12-23) |
| `AlaeddineMessadi/opencode-mcp` | 180 | 30 | MIT | TypeScript | 2026-12-08 | v4.0.0 (2026-12-08) |
| `nosolosoft/opencode-mcp` | 16 | 4 | MIT | Python | 2026-12-18 | — |
| `mcp-use/mcp-use` | 11096 | 1585 | MIT | TypeScript | 2026-12-23 | mcp-use@2.14.0 (2026-12-18) |
| `lastmile-ai/mcp-agent` | 8612 | 914 | Apache-2.0 | Python | 2026-01-25 | v0.0.21 (2025-05-09) |
| `PyGithub/PyGithub` | 7829 | 1927 | LGPL-3.0 | Python | 2026-12-18 | v2.11.0 (2026-12-04) |
| `yanyongyu/githubkit` | 362 | 48 | MIT | Python | 2026-12-24 | v0.18.1 (2026-12-24) |
| `gitpython-developers/GitPython` | 5203 | 1021 | BSD-3-Clause | Python | 2026-12-22 | 3.2.1 (2026-10-14) |
| `libgit2/pygit2` | 1737 | 418 | NOASSERTION | Python | 2026-12-24 | v1.21.1 (2026-12-20) |
| `anthropics/claude-agent-sdk-python` | 8858 | 1571 | MIT | Python | 2026-12-24 | v0.2.205 (2026-12-24) |
| `openai/codex` | 139926 | 22169 | Apache-2.0 | Rust | 2026-12-25 | rust-v0.180.0 (2026-12-23) |
| `OpenHands/software-agent-sdk` | 1555 | 933 | MIT | Python | 2026-12-25 | v1.73.1 (2026-12-18) |
| `humanlayer/humanlayer` | 13080 | 1113 | Apache-2.0 | TypeScript | 2026-12-20 | pro-0.20.0 (2025-12-23) |
| `BloopAI/vibe-kanban` | 29080 | 3091 | Apache-2.0 | Rust | 2026-12-05 | v0.1.48.1796459290 (2026-12-05) |
| `ParadevAI/Paradev` | 17692 | 1605 | MIT | TypeScript | 2026-12-25 | desktop-v2.0.24 (2026-12-24) |
| `imbue-ai/sculptor` | 289 | 26 | MIT | Python | 2026-12-24 | sculptor-v0.50.0 (2026-11-16) |
| `smtg-ai/claude-squad` | 9016 | 650 | AGPL-3.0 | Go | 2026-11-13 | v1.0.20 (2026-08-20) |
| `manaflow-ai/cmux` | 29316 | 2786 | NOASSERTION | Swift | 2026-12-25 | v0.65.2.2 (2026-10-27) |
| `terragon-labs/terragon-oss` | 267 | 41 | Apache-2.0 | TypeScript | 2026-02-10 | — |
| `OpenHands/OpenHands` | 96293 | 12967 | MIT | TypeScript | 2026-12-25 | v1.60.0 (2026-12-24) |
| `anthropics/claude-code-action` | 10423 | 2384 | MIT | TypeScript | 2026-12-24 | v1 (2025-08-26) |
| `rinadelph/Agent-MCP` | 1317 | 181 | NOASSERTION | TypeScript | 2026-03-28 | v4.20.1 (2025-09-02) |
| `eyaltoledano/claude-task-master` | 28664 | 2646 | NOASSERTION | JavaScript | 2026-12-15 | task-master-ai@0.43.1 (2026-03-31) |
| `BeehiveInnovations/pal-mcp-server` | 11936 | 1040 | NOASSERTION | Python | 2026-11-23 | v9.8.2 (2025-12-15) |
| `aaif-goose/goose` | 58186 | 6837 | Apache-2.0 | Rust | 2026-12-24 | v1.64.0 (2026-12-17) |
| `ruvnet/ruflo` | 85138 | 10000 | MIT | TypeScript | 2026-12-24 | v3.88.1 (2026-12-22) |
| `google/ax` | 15411 | 869 | Apache-2.0 | Go | 2026-12-22 | v0.4.0 (2026-12-07) |
| `conductor-oss/conductor` | 32607 | 1125 | Apache-2.0 | Java | 2026-12-24 | v3.34.12 (2026-12-12) |
| `mraza007/baton` | 34 | 2 | MIT | Python | 2026-03-27 | — |
| `SabatinoMasala/better-symphony` | 26 | 8 | MIT | TypeScript | 2026-04-20 | v1.3.0 (2026-04-20) |
| `yylo-dev/yylo` | 69 | 10 | MIT | TypeScript | 2026-12-18 | v0.2.17 (2026-12-09) |
| `its-ahoh/codey` | 19 | 8 | MIT | TypeScript | 2026-12-06 | v0.14.5 (2026-11-20) |
| `unhappychoice/kobito` | 14 | 0 | ISC | Rust | 2026-12-24 | v0.3.3 (2026-11-14) |
| `tofutools/tclaude` | 12 | 5 | MIT | Go | 2026-12-25 | v0.0.3005 (2026-12-24) |
| `alantriesagain/lightcode` | 15 | 10 | AGPL-3.0 | TypeScript | 2026-12-22 | v0.1.0 (2026-12-15) |
| `oskarhane/hone-ai` | 25 | 5 | none | — | 2026-06-30 | v0.25.0 (2026-03-09) |

All repositories in the appendix above were re-queried in this pass
(2026-12-25 ~00:04–00:15 UTC). Prior-survey <10★ candidates and
unverified/empty repos (`TNwkrk/claude-codex-bridge`,
`shivrajansingh/opencode-mcp-server`) remain excluded as recorded in
`2026-12-25-existing-mcp-worktree-orchestrators.md`; they are not counted.
`nekokode/agent-worktree` disappeared (404) on re-query and is excluded.
`automagik-si/genie`'s historical MCP design doc was read as context only; its
current README says the binary/skills are the only surfaces.
