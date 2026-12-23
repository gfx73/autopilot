Task dispatched by the owner via `{{DISPATCH_COMMAND}} dispatch` on {{date}}.

Route: {{route}}
Repository: `{{repo}}`

<task>
{{instructions}}
</task>

The local dispatcher created this issue automatically and applied the routing
labels. The local queue (`scripts/autopilot-local queue`, or `queue N` to target
one issue) runs approved+local issues in isolated git worktrees; the cloud lane
handles approved-only issues. Follow `AGENTS.md` and the shared docs; the lane
agent runs the normal workflow (branch, checks, commit/push, draft PR) and links
back to this issue. Dispatched runs are task mode: never merge PRs, never run
`{{DISPATCH_COMMAND}} merge`, and never call raw `gh pr merge` here.
{{base_metadata}}
