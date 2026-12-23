import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from autopilot_lane import versioning
from autopilot_lane.versioning import (
    BOT_EMAIL,
    VersionError,
    bump_commit_subject,
    bump_version,
    decide_pr_bump,
    github_output_lines,
    is_bump_commit,
    parse_bump_labels,
    parse_version,
    probe_pr_state,
    validate_manual_pr,
    validate_merge_gate,
)

ROOT = Path(__file__).resolve().parents[1]

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def git(repo: Path, *args: str, env: dict | None = None) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        env={**GIT_ENV, **(env or {})},
        check=True,
    )
    return proc.stdout.strip()


def commit_all(repo: Path, message: str, *, env: dict | None = None) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message, env=env)
    return git(repo, "rev-parse", "HEAD")


def init_repo_with_main(path: Path, version: str = "0.3.3") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    (path / "VERSION").write_text(version + "\n", encoding="utf-8")
    commit_all(path, "init")
    # Simulate a fetched origin/main ref for probe_pr_state.
    git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    return path


def advance_origin_main(repo: Path, version: str) -> str:
    """Commit a new VERSION on main and update origin/main (without moving PR branch)."""

    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    git(repo, "switch", "-q", "main")
    (repo / "VERSION").write_text(version + "\n", encoding="utf-8")
    sha = commit_all(repo, f"main version {version}")
    git(repo, "update-ref", "refs/remotes/origin/main", sha)
    git(repo, "switch", "-q", branch)
    return sha


class ParseAndBumpTests(unittest.TestCase):
    def test_parse_version_accepts_strict_semver(self) -> None:
        self.assertEqual(parse_version("0.3.3"), (0, 3, 3))
        self.assertEqual(parse_version(" 1.20.345\n"), (1, 20, 345))
        self.assertEqual(parse_version("0.0.0"), (0, 0, 0))

    def test_parse_version_rejects_malformed(self) -> None:
        bad_values = [
            "",
            "1",
            "1.2",
            "1.2.3.4",
            "v1.2.3",
            "1.2.x",
            "01.2.3",
            "1.02.3",
            "1.2.03",
            "1.2.3-rc1",
            "1.2.3+meta",
            "-1.2.3",
        ]
        for bad in bad_values:
            with self.subTest(bad=bad), self.assertRaises(VersionError) as ctx:
                parse_version(bad)
            self.assertIn("MAJOR.MINOR.PATCH", str(ctx.exception))

    def test_bump_version(self) -> None:
        self.assertEqual(bump_version("0.3.3"), "0.3.4")
        self.assertEqual(bump_version("0.3.3", "patch"), "0.3.4")
        self.assertEqual(bump_version("0.3.3", "minor"), "0.4.0")
        self.assertEqual(bump_version("0.3.3", "major"), "1.0.0")
        self.assertEqual(bump_version("1.9.9", "minor"), "1.10.0")
        self.assertEqual(bump_version("1.9.9", "patch"), "1.9.10")
        with self.assertRaises(VersionError):
            bump_version("0.3.3", "huge")
        with self.assertRaises(VersionError):
            bump_version("bad", "patch")


class LabelTests(unittest.TestCase):
    def test_default_is_patch(self) -> None:
        self.assertEqual(parse_bump_labels([]), "patch")
        self.assertEqual(parse_bump_labels(None), "patch")
        self.assertEqual(parse_bump_labels(["bug", "local", "versioning"]), "patch")
        self.assertEqual(parse_bump_labels(["", "  "]), "patch")
        self.assertEqual(parse_bump_labels(["bump"]), "patch")

    def test_supported_labels(self) -> None:
        cases = [
            ("bump:major", "major"),
            ("bump:minor", "minor"),
            ("bump:patch", "patch"),
            (" Bump:Minor ", "minor"),
        ]
        for label, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(parse_bump_labels([label, "local"]), expected)

    def test_comma_string_and_case(self) -> None:
        self.assertEqual(parse_bump_labels("local, bump:minor"), "minor")
        self.assertEqual(parse_bump_labels(["bump:minor", "BUMP:MINOR"]), "minor")

    def test_conflicting_labels_use_deterministic_precedence(self) -> None:
        self.assertEqual(parse_bump_labels(["bump:patch", "bump:minor"]), "minor")
        self.assertEqual(parse_bump_labels(["bump:minor", "bump:major"]), "major")
        self.assertEqual(parse_bump_labels(["bump:patch", "bump:minor", "bump:major"]), "major")
        self.assertEqual(parse_bump_labels("bump:patch,bump:minor"), "minor")

    def test_unknown_bump_label_fails_clearly(self) -> None:
        for labels in (["bump:typo"], ["local", "bump:huge"], "bump:skip"):
            with self.subTest(labels=labels), self.assertRaises(VersionError) as ctx:
                parse_bump_labels(labels)
            self.assertIn("bump", str(ctx.exception))
            self.assertIn("supported labels", str(ctx.exception))


