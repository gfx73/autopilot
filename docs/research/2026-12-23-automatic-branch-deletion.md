# Research: automatic branch deletion after PR merge to `main`

- **Date:** 2026-12-23
- **Repository:** `gfx73/autopilot` (branch
  `local/issue-21-research-automatic-branch-deletion-after-20261223`)
- **Status:** research complete; recommendation documented; no repository
  settings changed, no branches deleted, no PRs opened/merged.

## Question

How should the framework handle automatic deletion of branches after pull
requests are merged into `main`, without losing unmerged work or breaking
stacked-base/child PRs?

## Method

Primary-source documentation review (GitHub Docs, GitHub REST API docs, `gh`
CLI manual/help) plus read-only inspection of this repository's current
settings, PRs, remote branches, local branches, worktrees, and runner code
(`src/autopilot_lane/local_runner.py`). All access date: **2026-12-23**.

Commands used were read-only:

```bash
gh api repos/gfx73/autopilot \
  --jq '{delete_branch_on_merge,default_branch}'
gh repo view gfx73/autopilot --json deleteBranchOnMerge
gh pr list --state all --limit 40 \
  --json number,state,mergedAt,headRefName,baseRefName
gh api repos/gfx73/autopilot/branches --jq '.[].name'
git branch -a
git worktree list
git merge-base --is-ancestor <branch> origin/main
```

## Primary sources

1. **Managing the automatic deletion of branches** — GitHub Docs
   <https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-the-automatic-deletion-of-branches>
   (accessed 2026-12-23).
   - Setting name in UI: **Settings → General → Pull Requests →
     Automatically delete head branches** (repository-admin permission).
   - Head branches are automatically deleted after pull requests are **merged**
     (not for closed-unmerged PRs).
   - Branch protection rules and repository rules can prevent automatic
     deletion.
   - For PRs from a fork, the setting on the **head (fork) repository** and the
     merger's write access to the fork are required; the base repository's
     setting is not used.
2. **Deleting and restoring branches in a pull request** — GitHub Docs
   <https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-branches-in-your-repository/deleting-and-restoring-branches-in-a-pull-request>
   (accessed 2026-12-23).
   - With write access you can delete a branch associated with a closed or
     merged PR, but **not** a branch associated with an open PR.
   - A branch can be deleted if its PR is merged/closed and **there are no
     other open pull requests referencing the branch**.
3. **Update a repository** — GitHub REST API docs
   <https://docs.github.com/en/rest/repos/repos#update-a-repository>
   (accessed 2026-12-23).
   - `delete_branch_on_merge` boolean: "Either `true` to allow automatically
     deleting head branches when pull requests are merged, or `false` to prevent
     automatic deletion." Default: `false`. Requires admin permission.
4. **`gh repo edit` manual / local help** —
   <https://cli.github.com/manual/gh_repo_edit> (accessed 2026-12-23) and
   `gh repo edit --help`:
   - `--delete-branch-on-merge   Delete head branch when pull requests are
     merged`.
5. **Current runner implementation** — `src/autopilot_lane/local_runner.py`:
   - `LocalRunner.merge()` runs
     `gh pr merge <n> --merge --delete-branch` (or `--squash --delete-branch`);
     see `docs/AUTOPILOT.md` § "Owner-confirmed merge".
   - `LocalRunner.cleanup_branch()` removes the local worktree/branch after
     successful/no-op worktree runs; `_prune_stale_worktrees()` removes
     worktrees/branches older than `dispatch.worktree_ttl_hours` (default 72 h).

## Observed repository state (2026-12-23, as of 05:02 UTC)

- `delete_branch_on_merge` is **`false`** for `gfx73/autopilot`
  (`gh repo view ... --json deleteBranchOnMerge` →
  `{"deleteBranchOnMerge":false}`). The repository is public and has no
  automatic head-branch deletion.
