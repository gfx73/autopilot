import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autopilot_lane.local_runner import LocalRunner, RunnerError, run_lock


FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")

state_path = os.environ.get("FAKE_GH_STATE")
if args[:2] == ["issue", "view"]:
    number = int(args[2])
    labels = json.loads(os.environ.get("FAKE_ISSUE_LABELS", '["approved", "local"]'))
    print(json.dumps({
        "number": number,
        "title": "Add widget tests",
        "body": "Add tests for the widget.",
        "labels": [{"name": name} for name in labels],
        "comments": [],
        "state": "OPEN",
    }))
elif args[:2] == ["issue", "edit"]:
    print("")
elif args[:2] == ["issue", "comment"]:
    print("")
elif args[:2] == ["issue", "list"]:
    print(json.dumps([{
        "number": 7,
        "title": "Add widget tests",
        "labels": [{"name": "approved"}, {"name": "local"}],
    }]))
elif args[:2] == ["pr", "create"]:
    print("https://example.test/pull/99")
elif args[:2] == ["auth", "status"]:
    print("ok")
else:
    print("unexpected gh args: " + " ".join(args), file=sys.stderr)
    sys.exit(1)
'''

FAKE_OPENCODE = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("opencode v2.2.5-fake")
    sys.exit(0)

with open(os.environ["FAKE_OPENCODE_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")
env_log = os.environ.get("FAKE_OPENCODE_ENV")
if env_log:
    with open(env_log, "w", encoding="utf-8") as fh:
        json.dump({"PWD": os.environ.get("PWD"), "cwd": os.getcwd()}, fh)

mode = os.environ.get("FAKE_OPENCODE_MODE", "changed")
repo = Path.cwd()
if mode == "changed":
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "widget.py").write_text("def widget():\n    return 'ok'\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_widget_extra.py").write_text(
        "from autopilot_lane.widget import widget\n\n\ndef test_widget():\n    assert widget() == 'ok'\n",
        encoding="utf-8",
    )
    result = {"status": "changed", "title": "Add widget helper", "summary": "Added widget and tests."}
elif mode == "noop":
    result = {"status": "noop", "title": "Nothing to do", "summary": "No changes were needed."}
elif mode == "fail":
    print("simulated agent failure", file=sys.stderr)
    sys.exit(3)
else:
    raise SystemExit(f"unknown FAKE_OPENCODE_MODE={mode}")

(repo / ".autopilot").mkdir(exist_ok=True)
(repo / ".autopilot" / "result.json").write_text(json.dumps(result), encoding="utf-8")
print("fake opencode finished")
'''


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=repo, text=True, capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
             "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com"},
        check=True,
    )


class LocalRunnerTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.remote = self.root / "remote.git"
        self.repo = self.root / "repo"
        subprocess.run(["git", "init", "--bare", "-q", str(self.remote)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        (self.repo / ".gitignore").write_text(".autopilot/\n__pycache__/\n", encoding="utf-8")
        (self.repo / "AGENTS.md").write_text("# test\n", encoding="utf-8")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "widget.py").write_text("def widget():\n    return 'ok'\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "initial")
        git(self.repo, "remote", "add", "origin", str(self.remote))
        git(self.repo, "push", "-q", "-u", "origin", "main")

        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.fake_gh = self.bin_dir / "gh"
        self.fake_gh.write_text(FAKE_GH, encoding="utf-8")
        self.fake_gh.chmod(0o755)
        self.fake_opencode = self.bin_dir / "opencode"
        self.fake_opencode.write_text(FAKE_OPENCODE, encoding="utf-8")
        self.fake_opencode.chmod(0o755)
        self.gh_log = self.root / "gh.log"
        self.opencode_log = self.root / "opencode.log"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make_runner(self, **kwargs) -> LocalRunner:
        return LocalRunner(
            self.repo,
            opencode_bin=str(self.fake_opencode),
            gh_bin=str(self.fake_gh),
            timeout_minutes=1,
            **kwargs,
        )

    def env(self, **extra: str) -> dict[str, str]:
        return {
            "FAKE_GH_LOG": str(self.gh_log),
            "FAKE_OPENCODE_LOG": str(self.opencode_log),
            **extra,
        }


class TaskModeTests(LocalRunnerTestBase):
    def test_task_claims_commits_pushes_and_opens_draft_pr(self) -> None:
        runner = self.make_runner()
        env_log = self.root / "opencode-env.json"
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_ENV=str(env_log)), clear=False):
            url = runner.task(7)

        self.assertEqual(url, "https://example.test/pull/99")
        env_data = json.loads(env_log.read_text())
        self.assertEqual(Path(env_data["PWD"]).resolve(), self.repo.resolve())
        self.assertEqual(Path(env_data["cwd"]).resolve(), self.repo.resolve())
        commands = [json.loads(line) for line in self.gh_log.read_text().splitlines()]
        self.assertIn(["issue", "view", "7", "--json", "number,title,body,labels,comments,state"], commands)
        self.assertIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)
        # On success local-wip stays until the PR is merged/closed to prevent reruns.
        self.assertNotIn(["issue", "edit", "7", "--remove-label", "local-wip"], commands)
        pr_calls = [cmd for cmd in commands if cmd[:2] == ["pr", "create"]]
        self.assertEqual(len(pr_calls), 1)
        pr_args = pr_calls[0]
        self.assertIn("--draft", pr_args)
        branch = pr_args[pr_args.index("--head") + 1]
        self.assertTrue(branch.startswith("local/issue-7-add-widget-tests-"))
        self.assertIn("Closes #7.", pr_args[pr_args.index("--body") + 1])

        remote_branches = subprocess.run(
            ["git", "ls-remote", "--heads", str(self.remote)], text=True, capture_output=True, check=True
        ).stdout
        self.assertIn(f"refs/heads/{branch}", remote_branches)

        opencode_calls = [json.loads(line) for line in self.opencode_log.read_text().splitlines()]
        self.assertEqual(len(opencode_calls), 1)
        call = opencode_calls[0]
        self.assertEqual(call[0], "run")
        self.assertIn("--agent", call)
        self.assertIn("--model", call)
        self.assertTrue(any("Add tests for the widget." in part for part in call))
        self.assertEqual(runner.current_branch(), "main")

    def test_unapproved_issue_is_rejected_without_claiming(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_ISSUE_LABELS='["local"]'), clear=False):
            with self.assertRaisesRegex(RunnerError, "not labelled 'approved'"):
                self.make_runner().task(7)

        commands = [json.loads(line) for line in self.gh_log.read_text().splitlines()]
        self.assertNotIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)
        self.assertFalse(self.opencode_log.exists())

    def test_noop_task_creates_no_pr_and_cleans_branch(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="noop"), clear=False):
            url = self.make_runner().task(7)

        self.assertIsNone(url)
        commands = [json.loads(line) for line in self.gh_log.read_text().splitlines()]
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in commands))
        self.assertIn(["issue", "edit", "7", "--remove-label", "local-wip"], commands)
        branches = git(self.repo, "branch", "--list").stdout
        self.assertNotIn("local/issue-7", branches)
        self.assertEqual(self.make_runner().current_branch(), "main")

    def test_agent_failure_is_reported_and_unclaims(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="fail"), clear=False):
            url = self.make_runner().task(7)

        self.assertIsNone(url)
        commands = [json.loads(line) for line in self.gh_log.read_text().splitlines()]
        comments = [cmd for cmd in commands if cmd[:2] == ["issue", "comment"]]
        self.assertTrue(any("failed with exit code 3" in cmd[-1] for cmd in comments))
        self.assertIn(["issue", "edit", "7", "--remove-label", "local-wip"], commands)


class QueueAndDoctorTests(LocalRunnerTestBase):
    def test_queue_picks_first_approved_local_issue(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            urls = self.make_runner().queue()

        self.assertEqual(urls, ["https://example.test/pull/99"])
        commands = [json.loads(line) for line in self.gh_log.read_text().splitlines()]
        self.assertIn(
            ["issue", "list", "--state", "open", "--label", "approved", "--label", "local",
             "--json", "number,title,labels", "--limit", "50"],
            commands,
        )

    def test_doctor_reports_ok_with_fake_binaries(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            # doctor checks prompts relative to the real repo root, which exists.
            self.assertEqual(self.make_runner().doctor(), 0)


class LockTests(unittest.TestCase):
    def test_active_lock_blocks_and_dead_lock_is_reclaimed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lock"
            with run_lock(path, "one"):
                self.assertTrue(path.exists())
                with self.assertRaisesRegex(RunnerError, "another local autopilot run"):
                    with run_lock(path, "two"):
                        pass
            self.assertFalse(path.exists())

            path.write_text(json.dumps({"pid": 2**22, "started_at": "x", "mode": "old"}))
            with run_lock(path, "reclaimed"):
                payload = json.loads(path.read_text())
                self.assertEqual(payload["pid"], os.getpid())
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
