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
    VersionError,
    bump_commit_subject,
    bump_version,
    decide_bump,
    github_output_lines,
    parse_bump_commit_subject,
    parse_bump_labels,
    parse_version,
    probe_git_state,
)

ROOT = Path(__file__).resolve().parents[1]

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=repo, text=True, capture_output=True, env=GIT_ENV, check=True
    )
    return proc.stdout.strip()


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def init_version_repo(path: Path, version: str = "0.3.3") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    (path / "VERSION").write_text(version + "\n", encoding="utf-8")
    commit_all(path, "init")
    return path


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
    def test_no_version_labels_returns_none(self) -> None:
        self.assertIsNone(parse_bump_labels([]))
        self.assertIsNone(parse_bump_labels(None))
        self.assertIsNone(parse_bump_labels(["bug", "local", "versioning"]))
        self.assertIsNone(parse_bump_labels(["", "  "]))
        self.assertIsNone(parse_bump_labels(["version"]))

    def test_supported_labels(self) -> None:
        cases = [
            ("version:major", "major"),
            ("version:minor", "minor"),
            ("version:patch", "patch"),
            ("version:skip", "skip"),
            (" Version:Minor ", "minor"),
        ]
        for label, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(parse_bump_labels([label, "local"]), expected)

    def test_comma_string_and_duplicate_labels(self) -> None:
        self.assertEqual(parse_bump_labels("local, version:minor"), "minor")
        self.assertEqual(parse_bump_labels(["version:minor", "VERSION:MINOR"]), "minor")

    def test_conflicts_and_unknown_labels_raise(self) -> None:
        cases = [
            ["version:major", "version:minor"],
            ["version:skip", "version:patch"],
            ["version:typo"],
            "version:skip,version:minor",
        ]
        for labels in cases:
            with self.subTest(labels=labels), self.assertRaises(VersionError) as ctx:
                parse_bump_labels(labels)
            self.assertIn("version", str(ctx.exception))


class DecideTests(unittest.TestCase):
    def test_default_patch_bump(self) -> None:
        decision = decide_bump("0.3.3", labels=["local"], version_changed=False, actor="owner")
        self.assertEqual(decision.action, "bump")
        self.assertEqual(decision.reason, "default-patch")
        self.assertEqual(decision.current, "0.3.3")
        self.assertEqual(decision.bump, "patch")
        self.assertEqual(decision.next, "0.3.4")

    def test_label_overrides(self) -> None:
        cases = [
            ("version:major", "1.0.0", "major"),
            ("version:minor", "0.4.0", "minor"),
            ("version:patch", "0.3.4", "patch"),
        ]
        for label, expected_next, expected_bump in cases:
            with self.subTest(label=label):
                decision = decide_bump("0.3.3", labels=["local", label], actor="owner")
                self.assertEqual(decision.action, "bump")
                self.assertEqual(decision.bump, expected_bump)
                self.assertEqual(decision.next, expected_next)
                self.assertEqual(decision.reason, f"label-{expected_bump}")

    def test_skip_label(self) -> None:
        decision = decide_bump("0.3.3", labels=["version:skip"], actor="owner")
        self.assertEqual(decision.action, "skip")
        self.assertEqual(decision.reason, "skip-label")
        self.assertEqual(decision.current, "0.3.3")
        self.assertEqual(decision.next, "")
        self.assertEqual(decision.bump, "")

    def test_manual_version_change_wins_over_labels(self) -> None:
        decision = decide_bump(
            "0.3.3", labels=["version:major"], version_changed=True, actor="owner"
        )
        self.assertEqual(decision.action, "skip")
        self.assertEqual(decision.reason, "manual-version-change")
        self.assertEqual(decision.next, "")

    def test_bot_actor_is_skipped(self) -> None:
        decision = decide_bump(
            "0.3.3", labels=["version:major"], version_changed=False, actor="github-actions[bot]"
        )
        self.assertEqual(decision.action, "skip")
        self.assertEqual(decision.reason, "bot-actor")

    def test_already_bumped_is_skipped(self) -> None:
        decision = decide_bump(
            "0.3.4", labels=["version:minor"], already_bumped=True, actor="owner"
        )
        self.assertEqual(decision.action, "skip")
        self.assertEqual(decision.reason, "already-bumped")
        self.assertEqual(decision.current, "0.3.4")
        self.assertEqual(decision.next, "")

    def test_malformed_version_fails_even_when_skipping(self) -> None:
        with self.assertRaises(VersionError):
            decide_bump("0.3", version_changed=True, actor="owner")
        with self.assertRaises(VersionError):
            decide_bump("not-a-version", actor="github-actions[bot]")

    def test_invalid_labels_fail_even_when_skipping(self) -> None:
        with self.assertRaises(VersionError):
            decide_bump("0.3.3", labels=["version:typo"], version_changed=True, actor="owner")
        with self.assertRaises(VersionError):
            decide_bump("0.3.3", labels=["version:skip", "version:minor"], actor="github-actions[bot]")
        with self.assertRaises(VersionError):
            decide_bump("0.3.3", labels=["version:major", "version:minor"], already_bumped=True)

    def test_github_output_lines_are_plain_key_value(self) -> None:
        decision = decide_bump("1.2.3", labels=["version:minor"], actor="owner")
        self.assertEqual(
            github_output_lines(decision),
            [
                "action=bump",
                "reason=label-minor",
                "current=1.2.3",
                "next=1.3.0",
                "bump=minor",
            ],
        )