- Remote branches (`origin`): `main`, `memory/repo-assist-memory`, and **11
  `local/*` branches**:
  - **10** correspond to **merged** PRs and still exist on `origin`: #6, #7,
    #8, #10, #11, #12, #13, #15, #19, and #23 (PR #23 merged at 04:58 UTC
    during this research and its branch was left behind too):
    `local/issue-5-...`, `local/issue-16-...`, `local/issue-18-...`, and seven
    `local/task-...` branches.
  - **1** is a closed-unmerged PR branch (#14:
    `local/task-add-a-self-hosted-github-actions-workflo-20261223`).
  - **0** open PRs remain (PR #23 was the last open one). An earlier snapshot at
    ~04:50 UTC had PR #23 open; merging it via the UI left its branch behind,
    consistent with `delete_branch_on_merge=false`.
  - PR #20's branch (`local/issue-17-...`) and PR #9's branch were already
    deleted on `origin`.
- **Ancestry caveat:** 9 of the 10 merged-PR remote branches are ancestors of
  `origin/main` (fetched at 05:02 UTC); the branch for merged PR #15
  (`local/task-rework-the-self-hosted-auto-version-bump-20261223`) points at
  `28ab216 chore(version): bump VERSION to 0.3.5`, one post-merge commit beyond
  its merged head (`1b94768`). A simple `git merge-base --is-ancestor` check
  therefore both (a) can miss a merged PR branch that advanced after merge and
  (b) cannot by itself distinguish merged from closed-unmerged. Cleanup must
  inspect PR state as well as git ancestry.
- Local branches: `main`, the current research branch, plus four **merged**
  stale local branches (`local/issue-5-...`, `local/issue-16-...`,
  `local/issue-17-...`, `local/issue-18-...`). No stale worktrees are present
  (`git worktree list` shows only the main checkout).
- PR list (at 05:02 UTC) has 11 merged, 2 closed-unmerged, and 0 open PRs;
  repository `delete_branch_on_merge=false` plus UI/other merges explains the
  accumulated branches. `scripts/autopilot-local merge` already passes
  `--delete-branch`, but that only covers that command path; cloud-lane PRs
  merged in the GitHub UI (and merges performed without `--delete-branch`) leave
  branches behind.

## What the framework does today

- **GitHub setting:** off for this repository. No documentation tells consumer
  projects to enable it; `docs/AUTOPILOT.md` setup covers labels, secrets,
  Actions permissions, and validation, but not branch deletion.
- **`scripts/autopilot-local merge`:** already uses `gh pr merge ... --merge
  --delete-branch` (or `--squash`), so owner-requested interactive merges ask
  `gh` to delete the local and remote head branch. It does **not** check whether
  an open child PR references the head branch as its base, does not verify
  afterwards that the remote branch disappeared, and does not prune local
  tracking refs or other merged local branches.
- **Cloud lane (`repo-assist/*`):** opens draft PRs via safe outputs and has no
  post-merge branch deletion logic; it relies entirely on GitHub's
  `delete_branch_on_merge` setting (or the owner's UI merge option). With the
  setting off, merged cloud branches remain.
- **Local lane (`local/*`):** creates branches/worktrees locally and pushes
  them. On successful/no-op/blocked work it removes the local worktree and
  branch, but the pushed remote branch remains until PR merge/deletion. On
  failure/timeout it keeps the worktree and branch for inspection; the TTL
  pruning path force-removes stale worktrees and deletes their local branch
  (`git branch -D`) after 72 h without checking merge status (existing behavior
  worth keeping in mind for any cleanup work). Stale local branches from merges
  outside the worktree cleanup path also accumulate (observed above).
- **`memory/repo-assist-memory`:** a persistent repo-memory branch, not a PR
  head branch; it must be protected from any cleanup.

## Recommendation

### 1. Enable GitHub's automatic head-branch deletion (baseline)

Enable `delete_branch_on_merge=true` for `gfx73/autopilot` and document it as
the recommended default for every consumer project. It covers all merge entry
points (GitHub UI, `gh pr merge`, cloud-lane PRs, merge queue) without new
workflow code, and it is server-side and permission-checked.

Check:

```bash
gh api repos/OWNER/REPO --jq .delete_branch_on_merge
# or
gh repo view OWNER/REPO --json deleteBranchOnMerge --jq .deleteBranchOnMerge
```

Enable (repository admin; **not run by this research task**):

```bash
gh repo edit OWNER/REPO --delete-branch-on-merge
# equivalent REST call:
gh api --method PATCH repos/OWNER/REPO -F delete_branch_on_merge=true
```

Limitations to document: it only runs on merged PRs (closed-unmerged branches
stay), fork PRs depend on the head repository's setting and write access, and
branch protection/rules can block deletion. `main` and
`memory/repo-assist-memory` are not PR head branches and remain untouched.

### 2. Keep `merge --delete-branch` and add stacked-base safeguards

Retain `--delete-branch` in `scripts/autopilot-local merge` (defense in depth
even if the repo setting is off). Recommend a small follow-up to the command:

- **Before merging/deleting**, query open PRs that use the target PR's head
  branch as their **base** (`gh pr list --state open --base <headRefName>
  --json number,title,baseRefName`) and open PRs using it as a head. If any open
  PR references the branch, merge **without** `--delete-branch` and print a
  clear warning (the branch is still needed by the child PR); never force-delete
  it.
- For framework stacked tasks, child PRs target `main` and carry parent commits
  in their ancestry, so deleting the parent's merged head branch does not break
  an already-open child PR. However, a *future* queued task with
  `--base <branch-name>` fails after the branch is deleted (`_resolve_branch_base`
  reports "base branch ... not found on origin"). Prefer persisting
  `--base` as a PR number/URL, or resolve a branch name through merged PR
  metadata before failing; document that `--base` branch names are ephemeral
  once the parent PR merges.
- Optionally verify after merge that the remote branch is gone and run
  `git remote prune origin`; if deletion failed (e.g., protection or open PR),
  report it rather than retrying destructively.

### 3. Add an explicit, conservative branch-cleanup maintenance command

Do **not** put branch deletion in `sync` (file generation) or make `doctor`
mutating. Recommended follow-up: an owner-run
`scripts/autopilot-local cleanup [--dry-run|--apply] [--remote] [--local]`
(or an equivalent maintenance command; dry-run default for safety) that:

- Scopes to configured lane prefixes (`branches.local_prefix`,
  `branches.cloud_prefix`), never `main`/default branch, `memory/*`, the
  currently checked-out branch, or branches checked out in any worktree.
- **Deletes merged-PR head branches only** when:
  - a merged PR exists for the branch (via `gh pr list --state all --head
    <branch>` / `gh pr view`, not ancestry alone, because of the PR #15
    post-merge-commit case), **and**
  - no open PR references the branch as head or base, **and**
  - the branch tip is reachable from `origin/main` (or, if the branch advanced
    after merge, report it as "merged PR but extra commits" and skip unless
    explicitly forced by the owner, so orphan commits like `28ab216` are not
    silently discarded).
- **Reports but does not auto-delete closed-unmerged branches** (e.g., PR #14)
  by default; they may contain work the owner wants to revive. Require an
  explicit owner flag/time threshold for those.
- Removes matching stale local branches only when safe (merged/part of merged
  PR, not current/checked-out in a worktree, no open PR), and prunes stale
  remote-tracking refs with `git fetch --prune`.
- For stale failed worktrees, consider replacing the current TTL force-delete
  with a report/confirmation path (or at least skip branches with commits not
  reachable from the base/main) so unmerged failed work is not silently lost.
- Uses `git push origin --delete <branch>` or the GitHub API only for
  same-repository lane branches and reports a clear per-branch outcome.

### 4. Surface the setting in setup/doctor docs

- Add the `gh repo edit ... --delete-branch-on-merge` step to the new-project
  setup checklist in `docs/AUTOPILOT.md`.
- Recommended future `doctor` enhancement (read-only): warn when
  `delete_branch_on_merge` is false and report the count of merged-PR branches
  still present, without deleting anything.

## Safety rules (for any future implementation)

1. Never delete the default branch, `main`, `memory/*`, protected branches, or
   branches outside configured lane prefixes.
2. Never delete a branch referenced by any open PR as head **or** base (stacked
   child protection); skip and warn.
3. Never delete unmerged/closed-unmerged work automatically; report it and
   require explicit owner action.
4. Use PR state (`MERGED`) plus ancestry; skip branches with extra post-merge
   commits unless the owner explicitly forces deletion.
5. Never touch the currently checked-out branch or a branch in an active
   worktree; never force a dirty worktree.
6. Keep the GitHub repository setting change an explicit owner/admin step;
   research/agents do not change repository settings or delete real branches.
7. No secrets/credentials involved; commands print branch names and outcomes
   only.

## Out of scope for this task (follow-ups)

- Enabling `delete_branch_on_merge` on `gfx73/autopilot` and consumer repos
  (owner action; documented in `docs/AUTOPILOT.md`).
- Code changes to `merge`, a new `cleanup` command, `doctor` warning, and tests
  (recommended follow-ups; not implemented here).
- Deleting the currently stale branches (10 merged remote branches, 4 stale
  local branches, 1 closed-unmerged remote branch) — owner decision.
