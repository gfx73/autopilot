"""Semver VERSION bump logic for the self-hosted version-bump workflow.

The framework repository (``gfx73/autopilot``) commits a plain
``MAJOR.MINOR.PATCH`` version in ``VERSION``. Its self-hosted GitHub Actions
workflow ``.github/workflows/version-bump.yml`` bumps that file whenever a pull
request is merged into ``main`` unless the PR already changed ``VERSION``
itself or opted out with a label.

This module keeps the decision logic pure and offline-testable (stdlib only):

* :func:`parse_version` / :func:`format_version` — strict ``X.Y.Z`` validation.
* :func:`bump_version` — bump major, minor, or patch.
* :func:`parse_bump_labels` — read ``version:major``/``version:minor``/
  ``version:patch``/``version:skip`` labels from a merged PR.
* :func:`decide_bump` — combine the current version, PR labels, whether the PR
  changed ``VERSION`` manually, whether a previous run already bumped for the
  same PR, and the triggering actor into a decision.
* :func:`probe_git_state` / :func:`bump_commit_subject` — inspect the git
  history around a merge (base vs merge commit, bump commits after the merge)
  and format the canonical bump commit subject.
* CLI (``python3 -m autopilot_lane.versioning decide ...``) used by the
  workflow to write ``action``/``reason``/``current``/``next``/``bump`` outputs.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .config import VERSION_FILENAME

BUMP_TYPES = ("major", "minor", "patch")
DEFAULT_BUMP = "patch"
LABEL_PREFIX = "version:"
SKIP_LABEL = f"{LABEL_PREFIX}skip"
BOT_ACTORS = frozenset({"github-actions[bot]"})

_VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_BUMP_SUBJECT_RE = re.compile(
    r"^chore\(version\): bump VERSION to (?P<version>[0-9]+\.[0-9]+\.[0-9]+) "
    r"\(PR #(?P<pr>[0-9]+)\) \[skip ci\]$"
)

__all__ = [
    "BOT_ACTORS",
    "BUMP_TYPES",
    "DEFAULT_BUMP",
    "LABEL_PREFIX",
    "SKIP_LABEL",
    "BumpDecision",
    "GitState",
    "VersionError",
    "bump_commit_subject",
    "bump_version",
    "decide_bump",
    "format_version",
    "github_output_lines",
    "main",
    "parse_bump_commit_subject",
    "parse_bump_labels",
    "parse_version",
    "probe_git_state",
    "read_version_file",
    "write_github_output",
]


class VersionError(ValueError):
    """User-facing VERSION/label validation error."""


@dataclass(frozen=True)
class BumpDecision:
    """Outcome of the bump decision for one merged PR."""

    action: str  # "bump" | "skip"
    reason: str
    current: str
    bump: str = ""  # "major" | "minor" | "patch" when action == "bump"
    next: str = ""  # new version when action == "bump"


@dataclass(frozen=True)
class GitState:
    """VERSION-related facts derived from the repository history."""

    version_changed: bool = False
    already_bumped: bool = False
    warnings: tuple[str, ...] = ()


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


def parse_bump_labels(labels: Iterable[str] | None) -> str | None:
    """Return the requested bump type from PR labels (or ``None`` if absent).

    Supported labels: ``version:major``, ``version:minor``, ``version:patch``
    and ``version:skip``. Conflicting or unknown ``version:*`` labels raise
    :class:`VersionError` so typos fail loudly instead of being ignored.
    """

    requested: list[str] = []
    skip = False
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
            if not name or not name.startswith(LABEL_PREFIX):
                continue
            kind = name[len(LABEL_PREFIX):]
            if kind == "skip":
                skip = True
            elif kind in BUMP_TYPES:
                if kind not in requested:
                    requested.append(kind)
            else:
                raise VersionError(
                    f"unknown version label {item.strip()!r}; supported labels are "
                    + ", ".join(f"{LABEL_PREFIX}{kind}" for kind in (*BUMP_TYPES, "skip"))
                )
    if skip and requested:
        names = ", ".join(f"{LABEL_PREFIX}{kind}" for kind in requested)
        raise VersionError(f"conflicting version labels: {SKIP_LABEL} cannot be combined with {names}")
    if len(requested) > 1:
        names = ", ".join(f"{LABEL_PREFIX}{kind}" for kind in requested)
        raise VersionError(f"conflicting version labels: {names}")
    if skip:
        return "skip"
    return requested[0] if requested else None


# -- decision --------------------------------------------------------------


def decide_bump(
    current: str,
    *,
    labels: Iterable[str] | None = None,
    version_changed: bool = False,
    already_bumped: bool = False,
    actor: str = "",
) -> BumpDecision:
    """Decide whether and how to bump ``VERSION`` for a merged PR.

    Order of precedence:

    1. The current version must be valid ``X.Y.Z`` (always validated).
    2. Bot-triggered runs (``github-actions[bot]``) are skipped to avoid loops.
    3. If the merged PR already changed ``VERSION`` manually, the change is
       treated as intentional and skipped.
    4. If a previous workflow run already pushed a bump commit for this PR
       (re-run), skip again (idempotency).
    5. ``version:skip`` skips the bump; ``version:major``/``version:minor``/
       ``version:patch`` override the default ``patch`` bump.
    """

    normalized = format_version(parse_version(current))
    # Validate labels up front so typos/conflicts fail even on skip paths.
    requested = parse_bump_labels(labels)
    if (actor or "").strip().lower() in BOT_ACTORS:
        return BumpDecision(action="skip", reason="bot-actor", current=normalized)
    if version_changed:
        return BumpDecision(action="skip", reason="manual-version-change", current=normalized)
    if already_bumped:
        return BumpDecision(action="skip", reason="already-bumped", current=normalized)
    if requested == "skip":
        return BumpDecision(action="skip", reason="skip-label", current=normalized)
    bump = requested or DEFAULT_BUMP
    reason = "default-patch" if requested is None else f"label-{bump}"
    return BumpDecision(
        action="bump",
        reason=reason,
        current=normalized,
        bump=bump,
        next=bump_version(normalized, bump),
    )


# -- git history probing ---------------------------------------------------


def bump_commit_subject(version: str, pr_number: str | int) -> str:
    """Return the canonical subject for an automatic VERSION bump commit."""

    normalized = format_version(parse_version(version))
    pr = str(pr_number).strip()
    if not re.fullmatch(r"[0-9]+", pr):
        raise VersionError(f"PR number must be numeric, got {pr_number!r}")
    return f"chore(version): bump VERSION to {normalized} (PR #{pr}) [skip ci]"


def parse_bump_commit_subject(subject: str) -> tuple[str, str] | None:
    """Parse a bump commit subject into ``(version, pr_number)`` or ``None``."""

    match = _BUMP_SUBJECT_RE.fullmatch((subject or "").strip())
    if match is None:
        return None
    return match.group("version"), match.group("pr")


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


def _rev_exists(repo: Path, rev: str) -> bool:
    if not rev:
        return False
    return _run_git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}").returncode == 0


def _diff_quiet(repo: Path, left: str, right: str, path: str) -> bool:
    proc = _run_git(repo, "diff", "--quiet", left, right, "--", path)
    if proc.returncode in (0, 1):
        return proc.returncode == 0
    raise VersionError(f"git diff failed: {(proc.stderr or proc.stdout).strip()}")


def probe_git_state(
    repo: Path,
    *,
    base_sha: str = "",
    merged_sha: str = "",
    pr_number: str = "",
) -> GitState:
    """Inspect ``VERSION`` history around a merged PR.

    * ``version_changed`` is true when the PR itself changed ``VERSION`` (base
      vs merged commit) or when a non-bump commit changed ``VERSION`` after the
      merge (for example a concurrent manual override); the latter is treated
      conservatively as an intentional manual bump.
    * ``already_bumped`` is true when a previous workflow run already pushed a
      canonical bump commit for *pr_number* after the merge commit (re-run
      idempotency). Bump commits for other PR numbers do not set it, so queued
      merges still bump from the current ``main`` version.
    """

    repo = Path(repo)
    warnings: list[str] = []
    merged = (merged_sha or "").strip() or "HEAD"
    if not _rev_exists(repo, merged):
        raise VersionError(f"merged commit {merged!r} is not available in {repo}")
    version_changed = False
    base = (base_sha or "").strip()
    if base:
        if _rev_exists(repo, base):
            if not _diff_quiet(repo, base, merged, VERSION_FILENAME):
                version_changed = True
        else:
            warnings.append(
                f"base commit {base} is unavailable; assuming the PR did not change {VERSION_FILENAME}"
            )
    already_bumped = False
    pr = str(pr_number or "").strip()
    if pr:
        log = _run_git(repo, "log", "--format=%s", f"{merged}..HEAD", "--", VERSION_FILENAME)
        if log.returncode != 0:
            raise VersionError(f"git log failed: {(log.stderr or log.stdout).strip()}")
        for subject in log.stdout.splitlines():
            parsed = parse_bump_commit_subject(subject)
            if parsed is None:
                version_changed = True
            elif parsed[1] == pr:
                already_bumped = True
    return GitState(
        version_changed=version_changed,
        already_bumped=already_bumped,
        warnings=tuple(warnings),
    )


# -- CLI -------------------------------------------------------------------


def read_version_file(path: Path) -> str:
    if not path.is_file():
        raise VersionError(f"{VERSION_FILENAME} file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def github_output_lines(decision: BumpDecision) -> list[str]:
    return [
        f"action={decision.action}",
        f"reason={decision.reason}",
        f"current={decision.current}",
        f"next={decision.next}",
        f"bump={decision.bump}",
    ]


def write_github_output(path: Path, decision: BumpDecision) -> None:
    """Append ``key=value`` lines to a ``$GITHUB_OUTPUT`` file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for line in github_output_lines(decision):
            handle.write(line + "\n")


