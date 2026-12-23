import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from autopilot_lane.local_runner import (
    LocalRunner,
    RunnerError,
    encode_issue_metadata,
    parse_issue_base,
    run_lock,
)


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
        "title": os.environ.get("FAKE_ISSUE_TITLE", "Add widget tests"),
        "body": os.environ.get("FAKE_ISSUE_BODY", "Add tests for the widget."),
        "labels": [{"name": name} for name in labels],
        "comments": [],
        "state": "OPEN",
    }))
elif args[:2] == ["issue", "edit"]:
    print("")
elif args[:2] == ["issue", "create"]:
    print("https://example.test/issues/42")
elif args[:2] == ["issue", "comment"]:
    print("")
elif args[:2] == ["issue", "list"]:
    print(json.dumps([{
        "number": 7,
        "title": "Add widget tests",
        "labels": [{"name": "approved"}, {"name": "local"}],
    }]))
elif args[:2] == ["pr", "create"]:
    if os.environ.get("FAKE_GH_PR_FAIL") == "1":
        print("simulated pr failure", file=sys.stderr)
        sys.exit(1)
    print("https://example.test/pull/99")
elif args[:2] == ["pr", "view"]:
    if os.environ.get("FAKE_GH_PR_VIEW_FAIL") == "1":
        print("simulated pr view failure", file=sys.stderr)
        sys.exit(1)
    print(os.environ.get("FAKE_GH_PR_VIEW", json.dumps({
        "headRefName": "feature/parent",
        "isCrossRepository": False,
        "state": "OPEN",
        "mergedAt": None,
        "url": "https://example.test/pull/15",
    })))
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
elif mode == "blocked":
    result = {"status": "blocked", "title": "Blocked", "summary": "Need owner decision."}
elif mode == "fail":
    print("simulated agent failure", file=sys.stderr)
    sys.exit(3)
