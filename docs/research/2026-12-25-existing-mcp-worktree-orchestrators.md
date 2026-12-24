# Survey: existing MCP servers and adjacent OSS tools for the local-lane MCP proposal

- **Date:** 2026-12-25
- **Repository:** `gfx73/autopilot` (worktree branch
  `local/research-survey-existing-mcp-servers-and-adjacent-open-so-20261225`)
- **Proposal reviewed:** `docs/plans/2026-12-25-local-lane-mcp-server.md`
  (owner proposal in the main checkout; not present in this worktree).
- **Status:** survey complete; revised 2026-12-25 per owner clarification;
  documentation/research only, no code changes, no tool installation, no
  external side effects.
- **Revision note (2026-12-25, owner clarification):** the owner clarified the
  proposal goal in `docs/plans/2026-12-25-local-lane-mcp-server.md`: the flow
  should simply be available in any project session (default target project =
  the session workspace/cwd; switching happens only by explicit owner
  instruction/project argument; the `projects_root` registry is only for
  `list_projects()` and alias resolution/hints). It is **not** a
  cwd-independent global chat, automatic cross-repo routing, or a global sticky
  project resolver. This revision corrects novelty/verdict wording accordingly;
  all survey facts, sources, star counts and access dates are unchanged.
- **Hypothesis:** `docs/HYPOTHESES.md` **H-010**.

## Question

Does the workflow proposed for the Autopilot local lane already exist off the
shelf? Survey existing MCP servers and adjacent open-source tools for:

1. git worktree lifecycle management and isolated task branches;
2. MCP servers/orchestrators that dispatch coding tasks to headless coding
   agents (Claude Code, Codex CLI, Gemini CLI, OpenCode, ...) in isolated
   worktrees and open draft PRs;
3. issue-queue driven automation (`approved` issue → claim → worktree → PR)
   exposed over MCP or a global daemon;
4. project selection for a global MCP server (per-session workspace/cwd
   default, explicit project override, optional registry for listing/aliases)
   and multi-repo orchestration;
5. blocking task execution over MCP with permission gating and merge gating.

For each relevant tool: repo URL, maturity/stars/activity, what it does,
overlap with the proposal, and where it falls short. Then answer whether the
owner's assumption (that such a flow exists off the shelf) is right, which
pieces are commoditized vs genuinely novel, and whether anything can be
adopted, plugged into, or learned from instead of building the MCP server from
scratch.

## Method and evidence limits

- Primary sources only: GitHub REST API metadata (`gh api repos/<owner>/<repo>`),
  repository READMEs/source/docs fetched via the GitHub API, and official
  vendor/protocol documentation. Access date for all links and GitHub metadata:
  **2026-12-25** (GitHub API timestamps are UTC, mostly 2026-12-24/25).
- Stars/forks/pushed dates below are a snapshot from that API query; `pushed_at`
  is the last push, not release quality. No tool was installed or benchmarked.
  No star counts were copied from blog posts.
- Claims marked **not verified** could not be confirmed from primary sources.
- `TNwkrk/claude-codex-bridge` (description matches the proposal closely) is an
  **empty GitHub repository** (`size: 0`, no license/README/tree). The Glama
  listing for `shivrajansingh/opencode-mcp-server` links a GitHub repo that
  returns 404. Both are recorded as unverified rather than evidence.
- GitHub API metadata was queried without inspecting issues/PR discussions
  except where a linked source is cited.

## Feature checklist used for grading

| # | Proposal capability | Closest surveyed implementations |
|---|---|---|
| 1 | Worktree lifecycle / isolated task branch | Claude Code `--worktree`, Codex worktrees, OpenCode worktree tools, Vibe Kanban/Paradev/Sculptor, many worktree MCP servers, `cyanheads/git-mcp-server` |
| 2 | Dispatch headless agent → worktree → draft PR | HarflowMCP, Agent-Harness, Vestigial `proxenos`/agent-supervisor, issue-runner, Vibe Kanban, Sculptor, cloud agents |
| 3 | Issue-queue driven automation (`label → claim → worktree → PR`) via MCP/global daemon | `loope`, `issue-runner`, `ework`, MergeLoop build lane, OpenHands resolver, Copilot/Jules/Claude Code/GitHub Actions |
| 4 | Project selection per session (workspace/cwd default + explicit project override) and multi-repo listing/orchestration | standard/non-novel: OpenCode per-directory local MCP `cwd` + MCP Roots, `cyanheads` resolution precedence, `AlaeddineMessadi/opencode-mcp` `directory` arg, Vibe Kanban cwd context, Paradev/taba/ework multi-project UIs |
| 5 | Blocking MCP execution + permission gating + merge gating | MCP protocol supports long calls/Tasks/elicitation; issue-runner, MergeLoop, Agent-Harness, Harflow, OpenCode permissions; no single tool combines all as proposed |

**Bottom line:** Every individual capability exists in open-source projects or
hosted products, and several projects combine most of 1+2+3 or 1+2+5. Project
selection itself is standard: defaulting to the session workspace/cwd and
allowing an explicit project path/alias (with a registry only for
`list_projects()`/aliases) follows the same per-session pattern as OpenCode
per-directory local MCP servers and `cyanheads/git-mcp-server`'s resolution
precedence. No surveyed tool implements the full proposal — especially a single
global MCP adapter over the Autopilot `LocalRunner` preserving its worker/task-
mode/label/stacked-base/owner-confirmed-merge guards, the single blocking
`worktree` call for the whole pipeline, and single global installation with no
per-project vendoring. The proposal is mostly a novel integration around
commoditized parts, not a novel workflow category.

---

## 1. Git and worktree MCP servers

### `cyanheads/git-mcp-server` — the most capable local git/worktree MCP server found

- **URL:** <https://github.com/cyanheads/git-mcp-server>
- **Maturity:** 249★, 57 forks, Apache-2.0, active (last push 2026-12-22;
  created 2024-12-16).
- **What it does:** local git MCP server over stdio or Streamable HTTP; README
  advertises 30 tools / 1 resource / 1 prompt covering status, diffs, log,
  branches, commit, merge/rebase/cherry-pick/stash/tag, remotes, and linked
  worktrees (`git_worktree` add/remove/move/prune). Includes a `git-guide`
  skill for parallel worktree isolation/conflict recovery/protected branches.
  Repository-scoped tools resolve `path` argument → `git_set_working_dir`
  session repo → MCP client `roots` (when unique) → stdio launch directory.
- **Overlap:** directly covers proposal feature 1 and shows a practical,
  standards-based (MCP `roots`) project resolution pattern: `path` argument →
  persisted session working dir → unique MCP root → launch directory. The
  proposal's session-cwd default + explicit project argument mirrors this
  standard precedence (with `projects_root` used only for listing/aliases).
- **Shortfalls:** no agent dispatch, headless sessions, GitHub issues/claims,
  PR creation, merge gating, or multi-project registry/`list_projects` beyond
  resolving one repo at a time. It is a tool surface, not an Autopilot workflow.

### Official reference `mcp-server-git` (`modelcontextprotocol/servers/src/git`)

- **URL:** <https://github.com/modelcontextprotocol/servers/tree/main/src/git>
  (monorepo 93,149★, license `NOASSERTION` at repo level, last push 2026-12-21).
- **Maturity:** official reference server; README still calls it "early
  development".
- **What it does:** status, staged/unstaged diffs, diff summary, `git_commit`,
  `git_add`, `git_reset`, `git_log`, `git_create_branch`, `git_checkout`,
  `git_show`, `git_init` and related plumbing; path-scoped per call. Hardened
  path handling around `--repository`/worktree roots.
- **Overlap:** basic git and branch operations only.
- **Shortfalls:** no worktree lifecycle tool in the README; no agent dispatch,
  issues, PRs, or project selection/registry. Not a fit for feature 1 beyond
  branches.

### `joaopaulopresa/worktree-mcp`

- **URL:** <https://github.com/joaopaulopresa/worktree-mcp>
- **Maturity:** 0★, no license file, last push 2026-02-13; built on `gwtm`.
- **What it does:** MCP server for parallel AI coding agents: `setup_workspace`,
  `list_workspaces`, `sync_workspace`, `finish_workspace`, `cleanup_merged`;
  reports cross-worktree file overlaps, stale workspaces, conflict previews,
  diff summaries, unpushed-commit warnings; git status is the source of truth
  (no registry/heartbeat).
- **Overlap:** feature 1 worktree lifecycle + cross-agent conflict awareness.
- **Shortfalls:** no agent dispatch, no GitHub issues/PRs, no project registry,
  no permission/merge gating; tiny/unlicensed.

### `Saez520/worktree-manager` (`worktree-for-agents`)

- **URL:** <https://github.com/Saez520/worktree-manager>
- **Maturity:** 0★, no license file, last push 2026-11-24.
- **What it does:** Python stdlib CLI plus stdio MCP service (`worktree_create`,
  `worktree_complete`, `worktree_cleanup`, `recover`, `prune`, `list`); linked
  worktree transactions, submodule initialization, fail-closed `complete` if
  the base moved (`base_changed`), target-direct submodule support, installs
  MCP config for OpenCode and Claude.
