# Roadmap

Current focus is **Milestone 1**. Update this file when a milestone completes
or priorities change. Agents may propose roadmap changes in an issue or draft
PR; they must not silently rewrite this file.

## Milestone 0 — Extract the canonical framework (done, 2026-12-23)

- Created upstream `gfx73/autopilot` (public) and local checkout
  `/Users/khuzinja/opencode/autopilot` from the `autopilot-lab` reference
  implementation and the `game-trader` copy.
- Generic sources: `workflows/repo-assist.md` + `workflows/shared/opencode.md`
  (project names removed, framework rule added to hybrid coordination), generic
  agents/prompts (`agents/`, `prompts/`), script/launchd/issue-template
  templates (`templates/`), Python package renamed to `src/autopilot_lane/`.
- Vendored pinned model: `autopilot/` in projects, `autopilot.lock.json`
  (repo/version/commit/tree hash/generated hashes), `autopilot/VERSION`.
- Stdlib `scripts/autopilot` CLI: `sync`, `check`, `update` (`--ref`,
  `--upstream`, `--source`, `--dry-run`, `--no-sync`).
- Config-driven generated files from `autopilot.config.json` with
  `{{UPPER_CASE}}` sync variables and lowercase runtime prompt placeholders.
- Tests: framework suite (runner, telegram setup, sync/check/update, text);
  self-hosted `sync`/`check`; `gh aw compile repo-assist` with gh-aw v1.5.4.
- Upstream repo configured: labels via `scripts/setup-labels.sh`, secret
  `OPENCODE_API_KEY`, Actions PR creation, compiled workflow, initial
  `proposal`/`local` framework improvement issues (not approved).

## Milestone 1 — Adopt in projects and close the loop (in progress)

- Migrate `gfx73/game-trader`: vendor `autopilot/`, add `autopilot.config.json`
  (`game-trader`, `com.game-trader`, Go/Python commands) and
  `autopilot.lock.json`, generate root files, remove duplicated `src/`/`tests/`
  copies, add `autopilot-upstream` label + issue template, update `AGENTS.md`
  and docs, validate `scripts/autopilot check`, `scripts/autopilot-local
  doctor`, and `gh aw validate repo-assist`.
- Forward `autopilot-upstream` issues from projects upstream (local agent /
  owner); keep the project issues linked to upstream issues/PRs.
- Verify one end-to-end framework improvement: proposal → upstream PR → merge →
  `scripts/autopilot update` PR in a consumer.

## Milestone 2 — Hardening and developer experience (planned)

- Better `update` UX: concise changelog/diff summary between pinned and target
  commits, optional JSON output, clear `--source` review flow.
- Evaluate a reusable workflow/action or shared template option for the cloud
  workflow (the upstream is public, so GitHub reusable workflows are now an
  option; a pinned-template mechanism or gh-aw workflow sharing may still fit
  better).
- Optional CI drift-check workflow template for consumer projects
  (`scripts/autopilot check` + framework tests on PRs).
- Optional helper command to forward `autopilot-upstream` issues to the
  upstream (`scripts/autopilot propose` or similar), still owner-approved.

## Milestone 3 — Broader adoption (planned)

- Migrated `gfx73/autopilot-lab` to the vendored framework + generated overlay
  (done, 2026-12-23), so it remains a working public demo of a consumer.
- Additional framework-level agent roles/prompts only when a real project need
  is demonstrated.

## Backlog / ideas (not committed)

- Evaluation harness for agent success rate, cost per PR, and review load.
- Optional cloud-lane Telegram notifications via a small safe-output job.
- Multi-project dashboard for queue status and framework drift.