def _parse_bool_flag(value: str) -> bool:
    text = (value or "").strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off", ""):
        return False
    raise VersionError(f"expected true or false, got {value!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="autopilot-versioning",
        description="Compute the next framework VERSION for a merged PR",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    decide = sub.add_parser("decide", help="decide whether/how to bump VERSION")
    decide.add_argument(
        "--version-file",
        default=VERSION_FILENAME,
        help=f"path to the VERSION file (default: {VERSION_FILENAME})",
    )
    decide.add_argument("--version", default=None, help="current version text (overrides --version-file)")
    decide.add_argument("--repo", default=".", help="repository directory for git history probing (default: .)")
    decide.add_argument("--labels", default="", help="comma-separated PR label names")
    decide.add_argument(
        "--version-changed",
        default="false",
        help="true when VERSION changed in the merged PR itself (manual override)",
    )
    decide.add_argument(
        "--already-bumped",
        default="false",
        help="true when a previous run already pushed a bump commit for this PR",
    )
    decide.add_argument("--base-sha", default="", help="base branch SHA before the PR merge")
    decide.add_argument("--merged-sha", default="", help="merge commit SHA on main (default: HEAD)")
    decide.add_argument("--pr-number", default="", help="merged PR number for idempotency detection")
    decide.add_argument("--actor", default="", help="GitHub actor that triggered the workflow")
    decide.add_argument(
        "--github-output",
        default="",
        help="append action/reason/current/next/bump outputs to this file ($GITHUB_OUTPUT)",
    )
    subject = sub.add_parser("commit-subject", help="print the canonical VERSION bump commit subject")
    subject.add_argument("--version", required=True, help="new VERSION value")
    subject.add_argument("--pr", required=True, help="merged PR number")
    return parser


def _resolve_current_version(args: argparse.Namespace) -> str:
    if args.version is not None:
        return args.version
    repo = Path(args.repo).expanduser()
    version_path = Path(args.version_file)
    if not version_path.is_absolute():
        version_path = repo / version_path
    return read_version_file(version_path)


def _run_decide(args: argparse.Namespace) -> int:
    version_changed = _parse_bool_flag(args.version_changed)
    already_bumped = _parse_bool_flag(args.already_bumped)
    if args.base_sha or args.merged_sha or args.pr_number:
        state = probe_git_state(
            Path(args.repo).expanduser(),
            base_sha=args.base_sha,
            merged_sha=args.merged_sha,
            pr_number=args.pr_number,
        )
        for warning in state.warnings:
            print(f"::warning::{warning}")
        version_changed = version_changed or state.version_changed
        already_bumped = already_bumped or state.already_bumped
    current = _resolve_current_version(args)
    decision = decide_bump(
        current,
        labels=args.labels,
        version_changed=version_changed,
        already_bumped=already_bumped,
        actor=args.actor,
    )
    if decision.action == "bump":
        print(f"versioning: bump {decision.current} -> {decision.next} ({decision.reason})")
    else:
        print(f"versioning: skip bump at {decision.current} ({decision.reason})")
    if args.github_output:
        write_github_output(Path(args.github_output), decision)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "decide":
            return _run_decide(args)
        if args.command == "commit-subject":
            print(bump_commit_subject(args.version, args.pr))
            return 0
    except VersionError as exc:
        print(f"versioning: error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
