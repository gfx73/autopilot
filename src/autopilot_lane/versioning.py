"""Semver VERSION bump logic for the self-hosted version-bump workflow.

The framework repository (``gfx73/autopilot``) keeps a plain ``MAJOR.MINOR.PATCH``
version in ``VERSION``. Its self-hosted GitHub Actions workflow
``.github/workflows/version-bump.yml`` implements the owner-approved
"pre-merge bump + merge gate" design (variant B):

* **Before merge**, when a PR is marked ready for review (or a ``bump:*`` label
  is added or removed while it is not a draft), a same-repository PR branch is
  updated with a bot commit bumping ``VERSION`` relative to the latest
  ``origin/main``.
* **The merge gate** ``version-check`` verifies on every PR event that the PR
  head ``VERSION`` is valid semver and strictly greater than the latest
  ``origin/main`` ``VERSION``. The owner enables it as a required status check on
  ``main``; the workflow itself never mutates ``main``.

This module keeps the decision logic pure and offline-testable (stdlib only):

* :func:`parse_version` / :func:`format_version` — strict ``X.Y.Z`` validation.
* :func:`bump_version` — bump major, minor, or patch.
* :func:`parse_bump_labels` — read ``bump:major``/``bump:minor``/``bump:patch``
  labels (default ``patch``; conflicting labels pick deterministic precedence
  ``major > minor > patch``; unknown ``bump:*`` labels fail clearly).
* :func:`is_bump_commit` / :func:`bump_commit_subject` — recognize and format
  the canonical bot bump commit (``chore(version): bump VERSION to X.Y.Z``).
* :func:`decide_pr_bump` — combine latest main ``VERSION``, PR head ``VERSION``,
  bump labels, and whether the last PR change to ``VERSION`` was a bot bump
  commit or a manual edit into an ``update``/``noop`` decision.
* :func:`validate_merge_gate` — enforce PR ``VERSION`` strictly greater than
  latest main.
* :func:`validate_manual_pr` — validate ``gh pr view`` metadata for a manual
  ``workflow_dispatch`` bump (open, same-repository, targeting ``main``, head
  not ``main``) and extract the head branch and labels.
* :func:`probe_pr_state` — inspect a git checkout (latest main VERSION, PR
  head VERSION, and who last changed VERSION on the PR branch).
* CLI (``python3 -m autopilot_lane.versioning plan|gate|commit-subject|
  manual-pr``) used by the workflow so semver logic stays in tested Python,
  not shell.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .config import VERSION_FILENAME

BUMP_TYPES = ("major", "minor", "patch")
BUMP_PRECEDENCE = ("major", "minor", "patch")
DEFAULT_BUMP = "patch"
BUMP_LABEL_PREFIX = "bump:"
BOT_LOGIN = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
BUMP_SUBJECT_PREFIX = "chore(version): bump VERSION"

_VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")

__all__ = [
    "BOT_EMAIL",
    "BOT_LOGIN",
    "BUMP_LABEL_PREFIX",
    "BUMP_PRECEDENCE",
    "BUMP_SUBJECT_PREFIX",
    "BUMP_TYPES",
    "DEFAULT_BUMP",
    "ManualPr",
    "PrBumpDecision",
    "PrState",
    "VersionError",
    "bump_commit_subject",
    "bump_version",
    "decide_pr_bump",
    "format_version",
    "github_output_lines",
    "is_bump_commit",
    "main",
    "parse_bump_labels",
    "parse_version",
    "probe_pr_state",
    "read_version",
    "validate_manual_pr",
    "validate_merge_gate",
    "write_github_output",
]


class VersionError(ValueError):
    """User-facing VERSION/label validation error."""


@dataclass(frozen=True)
class PrBumpDecision:
    """Outcome of the pre-merge bump plan for one PR."""

    action: str  # "update" | "noop"
    reason: str
    main: str
    current: str
    target: str  # version computed from main + selected bump label (always set)
    bump: str


@dataclass(frozen=True)
class PrState:
    """VERSION-related facts probed from a git checkout."""

    main: str
    current: str
    changed_by: str  # "none" | "bot" | "manual"
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ManualPr:
    """Validated pull request metadata for a manual ``workflow_dispatch`` run."""

    number: int
    url: str
    head_branch: str
    base_branch: str
    labels: tuple[str, ...]

    def github_output_lines(self) -> list[str]:
        return [
            f"number={self.number}",
            f"url={self.url}",
            f"head_branch={self.head_branch}",
            f"base_branch={self.base_branch}",
            f"labels={','.join(self.labels)}",
        ]


# -- version parsing / bumping ---------------------------------------------


def parse_version(value: str) -> tuple[int, int, int]:
    """Parse and validate a strict ``MAJOR.MINOR.PATCH`` version string."""

    text = (value or "").strip()
    match = _VERSION_RE.fullmatch(text)
    if match is None:
        raise VersionError(
            f"{VERSION_FILENAME} must be a MAJOR.MINOR.PATCH semver string (digits only), got {text!r}"
        )
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def format_version(parts: tuple[int, int, int]) -> str:
    """Format a ``(major, minor, patch)`` tuple as ``X.Y.Z``."""

    major, minor, patch = parts
    return f"{major}.{minor}.{patch}"


def bump_version(current: str, bump: str = DEFAULT_BUMP) -> str:
    """Return the next version for *current* according to *bump*."""

    major, minor, patch = parse_version(current)
    kind = (bump or "").strip().lower()
    if kind == "major":
        return format_version((major + 1, 0, 0))
    if kind == "minor":
        return format_version((major, minor + 1, 0))
    if kind == "patch":
        return format_version((major, minor, patch + 1))
    raise VersionError(f"unknown bump type: {bump!r} (expected major, minor, or patch)")


# -- PR label parsing ------------------------------------------------------


def parse_bump_labels(labels: Iterable[str] | None) -> str:
    """Return the bump type requested by PR labels (default ``patch``).

    Supported labels: ``bump:major``, ``bump:minor``, ``bump:patch``. If several
    are present, a deterministic precedence is applied: ``major > minor >
    patch``. Unknown ``bump:*`` labels raise :class:`VersionError` so typos fail
    clearly instead of silently falling back to a patch bump. Unrelated labels
    are ignored.
    """

    requested: set[str] = set()
    # Accept None, an iterable of names, or a single comma-separated string.
    if labels is None:
        entries: Iterable[str] = ()
    elif isinstance(labels, str):
        entries = (labels,)
    else:
        entries = labels
    for raw in entries:
        for item in str(raw).split(","):
            name = item.strip().lower()
            if not name.startswith(BUMP_LABEL_PREFIX):
                continue
            kind = name[len(BUMP_LABEL_PREFIX):]
            if kind not in BUMP_TYPES:
                supported = ", ".join(f"{BUMP_LABEL_PREFIX}{kind}" for kind in BUMP_TYPES)
                raise VersionError(
                    f"unknown bump label {item.strip()!r}; supported labels are {supported}"
                )
            requested.add(kind)
    for kind in BUMP_PRECEDENCE:
        if kind in requested:
            return kind
    return DEFAULT_BUMP


# -- bump commit helpers ---------------------------------------------------


def bump_commit_subject(version: str) -> str:
    """Return the canonical subject for an automatic pre-merge VERSION bump."""

    normalized = format_version(parse_version(version))
    return f"{BUMP_SUBJECT_PREFIX} to {normalized}"


def is_bump_commit(subject: str, author_name: str = "", author_email: str = "") -> bool:
    """True for a canonical bot version-bump commit.

    Recognized by the ``chore(version): bump VERSION`` message prefix or by the
    ``github-actions[bot]`` author identity. A human/agent commit changing
    ``VERSION`` without those markers is treated as a manual override.
    """

    if (subject or "").strip().startswith(BUMP_SUBJECT_PREFIX):
        return True
    if (author_name or "").strip().lower() == BOT_LOGIN:
        return True
    if (author_email or "").strip().lower() == BOT_EMAIL:
        return True
    return False


# -- decision --------------------------------------------------------------


def decide_pr_bump(
    main_version: str,
    current_version: str,
    *,
    labels: Iterable[str] | None = None,
    changed_by: str = "none",
) -> PrBumpDecision:
    """Decide what to do with PR head ``VERSION`` relative to latest main.

    ``changed_by`` describes the last PR-branch commit touching ``VERSION``:
    ``"none"`` (no PR commit changed it), ``"bot"`` (canonical version-bump
    commit), or ``"manual"`` (human/agent edit).

    Precedence:

    1. Validate labels and both versions (strict semver).
    2. Compute ``target = bump(main, label_or_default_patch)``.
    3. Manual human/agent change: respected (no-op) only when strictly greater
       than main; otherwise fail clearly instead of overwriting the manual edit.
    4. PR head equals main (no bump yet) -> update to target (bot bump that
       caught up with main is recomputed).
    5. Bot-changed ``VERSION`` -> recompute to the current label target so a
       changed ``bump:*`` label updates the bot's previous bump; equal target
       is a no-op (idempotent).
    6. No PR commit touched ``VERSION`` and PR is behind latest main (stale
       branch) -> update to target from the latest main. If it is somehow above
       main, respect it.
    """

    bump = parse_bump_labels(labels)
    main = format_version(parse_version(main_version))
    current = format_version(parse_version(current_version))
    target = bump_version(main, bump)
    if changed_by not in ("none", "bot", "manual"):
        raise VersionError(f"unknown changed_by value: {changed_by!r}")

    if changed_by == "manual":
        if parse_version(current) > parse_version(main):
            return PrBumpDecision("noop", "manual-override", main, current, target, bump)
        raise VersionError(
            f"manual VERSION {current} must be greater than main {main}; "
            "rebase and update VERSION manually, or revert the manual VERSION change to use bump labels"
        )

    if current == main:
        reason = "recompute-bot-bump" if changed_by == "bot" else "no-bump-yet"
        return PrBumpDecision("update", reason, main, current, target, bump)

    if changed_by == "bot":
        if current == target:
            return PrBumpDecision("noop", "already-at-target", main, current, target, bump)
        return PrBumpDecision("update", "recompute-bot-bump", main, current, target, bump)

    # changed_by == "none": the PR branch never changed VERSION.
    if parse_version(current) < parse_version(main):
        return PrBumpDecision("update", "stale-branch", main, current, target, bump)
    return PrBumpDecision("noop", "existing-greater-version", main, current, target, bump)


def _extract_label_names(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    names: list[str] = []
    for entry in raw:
        if isinstance(entry, Mapping):
            name = entry.get("name")
        elif isinstance(entry, str):
            name = entry
        else:
            name = None
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return tuple(names)


def validate_manual_pr(
    data: Mapping[str, Any],
    *,
    repo_slug: str | None = None,
) -> ManualPr:
    """Validate ``gh pr view`` JSON for a manual VERSION bump run.

    The PR must be **open**, come from the **same repository**, target
    ``main``, and its head branch must not be ``main`` (the workflow never
    pushes to ``main``). Draft PRs are allowed: a manual dispatch is an
    explicit owner action, unlike the automatic non-draft-only triggers.
    """

    if not isinstance(data, Mapping):
        raise VersionError("PR metadata must be a JSON object")
    raw_number = data.get("number")
    if isinstance(raw_number, bool) or not isinstance(raw_number, int) or raw_number <= 0:
        raise VersionError(f"invalid PR number in metadata: {raw_number!r}")
    number = raw_number
    url = str(data.get("url") or f"#{number}")
    state = str(data.get("state") or "").strip().upper()
    if state == "MERGED" or data.get("mergedAt"):
        raise VersionError(f"PR #{number} is already merged ({url}); nothing to bump")
    if state == "CLOSED":
        raise VersionError(f"PR #{number} is closed ({url}); only open PRs can be bumped")
    if state != "OPEN":
        raise VersionError(
            f"PR #{number} has unsupported state {state or 'unknown'} ({url}); only open PRs can be bumped"
        )
    if data.get("isCrossRepository") is True:
        raise VersionError(
            f"PR #{number} comes from a fork; refusing to bump fork PRs (bump VERSION manually)"
        )

    head_repo = data.get("headRepository")
    head_owner = data.get("headRepositoryOwner")
    head_repo_name = None
    if isinstance(head_repo, Mapping):
        head_repo_name = head_repo.get("name")
    elif isinstance(head_repo, str):
        head_repo_name = head_repo
    owner_login = None
    if isinstance(head_owner, Mapping):
        owner_login = head_owner.get("login")
    elif isinstance(head_owner, str):
        owner_login = head_owner

    slug = (repo_slug or "").strip()
    if slug:
        if "/" not in slug:
            raise VersionError(f"invalid repository slug {slug!r}; expected owner/name")
        expected_owner, expected_name = slug.split("/", 1)
        if not head_repo_name and not owner_login:
            raise VersionError(
                f"PR #{number} metadata is missing head repository information; "
                "cannot verify it is a same-repository PR"
            )
        if head_repo_name and str(head_repo_name).lower() != expected_name.lower():
            raise VersionError(
                f"PR #{number} head repository is {head_repo_name!r}, not {expected_name!r} "
                f"({slug}); refusing to bump fork PRs"
            )
        if owner_login and str(owner_login).lower() != expected_owner.lower():
            raise VersionError(
                f"PR #{number} head owner is {owner_login!r}, not {expected_owner!r} "
                f"({slug}); refusing to bump fork PRs"
            )

    base_branch = str(data.get("baseRefName") or "").strip()
    if base_branch != "main":
        raise VersionError(
            f"PR #{number} targets base {base_branch or 'unknown'!r}, not 'main'; "
            "manual VERSION bumps only support PRs targeting main"
        )
    head_branch = str(data.get("headRefName") or "").strip()
    if not head_branch:
        raise VersionError(f"PR #{number} metadata is missing headRefName")
    if head_branch.lower() == "main":
        raise VersionError(
            f"PR #{number} head branch is 'main'; refusing to push a version bump to main"
        )
    return ManualPr(
        number=number,
        url=url,
        head_branch=head_branch,
        base_branch=base_branch,
        labels=_extract_label_names(data.get("labels")),
    )


def validate_merge_gate(main_version: str, current_version: str) -> str:
    """Validate the merge gate: PR ``VERSION`` must be strictly greater than main.

    Returns a short success message or raises :class:`VersionError` with a
    clear, actionable message.
    """

    main = format_version(parse_version(main_version))
    current = format_version(parse_version(current_version))
    if parse_version(current) <= parse_version(main):
        raise VersionError(
            f"VERSION {current} must be greater than main {main}; add a bump before merge"
        )
    return f"VERSION {current} is greater than main {main}"


# -- git probing -----------------------------------------------------------


def _run_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            text=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except FileNotFoundError as exc:
        raise VersionError("git is required to inspect VERSION history") from exc


def read_version(repo: Path, version_file: str = VERSION_FILENAME) -> str:
    """Read the working-tree ``VERSION`` file (stripped)."""

    path = Path(version_file)
    if not path.is_absolute():
        path = Path(repo) / path
    if not path.is_file():
        raise VersionError(f"{VERSION_FILENAME} file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def read_main_version(repo: Path, main_ref: str = "origin/main", version_file: str = VERSION_FILENAME) -> str:
    """Read ``VERSION`` from *main_ref* via git (e.g. ``origin/main``)."""

    proc = _run_git(repo, "show", f"{main_ref}:{version_file}")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise VersionError(f"could not read {version_file} from {main_ref}: {detail}")
    return proc.stdout.strip()


def probe_pr_state(
    repo: Path,
    *,
    main_ref: str = "origin/main",
    version_file: str = VERSION_FILENAME,
) -> PrState:
    """Inspect latest main ``VERSION``, PR head ``VERSION``, and its last changer.

    ``changed_by`` is determined from the last non-merge commit in
    ``<main_ref>..HEAD`` that touched ``VERSION`` (i.e. commits on the PR branch
    not yet in main): ``"bot"`` for a canonical bump commit, ``"manual"``
    otherwise, and ``"none"`` when no PR commit touched the file.
    """

    repo = Path(repo)
    main = read_main_version(repo, main_ref, version_file)
    # Validate main immediately for a clear error independent of git state.
    parse_version(main)
    current = read_version(repo, version_file)
    log = _run_git(
        repo,
        "log",
        "-1",
        "--no-merges",
        "--format=%s%x00%an%x00%ae",
        f"{main_ref}..HEAD",
        "--",
        version_file,
    )
    if log.returncode != 0:
        detail = (log.stderr or log.stdout or "").strip()
        raise VersionError(f"git log failed while probing {version_file}: {detail}")
    line = log.stdout.strip()
    warnings: list[str] = []
    if not line:
        changed_by = "none"
    else:
        parts = line.split("\x00")
        subject = parts[0] if len(parts) > 0 else ""
        author_name = parts[1] if len(parts) > 1 else ""
        author_email = parts[2] if len(parts) > 2 else ""
        changed_by = "bot" if is_bump_commit(subject, author_name, author_email) else "manual"
    return PrState(main=main, current=current, changed_by=changed_by, warnings=tuple(warnings))


# -- output helpers --------------------------------------------------------


def github_output_lines(decision: PrBumpDecision) -> list[str]:
    return [
        f"action={decision.action}",
        f"reason={decision.reason}",
        f"main={decision.main}",
        f"current={decision.current}",
        f"target={decision.target}",
        f"bump={decision.bump}",
    ]


def write_github_output(path: Path, decision: PrBumpDecision) -> None:
    """Append ``key=value`` lines to a ``$GITHUB_OUTPUT`` file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for line in github_output_lines(decision):
            handle.write(line + "\n")


