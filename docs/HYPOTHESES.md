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

## Active hypotheses

(none beyond the above)