- **Overlap:** feature 1 with stronger lifecycle safety than most tiny MCP
  servers.
- **Shortfalls:** no agents, PRs/issues, permissions, or multi-project/chat
  resolution; single-repo tool, 0★, unlicensed.

### Smaller / long-tail worktree MCP servers

- **`tzDel/orchestragent-mcp`** (<https://github.com/tzDel/orchestragent-mcp>):
  0★, no license, last push 2025-11-26; SQLite-backed sessions of worktrees
  (`create`, `remove`, `list`) scoped to `-repo`; in development. Overlap:
  feature 1 only.
- **`georgeasoto/worktree-tools-mcp`** (<https://github.com/georgeasoto/worktree-tools-mcp>):
  0★, no license, last push 2025-10-30; create/list/status/cleanup worktrees,
  writes branch `username/TICKET/...`, copies `.env`, installs deps, and has
  `create_pr` via `gh` with `draft` option. Overlap: features 1 + a narrow slice
  of 2 (PR from existing worktree, no headless agent dispatch or issue queue).
- **`Mandalorian007/git-worktree-mcp`** (<https://github.com/Mandalorian007/git-worktree-mcp>)
  and **`phuongwd/worktree-maestro`** (<https://github.com/phuongwd/worktree-maestro>):
  0★, no license, last pushes 2025-08-06 / 2026-03-17; create/list/cleanup
  worktrees (maestro adds iTerm tab/ports/`create_pr`). Overlap: feature 1 only.

### Worktree lifecycle is already built into the agent CLIs themselves

- **Claude Code** ships `claude --worktree` / EnterWorktree/ExitWorktree tools,
  worktree lock/cleanup, `.worktreeinclude` copying of gitignored files, and
  subagent worktree isolation (`isolation: worktree`):
  <https://code.claude.com/docs/en/worktrees> (accessed 2026-12-25).
- **Codex** has a documented worktrees environment (`$CODEX_HOME/worktrees`,
  handoff between Local and Worktree, automatic cleanup):
  <https://developers.openai.com/codex/environments/git-worktrees> (accessed
  2026-12-25).
- **OpenCode:** the local runtime this session runs in already exposes host
  worktree tools (`worktree_create`, `worktree_list`, `worktree_remove`) in its
  tool catalog (observed in-session 2026-12-25; not independently verified as a
  documented stable API).

Implication: worktree lifecycle is commoditized. The proposal's differentiator
is not worktree creation; it is the pipeline/safety/queue/project layer around
it.

---

## 2. MCP servers and orchestrators that dispatch headless coding agents

### `Harflow-Dev/HarflowMCP` — broad local MCP dispatcher (very early)

- **URL:** <https://github.com/Harflow-Dev/HarflowMCP>
- **Maturity:** 0★, 0 forks, Apache-2.0, created 2026-10-11, last push
  2026-11-27, 43 open items (`open_issues_count`), README says version 0.0.10
  is a **pre-release
  candidate**; companion `HarflowMac` app listed separately.
- **What it does:** local MCP server dispatching tasks to Claude Code, Codex,
  opencode, Vibe, Antigravity, and Cursor Agent CLI; persistent task history,
  bounded reads, cancellation, continuation, reusable workflows, resource/phase
  serialization (`resources`, `phase slots`). A task can run in its own linked
  Git worktree (`worktree`) and workflows can share root-run worktrees. It
  implements opt-in **caller approvals** for individual Bash/Read/Write/Edit
  requests on measured CLI versions, `allowed_commands` grants, and a `publish`
  permission whose Claude allowlist includes `git commit`, `git push`,
  `gh pr create/edit/view/comment/...` while excluding merge/releases/raw
  `gh api`. Unanswered approval requests (1800 s) are rejected, never approved.
- **Overlap:** features 1, 2, and 5 (worktree, headless CLI dispatch,
  permission/publish grants, durable task recovery, progress). Closest thing to
  a generic "dispatch coding tasks over MCP with approval gating" found.
- **Shortfalls:** no GitHub issue queue/claim labels, no built-in draft-PR
  workflow, no multi-project registry/`list_projects` or per-session project
  switching, no merge action at all (publish only grants agent commands).
  Pre-release, 0★, no independent adoption evidence.

### `vutl/Agent-Harness` (`ah`) — multi-agent task pipeline with MCP surface (very early)

- **URL:** <https://github.com/vutl/Agent-Harness>
- **Maturity:** 0★, MIT, created 2026-11-14, last push 2026-12-24; README
  describes research→plan→plan review→execute in worktree→tests→review→fix→
  push/PR→CI→merge policy.
- **What it does:** drives `codex exec` and `claude -p` with role fallback and
  subscription rotation; writes in isolated git worktrees; runs tests, agent
  PR review, CI fix rounds; exposes `ah mcp` (stdio) with background run tools
  (`harness_do`, `harness_review`, `harness_research`, status, cancel, usage,
  notifications). Shipping/merging stays on CLI; MCP jobs never run the
  project's test command and end `blocked`; host-test approvals require an
  interactive terminal (`ah approve <id>`), approvals cannot come from
  MCP/scripts/web. Default merge policy is `manual`; repo config cannot set
  auto-merge, only user config can.
- **Overlap:** features 2 and 5 strongly (isolated worktree execution, review,
  PR/CI, merge policy, approval separation); `ah orchestrate` adds
  graph/DAG/write-set/lease governance.
- **Shortfalls:** single project per run (`cd your-repo`), no GitHub issue
  queue, no multi-project registry/`list_projects`, no draft-PR-specific
  behavior documented, MCP API is async run-id based not blocking, 0★ and
  brand new.

### `ironheart122/proxenos`

- **URL:** <https://github.com/ironheart122/proxenos>
- **Maturity:** 3★, MIT, created 2026-07-03, last push 2026-11-03, 8 open
  issues; 0.1.4 on npm.
- **What it does:** MCP server for Claude Code to delegate coding tasks to
  Codex CLI workers, each in a fresh worktree/branch. Async ticket model
  (`delegate_task` → poll `check_delegation`/`get_delegation_result`, cancel);
  structured dispatch spec with acceptance criteria, `writeMode: patch|direct`,
  timeout, post-hoc `allowedPaths` check, orchestrator-run verification, result
  contract with diff/branch/usage/obstacles.
- **Overlap:** features 1, 2, 5 (worktree isolation, dispatch contract,
  verification, permission boundaries).
- **Shortfalls:** no GitHub issue queue, PR creation, merge gating, or
  multi-project registry/per-session project selection. Codex-only workers;
  very small project.

### `zriyox/agent-supervisor-mcp` (formerly codex-supervisor-mcp)

- **URL:** <https://github.com/zriyox/agent-supervisor-mcp>
- **Maturity:** 6★, MIT, last push 2026-12-09.
- **What it does:** MCP server running parallel Codex CLI or Claude Code workers
  from any MCP client; one worktree per worker; SQLite state; `owned_paths`
  conflict checks; acceptance commands run by supervisor; `land_worker` merges
  into integration branch; `verify_push` proves commit on remote but does not
  push; worktree cleanup; web board; `wait_workers` capped at 60 s per call.
- **Overlap:** features 1, 2, 5 (isolation, acceptance checks, landing gate,
  async polling), useful contract ideas.
- **Shortfalls:** no GitHub issue/PR automation or merge, no project
  registry/session-scoped multi-project selection, no blocking full pipeline;
  tiny.

### `bestony/herdr-dispatch`

- **URL:** <https://github.com/bestony/herdr-dispatch>
- **Maturity:** 27★, MIT, last push 2026-10-02.
- **What it does:** Claude Code plugin (not an MCP server) turning one Claude
  session into an orchestrator for lanes, each in its own worktree and agent
  (codex/opencode/antigravity), supervised on a timer until verified/pushed/PR.
- **Overlap:** features 1 + 2 (worktree lanes, push/PR after verification).
- **Shortfalls:** plugin for Claude Code only, no MCP surface, no GitHub issue
  queue, global daemon, or project selection/registry; small.

### `EschatiaLabs/reevesagents`

- **URL:** <https://github.com/EschatiaLabs/reevesagents>
- **Maturity:** 414★, 110 forks, Apache-2.0, active (last push 2026-12-24).
- **What it does:** workspace for 27 coding CLIs, each in its own tmux window,
  with TUI/Web UI/CLI and an "Agent Control" MCP server that lets one CLI spawn,
  steer, read and stop others; flows/spec queue, permission mode per agent,
  approvals from CLI/Web UI, JSON state under `~/.reeves`, no DB/Docker.
  Listed in the official MCP Registry.
- **Overlap:** MCP control plane for multiple coding agents, approvals, task
  queue/flows; relevant as an orchestration pattern.
- **Shortfalls:** README does not describe git worktree isolation for agents
  (grep for "worktree" found none) — agents run side by side in tmux, not
  branch-isolated pipelines; no GitHub issue→PR or merge gating found; not a
  worktree workflow.

### `AlaeddineMessadi/opencode-mcp`

- **URL:** <https://github.com/AlaeddineMessadi/opencode-mcp>
- **Maturity:** 179★, 30 forks, MIT, created 2026-02-08, last push 2026-12-08.
- **What it does:** MCP server exposing a running OpenCode 2.x server to other
  MCP clients (70 tools/10 resources/5 prompts); project-scoped tools take an
  absolute `directory`; `opencode_project_init`; job/session tools; optional
  MCP Tasks extension for `opencode_run`; permission/question replies; model
  selection; clients keep their own agent loop while OpenCode executes.
- **Overlap:** MCP-to-OpenCode bridge, project-directory parameterization,
  long-running task handling (MCP Tasks/polling), permission replies. Useful
  reference for the proposal's MCP adapter and OpenCode session control.
- **Shortfalls:** README explicitly warns independent sessions do not isolate
  filesystem changes ("Use separate project directories or Git worktrees");
  no worktree lifecycle, GitHub issue queue, PR creation, or merge gating; no
  `list_projects` registry or session-context project switching beyond the
  explicit `directory` argument. Not a drop-in for the local lane.

### Worktree/orchestrator MCP servers that could not be verified

- **`TNwkrk/claude-codex-bridge`** — <https://github.com/TNwkrk/claude-codex-bridge>.
  Description claims: "Local MCP bridge for Claude Code and Codex CLI: dispatch
  issue work to isolated git worktrees, capture run artifacts, and turn
  successful runs into draft GitHub PRs." That is almost exactly the proposal's
  dispatch surface, but the repo is **empty** (0 bytes, no commits/tree/README/
  license, created 2026-04-02). **Not usable; cannot verify any behavior.**
- **`shivrajansingh/opencode-mcp-server`** — appeared in a Glama directory
  listing with a detailed 19-tool README claiming workspace resolution
  (`directory` arg → MCP roots → env → default → cwd), `opencode_task`,
  background jobs, `opencode_permission`, etc. Its linked GitHub repository
  returns 404 from the GitHub API and it is not among the user's public repos;
  treated as **unverified / directory-only** and not counted as available OSS.

---

## 3. Issue-queue / label-driven automation (`label → claim → worktree → PR`)

This is the closest category to the proposal's `dispatch` → `queue` →
`worktree --issue` flow. Four small open-source projects implement it; several
hosted agents do too.

### `ngthluu/loope` — closest match to the label-driven global queue, no MCP

- **URL:** <https://github.com/ngthluu/loope>
- **Maturity:** 14★, 2 forks, MIT, created 2026-07-16, last push 2026-08-23
  (Go 1.25+ single binary). Docs include a `docs/superpowers` design archive;
  appears to be a small independent project.
- **What it does:** daemon watches issues carrying an eligible label (default
  `ai-agent`), picks oldest, gates on confidence (`ai-needs-info` instead of
  guessing), runs headless `claude -p` sessions, works on branch
  `ai/issue-<N>` in a dedicated git worktree from the remote default branch,
  pushes and opens PR with `Closes #N`, posts UAT checklist comments, optional
  post-ship code-review loop; failure/limit parks issue in `ai-rework`, no
  automatic retries. State is the **issue labels only** — README: "One board.
  Many machines. Every account. ... The issue board is the only thing they
  share — no queue, no database, no coordinator." Config is one `repoPath` /
  `repoSlug` per daemon; multiple machines/accounts route by worker labels.
- **Overlap:** features 1 + 2 + 3 almost exactly (label queue, worktree, headless
  agent, PR, label claim, failure parking, no job store). Strong evidence that
  label-driven stateless queue + worktree + PR is already off the shelf.
- **Shortfalls:** no MCP server; Claude Code only (not OpenCode); each daemon
  targets one repo via explicit `repoPath`/`repoSlug`, so not one global MCP
  server over many projects (no session-cwd project selection or
  `list_projects` registry); no merge automation/merge gating; custom label
  state machine (`ai-*`) not GitHub `approved`/`local`; last push 2026-08-23
  (less active than newer entrants).

### `iamnotdou/issue-runner` — MCP server + per-issue worktrees + AI review gate

- **URL:** <https://github.com/iamnotdou/issue-runner>
- **Maturity:** 0★, 0 forks, MIT, created 2026-12-07, last push 2026-12-08
  (Bun/TypeScript; macOS daily use, Linux tests only). Very new.
- **What it does:** terminal dashboard, CLI, and a **stdio MCP server**
  (`issues -C <repo> mcp`, scoped to one repo) — one Claude Code session per
  GitHub issue, each in its own worktree on `fix/issue-<n>`, then a fresh
  verifier session (`PASS`/`FAIL` loop). State/worktrees/reports live outside
  the repo under `~/.issue-runner`. MCP tools include `work_status`,
  `issue_details`, `list_prs`, `activity` (with `wait_seconds` max 300),
  `start_issues`, `open_pr`/`push_to_pr` (GitHub as you), `review_pr`,
  `send_back`, `merge_pr` (marked destructive), `message_fixer`, `verify_again`,
  `settle_issue`, issue finder/drafts. Sessions never push/comment on GitHub;
  push/PR/merge happen only when asked from dashboard/CLI/MCP; merge requires a
  finished AI review of the PR's current head and never bypasses branch
  protection unless `adminMerge` is enabled. Inside its own sessions the MCP
  server is read-only. Tool calls can be gated by Claude Code's per-tool
  approval; read-only tools can be pre-allowed.
- **Overlap:** features 1, 2, 3 (MCP-driven issue queue/worktree/PR), 5
  (destructive merge tool + AI review gate + read-only worker sessions).
- **Shortfalls:** per-repo MCP server registration (`issues -C ~/path/to/repo
  mcp`), not a single global multi-project MCP server with session-cwd project
  selection; Claude Code only; async/start + poll model, not one blocking
  worktree call; MCP tools do not create issue labels
  (`approved`/`local-wip`), state lives in `~/.issue-runner`; 0★ and days old.

### `ranxianglei/ework` — multi-project issue board + worktree daemon, no MCP

- **URL:** <https://github.com/ranxianglei/ework>
- **Maturity:** 29★, 2 forks, **no license file** (`none` via API), created
  2026-09-11, last push 2026-12-14. TypeScript/Bun monorepo (web, daemon,
  router, mirror, QQ bridge, chat).
- **What it does:** self-hosted issue-driven fleet: GitHub mirror board +
  `ework-web` config center, `ework-daemon` spawns one OpenCode agent per issue
  in an isolated worktree (npm-isolated `node_modules`, 7-day GC, per-daemon
  concurrency cap, per-issue serialization, replies/badges/wake-up recovery),
  agents reply in the issue thread, open PRs, close the loop; optional
  `ework-router` fans out across daemons; issue feed spans all projects;
  configurable decision-maker/wake whitelist/token least-privilege guidance.
- **Overlap:** features 1, 2, 3, and part of 4 at the daemon/board level;
  OpenCode runtime matches the local lane; multi-project issue feed and
  per-project settings are close to the proposed global queue + registry.
- **Shortfalls:** no MCP server; browser board + message bus architecture
  rather than an OpenCode session-cwd MCP server; heavier stack
  (Docker/Bun/web/mirror/router); **no license file** (cannot legally adopt
  without owner permission from author); Chinese-first documentation; merge
  behavior and draft-PR status not verified from docs; tiny project.

### `agent-labs-dev/mergeloop` — merge queue + labeled-issue build lane + MCP server

- **URL:** <https://github.com/agent-labs-dev/mergeloop>
- **Maturity:** 11★, 2 forks, Apache-2.0, created 2026-10-28, last push
  2026-12-24, "Status: early". Hosted at mergepatrol.ai or self-hosted.
- **What it does:** GitHub App + daemon merge queue. PRs labeled join a queue;
  agent resolves conflicts, fixes failing checks (budgeted), reviews the PR
  (confidence bars, threads), batches queued PRs into draft PRs for combined CI,
  and merges only when GitHub rules allow. **Build lane:** an issue with the
  repo label (default `mergeloop`) becomes a task; `mergeloop daemon` claims it
  (assignment/priority to developers who can push), in its own clone and fresh
  worktree on `mergeloop/build-<issue>` runs Claude Code or Codex, repo
  `verify` commands, a second-agent review (up to 3 rounds), commits/pushes with
  a short-lived repo-scoped token, App opens the PR (not a draft, `Closes #N`,
  labeled), then lands it through the queue. MCP server at `/mcp` (streamable
  HTTP, OAuth or GitHub token) exposes queue and build-lane tools
  (`list_queue`, `next_need`, `queue_pull`, `get_agent_review`, `list_builds`,
  `claim_build`, `heartbeat_build`, `open_build_pr`, `mint_build_token`,
  `report_build`, etc.) with structured refusal codes.
- **Overlap:** features 1, 2, 3, 5 (label issue → claim/lease → worktree →
  agent → review → PR → merge gate) via MCP/daemon.
- **Shortfalls:** requires GitHub App, repo config file, and hosted/self-hosted
  MergeLoop service; build lane opens a regular PR and the queue can auto-merge
  ("dark merge" governed by review + branch rules), unlike owner-confirmed
  merge; MCP build-lane protocol is claim/heartbeat async, not blocking; no
  local-project registry/session-cwd project selection; early and small; agent
  CLIs Claude Code/Codex, not OpenCode.

### `lcorneliussen/taba` — multi-repo worktree collections (adjacent, feature 4)

- **URL:** <https://github.com/lcorneliussen/taba>
- **Maturity:** 2★, 5 forks, MIT, created 2026-09-29, last push 2026-12-22;
  released binary/Homebrew.
- **What it does:** "One task. One workspace. All your repositories." — git
  worktree collections across repositories for one task, ports/env inventory,
  project-owned harness/agent guidance, PR status, `taba new`, OpenClaw gateway
  integration; CLI, not MCP.
- **Overlap:** feature 4 multi-repo task workspaces (per-repo worktrees in one
  task folder) and feature 1.
- **Shortfalls:** no MCP server, no coding-agent queue/dispatch, no GitHub issue
  claim/PR automation, no session-scoped MCP project selection/registry; small.

### `djm204/frankenbeast` (long tail)

- **URL:** <https://github.com/djm204/frankenbeast>
- **Maturity:** 2★, no license file, last push 2026-11-04; TS monorepo
  (`@franken/orchestrator`, `@franken/mcp-suite`).
- **What it does:** "Beast Loop" orchestrator with firewall/planner/governor/
  observer, MCP suite, issue runner, worktree isolation mentions, project-root
  override (`--base-dir`/`FBEAST_ROOT`), dashboard. Very broad; docs partially
  say operational dashboards moved elsewhere.
- **Overlap:** MCP suite + orchestrator + issue-runner/worktree concepts.
- **Shortfalls:** sprawling, unlicensed, unclear workflow boundaries; not
  verified end-to-end; not an off-the-shelf match.

### Hosted / cloud issue→PR agents

These prove the issue→agent→PR loop is a commodity at the platform level, but
they are not local Mac/MCP/OpenCode runners.

- **GitHub Copilot cloud agent** (proprietary; official docs).
  - URLs:
    <https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/use-cloud-agent-on-github>,
    <https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent>.
  - What it does: assign an issue to Copilot (or `/task` in Copilot Chat, or
    agents tab/prompt); Copilot works in a GitHub Actions environment or cloud
    sandbox, pushes to a branch, raises a pull request and requests review when
    finished; automations trigger on schedules/events; `@copilot` on PRs handles
    follow-ups/merge conflicts; seeding a new repository with a prompt opens a
    draft PR immediately. GitHub MCP server exposes `assign_copilot_to_issue` (Copilot
    toolset) so an MCP client can trigger this flow:
    <https://github.com/github/github-mcp-server>. GitHub Actions sessions are
    single-repo, one PR at a time, 59-minute cap; cloud sandboxes can span
    multiple repositories in an org.
  - Overlap: issue assignment → PR, MCP-triggerable dispatch (feature 3/2 via
    GitHub MCP).
  - Shortfalls: not local, not self-hosted, no owner-local worktree/runner;
    merge is reviewed/approved by humans in GitHub (branch protection), not an
    owner-confirmed MCP merge tool; cannot choose OpenCode worker profile or
    local config; no local project registry/session-scoped project selection.

- **Google Jules** (proprietary; official docs/changelog).
  - URLs: <https://jules.google/docs/changelog/2025-06-26/>,
    <https://jules.google/>.
  - What it does: adding the `jules` label to a GitHub issue starts a Jules
    task; Jules runs asynchronously in its own cloud VM, imports the repo,
    branches, and opens a PR. Official changelog also lists MCP support (Feb
    2026) and scheduled tasks/API; those were not deep-reviewed.
  - Overlap: label-on-issue → agent → PR (feature 3), exactly one of the
    proposal's entry points.
  - Shortfalls: hosted SaaS, not local/MCP-local runner, no worktree on owner's
    Mac, no Autopilot permission model or owner-confirmed merge via runner.

- **OpenHands** (`OpenHands/OpenHands`).
  - URL: <https://github.com/OpenHands/OpenHands>; resolver docs:
    <https://docs.openhands.dev/enterprise/integrations/github>.
  - Maturity: 96,290★, 12,966 forks, MIT, active (last push 2026-12-24). README
    describes "Agent Canvas" self-hosted control center supporting OpenHands,
    Claude Code, Codex, Gemini, Pi, OpenCode via ACP and local/Docker/remote
    backends, automations integrating Slack/GitHub/Linear, and an Agent
    Server/REST API. GitHub resolver: `@openhands` mention in issue/PR comment
    or `openhands` label starts a conversation with issue/PR context; app posts
    ack/completion; repository operations use triggering user's auth; requires
    GitHub App + signed-in user + write access. Automations can run on schedule
    or webhook.
  - Overlap: issue/comment/PR trigger → agent conversation → PR; multi-agent
    backend support; automations/queue-like execution; feature 3 heavily.
  - Shortfalls: platform/container architecture, not a local worktree-per-issue
    MCP server on the owner's Mac; heavy deployment; no evidence of a blocking
    MCP worktree tool or owner-confirmed MCP merge; GitHub resolver docs do not
    state draft-PR default; MCP surface not verified from README/docs reviewed.

- **Claude Code** (Anthropic; official docs and `anthropics/claude-code-action`).
  - URLs: <https://code.claude.com/docs/en/claude-code-on-the-web>,
    <https://code.claude.com/docs/en/github-actions>,
    <https://github.com/anthropics/claude-code-action>.
  - Maturity: `claude-code-action` 10,423★, MIT, active (last push 2026-12-24).
  - What it does: `claude --worktree` local worktree sessions (feature 1);
    Claude Code cloud sessions with `claude --cloud` and PR creation; GitHub
    Actions action triggered by `@claude` mentions in issue/PR comments or
    newly opened issue body/title (interactive mode) or `prompt` (automation
    mode), commits/pushes/opens PRs, auto-fix PR mode; workflow can run on
    schedules and use GitHub MCP tools.
  - Overlap: worktrees, headless agent in worktree, GitHub issue/PR trigger,
    PR creation.
  - Shortfalls: cloud/Actions-hosted not local Mac MCP runner; no label queue
    or local project registry/session-cwd selection; merge is human/GitHub
    review; no single MCP server exposing local `LocalRunner` semantics.

- **OpenAI Codex** (`openai/codex` + Codex Cloud docs).
  - URLs: <https://github.com/openai/codex>,
    <https://developers.openai.com/codex/cloud/>,
    <https://developers.openai.com/codex/third-party/github>,
    <https://developers.openai.com/codex/environments/git-worktrees>.
  - Maturity: 139,920★, Apache-2.0, active (last push 2026-12-24).
  - What it does: CLI/IDE/cloud coding agent; Codex Cloud runs each task in
    its own workspace from connected GitHub/GitLab repos, keeps working while
    the computer sleeps, and lets you review changes and commit or open a pull
    request; GitHub integration documents `@codex review` and automatic PR code
    review; CLI/desktop has worktrees with handoff/cleanup; GitHub Action and
    SDK exist. I did **not** find official documentation of a label-driven
    GitHub-issue → Codex Cloud → PR queue in the pages reviewed (one
    `openai/codex` issue report mentions `@codex` non-review mention starting a
    cloud task; treated as anecdotal, not official spec).
  - Overlap: cloud task workspace → PR; built-in worktrees; PR review/fix;
    feature 1/2.
  - Shortfalls: cloud tasks start from ChatGPT/app/CLI, not a local MCP
    dispatcher; no local Autopilot runner/permission model; no local project
    registry/session-cwd project selection over local repos.

---

## 4. Desktop / terminal agent orchestrators (adjacent, not MCP-first)

### `BloopAI/vibe-kanban`

- **URL:** <https://github.com/BloopAI/vibe-kanban>; MCP source:
  <https://github.com/BloopAI/vibe-kanban/tree/main/crates/mcp>; shutdown
  announcement: <https://www.vibekanban.com/blog/shutdown>.
- **Maturity:** 29,080★, 3,091 forks, Apache-2.0; last push 2026-12-05.
  README headline: "Vibe Kanban is sunsetting"; the April 10, 2026 announcement
  says the company (bloop) is shutting down and the project continues
  open-source/community-maintained, with remote kanban issues/comments/projects
  removed and local architecture kept.
- **What it does:** local web app kanban board + workspaces; each workspace has
  a worktree/branch, terminal, dev server; runs 10+ agents (Claude Code, Codex,
  Gemini CLI, Copilot, Amp, Cursor, OpenCode, Droid, CCR, Qwen Code), streams
  diffs, inline comments, PR creation and merge. Ships an MCP server binary
  `vibe-kanban-mcp --mode global|orchestrator` (`crates/mcp/src/task_server`)
  with tools for repositories, workspaces, task attempts, sessions, projects,
  issues, `get_context`, etc.; orchestrator mode scopes tools to the configured
  workspace/orchestrator-session context fetched from the backend by the
  server's current directory.
- **Overlap:** features 1 + 2 (worktree per task, multi-agent dispatch,
  diff review, PR/merge) and a real MCP surface with context scoping.
- **Shortfalls:** UI/kanban-centric, not a Telegram/OpenCode chat MCP dispatcher;
  GitHub issue queue not built in (local kanban issues; cloud issue tracking
  removed after sunset); MCP requires the Vibe Kanban app/backend running;
  project context is fetched by the server from the backend using its current
  directory (same per-directory cwd idea as the proposal's default) but is
  app-scoped, with no `list_projects` registry or per-session explicit project
  switch for local repos; community-maintained after company shutdown.

### `ParadevAI/Paradev` (formerly Superset)

- **URL:** <https://github.com/ParadevAI/Paradev> (docs:
  <https://docs.paradev.com>).
- **Maturity:** 17,689★, 1,605 forks, MIT, active (last push 2026-12-24).
- **What it does:** open-source desktop app (macOS/Linux, mobile) running
  Claude Code, Codex, OpenCode, Gemini, Cursor Agent and other CLIs; every task
  gets its own worktree/branch/terminal; diff viewer, PR review/merge, GitHub
  PR check watching, in-app browser; CLI, SDK, and **MCP server** let agents
  drive the app; automations trigger on GitHub PR events, Slack, Linear, Sentry
  or webhooks (Pro plan); agents grouped by project in sidebar; port monitoring;
  no OS sandboxing for worktrees.
- **Overlap:** features 1, 2, and an MCP control-plane surface; multi-project
  grouping in UI.
- **Shortfalls:** desktop app with project chosen in app/CLI rather than
  session-workspace cwd + explicit project argument from a global MCP server;
  automations documented for PR events/Linear/Slack rather than GitHub
  issue-label queue; MCP drives app sessions/terminals rather than wrapping the
  Autopilot runner safety model; automations are paid; no
  Telegram/owner-confirmed merge flow.

### `imbue-ai/sculptor`

- **URL:** <https://github.com/imbue-ai/sculptor>; docs:
  <https://github.com/imbue-ai/sculptor/tree/main/docs/help>.
- **Maturity:** 289★, 26 forks, MIT, active (last push 2026-12-24); experimental
  research preview.
- **What it does:** desktop app; default workspace is a git worktree (clone/in-
  place experimental modes, optional container backend); integrated Claude Code
  and Pi harness plus any terminal agent; workspace skills (spec, mocks,
  fix-bug); Create PR via `gh` with tracking; **CI Babysitter** polls open PRs
  (~30 s) and spawns an agent to fix failing CI/merge conflicts up to a retry
  cap, explicitly "never merges or closes a PR itself".
- **Overlap:** features 1 + 2 (worktree workspaces, agent runs, PR creation),
  partial feature 5 (CI/conflict remediation stopped before merge).
- **Shortfalls:** no MCP server, no GitHub issue-label queue, no global daemon
  or session-cwd project selection; Mac Apple Silicon/Linux only; very small
  project; experimental.

### `Conductor`

- **URL:** <https://conductor.build/> (closed source; no public repo found).
- **Maturity:** proprietary Mac desktop app; public GitHub repo/stars not
  available; official site says "Run parallel Claude Code, Codex, and Cursor
  agents in isolated workspaces on your Mac," review and merge changes.
- **What it does:** creates parallel agent workspaces (worktrees per docs from
  secondary sources), review/merge UI.
- **Overlap:** worktree-per-task + agent UI (features 1/2).
- **Shortfalls:** closed source and Mac-only; not MCP, not a global daemon;
  cannot be inspected, extended, or plugged into; no evidence of project
  resolution via MCP/issue queue. Not a candidate for adoption or direct
  integration.

### `smtg-ai/claude-squad`

- **URL:** <https://github.com/smtg-ai/claude-squad>
- **Maturity:** 9,015★, 650 forks, AGPL-3.0, last push 2026-11-13.
- **What it does:** terminal app (`cs`) managing multiple terminal agents
  (Claude Code, Codex, Gemini, Aider, ...), each task in its own isolated git
  workspace, background auto-accept mode, review/apply changes.
- **Overlap:** features 1 + 2 minimal (worktree isolation + agent sessions).
- **Shortfalls:** no MCP server, issue queue, PR automation, merge gating, or
  multi-project chat; AGPL-3.0 copyleft; terminal UI only.

### `manaflow-ai/cmux`

- **URL:** <https://github.com/manaflow-ai/cmux>
- **Maturity:** 29,316★, 2,785 forks, GPL-licensed per README, active (last push
  2026-12-24).
- **What it does:** Ghostty-based native macOS terminal with vertical tabs,
  notification rings/OSC hooks for agents, sidebar showing git branch/PR/ports,
  scriptable browser, CLI/socket API; supports Claude Code teams/oh-my-opencode
  multi-agent panes.
- **Overlap:** adjacent agent terminal/UI with PR/branch awareness.
- **Shortfalls:** README has no worktree creation/lifecycle, no issue queue,
  agent dispatch API, merge gating, or project selection/registry; explicitly a
  primitive/terminal, not an orchestrator.

### `terragon-labs/terragon-oss`

- **URL:** <https://github.com/terragon-labs/terragon-oss>
- **Maturity:** 267★, 41 forks, Apache-2.0, created 2026-01-16, last push
  2026-02-10; README: open-source **shutdown snapshot** (Jan 16, 2026), as-is,
  no maintenance.
- **What it does (historically):** remote background agent orchestrator:
  sandboxed containers per task, unique branches/checkpointed commits/auto PRs,
  `terry` CLI local handoff, **MCP server** for managing/creating tasks from
  MCP clients, automations on new issues/PRs, Slack/GitHub mentions, task
  management UI.
- **Overlap:** features 2, 3, 5 historically; proof that cloud task + MCP +
  GitHub issue/PR automation existed.
- **Shortfalls:** dead/unmaintained snapshot, heavy self-host stack
  (Postgres/Redis/Docker/Stripe/GitHub App/R2/Slack), hosted cloud service
  gone; cannot adopt as active dependency.

---

## 5. Named general agent / task MCP frameworks

These are listed as candidates; each is adjacent but not an implementation of
the local-lane workflow.

### `rinadelph/Agent-MCP`

- **URL:** <https://github.com/rinadelph/Agent-MCP>
- **Maturity:** 1,317★, 181 forks, license `NOASSERTION`, last push 2026-03-28
  (stale-ish).
- **What it does:** MCP-based multi-agent coordination framework: shared project
  knowledge graph/RAG, task assignment/dependencies, agent status, real-time
  visualization, run with `--project-dir`.
- **Overlap:** task assignment over MCP, multi-agent coordination.
- **Shortfalls:** no git worktrees, GitHub issue queue, PR/merge automation, or
  multi-project registry/session-cwd selection (`--project-dir` is explicit);
  not a coding-task runner.

### `lastmile-ai/mcp-agent`

- **URL:** <https://github.com/lastmile-ai/mcp-agent>
- **Maturity:** 8,612★, 914 forks, Apache-2.0, last push 2026-01-25.
- **What it does:** Python framework/SDK for building MCP agents with workflow
  patterns (orchestrator, evaluator-optimizer, router, map-reduce, durable
  Temporal workflows) and MCP client/server plumbing.
- **Overlap:** building block for orchestration/durable workflows.
- **Shortfalls:** library, not a coding-agent worktree/PR/issue workflow; no
  repo worktree lifecycle, GitHub queue, or merge policy.

### `eyaltoledano/claude-task-master`

- **URL:** <https://github.com/eyaltoledano/claude-task-master>
- **Maturity:** 28,663★, 2,646 forks, license `NOASSERTION`, active (last push
  2026-12-15).
- **What it does:** AI task-management MCP server (36 tools; tiers
  core/standard/all) for PRD parsing, task graphs/subtasks/dependencies,
  statuses, complexity analysis; Claude Code plugin/orchestrator agents.
- **Overlap:** task queue/planning MCP; could organize tasks before dispatch.
- **Shortfalls:** no git worktrees, headless coding-agent dispatch, GitHub
  issue labels/PRs, or merge/permission gating; per-project task files.

### `BeehiveInnovations/pal-mcp-server` (formerly Zen MCP Server)

- **URL:** <https://github.com/BeehiveInnovations/pal-mcp-server>
- **Maturity:** 11,936★, 1,040 forks, license `NOASSERTION`, last push
  2026-11-23 (renamed from `zen-mcp-server`; API repo metadata resolves to
  `pal-mcp-server`).
- **What it does:** multi-model MCP tooling (chat, planner, codereview, etc.)
  plus `clink` CLI-to-CLI bridge allowing Claude Code/Codex/Gemini CLI to spawn
  isolated CLI subagents and return final results.
- **Overlap:** spawning other CLI agents as subagents; multi-model review.
- **Shortfalls:** no worktree management, GitHub issue queue, PR/merge gating,
  or multi-project session selection; not a task-runner pipeline.

---

## 6. Cross-cutting findings

### 6.1 Project selection and multi-repo orchestration (standard per-session context, not a novelty)

Owner-clarified goal: default target project = the project of the current
OpenCode session (session workspace/cwd); an explicit owner instruction or
`project` argument/alias switches the current session to another project; the
`projects_root` registry is only for `list_projects()` and alias
resolution/hints, never silent guessing. This is session context, not a
cwd-independent global chat or a persisted cross-repo sticky resolver. The
surveyed tools confirm that per-session/per-call project selection is standard:

- **MCP Roots** is the standard mechanism for clients to expose workspace roots
  to servers; a server can call `roots/list`; roots support multiple
  repositories. It does not mandate UI and is client-capability-dependent:
  <https://modelcontextprotocol.io/specification/2025-06-18/client/roots>.
- **OpenCode MCP docs** (accessed 2026-12-25) say local stdio servers have a
  `cwd` field whose relative paths resolve from the workspace, which is also
  the default; "Local servers run once per directory unless you set `pool` to
  `true`"; a pooled/shared local server needs a fixed `cwd` (e.g. `"~"`) and
  "A shared connection has no roots"; `tools/call` for a session carries
  `_meta["ai.opencode/sessionID"]` (opaque correlation, not auth); MCP
  elicitation input requests are rendered as forms; permission rules match the
  normalized `<server>_<tool>` name; execution timeout default is 12 hours
  (configurable):
  <https://opencode.ai/docs/mcp-servers/>.
  This supports the proposal's default: a globally configured local MCP server
  is started per workspace directory, so its cwd/launch directory already
  identifies the session's project. **Pooling caveat:** a pooled server
  (`pool: true`) has a fixed cwd and no roots, so it cannot use the session
  workspace/cwd — do not pool across workspaces when relying on the session cwd
  (or pass/persist the session's workspace explicitly). The probe on the
  installed OpenCode version should confirm the per-workspace stdio cwd and
  whether roots/session metadata are available; this was not runtime-tested
  here.
- **`cyanheads/git-mcp-server`** resolves repo root as `path` argument →
  persisted session working dir → MCP roots (when unique) → stdio launch dir —
  a concrete, standard precedence worth mirroring: explicit project argument →
  session workspace/cwd → clear error (never a silent guess).
- **Vibe Kanban MCP** loads context from `/api/containers/attempt-context`
  using the server's current directory and offers global vs orchestrator-scoped
  tools (`get_context`, workspace/orchestrator-session IDs) — app-scoped
  per-directory context, the same general idea as session-cwd selection.
- **Paradev/Vibe Kanban/ework** group multiple projects in their own UIs;
  **taba** models one task across multiple repositories via worktree
  collections; **Agent-MCP** takes `--project-dir`; **AlaeddineMessadi/opencode-mcp**
  takes an absolute `directory` per project-scoped tool call. Explicit project
  targeting is common; no surveyed tool implements the exact Autopilot
  integration (a single globally installed MCP adapter over `LocalRunner` with
  its runner guards). Treating the `projects_root` scan as a hint/list source
  and refusing silent guessing is a sensible safety rule consistent with
  `cyanheads`'s explicit precedence, not a novel capability.

### 6.2 Blocking execution over MCP vs async jobs/Tasks

- MCP `tools/call` is a request/response call; long-running work is allowed by
  the transport but bounded by client timeouts. MCP 2025-11-25 added
  **experimental Tasks** (`tasks/get`, `tasks/result`, `tasks/cancel`,
  `input_required`, TTL/polling) for durable async requests:
  <https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks>.
- OpenCode's documented MCP execution timeout default is 12 h, so a 180-minute
  blocking tool call is within the documented default client limit (still
  version-dependent; not runtime-tested here).
- Existing agent orchestrators overwhelmingly chose async/ticket/poll rather
  than one long blocking call: `proxenos` (ticket/poll), `agent-supervisor-mcp`
  (`wait_workers` ≤ 60 s), `HarflowMCP` (task status/wait, suggested wait holds
  ≤ 50 s on remote), `Agent-Harness` (background run ID), `issue-runner`
  (`activity` wait ≤ 300 s), `AlaeddineMessadi/opencode-mcp` (optional MCP
  Tasks extension for `opencode_run`), MergeLoop build lane
  (claim/heartbeat).
- None surveyed exposes the entire `issue/worktree → agent → verify → PR`
  pipeline as a single blocking MCP tool returning the final structured
  outcome. This is an unusual design choice for the proposal, not a
  commoditized one. It is technically supportable with OpenCode's documented
  timeout, but client timeout/interrupt behavior needs an empirical probe on the
  installed OpenCode version (proposal §12 open question 5).

### 6.3 Permission gating and merge gating

- MCP's own security text says a human in the loop SHOULD be able to deny tool
  invocation, and clients SHOULD prompt for sensitive operations; tool
  annotations MUST be treated as untrusted unless the server is trusted:
  <https://modelcontextprotocol.io/specification/2025-06-18/server/tools>.
  Permission gating therefore lives in the client/host (OpenCode `ask`/`deny`
  permission rules, elicitation forms) and in server-side guards.
- Existing patterns:
  - **issue-runner:** MCP `merge_pr` marked destructive, client approval per
    tool, read-only tool set inside its own headless worker sessions, merge
    requires a finished AI review of current PR head, `adminMerge` opt-in only.
  - **MergeLoop:** GitHub App/user permissions, required checks, review
    confidence gates, never approves a PR its App built, optional human
    requirements via branch rules; MCP tools refuse with structured `_meta`
    codes; queue can merge without per-merge human action ("dark merges").
  - **Agent-Harness:** merge defaults to manual; auto-merge only in user
    config; host test commands require interactive terminal approval (`ah
    approve`) that MCP/scripts/web cannot perform; MCP jobs never run tests
    and end blocked.
  - **HarflowMCP:** opt-in caller approvals for measured CLI versions; bounded
    `allowed_commands`; publish grants exclude merge/releases/raw `gh api`;
    unanswered requests rejected after 1800 s; authority is cooperative
    same-user, not authenticated human.
  - **Vibe Kanban:** orchestrator-scoped MCP limits tools to configured
    workspace/session; app UI owns merges/remote permissions.
  - **Cloud agents:** GitHub branch protection/rules, required checks, human
    review/merge; Copilot can require approval to run Actions workflows from
    agent PRs.
- The proposal's combination — interactive `autopilot` has `ask` on MCP
  mutation tools, strict `autopilot-worker` headless profile denies push/PR/
  merge, runner refuses merge in `AUTOPILOT_TASK_MODE`, owner-confirmed
  `autopilot-local merge` with stale-`version-check`/fork/draft handling — has
  no direct off-the-shelf equivalent. Merge gating patterns are well known, but
  the owner-only runner gate is a genuine safeguard/differentiator. Note the
  owner's cloud lane already implements its own issue/label -> draft PR
  workflow (`repo-assist`), separate from this local proposal.

### 6.4 "No job store" and label-as-state

- **Not novel by itself:** `loope` explicitly uses issue labels as the only
  shared state ("no queue, no database, no coordinator"), claims/routes across
  machines via labels, and parks failures as labels. `issue-runner` persists
  local state under `~/.issue-runner` instead; `ework` uses a SQLite/MySQL
  web+daemon; `MergeLoop` uses a GitHub App task claim/lease + heartbeat; and
  `AlaeddineMessadi/opencode-mcp` and `HarflowMCP` implement local job stores
  for async tasks. So the proposal's choice to avoid a job store is consistent
  with `loope` and with the blocking-call decision, but it is a design choice,
  not a unique capability.

---

## 7. Verdict

### Is the owner's assumption right that such a flow already exists off the shelf?

**Partly — true at the workflow-component level, false for the exact proposed
tool.**

- **Yes, mostly commoditized:** isolated worktree per task, headless coding
  agent execution in that worktree, issue label/mention/assignment → agent →
  branch → PR, AI review + merge gating, MCP wrappers around git/agents, and
  per-session/per-call project selection (session cwd, explicit path/alias
  argument, MCP roots) all exist today in multiple open-source projects
  (`loope`, `issue-runner`, `ework`, MergeLoop, HarflowMCP, Agent-Harness, Vibe
  Kanban, Paradev, Sculptor, `cyanheads/git-mcp-server`) and hosted platforms
  (Copilot cloud agent, Jules, Claude Code cloud/GitHub Actions, Codex Cloud,
  OpenHands). The label-driven daemon with no database (`loope`) is particularly
  close to the proposal's queue philosophy, and `issue-runner` is particularly
  close to its MCP side.
- **No, not as one off-the-shelf component:** no surveyed tool provides a
  single **global local MCP server** that (a) wraps the Autopilot `LocalRunner`
  with its worktree/claim/label/`AUTOPILOT_TASK_MODE`/worker-profile
  guarantees, (b) exposes the whole dispatch→queue→issue→PR pipeline in one
  blocking MCP `worktree` call with immediate structured outcome, (c) keeps
  owner-confirmed merge gating over MCP, and (d) needs no per-project vendored
  framework. Its project selection — session workspace/cwd by default, explicit
  project argument/alias switch, registry only for `projects_root` listing/
  aliases — is standard/non-novel (cf. `cyanheads/git-mcp-server` precedence
  and OpenCode per-directory local MCP behavior) and is not a differentiator.
  The surveyed projects each cover subsets and none is a drop-in replacement.
- **Maturity caveat:** the closest open-source matches for the MCP+issue+
  worktree+merge combination (`issue-runner`, `HarflowMCP`, `Agent-Harness`,
  `ework`, `loope`, MergeLoop build lane) are very small/0–29★ or early/pre-
  release; the large mature projects (Vibe Kanban 29k, Paradev 17.7k, OpenHands
  96k, Claude Squad 9k, Sculptor 289) are UI/platform products with different
  architectures, and Vibe Kanban's company shut down (community-maintained).
  `TNwkrk/claude-codex-bridge` has the exact description but is an empty repo.

### What is commoditized vs genuinely novel in the proposal

**Commoditized / already implemented (reuse or borrow):**
1. Git worktree creation/cleanup/isolation, including `.env` copy, locks,
   stale cleanup, conflict/diff summaries, and cross-worktree awareness.
2. Headless dispatch to Claude Code/Codex/OpenCode/Gemini/Cursor and session
   control over MCP (start/prompt/stream/cancel/permissions).
3. Label/mention-triggered issue → agent → worktree/branch → PR pipelines,
   including label-based states and failure parking (`loope`), issue MCP tools
   (`issue-runner`), multi-project boards (`ework`), and cloud assignment
   (`Copilot`, `Jules`, `OpenHands`, Claude Actions).
4. Merge queues/review/check/approval gates and permission/publish grants.
5. Per-session/per-call project selection: default from the session workspace/
   cwd (OpenCode per-directory local MCP server), explicit project path/alias
   argument (`cyanheads/git-mcp-server` `path` arg, `AlaeddineMessadi/opencode-mcp`
   `directory`, `Agent-MCP --project-dir`), plus MCP Roots and OpenCode
   `_meta["ai.opencode/sessionID"]`/elicitation/12h tool timeout primitives.
   The proposal's registry (`projects_root` scan for `list_projects()` and
   aliases) is a convenience layer, not a novel selector.
6. Multi-project / multi-repo grouping in desktop/CLI tools (Paradev, Vibe
   Kanban, taba, ework).

**Genuinely novel or differentiated (the reason to build rather than adopt):**
1. A **thin/global MCP adapter over the Autopilot `LocalRunner` preserving its
   safety contract** (`autopilot` ask profile vs `autopilot-worker`
   deny/task-mode, issue claim via labels, stacked-base metadata, stale
   worktree/TTL handling, owner-confirmed merge with draft/fork/check rules).
   Existing MCP dispatchers implement their own lighter policies, not this one.
2. **Blocking full-pipeline `worktree` MCP call** returning a structured
   outcome, with no async job store (existing tools favor async run IDs/Tasks/
   polling; `loope` has no MCP; `issue-runner` has async waits ≤300 s).
3. **Single global install / no per-project vendoring** for the local lane
   (one globally installed agent profile + CLI + MCP server, available in any
   project session), keeping the issue queue as the only durable state while
   preserving the owner's Telegram/OpenCode workflow. (Architectural
   differentiator, not a feature that exists in any surveyed project.)

Project selection itself (session workspace/cwd by default; explicit project
override/alias; registry only for `list_projects()`/aliases; clear error
instead of silent guessing) is **standard/non-novel** — comparable to
`cyanheads/git-mcp-server`'s precedence and OpenCode's per-directory local MCP
behavior. It is session context, not a global sticky resolver across repos.
The owner's cloud lane already covers issue → draft PR via GitHub Actions; the
local proposal's value is local-only unified tooling, not the workflow concept
itself.

### Adopt, plug into, or learn from instead of building from scratch?

**No project can be adopted wholesale as the Autopilot local-lane MCP server.**
The closest open-source candidates each fail a core requirement:

| Candidate | Why not adopt wholesale | Best use |
|---|---|---|
| `issue-runner` | MCP server is per-repo, Claude-only, async, 0★, state in `~/.issue-runner`; no session-cwd multi-project selection or registry | Borrow MCP tool names/approval/read-only-worker-session design and AI-review merge gate |
| `loope` | No MCP, Claude-only, one repo per daemon, no merge; last push Aug 2026 | Borrow label state machine, failure parking, no-DB daemon design |
| `ework` | No MCP, browser-board architecture, no license file, heavier stack | Borrow multi-project queue/daemon/lease/recovery ideas |
| `HarflowMCP` | Pre-release 0.0.10, 0★, no GitHub issue/PR workflow, 43 open items | Borrow per-action approvals, publish grant, task/worktree contracts |
| `Agent-Harness` | 0★/new, single-project, async run IDs, no issue queue | Borrow pipeline stages, merge policy defaults, terminal-only approval separation |
| `mergeloop` | GitHub-App/hosted-service-centric, auto-merge queue ("dark merges"), builds open non-draft PRs, Claude/Codex only | Borrow claim/lease/heartbeat + review/check gating, structured refusal codes |
| `Vibe Kanban` / `Paradev` / `Sculptor` / `Conductor` | Desktop/web UI apps, different runtime and project-selection model; Vibe Kanban sunsetting; Conductor closed | Borrow worktree UX/context-scoping patterns or use as human UI instead of Telegram |
| `AlaeddineMessadi/opencode-mcp` | OpenCode bridge only; no worktrees/PR/queue; warns sessions share filesystem | Borrow OpenCode session/job/permission bridging; project `directory` param |
| `cyanheads/git-mcp-server` | Git tools only, no workflow | Reuse or model worktree tools + repo resolution precedence |
| Hosted agents (Copilot/Jules/OpenHands/Claude/Codex) | Not local, not owner-controlled runner; different permission/merge model | Reference behavior; `assign_copilot_to_issue` proves MCP-triggered dispatch exists |

**Recommendation:** build the thin MCP adapter over the existing `LocalRunner`
rather than adopting a foreign orchestrator, but:
- reuse OpenCode's per-workspace `cwd` (the default target project) + MCP
  `roots`/`_meta["ai.opencode/sessionID"]` after an empirical probe on the
  installed OpenCode version; do not set `pool: true` across workspaces when
  relying on cwd/roots (a pooled server has a fixed cwd and no roots);
- follow the standard project-resolution precedence (`explicit project
  argument/alias → session cwd/workspace → roots → clear error`) modeled on
  `cyanheads/git-mcp-server` and the proposal's no-silent-guess rule; use the
  `projects_root` registry only for `list_projects()` and alias hints;
- copy the MCP tool/approval design lessons from `issue-runner` (read-only
  worker sessions, destructive annotation, wait/poll convention) and
  `Harflow`/`Agent-Harness` (bounded grants, terminal-only approval, explicit
  merge gate);
- keep blocking `worktree` (consistent with OpenCode's documented 12h default
  execution timeout) but validate client timeout/interrupt and consider MCP
  Tasks only if a caller needs async;
- do not add a job store; `loope` confirms labels-as-state works, and the
  proposal's `dispatch`+`queue` already covers durability.

## 8. Suggested follow-ups (no code changes in this task)

1. **Empirical OpenCode probe:** configure a tiny stdio MCP server globally
   (e.g. in a scratch user profile) and verify on the installed OpenCode v2
   version: stdio server cwd (per workspace vs pooled), whether `roots/list`
   works, whether `_meta["ai.opencode/sessionID"]` is present on tool calls,
   elicitation/form rendering, tool permission `ask`/`deny` matching, and
   timeout/interrupt behavior for a long (simulate 180 min or configurable
   short) tool call. This directly resolves proposal §12 questions 1, 3, 4, 5.
2. **Project selection/registry design:** decide `autopilot.config.json`
   minimal schema vs global registry (`projects_root` scan for
   `list_projects()`/alias hints), how an explicit per-session project switch
   is carried in chat/session context (not a global sticky store), and error
   behavior for missing/unconfigured/ambiguous project.
3. **Reuse candidate spike:** evaluate `cyanheads/git-mcp-server`'s worktree
   tool semantics (or OpenCode's native worktree tools) as an alternative to
   shelling out to `git worktree` in the adapter; compare with runner's branch/
   base/cleanup guarantees.
4. **Safety parity review:** map `issue-runner`/`loope`/`MergeLoop` failure and
   label states onto `approved`+`local`/`local-wip`/`needs-human`/research
   labels, including parking and stale-worktree TTL, before implementation.
5. **License/ownership note:** if ever considering `ework`, note the missing
   license file; `claude-squad` is AGPL-3.0; Vibe Kanban is Apache-2.0 but
   community-maintained post-shutdown; Conductor is closed source.

## 9. Source index (all accessed 2026-12-25)

Protocol / client docs:
- MCP Roots spec (2025-06-18): <https://modelcontextprotocol.io/specification/2025-06-18/client/roots>
- MCP Tools spec/security notes (2025-06-18): <https://modelcontextprotocol.io/specification/2025-06-18/server/tools>
- MCP Tasks spec (2025-11-25, experimental): <https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks>
- OpenCode MCP servers docs: <https://opencode.ai/docs/mcp-servers/>
- Claude Code worktrees: <https://code.claude.com/docs/en/worktrees>
- Claude Code cloud: <https://code.claude.com/docs/en/claude-code-on-the-web>
- Claude Code GitHub Actions: <https://code.claude.com/docs/en/github-actions>
- Codex Cloud: <https://developers.openai.com/codex/cloud/>
- Codex worktrees: <https://developers.openai.com/codex/environments/git-worktrees>
- Codex GitHub integration: <https://developers.openai.com/codex/third-party/github>
- Copilot cloud agent on GitHub: <https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/use-cloud-agent-on-github>
- Copilot coding agent overview: <https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent>
- Jules issue-label changelog: <https://jules.google/docs/changelog/2025-06-26/>
- OpenHands GitHub resolver: <https://docs.openhands.dev/enterprise/integrations/github>

Repositories:
- <https://github.com/github/github-mcp-server>
- <https://github.com/modelcontextprotocol/servers/tree/main/src/git>
- <https://github.com/cyanheads/git-mcp-server>
- <https://github.com/joaopaulopresa/worktree-mcp>
- <https://github.com/Saez520/worktree-manager>
- <https://github.com/tzDel/orchestragent-mcp>
- <https://github.com/georgeasoto/worktree-tools-mcp>
- <https://github.com/Mandalorian007/git-worktree-mcp>
- <https://github.com/phuongwd/worktree-maestro>
- <https://github.com/Harflow-Dev/HarflowMCP>
- <https://github.com/vutl/Agent-Harness>
- <https://github.com/ironheart122/proxenos>
- <https://github.com/zriyox/agent-supervisor-mcp>
- <https://github.com/bestony/herdr-dispatch>
- <https://github.com/EschatiaLabs/reevesagents>
- <https://github.com/AlaeddineMessadi/opencode-mcp>
- <https://github.com/TNwkrk/claude-codex-bridge> (empty)
- <https://github.com/ngthluu/loope>
- <https://github.com/iamnotdou/issue-runner>
- <https://github.com/ranxianglei/ework>
- <https://github.com/agent-labs-dev/mergeloop>
- <https://github.com/lcorneliussen/taba>
- <https://github.com/djm204/frankenbeast>
- <https://github.com/BloopAI/vibe-kanban> and <https://www.vibekanban.com/blog/shutdown>
- <https://github.com/ParadevAI/Paradev>
- <https://github.com/imbue-ai/sculptor>
- <https://conductor.build/>
- <https://github.com/smtg-ai/claude-squad>
- <https://github.com/manaflow-ai/cmux>
- <https://github.com/terragon-labs/terragon-oss>
- <https://github.com/rinadelph/Agent-MCP>
- <https://github.com/lastmile-ai/mcp-agent>
- <https://github.com/eyaltoledano/claude-task-master>
- <https://github.com/BeehiveInnovations/pal-mcp-server>
- <https://github.com/OpenHands/OpenHands>
- <https://github.com/anthropics/claude-code-action>
- <https://github.com/openai/codex>

## Appendix: GitHub metadata snapshot (queried 2026-12-25; UTC last-push dates)

| Repo | Stars | Forks | Last push | License | Note |
|---|---:|---:|---|---|---|
| github/github-mcp-server | 35,518 | 5,623 | 2026-12-24 | MIT | official GitHub MCP; has `assign_copilot_to_issue` |
| modelcontextprotocol/servers | 93,149 | 12,087 | 2026-12-21 | NOASSERTION | official reference servers; git has no worktree tool |
| cyanheads/git-mcp-server | 249 | 57 | 2026-12-22 | Apache-2.0 | 30 tools incl. worktrees/roots resolution |
| joaopaulopresa/worktree-mcp | 0 | 0 | 2026-02-13 | none | worktree MCP |
| Saez520/worktree-manager | 0 | 0 | 2026-11-24 | none | worktree CLI+MCP |
| tzDel/orchestragent-mcp | 0 | 0 | 2025-11-26 | none | SQLite worktree sessions |
| georgeasoto/worktree-tools-mcp | 0 | 0 | 2025-10-30 | none | worktrees + create PR |
| Mandalorian007/git-worktree-mcp | 0 | 0 | 2025-08-06 | none | worktree MCP |
| phuongwd/worktree-maestro | 0 | 0 | 2026-03-17 | none | worktree MCP + iTerm |
| Harflow-Dev/HarflowMCP | 0 | 0 | 2026-11-27 | Apache-2.0 | pre-release MCP dispatcher |
| vutl/Agent-Harness | 0 | 0 | 2026-12-24 | MIT | multi-agent worktree pipeline + MCP |
| ironheart122/proxenos | 3 | 0 | 2026-11-03 | MIT | async Codex worker MCP |
| zriyox/agent-supervisor-mcp | 6 | 1 | 2026-12-09 | MIT | worktree worker MCP |
| bestony/herdr-dispatch | 27 | 3 | 2026-10-02 | MIT | Claude plugin, worktree lanes |
| EschatiaLabs/reevesagents | 414 | 110 | 2026-12-24 | Apache-2.0 | 27-CLI tmux + MCP; no worktree found |
| AlaeddineMessadi/opencode-mcp | 179 | 30 | 2026-12-08 | MIT | OpenCode MCP bridge; no worktree |
| TNwkrk/claude-codex-bridge | 0 | 0 | 2026-04-02 | none | empty repository |
| ngthluu/loope | 14 | 2 | 2026-08-23 | MIT | label daemon + worktree + PR |
| iamnotdou/issue-runner | 0 | 0 | 2026-12-08 | MIT | per-issue worktrees + MCP |
| ranxianglei/ework | 29 | 2 | 2026-12-14 | none | web+daemon issue fleet + OpenCode |
| agent-labs-dev/mergeloop | 11 | 2 | 2026-12-24 | Apache-2.0 | merge queue + build lane + MCP |
| lcorneliussen/taba | 2 | 5 | 2026-12-22 | MIT | multi-repo worktree collections |
| djm204/frankenbeast | 2 | 5 | 2026-11-04 | none | orchestrator + MCP suite |
| BloopAI/vibe-kanban | 29,080 | 3,091 | 2026-12-05 | Apache-2.0 | sunsetting/community; MCP server |
| ParadevAI/Paradev | 17,689 | 1,605 | 2026-12-24 | MIT | desktop worktrees + MCP; formerly Superset |
| imbue-ai/sculptor | 289 | 26 | 2026-12-24 | MIT | desktop worktrees + CI babysitter |
| smtg-ai/claude-squad | 9,015 | 650 | 2026-11-13 | AGPL-3.0 | terminal worktree agent manager |
| manaflow-ai/cmux | 29,316 | 2,785 | 2026-12-24 | NOASSERTION (README GPL) | terminal, no worktree manager |
| terragon-labs/terragon-oss | 267 | 41 | 2026-02-10 | Apache-2.0 | shutdown snapshot; MCP tasks |
| rinadelph/Agent-MCP | 1,317 | 181 | 2026-03-28 | NOASSERTION | multi-agent coordination MCP |
| lastmile-ai/mcp-agent | 8,612 | 914 | 2026-01-25 | Apache-2.0 | agent workflow framework |
| eyaltoledano/claude-task-master | 28,663 | 2,646 | 2026-12-15 | NOASSERTION | task-management MCP |
| BeehiveInnovations/pal-mcp-server | 11,936 | 1,040 | 2026-11-23 | NOASSERTION | Zen MCP renamed; `clink` CLI subagents |
| OpenHands/OpenHands | 96,290 | 12,966 | 2026-12-24 | MIT | agent platform + GitHub resolver |
| anthropics/claude-code-action | 10,423 | 2,383 | 2026-12-24 | MIT | GitHub Actions Claude Code |
| openai/codex | 139,920 | 22,165 | 2026-12-24 | Apache-2.0 | Codex CLI/cloud |
| Conductor | — | — | — | closed source | Mac app; no public repo |
| shivrajansingh/opencode-mcp-server | — | — | — | — | Glama listing only; GitHub API 404 (unverified) |