# -- CLI -------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="autopilot-versioning",
        description="Pre-merge VERSION bump planning and merge-gate checks",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="decide whether/how to update the PR branch VERSION")
    plan.add_argument("--repo", default=".", help="repository directory (default: .)")
    plan.add_argument("--main-ref", default="origin/main", help="git ref for latest main (default: origin/main)")
    plan.add_argument("--version-file", default=VERSION_FILENAME, help="path to the VERSION file")
    plan.add_argument("--labels", default="", help="comma-separated PR label names")
    plan.add_argument(
        "--changed-by",
        default="auto",
        choices=("auto", "none", "bot", "manual"),
        help="override how VERSION was last changed on the PR branch (default: auto probe)",
    )
    plan.add_argument(
        "--github-output",
        default="",
        help="append action/reason/main/current/target/bump outputs to this file ($GITHUB_OUTPUT)",
    )

    gate = sub.add_parser("gate", help="verify PR VERSION is strictly greater than latest main")
    gate.add_argument("--repo", default=".", help="repository directory (default: .)")
    gate.add_argument("--main-ref", default="origin/main", help="git ref for latest main (default: origin/main)")
    gate.add_argument("--version-file", default=VERSION_FILENAME, help="path to the VERSION file")

    subject = sub.add_parser("commit-subject", help="print the canonical VERSION bump commit subject")
    subject.add_argument("--version", required=True, help="new VERSION value")

    manual_pr = sub.add_parser(
        "manual-pr",
        help="validate gh pr view JSON for a manual workflow_dispatch bump",
    )
    manual_pr.add_argument(
        "--input",
        default="-",
        help="path to gh pr view JSON (default: - for stdin)",
    )
    manual_pr.add_argument(
        "--repo-slug",
        default="",
        help="expected owner/name repository slug for same-repository validation",
    )
    manual_pr.add_argument(
        "--github-output",
        default="",
        help="append number/url/head_branch/base_branch/labels outputs to this file ($GITHUB_OUTPUT)",
    )
    return parser