class CommitSubjectTests(unittest.TestCase):
    def test_bump_commit_subject(self) -> None:
        self.assertEqual(
            bump_commit_subject("1.2.3"), "chore(version): bump VERSION to 1.2.3"
        )
        with self.assertRaises(VersionError):
            bump_commit_subject("1.2")

    def test_is_bump_commit(self) -> None:
        self.assertTrue(is_bump_commit("chore(version): bump VERSION to 0.3.4"))
        self.assertTrue(is_bump_commit("anything", "github-actions[bot]", "x@example.com"))
        self.assertTrue(is_bump_commit("anything", "Someone", BOT_EMAIL))
        self.assertFalse(is_bump_commit("feat: add feature", "Owner", "owner@example.com"))
        self.assertFalse(is_bump_commit("chore: something", "Owner", "owner@example.com"))


class DecideTests(unittest.TestCase):
    def test_no_bump_yet_writes_target(self) -> None:
        decision = decide_pr_bump("0.3.3", "0.3.3", labels=["local"])
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.reason, "no-bump-yet")
        self.assertEqual(decision.target, "0.3.4")
        self.assertEqual(decision.bump, "patch")

    def test_no_bump_yet_uses_label(self) -> None:
        cases = [
            (["bump:minor"], "0.4.0", "minor"),
            (["bump:major"], "1.0.0", "major"),
            (["bump:patch"], "0.3.4", "patch"),
            (["bump:minor", "bump:major"], "1.0.0", "major"),
        ]
        for labels, target, bump in cases:
            with self.subTest(labels=labels):
                decision = decide_pr_bump("0.3.3", "0.3.3", labels=labels)
                self.assertEqual(decision.action, "update")
                self.assertEqual(decision.target, target)
                self.assertEqual(decision.bump, bump)

    def test_bot_bump_at_target_is_idempotent_noop(self) -> None:
        decision = decide_pr_bump("0.3.3", "0.3.4", labels=["bump:patch"], changed_by="bot")
        self.assertEqual(decision.action, "noop")
        self.assertEqual(decision.reason, "already-at-target")
        self.assertEqual(decision.target, "0.3.4")

    def test_bot_bump_recomputed_when_label_changes(self) -> None:
        # Minor bump applied by bot, then owner changes label to major.
        decision = decide_pr_bump("0.3.3", "0.4.0", labels=["bump:major"], changed_by="bot")
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.reason, "recompute-bot-bump")
        self.assertEqual(decision.target, "1.0.0")
        # Changing from minor to patch recomputes downward to patch target (still > main).
        decision = decide_pr_bump("0.3.3", "0.4.0", labels=["bump:patch"], changed_by="bot")
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.target, "0.3.4")

    def test_bot_bump_recomputed_from_latest_main_when_stale_or_caught_up(self) -> None:
        decision = decide_pr_bump("0.4.0", "0.4.0", changed_by="bot")
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.reason, "recompute-bot-bump")
        self.assertEqual(decision.target, "0.4.1")
        decision = decide_pr_bump("0.5.0", "0.4.0", changed_by="bot")
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.target, "0.5.1")

    def test_manual_version_override_above_main_is_respected(self) -> None:
        decision = decide_pr_bump(
            "0.3.3", "0.4.0", labels=["bump:major"], changed_by="manual"
        )
        self.assertEqual(decision.action, "noop")
        self.assertEqual(decision.reason, "manual-override")
        self.assertEqual(decision.target, "1.0.0")

    def test_manual_minor_override_is_not_rewritten_to_patch(self) -> None:
        # Historical local task prompts asked agents to hand-bump VERSION to the
        # next minor (0.3.4 -> 0.4.0, 0.4.0 -> 0.5.0). Those are manual
        # overrides, so auto-bump preserves them while still computing the
        # default patch target for reference.
        decision = decide_pr_bump("0.3.4", "0.4.0", labels=["local"], changed_by="manual")
        self.assertEqual(decision.action, "noop")
        self.assertEqual(decision.reason, "manual-override")
        self.assertEqual(decision.target, "0.3.5")
        self.assertEqual(decision.bump, "patch")

    def test_default_patch_bump_at_current_history_version(self) -> None:
        # The bot's actual pre-merge bump on PR #23: 0.5.0 -> 0.5.1.
        decision = decide_pr_bump("0.5.0", "0.5.0", labels=["local"], changed_by="none")
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.reason, "no-bump-yet")
        self.assertEqual(decision.target, "0.5.1")

    def test_bot_bump_recomputed_to_patch_when_bump_label_removed(self) -> None:
        # Removing bump:minor leaves default labels; the unlabeled trigger
        # recomputes the bot's 0.4.0 back to the patch target 0.3.4.
        decision = decide_pr_bump("0.3.3", "0.4.0", labels=["local"], changed_by="bot")
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.reason, "recompute-bot-bump")
        self.assertEqual(decision.target, "0.3.4")
        self.assertEqual(decision.bump, "patch")

    def test_manual_version_equal_to_main_fails_clearly(self) -> None:
        with self.assertRaises(VersionError) as ctx:
            decide_pr_bump("0.3.3", "0.3.3", changed_by="manual")
        self.assertIn("manual VERSION 0.3.3 must be greater than main 0.3.3", str(ctx.exception))

    def test_manual_version_at_or_below_main_fails_clearly(self) -> None:
        with self.assertRaises(VersionError) as ctx:
            decide_pr_bump("0.4.0", "0.3.4", changed_by="manual")
        message = str(ctx.exception)
        self.assertIn("manual VERSION 0.3.4 must be greater than main 0.4.0", message)
        self.assertIn("bump labels", message)

    def test_stale_branch_without_version_change_updates_to_target(self) -> None:
        decision = decide_pr_bump("0.3.4", "0.3.3", changed_by="none")
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.reason, "stale-branch")
        self.assertEqual(decision.target, "0.3.5")

    def test_unexplained_greater_version_is_respected(self) -> None:
        decision = decide_pr_bump("0.3.3", "0.4.0", changed_by="none")
        self.assertEqual(decision.action, "noop")
        self.assertEqual(decision.reason, "existing-greater-version")

    def test_invalid_inputs_fail_even_on_noop_paths(self) -> None:
        with self.assertRaises(VersionError):
            decide_pr_bump("0.3", "0.3.4")
        with self.assertRaises(VersionError):
            decide_pr_bump("0.3.3", "bad")
        with self.assertRaises(VersionError):
            decide_pr_bump("0.3.3", "0.3.4", labels=["bump:typo"])
        with self.assertRaises(VersionError):
            decide_pr_bump("0.3.3", "0.4.0", changed_by="manual-ish")

    def test_github_output_lines(self) -> None:
        decision = decide_pr_bump("1.2.3", "1.2.3", labels=["bump:minor"])
        self.assertEqual(
            github_output_lines(decision),
            [
                "action=update",
                "reason=no-bump-yet",
                "main=1.2.3",
                "current=1.2.3",
                "target=1.3.0",
                "bump=minor",
            ],
        )


