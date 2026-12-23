# Development journal

Chronological log of autonomous runs, architectural decisions, and fixes.
Both lanes and the human append entries. Newest first.

## 2026-12-23 — Backlog idea (blocked): reduce framework update PR noise

- Task asked to add a backlog idea to `docs/ROADMAP.md` (under "Backlog /
  ideas (not committed)") for reducing framework update PR noise (relates to
  issue #2): static generated-file headers with no per-commit/version marker
  churn, a concise update summary with a compare link, and dropping or
  relocating non-mandatory generated copies (rendered root prompts, launchd
  templates rendered at install time).
- Blocked: `docs/ROADMAP.md` is human-owned (`AGENTS.md`) and edit-denied in
  the generated agent permissions (`protected_docs`), so the agent did not
  modify it. Proposed bullet for the owner to apply:
  `Reduce framework update PR noise (relates to issue #2): static
  generated-file headers (no per-commit/version marker churn), a concise
  update summary with a compare link, and dropping or relocating non-mandatory
  generated copies (e.g. rendered root prompts and launchd templates rendered
  at install time).`
- Documentation-only run; no code changed.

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