def _run_plan(args: argparse.Namespace) -> int:
    repo = Path(args.repo).expanduser()
    if args.changed_by == "auto":
        state = probe_pr_state(repo, main_ref=args.main_ref, version_file=args.version_file)
        for warning in state.warnings:
            print(f"::warning::{warning}")
        main_version, current_version, changed_by = state.main, state.current, state.changed_by
    else:
        main_version = read_main_version(repo, args.main_ref, args.version_file)
        current_version = read_version(repo, args.version_file)
        changed_by = args.changed_by
    decision = decide_pr_bump(
        main_version, current_version, labels=args.labels, changed_by=changed_by
    )
    if decision.action == "update":
        print(
            f"versioning: update VERSION {decision.current} -> {decision.target} "
            f"(reason: {decision.reason}; main {decision.main}; changed_by {changed_by})"
        )
    else:
        print(
            f"versioning: noop VERSION {decision.current} (reason: {decision.reason}; "
            f"main {decision.main}; target {decision.target}; changed_by {changed_by})"
        )
    if args.github_output:
        write_github_output(Path(args.github_output), decision)
    return 0


def _run_gate(args: argparse.Namespace) -> int:
    repo = Path(args.repo).expanduser()
    main_version = read_main_version(repo, args.main_ref, args.version_file)
    current_version = read_version(repo, args.version_file)
    message = validate_merge_gate(main_version, current_version)
    print(f"versioning: {message}")
    return 0


def _read_manual_pr_json(path_value: str) -> Any:
    if path_value == "-":
        raw = sys.stdin.read()
    else:
        try:
            raw = Path(path_value).read_text(encoding="utf-8")
        except OSError as exc:
            raise VersionError(f"could not read PR metadata from {path_value}: {exc}") from exc
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise VersionError(f"could not parse PR metadata JSON: {exc}") from exc


def _run_manual_pr(args: argparse.Namespace) -> int:
    data = _read_manual_pr_json(args.input)
    pr = validate_manual_pr(data, repo_slug=args.repo_slug or None)
    label_text = ",".join(pr.labels) or "(none)"
    print(
        f"versioning: manual bump PR #{pr.number} ({pr.url}): "
        f"head {pr.head_branch} -> {pr.base_branch}; labels {label_text}"
    )
    if args.github_output:
        path = Path(args.github_output)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for line in pr.github_output_lines():
                handle.write(line + "\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            return _run_plan(args)
        if args.command == "gate":
            return _run_gate(args)
        if args.command == "commit-subject":
            print(bump_commit_subject(args.version))
            return 0
        if args.command == "manual-pr":
            return _run_manual_pr(args)
    except VersionError as exc:
        print(f"versioning: error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