elif mode == "hang":
    import time
    time.sleep(60)
    sys.exit(0)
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
        kwargs.setdefault("timeout_minutes", 1)
        return LocalRunner(
            self.repo,
            opencode_bin=str(self.fake_opencode),
            gh_bin=str(self.fake_gh),
            **kwargs,
        )

    def env(self, **extra: str) -> dict[str, str]:
        return {
            "FAKE_GH_LOG": str(self.gh_log),
            "FAKE_OPENCODE_LOG": str(self.opencode_log),
            "HOME": str(self.root / "home"),
            "AUTOPILOT_OPENCODE_TRANSPORT": "cli",
            "AUTOPILOT_TELEGRAM_BOT_TOKEN": "",
            "AUTOPILOT_TELEGRAM_CHAT_ID": "",
            "TELEGRAM_BOT_TOKEN": "",
            "TELEGRAM_ALLOWED_USER_ID": "",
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


class IsolatedWorktreeTests(LocalRunnerTestBase):
    def gh_commands(self) -> list[list[str]]:
        if not self.gh_log.exists():
            return []
        return [json.loads(line) for line in self.gh_log.read_text().splitlines()]

    def test_worktree_success_branches_from_origin_main_and_cleans_up(self) -> None:
        # Advance origin/main beyond the local checkout to prove the worktree
        # starts from a fresh origin/main fetch.
        other = self.root / "other"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True)
        (other / "REMOTE_MARKER").write_text("remote\n", encoding="utf-8")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "remote advance")
        git(other, "push", "-q", "origin", "main")

        runner = self.make_runner()
        env_log = self.root / "opencode-env.json"
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_ENV=str(env_log)), clear=False):
            outcome = runner.worktree("Implement widget tests")

        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        self.assertIsNotNone(outcome.worktree)
        worktree_path = Path(outcome.worktree)
        self.assertEqual(worktree_path.parent, (self.repo / ".autopilot" / "worktrees").resolve())
        self.assertTrue(outcome.branch.startswith("local/task-implement-widget-tests-"))
        self.assertFalse(worktree_path.exists())

        env_data = json.loads(env_log.read_text())
        self.assertEqual(Path(env_data["PWD"]).resolve(), worktree_path)
        self.assertEqual(Path(env_data["cwd"]).resolve(), worktree_path)
        self.assertNotEqual(worktree_path, self.repo)

        commands = self.gh_commands()
        pr_calls = [cmd for cmd in commands if cmd[:2] == ["pr", "create"]]
        self.assertEqual(len(pr_calls), 1)
        pr_args = pr_calls[0]
        self.assertIn("--draft", pr_args)
        branch = pr_args[pr_args.index("--head") + 1]
        self.assertEqual(branch, outcome.branch)
        self.assertIn("[local] Add widget helper", pr_args[pr_args.index("--title") + 1])
        self.assertNotIn("Closes #", pr_args[pr_args.index("--body") + 1])

        remote_log = subprocess.run(
            ["git", "--git-dir", str(self.remote), "log", "--format=%s", branch],
            text=True, capture_output=True, check=True,
        ).stdout
        self.assertIn("remote advance", remote_log)
        self.assertIn("Add widget helper", remote_log)
        self.assertEqual(runner.current_branch(), "main")
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")
        self.assertFalse((self.repo / "tests" / "test_widget_extra.py").exists())
        self.assertNotIn(str(worktree_path), git(self.repo, "worktree", "list").stdout)

    def test_worktree_noop_creates_no_pr_and_cleans_up(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="noop"), clear=False):
            outcome = self.make_runner().worktree("Nothing to change")

        self.assertEqual(outcome.status, "noop")
        self.assertIsNone(outcome.url)
        self.assertFalse(Path(outcome.worktree).exists())
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in self.gh_commands()))
        branches = git(self.repo, "branch", "--list").stdout
        self.assertNotIn(outcome.branch, branches)
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")
        self.assertEqual(self.make_runner().current_branch(), "main")

    def test_worktree_blocked_reports_blocked_and_cleans_up(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="blocked"), clear=False):
            outcome = self.make_runner().worktree("Blocked task")

        self.assertEqual(outcome.status, "blocked")
        self.assertIsNone(outcome.url)
        self.assertEqual(outcome.message, "Need owner decision.")
        self.assertFalse(Path(outcome.worktree).exists())
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in self.gh_commands()))
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")

    def test_worktree_failure_keeps_worktree_for_inspection(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="fail"), clear=False):
            outcome = self.make_runner().worktree("Failing task")

        self.assertEqual(outcome.status, "failed")
        self.assertIsNone(outcome.url)
        self.assertIn("failed with exit code 3", outcome.message)
        self.assertTrue(Path(outcome.worktree).is_dir())
        branches = git(self.repo, "branch", "--list").stdout
        self.assertIn(outcome.branch, branches)
        self.assertIn(outcome.worktree, git(self.repo, "worktree", "list").stdout)
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in self.gh_commands()))
        self.assertEqual(self.make_runner().current_branch(), "main")
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")

    def test_worktree_timeout_reports_timeout_and_keeps_worktree(self) -> None:
        runner = self.make_runner(timeout_minutes=0.02)
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="hang"), clear=False):
            outcome = runner.worktree("Hanging task")

        self.assertEqual(outcome.status, "timeout")
        self.assertIsNone(outcome.url)
        self.assertIn("timed out", outcome.message)
        self.assertTrue(Path(outcome.worktree).is_dir())
        self.assertIn(outcome.worktree, git(self.repo, "worktree", "list").stdout)
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")

    def test_worktree_runs_with_dirty_main_checkout_untouched(self) -> None:
        (self.repo / "src" / "widget.py").write_text("dirty main\n", encoding="utf-8")
        (self.repo / "untracked.txt").write_text("keep me\n", encoding="utf-8")
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().worktree("Implement widget tests")

        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        self.assertFalse(Path(outcome.worktree).exists())
        self.assertEqual((self.repo / "src" / "widget.py").read_text(encoding="utf-8"), "dirty main\n")
        self.assertEqual((self.repo / "untracked.txt").read_text(encoding="utf-8"), "keep me\n")
        self.assertFalse((self.repo / "tests" / "test_widget_extra.py").exists())
        self.assertEqual(self.make_runner().current_branch(), "main")
        self.assertIn("src/widget.py", git(self.repo, "status", "--porcelain").stdout)

    def test_worktree_with_issue_claims_and_closes_issue(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().worktree("Implement widget tests", issue=7)

        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        self.assertTrue(outcome.branch.startswith("local/issue-7-add-widget-tests-"))
        commands = self.gh_commands()
        self.assertIn(["issue", "view", "7", "--json", "number,title,body,labels,comments,state"], commands)
        self.assertIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)
        self.assertNotIn(["issue", "edit", "7", "--remove-label", "local-wip"], commands)
        pr_calls = [cmd for cmd in commands if cmd[:2] == ["pr", "create"]]
        self.assertEqual(len(pr_calls), 1)
        self.assertIn("Closes #7.", pr_calls[0][pr_calls[0].index("--body") + 1])
        self.assertTrue(any("opened a draft PR" in cmd[-1] for cmd in commands if cmd[:2] == ["issue", "comment"]))
        self.assertFalse(Path(outcome.worktree).exists())

    def test_worktree_issue_requires_approved_label(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_ISSUE_LABELS='["local"]'), clear=False):
            with self.assertRaisesRegex(RunnerError, "not labelled 'approved'"):
                self.make_runner().worktree("Implement widget tests", issue=7)
        commands = self.gh_commands()
        self.assertNotIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)
        self.assertFalse(self.opencode_log.exists())

    def test_worktree_detach_runs_background_job_and_reports_status(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", detach=True)
            self.assertEqual(outcome.status, "detached")
            self.assertIsNotNone(outcome.job_id)
            job_id = outcome.job_id
            deadline = time.time() + 30
            data = runner.job_status(job_id)
            while data.get("status") in ("queued", "running") and time.time() < deadline:
                time.sleep(0.1)
                data = runner.job_status(job_id)
        self.assertNotIn(data.get("status"), ("queued", "running"))
        self.assertEqual(data.get("status"), "changed")
        self.assertEqual(data.get("url"), "https://example.test/pull/99")
        self.assertTrue(Path(data["log"]).is_file())
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")
        worktrees = self.repo / ".autopilot" / "worktrees"
        if worktrees.exists():
            self.assertEqual([p for p in worktrees.iterdir()], [])

    def test_dispatch_local_default_uses_worktree_without_issue(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().dispatch("Implement widget tests")

        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        commands = self.gh_commands()
        self.assertFalse(any(cmd[:2] == ["issue", "create"] for cmd in commands))
        self.assertTrue(any(cmd[:2] == ["pr", "create"] for cmd in commands))

    def test_dispatch_queue_creates_issue_with_approved_local_labels(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().dispatch(
                "Implement widget tests\n\nMore details here.", route="queue", title="Widget tests"
            )

        self.assertEqual(outcome.status, "issue-created")
        self.assertEqual(outcome.url, "https://example.test/issues/42")
        self.assertEqual(outcome.issue_number, 42)
        commands = self.gh_commands()
        create = [cmd for cmd in commands if cmd[:2] == ["issue", "create"]]
        self.assertEqual(len(create), 1)
        self.assertIn("Widget tests", create[0])
        body = create[0][create[0].index("--body") + 1]
        self.assertIn("Implement widget tests", body)
        self.assertIn("Route: queue", body)
        self.assertIn(
            ["issue", "edit", "42", "--add-label", "approved", "--add-label", "local"],
            commands,
        )
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in commands))
        self.assertFalse(self.opencode_log.exists())
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")

    def test_dispatch_queue_research_adds_research_label(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().dispatch("Research widget options", route="queue", research=True)

        self.assertEqual(outcome.status, "issue-created")
        commands = self.gh_commands()
        self.assertIn(
            ["issue", "edit", "42", "--add-label", "approved", "--add-label", "local", "--add-label", "research"],
            commands,
        )

    def test_dispatch_cloud_creates_issue_with_approved_label_only(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().dispatch("Small cloud task", route="cloud")

        self.assertEqual(outcome.status, "issue-created")
        commands = self.gh_commands()
        self.assertIn(["issue", "edit", "42", "--add-label", "approved"], commands)
        create = [cmd for cmd in commands if cmd[:2] == ["issue", "create"]][0]
        self.assertIn("Route: cloud", create[create.index("--body") + 1])
        with mock.patch.dict(os.environ, self.env(), clear=False):
            with self.assertRaisesRegex(RunnerError, "research tasks belong to the local queue"):
                self.make_runner().dispatch("Research in cloud", route="cloud", research=True)

    def test_dispatch_respects_auto_issue_disabled(self) -> None:
        runner = self.make_runner()
        runner.auto_issue = False
        with self.assertRaisesRegex(RunnerError, "automatic GitHub issue creation is disabled"):
            runner.dispatch("Implement widget tests", route="queue")

    def test_worktree_pr_failure_keeps_worktree_and_branch(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_GH_PR_FAIL="1"), clear=False):
            with self.assertRaisesRegex(RunnerError, "command failed"):
                self.make_runner().worktree("Implement widget tests")

        worktrees_root = self.repo / ".autopilot" / "worktrees"
        kept = [p for p in worktrees_root.iterdir()]
        self.assertEqual(len(kept), 1)
        self.assertTrue(kept[0].is_dir())
        self.assertIn(str(kept[0]), git(self.repo, "worktree", "list").stdout)
        branches = git(self.repo, "branch", "--list").stdout
        self.assertIn("local/task-implement-widget-tests-", branches)
        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")

    def test_worktree_issue_noop_releases_wip_label(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="noop"), clear=False):
            outcome = self.make_runner().worktree("Nothing to change", issue=7)

        self.assertEqual(outcome.status, "noop")
        commands = self.gh_commands()
        self.assertIn(["issue", "edit", "7", "--remove-label", "local-wip"], commands)
        self.assertTrue(any("no repository changes" in cmd[-1] for cmd in commands if cmd[:2] == ["issue", "comment"]))
        self.assertFalse(Path(outcome.worktree).exists())

    def test_worktree_research_uses_research_branch_and_template(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().worktree("Does widget improve speed?", research=True)

        self.assertEqual(outcome.status, "changed")
        self.assertTrue(outcome.branch.startswith("local/research-does-widget-improve-speed-"))
        calls = [json.loads(line) for line in self.opencode_log.read_text().splitlines()]
        self.assertIn("Does widget improve speed?", calls[-1][-1])

    def test_worktree_prunes_stale_worktrees_before_creating_new_one(self) -> None:
        old_runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="fail"), clear=False):
            old_outcome = old_runner.worktree("Old failing task")
        stale_path = Path(old_outcome.worktree)
        old_branch = old_outcome.branch
        self.assertTrue(stale_path.is_dir())
        old_time = time.time() - 7200
        os.utime(stale_path, (old_time, old_time))

        new_runner = self.make_runner()
        new_runner.worktree_ttl_hours = 1
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = new_runner.worktree("Implement widget tests")

        self.assertEqual(outcome.status, "changed")
        self.assertFalse(stale_path.exists())
        self.assertNotIn(old_branch, git(self.repo, "branch", "--list").stdout)
        self.assertFalse(Path(outcome.worktree).exists())

    def test_detach_lock_contention_marks_job_failed(self) -> None:
        runner = self.make_runner()
        with run_lock(runner.lock_path, "holder"):
            with mock.patch.dict(os.environ, self.env(), clear=False):
                outcome = runner.worktree("Implement widget tests", detach=True)
                self.assertEqual(outcome.status, "detached")
                job_id = outcome.job_id
                deadline = time.time() + 20
                data = runner.job_status(job_id)
                while data.get("status") in ("queued", "running") and time.time() < deadline:
                    time.sleep(0.1)
                    data = runner.job_status(job_id)
        self.assertEqual(data.get("status"), "failed")
        self.assertIn("another local autopilot run is active", data.get("message", ""))
        self.assertTrue(Path(data["log"]).is_file())

    def test_job_status_missing_job_raises(self) -> None:
        runner = self.make_runner()
        with self.assertRaisesRegex(RunnerError, "job not found"):
            runner.job_status("no-such-job")
        with self.assertRaisesRegex(RunnerError, "invalid job id"):
            runner.job_status("../autopilot.config")