class GateTests(unittest.TestCase):
    def test_greater_version_passes(self) -> None:
        message = validate_merge_gate("0.3.3", "0.3.4")
        self.assertIn("0.3.4", message)
        self.assertIn("0.3.3", message)
        self.assertIn("greater", message)
        self.assertIn("greater", validate_merge_gate("0.3.3", "1.0.0"))
        self.assertIn("greater", validate_merge_gate("0.3.3", "0.4.0"))

    def test_equal_or_lower_fails_with_actionable_message(self) -> None:
        for main, current in (("0.3.4", "0.3.4"), ("0.4.0", "0.3.9"), ("1.0.0", "0.9.9")):
            with self.subTest(main=main, current=current), self.assertRaises(VersionError) as ctx:
                validate_merge_gate(main, current)
            self.assertEqual(
                str(ctx.exception),
                f"VERSION {current} must be greater than main {main}; add a bump before merge",
            )

    def test_invalid_version_fails(self) -> None:
        with self.assertRaises(VersionError):
            validate_merge_gate("0.3.3", "0.3")
        with self.assertRaises(VersionError):
            validate_merge_gate("bad", "0.3.4")


class ManualPrTests(unittest.TestCase):
    def base_meta(self, **overrides):
        data = {
            "number": 23,
            "url": "https://github.com/gfx73/autopilot/pull/23",
            "state": "OPEN",
            "isDraft": True,
            "isCrossRepository": False,
            "headRefName": "local/task-23",
            "baseRefName": "main",
            "headRepository": {"name": "autopilot"},
            "headRepositoryOwner": {"login": "gfx73"},
            "labels": [{"name": "local"}, {"name": "bump:minor"}],
        }
        data.update(overrides)
        return data

    def test_valid_open_same_repo_pr_is_accepted(self) -> None:
        pr = validate_manual_pr(self.base_meta(), repo_slug="gfx73/autopilot")
        self.assertEqual(pr.number, 23)
        self.assertEqual(pr.url, "https://github.com/gfx73/autopilot/pull/23")
        self.assertEqual(pr.head_branch, "local/task-23")
        self.assertEqual(pr.base_branch, "main")
        self.assertEqual(pr.labels, ("local", "bump:minor"))
        self.assertEqual(
            pr.github_output_lines(),
            [
                "number=23",
                "url=https://github.com/gfx73/autopilot/pull/23",
                "head_branch=local/task-23",
                "base_branch=main",
                "labels=local,bump:minor",
            ],
        )

    def test_accepts_draft_and_string_head_repo_fields(self) -> None:
        pr = validate_manual_pr(
            self.base_meta(
                isDraft=True,
                headRepository="Autopilot",
                headRepositoryOwner="GFX73",
                state="open",
            ),
            repo_slug="gfx73/autopilot",
        )
        self.assertEqual(pr.head_branch, "local/task-23")

    def test_rejects_closed_merged_and_unknown_states(self) -> None:
        for state, fragment in (
            ("CLOSED", "closed"),
            ("MERGED", "merged"),
            ("WEIRD", "unsupported state"),
        ):
            with self.subTest(state=state), self.assertRaises(VersionError) as ctx:
                validate_manual_pr(self.base_meta(state=state))
            self.assertIn(fragment, str(ctx.exception))
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(self.base_meta(state="OPEN", mergedAt="2026-12-23T00:00:00Z"))
        self.assertIn("merged", str(ctx.exception))

    def test_rejects_fork_and_mismatched_head_repo(self) -> None:
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(
                self.base_meta(isCrossRepository=True), repo_slug="gfx73/autopilot"
            )
        self.assertIn("fork", str(ctx.exception))
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(
                self.base_meta(headRepository={"name": "other"}), repo_slug="gfx73/autopilot"
            )
        self.assertIn("refusing to bump fork PRs", str(ctx.exception))
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(
                self.base_meta(headRepositoryOwner={"login": "someone"}),
                repo_slug="gfx73/autopilot",
            )
        self.assertIn("refusing to bump fork PRs", str(ctx.exception))

    def test_rejects_missing_head_repository_info(self) -> None:
        data = self.base_meta()
        data.pop("headRepository")
        data.pop("headRepositoryOwner")
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(data, repo_slug="gfx73/autopilot")
        self.assertIn("head repository", str(ctx.exception))

    def test_rejects_non_main_base_and_main_head(self) -> None:
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(self.base_meta(baseRefName="release"))
        self.assertIn("not 'main'", str(ctx.exception))
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(self.base_meta(headRefName="main"))
        self.assertIn("refusing to push a version bump to main", str(ctx.exception))
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(self.base_meta(headRefName="MAIN"))
        self.assertIn("refusing to push a version bump to main", str(ctx.exception))
        with self.assertRaises(VersionError) as ctx:
            validate_manual_pr(self.base_meta(headRefName=""))
        self.assertIn("headRefName", str(ctx.exception))

    def test_rejects_invalid_number_and_non_object(self) -> None:
        for number in (0, -1, "23", None, True):
            with self.subTest(number=number), self.assertRaises(VersionError):
                validate_manual_pr(self.base_meta(number=number))
        with self.assertRaises(VersionError):
            validate_manual_pr(["not", "an", "object"])  # type: ignore[arg-type]
        with self.assertRaises(VersionError):
            validate_manual_pr(self.base_meta(), repo_slug="not-a-slug")

    def test_extracts_labels_and_defaults_bump_to_patch(self) -> None:
        pr = validate_manual_pr(self.base_meta(labels=[]), repo_slug="gfx73/autopilot")
        self.assertEqual(pr.labels, ())
        decision = decide_pr_bump("0.5.1", "0.5.1", labels=pr.labels)
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.target, "0.5.2")
        pr = validate_manual_pr(
            self.base_meta(labels=["local", {"name": "bump:major"}, {"ignored": True}]),
            repo_slug="gfx73/autopilot",
        )
        decision = decide_pr_bump("0.5.1", "0.5.1", labels=pr.labels)
        self.assertEqual(decision.target, "1.0.0")


class ProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = init_repo_with_main(self.root / "repo")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_no_pr_version_change(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "file.txt").write_text("x\n", encoding="utf-8")
        commit_all(self.repo, "add file")
        state = probe_pr_state(self.repo)
        self.assertEqual(state.main, "0.3.3")
        self.assertEqual(state.current, "0.3.3")
        self.assertEqual(state.changed_by, "none")

    def test_manual_version_change_detected(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.4.0\n", encoding="utf-8")
        commit_all(self.repo, "manual version bump")
        state = probe_pr_state(self.repo)
        self.assertEqual(state.current, "0.4.0")
        self.assertEqual(state.changed_by, "manual")

    def test_bot_version_commit_detected_by_subject(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, "chore(version): bump VERSION to 0.3.4")
        state = probe_pr_state(self.repo)
        self.assertEqual(state.changed_by, "bot")

    def test_bot_version_commit_detected_by_author(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(
            self.repo,
            "some automation message",
            env={
                "GIT_AUTHOR_NAME": "github-actions[bot]",
                "GIT_AUTHOR_EMAIL": BOT_EMAIL,
                "GIT_COMMITTER_NAME": "github-actions[bot]",
                "GIT_COMMITTER_EMAIL": BOT_EMAIL,
            },
        )
        state = probe_pr_state(self.repo)
        self.assertEqual(state.changed_by, "bot")

    def test_last_version_change_wins(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, "chore(version): bump VERSION to 0.3.4")
        (self.repo / "VERSION").write_text("0.5.0\n", encoding="utf-8")
        commit_all(self.repo, "manual override to 0.5.0")
        self.assertEqual(probe_pr_state(self.repo).changed_by, "manual")
        (self.repo / "VERSION").write_text("0.3.5\n", encoding="utf-8")
        commit_all(self.repo, "chore(version): bump VERSION to 0.3.5")
        self.assertEqual(probe_pr_state(self.repo).changed_by, "bot")

    def test_non_version_commit_does_not_change_detection(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, "chore(version): bump VERSION to 0.3.4")
        (self.repo / "file.txt").write_text("x\n", encoding="utf-8")
        commit_all(self.repo, "feat: unrelated")
        self.assertEqual(probe_pr_state(self.repo).changed_by, "bot")

    def test_main_advancing_makes_unchanged_branch_stale(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "file.txt").write_text("x\n", encoding="utf-8")
        commit_all(self.repo, "add file")
        advance_origin_main(self.repo, "0.3.4")
        state = probe_pr_state(self.repo)
        self.assertEqual(state.main, "0.3.4")
        self.assertEqual(state.current, "0.3.3")
        self.assertEqual(state.changed_by, "none")
        # plan reacts to the stale branch.
        decision = decide_pr_bump(state.main, state.current, changed_by=state.changed_by)
        self.assertEqual(decision.action, "update")
        self.assertEqual(decision.target, "0.3.5")

    def test_missing_main_ref_fails_clearly(self) -> None:
        with self.assertRaises(VersionError) as ctx:
            probe_pr_state(self.repo, main_ref="origin/does-not-exist")
        self.assertIn("could not read VERSION", str(ctx.exception))

    def test_missing_version_file_fails_clearly(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").unlink()
        commit_all(self.repo, "remove version")
        with self.assertRaises(VersionError) as ctx:
            probe_pr_state(self.repo)
        self.assertIn("VERSION", str(ctx.exception))


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = init_repo_with_main(self.root / "repo")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = versioning.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_plan_updates_and_writes_github_output(self) -> None:
        output = self.root / "github-output"
        code, out, err = self.run_cli(
            "plan",
            "--repo",
            str(self.repo),
            "--labels",
            "local,bump:minor",
            "--github-output",
            str(output),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("update VERSION 0.3.3 -> 0.4.0", out)
        self.assertEqual(
            output.read_text(encoding="utf-8").splitlines(),
            [
                "action=update",
                "reason=no-bump-yet",
                "main=0.3.3",
                "current=0.3.3",
                "target=0.4.0",
                "bump=minor",
            ],
        )

    def test_plan_noop_after_bot_bump_at_target(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, "chore(version): bump VERSION to 0.3.4")
        output = self.root / "out"
        code, out, err = self.run_cli(
            "plan", "--repo", str(self.repo), "--labels", "bump:patch", "--github-output", str(output)
        )
        self.assertEqual(code, 0, err)
        self.assertIn("noop", out)
        self.assertIn("already-at-target", out)
        lines = output.read_text(encoding="utf-8").splitlines()
        self.assertIn("action=noop", lines)
        self.assertIn("target=0.3.4", lines)

    def test_plan_respects_manual_override(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.5.0\n", encoding="utf-8")
        commit_all(self.repo, "manual version bump")
        code, out, err = self.run_cli("plan", "--repo", str(self.repo), "--labels", "bump:major")
        self.assertEqual(code, 0, err)
        self.assertIn("noop", out)
        self.assertIn("manual-override", out)

    def test_plan_fails_on_bad_manual_version_and_bad_labels(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3\n", encoding="utf-8")
        commit_all(self.repo, "manual bad version")
        code, out, err = self.run_cli("plan", "--repo", str(self.repo))
        self.assertEqual(code, 2)
        self.assertIn("MAJOR.MINOR.PATCH", err)
        self.assertEqual(out, "")

        code, out, err = self.run_cli("plan", "--repo", str(self.repo), "--labels", "bump:typo")
        self.assertEqual(code, 2)
        self.assertIn("unknown bump label", err)

    def test_plan_manual_conflict_fails(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        advance_origin_main(self.repo, "0.4.0")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, "manual version bump")
        code, out, err = self.run_cli("plan", "--repo", str(self.repo))
        self.assertEqual(code, 2)
        self.assertIn("must be greater than main 0.4.0", err)
        # A manual edit equal to main is a collision, not "no bump yet".
        (self.repo / "VERSION").write_text("0.4.0\n", encoding="utf-8")
        commit_all(self.repo, "manual version equals main")
        code, out, err = self.run_cli("plan", "--repo", str(self.repo))
        self.assertEqual(code, 2)
        self.assertIn("manual VERSION 0.4.0 must be greater than main 0.4.0", err)

    def test_plan_changed_by_override(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, "chore(version): bump VERSION to 0.3.4")
        code, out, err = self.run_cli(
            "plan", "--repo", str(self.repo), "--labels", "bump:minor", "--changed-by", "manual"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("manual-override", out)

    def test_gate_passes_when_greater(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, "bump")
        code, out, err = self.run_cli("gate", "--repo", str(self.repo))
        self.assertEqual(code, 0, err)
        self.assertIn("VERSION 0.3.4 is greater than main 0.3.3", out)

    def test_gate_fails_with_clear_message_when_equal(self) -> None:
        code, out, err = self.run_cli("gate", "--repo", str(self.repo))
        self.assertEqual(code, 2)
        self.assertIn(
            "VERSION 0.3.3 must be greater than main 0.3.3; add a bump before merge", err
        )
        self.assertEqual(out, "")

    def test_gate_compares_against_latest_main_not_stale_base(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, "bump")
        advance_origin_main(self.repo, "0.3.4")
        code, out, err = self.run_cli("gate", "--repo", str(self.repo))
        self.assertEqual(code, 2)
        self.assertIn(
            "VERSION 0.3.4 must be greater than main 0.3.4; add a bump before merge", err
        )

    def test_gate_fails_on_invalid_version(self) -> None:
        git(self.repo, "switch", "-qc", "feature")
        (self.repo / "VERSION").write_text("v1.0\n", encoding="utf-8")
        commit_all(self.repo, "bad version")
        code, out, err = self.run_cli("gate", "--repo", str(self.repo))
        self.assertEqual(code, 2)
        self.assertIn("MAJOR.MINOR.PATCH", err)

    def test_manual_pr_subcommand_validates_and_writes_outputs(self) -> None:
        metadata = {
            "number": 23,
            "url": "https://github.com/gfx73/autopilot/pull/23",
            "state": "OPEN",
            "isDraft": False,
            "isCrossRepository": False,
            "headRefName": "local/task-23",
            "baseRefName": "main",
            "headRepository": {"name": "autopilot"},
            "headRepositoryOwner": {"login": "gfx73"},
            "labels": [{"name": "local"}, {"name": "bump:patch"}],
        }
        meta_file = self.root / "meta.json"
        meta_file.write_text(__import__("json").dumps(metadata), encoding="utf-8")
        output = self.root / "manual-output"
        code, out, err = self.run_cli(
            "manual-pr",
            "--input",
            str(meta_file),
            "--repo-slug",
            "gfx73/autopilot",
            "--github-output",
            str(output),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("manual bump PR #23", out)
        self.assertIn("bump:patch", out)
        self.assertEqual(
            output.read_text(encoding="utf-8").splitlines(),
            [
                "number=23",
                "url=https://github.com/gfx73/autopilot/pull/23",
                "head_branch=local/task-23",
                "base_branch=main",
                "labels=local,bump:patch",
            ],
        )

    def test_manual_pr_subcommand_reads_stdin_and_rejects_bad_pr(self) -> None:
        import json
        from unittest import mock

        metadata = {
            "number": 23,
            "state": "OPEN",
            "headRefName": "local/task-23",
            "baseRefName": "release",
            "isCrossRepository": False,
            "headRepository": {"name": "autopilot"},
            "headRepositoryOwner": {"login": "gfx73"},
            "labels": [],
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(metadata))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = versioning.main(["manual-pr", "--repo-slug", "gfx73/autopilot"])
        self.assertEqual(code, 2)
        self.assertIn("not 'main'", err.getvalue())
        self.assertEqual(out.getvalue(), "")

        # Invalid JSON fails clearly instead of raising a traceback.
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin", io.StringIO("{not json")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = versioning.main(["manual-pr"])
        self.assertEqual(code, 2)
        self.assertIn("could not parse PR metadata JSON", err.getvalue())

    def test_commit_subject_subcommand(self) -> None:
        code, out, err = self.run_cli("commit-subject", "--version", "0.3.4")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "chore(version): bump VERSION to 0.3.4")
        code, _, err = self.run_cli("commit-subject", "--version", "0.3")
        self.assertEqual(code, 2)
        self.assertIn("MAJOR.MINOR.PATCH", err)

    def test_module_runs_as_script(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "autopilot_lane.versioning",
                "plan",
                "--repo",
                str(self.repo),
                "--labels",
                "bump:minor",
            ],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("0.3.3 -> 0.4.0", proc.stdout)


if __name__ == "__main__":
    unittest.main()
