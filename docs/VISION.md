# Vision — Autopilot Framework

`gfx73/autopilot` is the **canonical upstream** for a hybrid autonomous
software-development setup shared across projects. It is not a product and not
a hosted service: it is the reusable process, templates, scripts, and stdlib
tooling that let a single human owner direct AI agents on many repositories.

## What we are building

- **A generic framework** — cloud lane (gh-aw Repo Assist on OpenCode Go),
  local lane (OpenCode CLI on the Mac with a runner, launchd scheduling, and
  optional Telegram control), generic agents/prompts/scripts/launchd templates,
  and a small stdlib CLI for vendoring, syncing, checking, and updating the
  framework in consumer projects.
- **Clean separation** — generic machinery lives here and is vendored as a
  pinned, read-only snapshot (`autopilot/`) into each project; projects keep
  only their own overlay (`AGENTS.md`, vision, roadmap, hypotheses, journal,
  research, project config, product code).
- **A two-way improvement loop** — local and cloud agents can read the
  framework source in their project and propose improvements: local agents and
  humans upstream issues/PRs directly; cloud agents open structured
  `autopilot-upstream` issues in the project that are forwarded upstream;
  merged improvements are pulled back with `scripts/autopilot update`.
- **Drift safety** — every vendored tree and generated file is pinned by hash
  in `autopilot.lock.json`, and `scripts/autopilot check` fails on any missing,
  stale, or hand-edited framework file.

## Principles

1. **One source of truth per concern.** Framework changes only in the upstream;
   project knowledge only in the project; generated files only from templates
   plus `autopilot.config.json`.
2. **Plain files over magic.** Vendored directories instead of submodules (no
   nested git auth problems for cloud agents), POSIX shell wrappers, Python
   standard library only, JSON config/lock files, deterministic rendering.
3. **Reuse, do not reinvent.** gh-aw + Repo Assist, the vendored experimental
   OpenCode engine, OpenCode native agents, `grinev/opencode-telegram-bot`.
   Custom code stays thin: runner glue, templates, sync/check/update.
4. **Small, safe autonomy.** Draft PRs only, owner merges, human-owned
   vision/roadmap, workflow edits restricted to owner/upstream, secrets never
   committed or printed.
5. **Public framework, private projects.** The upstream is public and contains
   no project-specific secrets, domain data, or private project names. Product
   knowledge lives only in the (possibly private) consumer repositories.
6. **Proof over claims.** Tests for every behaviour; `check` and workflow
   validation are part of every framework PR.

## Non-goals

- No product logic, domain rules, research topics, or private project data in
  the framework.
- No hosted service, package registry, or third-party runtime dependencies.
- Not a security sandbox: agent permission denies are guardrails; secrets stay
  outside the repository.
- No product-specific logic, domain data, or private project data in this
  public repository.

## Success criteria

1. A new project adopts the framework by writing `autopilot.config.json` and
   running one `update`/`sync` command, then `scripts/autopilot check` passes.
2. A framework improvement proposed from a project can land upstream and be
   pulled back into projects with `scripts/autopilot update`, with the diff
   reviewed as a normal draft PR.
3. `scripts/autopilot check` reliably catches stale/missing generated files,
   hand edits in `autopilot/`, and lock mismatches; framework tests pass offline.
4. Both the upstream repo itself and consumer projects run the hybrid lanes
   (cloud Repo Assist + local runner) from the same templates.