class StackedBaseTests(LocalRunnerTestBase):
    def gh_commands(self) -> list[list[str]]:
        if not self.gh_log.exists():
            return []
        return [json.loads(line) for line in self.gh_log.read_text().splitlines()]

    def create_parent_branch(self, branch: str = "feature/parent") -> str:
        git(self.repo, "checkout", "-q", "-b", branch)
        (self.repo / "parent.txt").write_text("parent\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "parent commit")
        git(self.repo, "push", "-q", "-u", "origin", branch)
        sha = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        git(self.repo, "checkout", "-q", "main")
        return sha

    def advance_remote_main(self, filename: str = "REMOTE_MARKER", message: str = "remote main advance") -> str:
        other = self.root / "other-main"
        if not other.exists():
            subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True)
        (other / filename).write_text("remote\n", encoding="utf-8")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", message)
        git(other, "push", "-q", "origin", "main")
        return git(other, "rev-parse", "HEAD").stdout.strip()

    def remote_git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "--git-dir", str(self.remote), *args],
            text=True, capture_output=True, check=True,
        )

    def remote_is_ancestor(self, ancestor: str, descendant: str) -> bool:
        proc = subprocess.run(
            ["git", "--git-dir", str(self.remote), "merge-base", "--is-ancestor", ancestor, descendant],
            text=True, capture_output=True,
        )
        return proc.returncode == 0

    def open_pr_json(self, **overrides: object) -> str:
        data = {
            "headRefName": "feature/parent",
            "isCrossRepository": False,
            "state": "OPEN",
            "mergedAt": None,
            "url": "https://example.test/pull/15",
        }
        data.update(overrides)
        return json.dumps(data)

    def test_worktree_branch_base_stacks_parent_and_clean_diff_after_merge(self) -> None:
        parent_sha = self.create_parent_branch()
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().worktree("Child task", base="feature/parent")

        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        branch = outcome.branch
        self.assertTrue(self.remote_is_ancestor(parent_sha, branch))
        tree = self.remote_git("ls-tree", "-r", "--name-only", branch).stdout
        self.assertIn("parent.txt", tree)
        self.assertIn("src/widget.py", tree)

        commands = self.gh_commands()
        pr_calls = [cmd for cmd in commands if cmd[:2] == ["pr", "create"]]
        self.assertEqual(len(pr_calls), 1)
        self.assertEqual(pr_calls[0][pr_calls[0].index("--base") + 1], "main")

        # Parent PR must be merged with a merge commit (never squash): after the
        # merge, the child PR's diff against main contains only child changes.
        before_diff = self.remote_git("diff", "--name-only", f"main...{branch}").stdout
        self.assertIn("parent.txt", before_diff)
        other = self.root / "other-merge"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True)
        git(other, "merge", "--no-ff", "--no-edit", "origin/feature/parent")
        git(other, "push", "-q", "origin", "main")
        after_diff = self.remote_git("diff", "--name-only", f"main...{branch}").stdout
        self.assertNotIn("parent.txt", after_diff)
        self.assertIn("tests/test_widget_extra.py", after_diff)
        self.assertTrue(self.remote_is_ancestor(parent_sha, branch))

        self.assertEqual(git(self.repo, "status", "--porcelain").stdout.strip(), "")
        self.assertFalse(Path(outcome.worktree).exists())

    def test_worktree_stacked_base_noop_creates_no_empty_pr(self) -> None:
        self.create_parent_branch()
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="noop"), clear=False):
            outcome = self.make_runner().worktree("Nothing to change", base="feature/parent")

        self.assertEqual(outcome.status, "noop")
        self.assertIsNone(outcome.url)
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in self.gh_commands()))
        remote_heads = self.remote_git("for-each-ref", "--format=%(refname)", "refs/heads").stdout
        self.assertNotIn(outcome.branch, remote_heads)
        self.assertFalse(Path(outcome.worktree).exists())

    def test_resolve_base_formats_and_job_lookup(self) -> None:
        self.create_parent_branch()
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(FAKE_GH_PR_VIEW=self.open_pr_json()), clear=False):
            for ref in ("15", "#15", "https://github.com/acme/repo/pull/15"):
                resolved = runner.resolve_base(ref)
                self.assertEqual(resolved.kind, "branch")
                self.assertEqual(resolved.branch, "feature/parent")
                self.assertEqual(resolved.ref, "origin/feature/parent")
                self.assertEqual(resolved.pr_number, 15)
            resolved = runner.resolve_base("feature/parent")
            self.assertEqual(resolved.kind, "branch")
            self.assertEqual(resolved.ref, "origin/feature/parent")

            runner.job_dir.mkdir(parents=True, exist_ok=True)
            runner._write_job("job-abc", {"job_id": "job-abc", "branch": "feature/parent"})
            resolved = runner.resolve_base("job-abc")
            self.assertEqual(resolved.ref, "origin/feature/parent")
            runner._write_job(
                "job-url",
                {"job_id": "job-url", "url": "https://github.com/acme/repo/pull/15"},
            )
            resolved = runner.resolve_base("job-url")
            self.assertEqual(resolved.branch, "feature/parent")
            self.assertEqual(resolved.pr_number, 15)

        pr_views = [cmd for cmd in self.gh_commands() if cmd[:2] == ["pr", "view"]]
        self.assertTrue(pr_views)
        self.assertTrue(all(cmd[2] == "15" for cmd in pr_views))

    def test_worktree_open_pr_base_resolves_same_repo_head(self) -> None:
        parent_sha = self.create_parent_branch()
        with mock.patch.dict(os.environ, self.env(FAKE_GH_PR_VIEW=self.open_pr_json()), clear=False):
            outcome = self.make_runner().worktree("Child task", base="15")

        self.assertEqual(outcome.status, "changed")
        self.assertTrue(self.remote_is_ancestor(parent_sha, outcome.branch))
        tree = self.remote_git("ls-tree", "-r", "--name-only", outcome.branch).stdout
        self.assertIn("parent.txt", tree)
        pr_views = [cmd for cmd in self.gh_commands() if cmd[:2] == ["pr", "view"]]
        self.assertTrue(any(cmd[2] == "15" for cmd in pr_views))
        pr_calls = [cmd for cmd in self.gh_commands() if cmd[:2] == ["pr", "create"]]
        self.assertEqual(pr_calls[0][pr_calls[0].index("--base") + 1], "main")

    def test_merged_pr_base_uses_fresh_origin_main(self) -> None:
        self.create_parent_branch()
        remote_main_sha = self.advance_remote_main()
        view = self.open_pr_json(state="MERGED", mergedAt="2026-12-23T00:00:00Z")
        with mock.patch.dict(os.environ, self.env(FAKE_GH_PR_VIEW=view), clear=False):
            outcome = self.make_runner().worktree("Child task", base="#15")

        self.assertEqual(outcome.status, "changed")
        self.assertTrue(self.remote_is_ancestor(remote_main_sha, outcome.branch))
        tree = self.remote_git("ls-tree", "-r", "--name-only", outcome.branch).stdout
        self.assertIn("REMOTE_MARKER", tree)
        self.assertNotIn("parent.txt", tree)

    def test_closed_unmerged_pr_base_fails(self) -> None:
        view = self.open_pr_json(state="CLOSED", mergedAt=None)
        with mock.patch.dict(os.environ, self.env(FAKE_GH_PR_VIEW=view), clear=False):
            with self.assertRaisesRegex(RunnerError, "closed without being merged"):
                self.make_runner().worktree("Child task", base="15")
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in self.gh_commands()))
        self.assertFalse((self.repo / "local").exists())
        self.assertFalse(self.opencode_log.exists())

    def test_fork_pr_base_is_refused(self) -> None:
        view = self.open_pr_json(isCrossRepository=True)
        with mock.patch.dict(os.environ, self.env(FAKE_GH_PR_VIEW=view), clear=False):
            with self.assertRaisesRegex(RunnerError, "fork"):
                self.make_runner().worktree("Child task", base="15")
        branches = git(self.repo, "branch", "--list").stdout
        self.assertNotIn("local/task", branches)
        self.assertFalse(self.opencode_log.exists())
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in self.gh_commands()))

    def test_missing_base_branch_fails_without_fallback(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            with self.assertRaisesRegex(RunnerError, "not found on origin"):
                self.make_runner().worktree("Child task", base="feature/missing")
        branches = git(self.repo, "branch", "--list").stdout
        self.assertNotIn("local/task", branches)
        self.assertFalse(self.opencode_log.exists())
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in self.gh_commands()))

    def test_task_uses_stacked_base_from_issue_metadata_and_strips_marker(self) -> None:
        parent_sha = self.create_parent_branch()
        marker = encode_issue_metadata({"base": "feature/parent"})
        body = f"Add tests for the widget.\n\n{marker}\n"
        with mock.patch.dict(os.environ, self.env(FAKE_ISSUE_BODY=body), clear=False):
            url = self.make_runner().task(7)

        self.assertEqual(url, "https://example.test/pull/99")
        commands = self.gh_commands()
        pr_calls = [cmd for cmd in commands if cmd[:2] == ["pr", "create"]]
        branch = pr_calls[0][pr_calls[0].index("--head") + 1]
        self.assertTrue(self.remote_is_ancestor(parent_sha, branch))
        self.assertEqual(pr_calls[0][pr_calls[0].index("--base") + 1], "main")
        calls = [json.loads(line) for line in self.opencode_log.read_text().splitlines()]
        prompt = calls[-1][-1]
        self.assertIn("Add tests for the widget.", prompt)
        self.assertNotIn("autopilot-meta", prompt)

    def test_task_explicit_base_argument(self) -> None:
        parent_sha = self.create_parent_branch()
        with mock.patch.dict(os.environ, self.env(), clear=False):
            url = self.make_runner().task(7, base="feature/parent")
        self.assertEqual(url, "https://example.test/pull/99")
        pr_calls = [cmd for cmd in self.gh_commands() if cmd[:2] == ["pr", "create"]]
        branch = pr_calls[0][pr_calls[0].index("--head") + 1]
        self.assertTrue(self.remote_is_ancestor(parent_sha, branch))

    def test_dispatch_queue_base_roundtrip_through_queue(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().dispatch(
                "Implement widget tests\n\nMore details here.",
                route="queue", title="Widget tests", base="#15",
            )
        self.assertEqual(outcome.status, "issue-created")
        create = [cmd for cmd in self.gh_commands() if cmd[:2] == ["issue", "create"]][0]
        body = create[create.index("--body") + 1]
        parsed_base, cleaned = parse_issue_base(body)
        self.assertEqual(parsed_base, "#15")
        self.assertIn("Implement widget tests", cleaned)
        self.assertNotIn("autopilot-meta", cleaned)

        # The base may not exist when the issue is created; it resolves at
        # execution time when the queue picks the issue (parent finished first).
        parent_sha = self.create_parent_branch()
        view = self.open_pr_json(headRefName="feature/parent")
        with mock.patch.dict(
            os.environ,
            self.env(FAKE_ISSUE_BODY=body, FAKE_GH_PR_VIEW=view),
            clear=False,
        ):
            urls = self.make_runner().queue()

        self.assertEqual(urls, ["https://example.test/pull/99"])
        pr_calls = [cmd for cmd in self.gh_commands() if cmd[:2] == ["pr", "create"]]
        self.assertEqual(len(pr_calls), 1)
        branch = pr_calls[0][pr_calls[0].index("--head") + 1]
        self.assertTrue(self.remote_is_ancestor(parent_sha, branch))
        calls = [json.loads(line) for line in self.opencode_log.read_text().splitlines()]
        self.assertIn("Implement widget tests", calls[-1][-1])
        self.assertNotIn("autopilot-meta", calls[-1][-1])

    def test_dispatch_cloud_rejects_base(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            with self.assertRaisesRegex(RunnerError, "--base is only supported"):
                self.make_runner().dispatch("Small cloud task", route="cloud", base="15")

    def test_queue_missing_base_fails_releases_wip_and_comments(self) -> None:
        marker = encode_issue_metadata({"base": "feature/missing"})
        body = f"Add tests for the widget.\n\n{marker}\n"
        with mock.patch.dict(os.environ, self.env(FAKE_ISSUE_BODY=body), clear=False):
            with self.assertRaisesRegex(RunnerError, "not found on origin"):
                self.make_runner().queue()

        commands = self.gh_commands()
        self.assertIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)
        self.assertIn(["issue", "edit", "7", "--remove-label", "local-wip"], commands)
        comments = [cmd for cmd in commands if cmd[:2] == ["issue", "comment"]]
        self.assertTrue(any("could not complete" in cmd[-1] and "feature/missing" in cmd[-1] for cmd in comments))
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in commands))
        self.assertFalse(self.opencode_log.exists())

    def test_detached_worktree_with_base_passes_base_to_job(self) -> None:
        parent_sha = self.create_parent_branch()
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Child task", detach=True, base="feature/parent")
            self.assertEqual(outcome.status, "detached")
            job_id = outcome.job_id
            deadline = time.time() + 30
            data = runner.job_status(job_id)
            while data.get("status") in ("queued", "running") and time.time() < deadline:
                time.sleep(0.1)
                data = runner.job_status(job_id)
        self.assertEqual(data.get("status"), "changed")
        self.assertEqual(data.get("base_ref"), "feature/parent")
        self.assertTrue(self.remote_is_ancestor(parent_sha, data.get("branch")))

    def test_worktree_issue_honors_metadata_base_and_explicit_base_overrides(self) -> None:
        parent_sha = self.create_parent_branch()
        marker = encode_issue_metadata({"base": "feature/parent"})
        body = f"Add tests for the widget.\n\n{marker}\n"
        with mock.patch.dict(os.environ, self.env(FAKE_ISSUE_BODY=body), clear=False):
            outcome = self.make_runner().worktree("Implement widget tests", issue=7)
        self.assertEqual(outcome.status, "changed")
        self.assertTrue(self.remote_is_ancestor(parent_sha, outcome.branch))
        calls = [json.loads(line) for line in self.opencode_log.read_text().splitlines()]
        self.assertNotIn("autopilot-meta", calls[-1][-1])

        # Explicit --base overrides even an unresolvable persisted base.
        missing_marker = encode_issue_metadata({"base": "feature/missing"})
        missing_body = f"Add tests for the widget.\n\n{missing_marker}\n"
        with mock.patch.dict(os.environ, self.env(FAKE_ISSUE_BODY=missing_body), clear=False):
            outcome2 = self.make_runner().worktree(
                "Second widget change", issue=7, base="feature/parent"
            )
        self.assertEqual(outcome2.status, "changed")
        self.assertTrue(self.remote_is_ancestor(parent_sha, outcome2.branch))

    def test_resolve_base_branch_works_with_single_branch_fetch_refspec(self) -> None:
        self.create_parent_branch()
        git(self.repo, "config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
        resolved = self.make_runner().resolve_base("feature/parent")
        self.assertEqual(resolved.ref, "origin/feature/parent")
        verify = git(self.repo, "rev-parse", "--verify", "refs/remotes/origin/feature/parent")
        self.assertTrue(verify.stdout.strip())

    def test_pr_url_from_other_repo_is_rejected(self) -> None:
        original = git(self.repo, "remote", "get-url", "origin").stdout.strip()
        git(self.repo, "remote", "set-url", "origin", "https://github.com/acme/repo.git")
        try:
            runner = self.make_runner()
            with self.assertRaisesRegex(RunnerError, "not this repository's origin"):
                runner.resolve_base("https://github.com/other/repo/pull/15")
        finally:
            git(self.repo, "remote", "set-url", "origin", original)

    def test_pr_view_failure_fails_clearly(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_GH_PR_VIEW_FAIL="1"), clear=False):
            with self.assertRaisesRegex(RunnerError, "could not resolve base PR #15"):
                self.make_runner().resolve_base("15")


class IssueMetadataTests(unittest.TestCase):
    def test_roundtrip_and_cleaning(self) -> None:
        marker = encode_issue_metadata({"base": "#15"})
        body = f"Do the task.\n\n{marker}\n"
        base, cleaned = parse_issue_base(body)
        self.assertEqual(base, "#15")
        self.assertEqual(cleaned.strip(), "Do the task.")
        self.assertNotIn("autopilot-meta", cleaned)

    def test_plain_body_unchanged(self) -> None:
        base, cleaned = parse_issue_base("Plain body")
        self.assertIsNone(base)
        self.assertEqual(cleaned, "Plain body")

    def test_invalid_marker_fails_clearly(self) -> None:
        with self.assertRaisesRegex(RunnerError, "invalid autopilot metadata JSON"):
            parse_issue_base("Task\n<!-- autopilot-meta {bad} -->")
        with self.assertRaisesRegex(RunnerError, "invalid autopilot metadata marker"):
            parse_issue_base("Task\n<!-- autopilot-meta broken")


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