class CliTests(unittest.TestCase):
    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = versioning.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_decide_bump_writes_github_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "VERSION").write_text("0.3.3\n", encoding="utf-8")
            output = root / "github-output"
            code, out, err = self.run_cli(
                "decide",
                "--version-file",
                str(root / "VERSION"),
                "--labels",
                "local,version:minor",
                "--version-changed",
                "false",
                "--actor",
                "owner",
                "--github-output",
                str(output),
            )
            self.assertEqual(code, 0, err)
            self.assertIn("0.3.3 -> 0.4.0", out)
            self.assertEqual(
                output.read_text(encoding="utf-8").splitlines(),
                [
                    "action=bump",
                    "reason=label-minor",
                    "current=0.3.3",
                    "next=0.4.0",
                    "bump=minor",
                ],
            )

    def test_decide_skip_manual_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "VERSION").write_text("0.3.3\n", encoding="utf-8")
            output = root / "github-output"
            code, out, err = self.run_cli(
                "decide",
                "--version-file",
                str(root / "VERSION"),
                "--labels",
                "version:major",
                "--version-changed",
                "true",
                "--actor",
                "owner",
                "--github-output",
                str(output),
            )
            self.assertEqual(code, 0, err)
            self.assertIn("skip bump at 0.3.3 (manual-version-change)", out)
            lines = output.read_text(encoding="utf-8").splitlines()
            self.assertIn("action=skip", lines)
            self.assertIn("reason=manual-version-change", lines)
            self.assertIn("next=", lines)

    def test_decide_skip_already_bumped(self) -> None:
        code, out, err = self.run_cli(
            "decide",
            "--version",
            "0.3.4",
            "--labels",
            "version:major",
            "--already-bumped",
            "true",
            "--actor",
            "owner",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("skip bump at 0.3.4 (already-bumped)", out)

    def test_decide_fails_clearly_on_malformed_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "VERSION").write_text("0.3\n", encoding="utf-8")
            code, out, err = self.run_cli("decide", "--version-file", str(root / "VERSION"))
            self.assertEqual(code, 2)
            self.assertIn("MAJOR.MINOR.PATCH", err)
            self.assertIn("'0.3'", err)
            self.assertEqual(out, "")

    def test_decide_fails_on_missing_version_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_cli(
                "decide", "--version-file", str(Path(tmp) / "VERSION")
            )
            self.assertEqual(code, 2)
            self.assertIn("not found", err)

    def test_decide_fails_on_conflicting_labels(self) -> None:
        code, out, err = self.run_cli(
            "decide", "--version", "1.2.3", "--labels", "version:skip,version:minor"
        )
        self.assertEqual(code, 2)
        self.assertIn("conflicting version labels", err)

    def test_invalid_version_changed_flag(self) -> None:
        code, out, err = self.run_cli(
            "decide", "--version", "1.2.3", "--version-changed", "maybe"
        )
        self.assertEqual(code, 2)
        self.assertIn("true or false", err)

    def test_module_runs_as_script(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "autopilot_lane.versioning",
                "decide",
                "--version",
                "0.3.3",
                "--labels",
                "version:minor",
            ],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("0.3.3 -> 0.4.0", proc.stdout)

    def test_commit_subject_subcommand(self) -> None:
        code, out, err = self.run_cli(
            "commit-subject", "--version", "0.3.4", "--pr", "42"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            out.strip(), "chore(version): bump VERSION to 0.3.4 (PR #42) [skip ci]"
        )
        code, _, err = self.run_cli(
            "commit-subject", "--version", "0.3", "--pr", "42"
        )
        self.assertEqual(code, 2)
        self.assertIn("MAJOR.MINOR.PATCH", err)


class CommitSubjectTests(unittest.TestCase):
    def test_bump_commit_subject_roundtrip(self) -> None:
        subject = bump_commit_subject("1.2.3", 17)
        self.assertEqual(subject, "chore(version): bump VERSION to 1.2.3 (PR #17) [skip ci]")
        self.assertEqual(parse_bump_commit_subject(subject), ("1.2.3", "17"))
        self.assertIsNone(parse_bump_commit_subject("Merge pull request #17"))
        self.assertIsNone(parse_bump_commit_subject("feat: something"))
        self.assertIsNone(
            parse_bump_commit_subject("chore(version): bump VERSION to 1.2.3 [skip ci]")
        )

    def test_bump_commit_subject_validates_inputs(self) -> None:
        with self.assertRaises(VersionError):
            bump_commit_subject("1.2", 5)
        with self.assertRaises(VersionError):
            bump_commit_subject("1.2.3", "abc")


class GitProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = init_version_repo(self.root / "repo")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def merge_feature(self, name: str, *, change_version: str | None = None, message: str = "feature") -> str:
        git(self.repo, "switch", "-qc", name)
        (self.repo / f"{name}.txt").write_text(message + "\n", encoding="utf-8")
        if change_version is not None:
            (self.repo / "VERSION").write_text(change_version + "\n", encoding="utf-8")
        commit_all(self.repo, message)
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "merge", "--no-ff", "-q", name, "-m", f"Merge {name}")
        return git(self.repo, "rev-parse", "HEAD")

    def test_clean_merge_needs_bump(self) -> None:
        base = git(self.repo, "rev-parse", "HEAD")
        merged = self.merge_feature("p1")
        state = probe_git_state(self.repo, base_sha=base, merged_sha=merged, pr_number="1")
        self.assertFalse(state.version_changed)
        self.assertFalse(state.already_bumped)
        self.assertEqual(state.warnings, ())

    def test_pr_changing_version_is_manual_override(self) -> None:
        base = git(self.repo, "rev-parse", "HEAD")
        merged = self.merge_feature("p1", change_version="0.4.0", message="manual minor")
        state = probe_git_state(self.repo, base_sha=base, merged_sha=merged, pr_number="1")
        self.assertTrue(state.version_changed)
        self.assertFalse(state.already_bumped)

    def test_previous_bump_commit_for_same_pr_is_detected(self) -> None:
        base = git(self.repo, "rev-parse", "HEAD")
        merged = self.merge_feature("p1")
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, bump_commit_subject("0.3.4", 1))
        state = probe_git_state(self.repo, base_sha=base, merged_sha=merged, pr_number="1")
        self.assertFalse(state.version_changed)
        self.assertTrue(state.already_bumped)

    def test_other_pr_bump_does_not_mark_this_pr_already_bumped(self) -> None:
        base = git(self.repo, "rev-parse", "HEAD")
        merged = self.merge_feature("p2")
        # Another PR's auto-bump commit lands on main after p2 merged.
        (self.repo / "VERSION").write_text("0.3.4\n", encoding="utf-8")
        commit_all(self.repo, bump_commit_subject("0.3.4", 1))
        state = probe_git_state(self.repo, base_sha=base, merged_sha=merged, pr_number="2")
        self.assertFalse(state.version_changed)
        self.assertFalse(state.already_bumped)

    def test_unrecorded_version_change_after_merge_is_manual_override(self) -> None:
        merged = self.merge_feature("p1")
        # Another commit changed VERSION after p1 merged (not a bump commit).
        (self.repo / "VERSION").write_text("1.0.0\n", encoding="utf-8")
        commit_all(self.repo, "manual version 1.0.0")
        state = probe_git_state(self.repo, merged_sha=merged, pr_number="1")
        self.assertTrue(state.version_changed)

    def test_missing_base_commit_warns_and_assumes_unchanged(self) -> None:
        merged = git(self.repo, "rev-parse", "HEAD")
        state = probe_git_state(
            self.repo, base_sha="deadbeef" * 5, merged_sha=merged, pr_number="1"
        )
        self.assertFalse(state.version_changed)
        self.assertTrue(any("unavailable" in warning for warning in state.warnings))

    def test_unknown_merged_commit_fails(self) -> None:
        with self.assertRaises(VersionError):
            probe_git_state(self.repo, merged_sha="deadbeef" * 5, pr_number="1")

    def test_cli_decide_uses_git_state(self) -> None:
        base = git(self.repo, "rev-parse", "HEAD")
        merged = self.merge_feature("p1")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            out = io.StringIO()
            err = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = versioning.main(
                    [
                        "decide",
                        "--repo",
                        str(self.repo),
                        "--labels",
                        "version:minor",
                        "--base-sha",
                        base,
                        "--merged-sha",
                        merged,
                        "--pr-number",
                        "1",
                        "--actor",
                        "owner",
                        "--github-output",
                        str(output),
                    ]
                )
            self.assertEqual(code, 0, err.getvalue())
            self.assertIn("0.3.3 -> 0.4.0", out.getvalue())
            self.assertIn("action=bump", output.read_text(encoding="utf-8").splitlines())

    def test_cli_decide_skips_when_pr_changed_version(self) -> None:
        base = git(self.repo, "rev-parse", "HEAD")
        merged = self.merge_feature("p1", change_version="0.4.0", message="manual minor")
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = versioning.main(
                [
                    "decide",
                    "--repo",
                    str(self.repo),
                    "--base-sha",
                    base,
                    "--merged-sha",
                    merged,
                    "--pr-number",
                    "1",
                    "--actor",
                    "owner",
                ]
            )
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("skip bump at 0.4.0 (manual-version-change)", out.getvalue())


if __name__ == "__main__":
    unittest.main()
