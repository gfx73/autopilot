---
name: Autopilot framework improvement
about: Propose a change to the shared autopilot framework ({{UPSTREAM_REPO}})
title: "[autopilot-upstream] "
labels: {{UPSTREAM_LABEL}}
---

## Problem or opportunity

<!-- What is missing, awkward, or broken in the agentic development framework? -->

## Proposed framework change

<!-- Describe the behaviour you want in the generic framework. -->

## Affected framework files

<!-- e.g. autopilot/templates/..., autopilot/agents/..., autopilot/src/autopilot_lane/..., autopilot/workflows/... -->

## Project context / evidence

<!-- What happened in this project that motivated the change? Include logs, commands, PR links. -->

## Scope and constraints

<!-- Is this generic (useful to every project) or project-specific? Could it leak secrets? -->

---

> **Protocol:** this issue is a framework improvement proposal for
> `{{UPSTREAM_REPO}}`. Do **not** edit `autopilot/` or generated files in a
> project PR. Local agents with `gh` access or the owner forward this issue
> upstream to `{{UPSTREAM_REPO}}` (open an issue or PR there with this content).
> After the upstream change is merged, update this project with
> `scripts/autopilot update` and open a normal PR.
