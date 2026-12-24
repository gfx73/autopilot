import contextlib
import io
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
    build_parser,
    encode_issue_metadata,
    main as runner_main,
    parse_issue_base,
    parse_issue_marker,
    parse_issue_metadata,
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
        "state": os.environ.get("FAKE_ISSUE_STATE", "OPEN"),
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
        json.dump({
            "PWD": os.environ.get("PWD"),
            "cwd": os.getcwd(),
            "AUTOPILOT_TASK_MODE": os.environ.get("AUTOPILOT_TASK_MODE"),
        }, fh)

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


FAKE_MERGE_GH = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
log = os.environ.get("FAKE_GH_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(1)


def load_state():
    path = os.environ.get("FAKE_MERGE_STATE")
    if path and Path(path).is_file():
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return json.loads(os.environ.get("FAKE_MERGE_PR", "{}"))


def save_state(data):
    path = os.environ.get("FAKE_MERGE_STATE")
    if path:
        Path(path).write_text(json.dumps(data), encoding="utf-8")


def pop_view():
    path = os.environ.get("FAKE_MERGE_VIEW_QUEUE")
    if path and Path(path).is_file():
        queue = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(queue, list) and queue:
            first = queue.pop(0)
            Path(path).write_text(json.dumps(queue), encoding="utf-8")
            return first
    return load_state()


if args[:2] == ["pr", "view"]:
    number = int(args[2])
    fields = args[args.index("--json") + 1] if "--json" in args else ""
    if "statusCheckRollup" in fields:
        data = dict(pop_view())
    else:
        if os.environ.get("FAKE_MERGE_FINAL_FAIL") == "1":
            fail("simulated final view failure")
        final = os.environ.get("FAKE_MERGE_FINAL")
        if final:
            data = dict(json.loads(final))
        else:
            data = {
                "url": "https://example.test/pull/16",
                "state": "MERGED",
                "mergeCommit": {"oid": "abc123def4567890abc123def4567890abc123de"},
            }
    data.setdefault("number", number)
    data.setdefault("url", "https://example.test/pull/" + str(number))
    if "statusCheckRollup" in fields:
        data.setdefault("state", "OPEN")
        data.setdefault("isDraft", False)
        data.setdefault("isCrossRepository", False)
        data.setdefault("headRefName", "local/feature")
        data.setdefault("baseRefName", "main")
        data.setdefault("mergedAt", None)
        data.setdefault("statusCheckRollup", [
            {"__typename": "CheckRun", "name": "version-check",
             "status": "COMPLETED", "conclusion": "SUCCESS"},
        ])
    print(json.dumps(data))
elif args[:2] == ["pr", "create"]:
    print("https://example.test/pull/99")
elif args[:2] == ["pr", "list"]:
    branch = args[args.index("--head") + 1] if "--head" in args else ""
    payload = json.loads(os.environ.get("FAKE_MERGE_LIST", "[]"))
    if isinstance(payload, dict) and branch in payload:
        payload = payload[branch]
    print(json.dumps(payload))
elif args[:2] == ["pr", "ready"]:
    if os.environ.get("FAKE_MERGE_READY_FAIL") == "1":
        fail("simulated ready failure")
    state = load_state()
    if isinstance(state, dict) and "isDraft" in state:
        state["isDraft"] = False
        save_state(state)
    print("")
elif args[:2] == ["pr", "merge"]:
    if os.environ.get("FAKE_MERGE_FAIL"):
        fail(os.environ["FAKE_MERGE_FAIL"])
    print("✓ Merged pull request #" + args[2] + " (merge commit abc123def4567890abc123def4567890abc123de)")
else:
    fail("unexpected gh args: " + " ".join(args))
'''


class LocalRunnerTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.remote = self.root / "remote.git"
        self.repo = self.root / "repo"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(self.remote)], check=True)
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
            "AUTOPILOT_TASK_MODE": "",
            "OPENCODE_SESSION_ID": "",
            **extra,
        }


class WorktreeIssueTests(LocalRunnerTestBase):
    def test_worktree_issue_claims_commits_pushes_and_opens_draft_pr(self) -> None:
        runner = self.make_runner()
        env_log = self.root / "opencode-env.json"
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_ENV=str(env_log)), clear=False):
            outcome = runner.worktree("", issue=7)

        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        env_data = json.loads(env_log.read_text())
        self.assertTrue(Path(env_data["cwd"]).is_relative_to(self.repo.resolve()))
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
        self.assertEqual(call[call.index("--agent") + 1], "autopilot-worker")
        self.assertIn("--model", call)
        self.assertTrue(any("Add tests for the widget." in part for part in call))
        self.assertFalse(any("{{" in part for part in call))
        self.assertEqual(runner.current_branch(), "main")

    def test_unapproved_issue_is_rejected_without_claiming(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_ISSUE_LABELS='["local"]'), clear=False):
            with self.assertRaisesRegex(RunnerError, "not labelled 'approved'"):
                self.make_runner().worktree("", issue=7)

        commands = [json.loads(line) for line in self.gh_log.read_text().splitlines()]
        self.assertNotIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)
        self.assertFalse(self.opencode_log.exists())

    def test_worktree_issue_noop_cleans_branch_and_releases_wip(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="noop"), clear=False):
            outcome = self.make_runner().worktree("", issue=7)

        self.assertEqual(outcome.status, "noop")
        self.assertIsNone(outcome.url)
        commands = [json.loads(line) for line in self.gh_log.read_text().splitlines()]
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in commands))
        self.assertIn(["issue", "edit", "7", "--remove-label", "local-wip"], commands)
        branches = git(self.repo, "branch", "--list").stdout
        self.assertNotIn("local/issue-7", branches)
        self.assertEqual(self.make_runner().current_branch(), "main")

    def test_worktree_issue_agent_failure_is_reported_and_unclaims(self) -> None:
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="fail"), clear=False):
            outcome = self.make_runner().worktree("", issue=7)

        self.assertEqual(outcome.status, "failed")
        self.assertIsNone(outcome.url)
        commands = [json.loads(line) for line in self.gh_log.read_text().splitlines()]
        comments = [cmd for cmd in commands if cmd[:2] == ["issue", "comment"]]
        self.assertTrue(any("failed with exit code 3" in cmd[-1] for cmd in comments))
        self.assertIn(["issue", "edit", "7", "--remove-label", "local-wip"], commands)
        self.assertTrue(Path(outcome.worktree).is_dir())


class AgentSelectionTests(LocalRunnerTestBase):
    def opencode_calls(self) -> list[list[str]]:
        return [json.loads(line) for line in self.opencode_log.read_text().splitlines()]

    def test_headless_worktree_uses_strict_task_agent_by_default(self) -> None:
        runner = self.make_runner()
        self.assertEqual(runner.agent, "autopilot-worker")
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="noop"), clear=False):
            outcome = runner.worktree("Noop task")
        self.assertEqual(outcome.status, "noop")
        calls = self.opencode_calls()
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual(call[call.index("--agent") + 1], "autopilot-worker")

    def test_interactive_agent_is_refused_for_headless_runs(self) -> None:
        for kwargs, env_extra in (
            ({"agent": "autopilot"}, {}),
            ({}, {"AUTOPILOT_AGENT": "autopilot"}),
        ):
            with mock.patch.dict(os.environ, self.env(**env_extra), clear=False):
                with self.assertRaisesRegex(RunnerError, r"interactive agent"):
                    self.make_runner(**kwargs)
        self.assertFalse(self.opencode_log.exists())

    def test_config_task_agent_override_and_interactive_default_isolation(self) -> None:
        cfg_path = self.repo / "autopilot.config.json"
        base = {
            "version": 1,
            "project": {"name": "Test", "slug": "test"},
            "upstream": {"repo": "example/autopilot"},
            "launchd": {"label_prefix": "com.test"},
            "agent": {
                "model": "provider/model",
                "default_agent": "custom-chat",
                "task_agent": "custom-worker",
            },
        }
        cfg_path.write_text(json.dumps(base), encoding="utf-8")
        self.assertEqual(self.make_runner().agent, "custom-worker")

        # default_agent selects the chat/interactive profile only; headless
        # task runs fall back to the built-in worker default.
        cfg_path.write_text(
            json.dumps({**base, "agent": {"model": "provider/model", "default_agent": "custom-chat"}}),
            encoding="utf-8",
        )
        self.assertEqual(self.make_runner().agent, "autopilot-worker")

    def test_env_and_cli_agent_override_task_agent(self) -> None:
        with mock.patch.dict(os.environ, self.env(AUTOPILOT_AGENT="env-worker"), clear=False):
            self.assertEqual(self.make_runner().agent, "env-worker")
            self.assertEqual(self.make_runner(agent="explicit-agent").agent, "explicit-agent")

        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="noop"), clear=False):
            with contextlib.redirect_stdout(out):
                code = runner_main([
                    "--repo", str(self.repo),
                    "--opencode-bin", str(self.fake_opencode),
                    "--gh-bin", str(self.fake_gh),
                    "--timeout-minutes", "1",
                    "--agent", "cli-worker",
                    "worktree", "Noop task",
                ])
        self.assertEqual(code, 0, out.getvalue())
        calls = self.opencode_calls()
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual(call[call.index("--agent") + 1], "cli-worker")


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

    def test_dispatch_default_creates_queue_issue_with_approved_local_labels(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().dispatch("Implement widget tests")

        self.assertEqual(outcome.status, "issue-created")
        self.assertEqual(outcome.url, "https://example.test/issues/42")
        self.assertEqual(outcome.issue_number, 42)
        commands = self.gh_commands()
        self.assertIn(
            ["issue", "edit", "42", "--add-label", "approved", "--add-label", "local"],
            commands,
        )
        create = [cmd for cmd in commands if cmd[:2] == ["issue", "create"]][0]
        body = create[create.index("--body") + 1]
        self.assertIn("Implement widget tests", body)
        self.assertIn("Route: queue", body)
        self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in commands))
        self.assertFalse(self.opencode_log.exists())

    def test_dispatch_rejects_local_route_and_removed_flags(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            with self.assertRaisesRegex(RunnerError, "unknown dispatch route: local"):
                self.make_runner().dispatch("Implement widget tests", route="local")
        parser = build_parser()
        for argv in (
            ["dispatch", "--detach", "task"],
            ["dispatch", "--notify", "off", "task"],
            ["dispatch", "--issue", "7", "task"],
            ["dispatch", "--force", "task"],
            ["worktree", "--detach", "task"],
            ["worktree", "--notify", "off", "task"],
            ["worktree", "--job-id", "x", "task"],
            ["cycle"],
            ["task", "7"],
            ["research", "question"],
            ["prompt", "instructions"],
            ["job", "abc"],
        ):
            with self.subTest(argv=argv):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args(argv)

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

    def test_dispatch_queue_writes_origin_session_marker_from_env(self) -> None:
        env = self.env(OPENCODE_SESSION_ID="ses_origin_env_1")
        with mock.patch.dict(os.environ, env, clear=False):
            outcome = self.make_runner().dispatch(
                "Implement widget tests", route="queue", base="feature/parent"
            )
        self.assertEqual(outcome.status, "issue-created")
        create = [cmd for cmd in self.gh_commands() if cmd[:2] == ["issue", "create"]][0]
        body = create[create.index("--body") + 1]
        metadata, cleaned = parse_issue_metadata(body)
        self.assertEqual(metadata.get("origin_session_id"), "ses_origin_env_1")
        self.assertEqual(metadata.get("base"), "feature/parent")
        base, origin, cleaned_marker = parse_issue_marker(body)
        self.assertEqual((base, origin), ("feature/parent", "ses_origin_env_1"))
        self.assertIn("Implement widget tests", cleaned)
        self.assertEqual(cleaned, cleaned_marker)
        self.assertNotIn("autopilot-meta", cleaned)

        # Base is omitted when absent; invalid origin ids are ignored.
        with mock.patch.dict(os.environ, self.env(OPENCODE_SESSION_ID="not a session"), clear=False):
            outcome = self.make_runner().dispatch("Another queue task", route="queue")
        self.assertEqual(outcome.status, "issue-created")
        latest = [cmd for cmd in self.gh_commands() if cmd[:2] == ["issue", "create"]][-1]
        body2 = latest[latest.index("--body") + 1]
        metadata2, _ = parse_issue_metadata(body2)
        self.assertNotIn("origin_session_id", metadata2)
        self.assertNotIn("base", metadata2)

        # Cloud issues never record a queue origin session.
        with mock.patch.dict(os.environ, self.env(OPENCODE_SESSION_ID="ses_cloud_1"), clear=False):
            outcome = self.make_runner().dispatch("Cloud task", route="cloud")
        self.assertEqual(outcome.status, "issue-created")
        latest = [cmd for cmd in self.gh_commands() if cmd[:2] == ["issue", "create"]][-1]
        body3 = latest[latest.index("--body") + 1]
        metadata3, _ = parse_issue_metadata(body3)
        self.assertNotIn("origin_session_id", metadata3)

    def test_cli_fallback_worktree_issue_skips_notification_gracefully(self) -> None:
        marker = encode_issue_metadata({"origin_session_id": "ses_origin_queue"})
        body = f"Add tests for the widget.\n\n{marker}\n"
        env = self.env(
            FAKE_ISSUE_BODY=body,
            AUTOPILOT_OPENCODE_URL="",
            OPENCODE_API_URL="",
            AUTOPILOT_OPENCODE_PASSWORD="",
            OPENCODE_SERVER_PASSWORD="",
            XDG_STATE_HOME="",
        )
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network")):
            outcome = self.make_runner().worktree("", issue=7)

        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        calls = [json.loads(line) for line in self.opencode_log.read_text().splitlines()]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "run")
        self.assertIn("--agent", calls[0])
        self.assertNotIn("autopilot-meta", calls[0][-1])
        self.assertIn("Add tests for the widget.", calls[0][-1])
        logs = list((self.repo / ".autopilot" / "logs").glob("*.log"))
        self.assertTrue(logs)
        log_text = max(logs, key=lambda path: path.stat().st_mtime).read_text(encoding="utf-8")
        self.assertIn("origin session notification skipped", log_text)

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

    def test_resolve_base_formats_without_job_lookup(self) -> None:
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

            # Job-id refs are no longer resolved: they are treated as branch names.
            with self.assertRaisesRegex(RunnerError, "not found on origin"):
                runner.resolve_base("job-abc")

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

    def test_worktree_issue_uses_stacked_base_from_issue_metadata_and_strips_marker(self) -> None:
        parent_sha = self.create_parent_branch()
        marker = encode_issue_metadata({"base": "feature/parent"})
        body = f"Add tests for the widget.\n\n{marker}\n"
        with mock.patch.dict(os.environ, self.env(FAKE_ISSUE_BODY=body), clear=False):
            outcome = self.make_runner().worktree("", issue=7)

        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        commands = self.gh_commands()
        pr_calls = [cmd for cmd in commands if cmd[:2] == ["pr", "create"]]
        branch = pr_calls[0][pr_calls[0].index("--head") + 1]
        self.assertTrue(self.remote_is_ancestor(parent_sha, branch))
        self.assertEqual(pr_calls[0][pr_calls[0].index("--base") + 1], "main")
        calls = [json.loads(line) for line in self.opencode_log.read_text().splitlines()]
        prompt = calls[-1][-1]
        self.assertIn("Add tests for the widget.", prompt)
        self.assertNotIn("autopilot-meta", prompt)

    def test_worktree_issue_explicit_base_argument(self) -> None:
        parent_sha = self.create_parent_branch()
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = self.make_runner().worktree("", issue=7, base="feature/parent")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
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

    def test_roundtrip_with_origin_session_id_and_base(self) -> None:
        marker = encode_issue_metadata({
            "base": "feature/parent",
            "origin_session_id": "ses_origin_123",
        })
        body = f"Do the task.\n\n{marker}\n"
        base, origin, cleaned = parse_issue_marker(body)
        self.assertEqual(base, "feature/parent")
        self.assertEqual(origin, "ses_origin_123")
        self.assertEqual(cleaned.strip(), "Do the task.")
        self.assertNotIn("autopilot-meta", cleaned)
        base_only, cleaned_base = parse_issue_base(body)
        self.assertEqual(base_only, "feature/parent")
        self.assertEqual(cleaned_base.strip(), "Do the task.")

    def test_invalid_origin_is_ignored_and_invalid_base_still_fails(self) -> None:
        marker = encode_issue_metadata({"origin_session_id": "not a session"})
        base, origin, cleaned = parse_issue_marker(f"Task\n\n{marker}\n")
        self.assertIsNone(base)
        self.assertIsNone(origin)
        self.assertEqual(cleaned.strip(), "Task")

        bad_base = encode_issue_metadata({"base": "  "})
        with self.assertRaisesRegex(RunnerError, "invalid 'base'"):
            parse_issue_marker(f"Task\n\n{bad_base}\n")

    def test_plain_body_unchanged(self) -> None:
        base, origin, cleaned = parse_issue_marker("Plain body")
        self.assertIsNone(base)
        self.assertIsNone(origin)
        self.assertEqual(cleaned, "Plain body")
        base, cleaned = parse_issue_base("Plain body")
        self.assertIsNone(base)
        self.assertEqual(cleaned, "Plain body")

    def test_invalid_marker_fails_clearly(self) -> None:
        with self.assertRaisesRegex(RunnerError, "invalid autopilot metadata JSON"):
            parse_issue_base("Task\n<!-- autopilot-meta {bad} -->")
        with self.assertRaisesRegex(RunnerError, "invalid autopilot metadata marker"):
            parse_issue_base("Task\n<!-- autopilot-meta broken")


class QueueAndDoctorTests(LocalRunnerTestBase):
    def gh_commands(self) -> list[list[str]]:
        if not self.gh_log.exists():
            return []
        return [json.loads(line) for line in self.gh_log.read_text().splitlines()]

    def test_queue_picks_first_approved_local_issue(self) -> None:
        with mock.patch.dict(os.environ, self.env(), clear=False):
            urls = self.make_runner().queue()

        self.assertEqual(urls, ["https://example.test/pull/99"])
        commands = self.gh_commands()
        self.assertIn(
            ["issue", "list", "--state", "open", "--label", "approved", "--label", "local",
             "--json", "number,title,labels", "--limit", "50"],
            commands,
        )
        # The queue executes the picked issue through the isolated worktree
        # executor, which claims it and opens the draft PR.
        self.assertIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)
        self.assertTrue(any(cmd[:2] == ["pr", "create"] for cmd in commands))

    def test_queue_specific_issue_targeting(self) -> None:
        for target in (7,):
            with self.subTest(target=target):
                self.gh_log.unlink(missing_ok=True)
                self.opencode_log.unlink(missing_ok=True)
                (self.repo / ".autopilot" / "logs").mkdir(parents=True, exist_ok=True)
                with mock.patch.dict(os.environ, self.env(), clear=False):
                    urls = self.make_runner().queue(target)
                self.assertEqual(urls, ["https://example.test/pull/99"])
                commands = self.gh_commands()
                self.assertFalse(any(cmd[:2] == ["issue", "list"] for cmd in commands))
                self.assertIn(["issue", "view", "7", "--json", "number,title,body,labels,comments,state"], commands)
                self.assertIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)

    def test_queue_target_validation_errors(self) -> None:
        cases = [
            ({"FAKE_ISSUE_STATE": "CLOSED"}, "not open"),
            ({"FAKE_ISSUE_LABELS": '["approved"]'}, "missing required label"),
            ({"FAKE_ISSUE_LABELS": '["local"]'}, "missing required label"),
            ({"FAKE_ISSUE_LABELS": '["approved", "local", "local-wip"]'}, "already claimed"),
        ]
        for extra, pattern in cases:
            with self.subTest(extra=extra):
                self.gh_log.unlink(missing_ok=True)
                with mock.patch.dict(os.environ, self.env(**extra), clear=False):
                    with self.assertRaisesRegex(RunnerError, pattern):
                        self.make_runner().queue(7)
                commands = self.gh_commands()
                self.assertFalse(any(cmd[:2] == ["issue", "edit"] for cmd in commands))
                self.assertFalse(any(cmd[:2] == ["pr", "create"] for cmd in commands))
                self.assertFalse(self.opencode_log.exists())

    def test_queue_cli_accepts_positional_and_flag_target(self) -> None:
        for argv_tail in (["queue", "7"], ["queue", "--issue", "7"]):
            with self.subTest(argv_tail=argv_tail):
                self.gh_log.unlink(missing_ok=True)
                self.opencode_log.unlink(missing_ok=True)
                out = io.StringIO()
                with mock.patch.dict(
                    os.environ, self.env(FAKE_OPENCODE_MODE="noop"), clear=False
                ), contextlib.redirect_stdout(out):
                    code = runner_main([
                        "--repo", str(self.repo),
                        "--opencode-bin", str(self.fake_opencode),
                        "--gh-bin", str(self.fake_gh),
                        "--timeout-minutes", "1",
                        *argv_tail,
                    ])
                self.assertEqual(code, 0, out.getvalue())
                commands = self.gh_commands()
                self.assertIn(["issue", "edit", "7", "--add-label", "local-wip"], commands)

    def test_queue_cli_rejects_conflicting_targets_and_invalid_target(self) -> None:
        err = io.StringIO()
        with mock.patch.dict(os.environ, self.env(), clear=False), \
                contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            code = runner_main([
                "--repo", str(self.repo),
                "--opencode-bin", str(self.fake_opencode),
                "--gh-bin", str(self.fake_gh),
                "queue", "7", "--issue", "8",
            ])
        self.assertEqual(code, 2)
        self.assertIn("conflicting queue issue targets", err.getvalue())

        self.gh_log.unlink(missing_ok=True)
        err = io.StringIO()
        with mock.patch.dict(
            os.environ, self.env(FAKE_ISSUE_LABELS='["approved"]'), clear=False
        ), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            code = runner_main([
                "--repo", str(self.repo),
                "--opencode-bin", str(self.fake_opencode),
                "--gh-bin", str(self.fake_gh),
                "queue", "7",
            ])
        self.assertEqual(code, 2)
        self.assertIn("missing required label", err.getvalue())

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


class MergeCommandTests(LocalRunnerTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.fake_gh.write_text(FAKE_MERGE_GH, encoding="utf-8")
        self.fake_gh.chmod(0o755)
        self.merge_state = self.root / "merge-state.json"
        self.view_queue = self.root / "merge-view-queue.json"

    def gh_commands(self) -> list[list[str]]:
        if not self.gh_log.exists():
            return []
        return [json.loads(line) for line in self.gh_log.read_text().splitlines()]

    def pr_json(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "number": 16,
            "url": "https://example.test/pull/16",
            "state": "OPEN",
            "isDraft": False,
            "isCrossRepository": False,
            "headRefName": "local/issue-16-feature",
            "baseRefName": "main",
            "mergedAt": None,
            "mergeCommit": None,
            "statusCheckRollup": [
                {"__typename": "CheckRun", "name": "version-check",
                 "status": "COMPLETED", "conclusion": "SUCCESS"},
            ],
        }
        data.update(overrides)
        return data

    def merge_env(self, **extra: str) -> dict[str, str]:
        return self.env(**extra)

    def write_queue(self, items: list[dict[str, object]]) -> None:
        self.view_queue.write_text(json.dumps(items), encoding="utf-8")

    def test_target_resolution_number_hash_url_branch(self) -> None:
        runner = self.make_runner()
        list_payload = json.dumps([
            {"number": 16, "state": "OPEN", "url": "https://example.test/pull/16"}
        ])
        env = self.merge_env(
            FAKE_MERGE_PR=json.dumps(self.pr_json()),
            FAKE_MERGE_LIST=list_payload,
        )
        with mock.patch.dict(os.environ, env, clear=False):
            for target in ("16", "#16", "https://example.test/acme/repo/pull/16"):
                outcome = runner.merge(target, wait=False)
                self.assertEqual(outcome.pr_number, 16)
                self.assertEqual(outcome.url, "https://example.test/pull/16")

            outcome = runner.merge("feature/merge-me", wait=False)
            self.assertEqual(outcome.pr_number, 16)

        commands = self.gh_commands()
        lists = [cmd for cmd in commands if cmd[:2] == ["pr", "list"]]
        self.assertTrue(any("feature/merge-me" in cmd for cmd in lists))

    def test_job_id_merge_target_is_not_resolved(self) -> None:
        with mock.patch.dict(os.environ, self.merge_env(), clear=False):
            with self.assertRaisesRegex(RunnerError, r"no pull request found|invalid merge target"):
                self.make_runner().merge("job-empty")

    def test_draft_is_marked_ready_then_checks_are_waited_again(self) -> None:
        self.merge_state.write_text(json.dumps(self.pr_json(isDraft=True)), encoding="utf-8")
        runner = self.make_runner()
        with mock.patch.dict(
            os.environ, self.merge_env(FAKE_MERGE_STATE=str(self.merge_state)), clear=False
        ):
            outcome = runner.merge("16", wait=False, poll_seconds=0, sleep=lambda _s: None)
        self.assertTrue(outcome.was_draft)
        commands = self.gh_commands()
        ready_index = commands.index(["pr", "ready", "16"])
        merge_index = next(i for i, cmd in enumerate(commands) if cmd[:2] == ["pr", "merge"])
        self.assertLess(ready_index, merge_index)
        view_indexes = [
            i for i, cmd in enumerate(commands)
            if cmd[:2] == ["pr", "view"] and "statusCheckRollup" in cmd[cmd.index("--json") + 1]
        ]
        # One initial view before ready, one check view after ready before merge.
        self.assertTrue(any(ready_index < i < merge_index for i in view_indexes))
        self.assertGreaterEqual(len(view_indexes), 2)
        self.assertFalse(json.loads(self.merge_state.read_text()).get("isDraft"))

    def test_draft_ready_waits_past_skipped_version_check(self) -> None:
        skipped_draft = self.pr_json(isDraft=True, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check",
             "status": "COMPLETED", "conclusion": "SKIPPED"},
        ])
        still_skipped = self.pr_json(isDraft=False, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check",
             "status": "COMPLETED", "conclusion": "SKIPPED"},
        ])
        passed = self.pr_json(isDraft=False)
        self.write_queue([skipped_draft, still_skipped, passed])
        sleeps: list[float] = []
        with mock.patch.dict(
            os.environ,
            self.merge_env(FAKE_MERGE_VIEW_QUEUE=str(self.view_queue)),
            clear=False,
        ):
            outcome = self.make_runner().merge(
                "16", timeout_minutes=1, poll_seconds=5, sleep=lambda s: sleeps.append(s)
            )
        self.assertTrue(outcome.was_draft)
        self.assertEqual(sleeps, [5.0])
        self.assertEqual(len([c for c in self.gh_commands() if c[:2] == ["pr", "merge"]]), 1)

    def test_draft_ready_skipped_version_check_is_not_passing(self) -> None:
        skipped = self.pr_json(isDraft=True, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check",
             "status": "COMPLETED", "conclusion": "SKIPPED"},
        ])
        with mock.patch.dict(
            os.environ, self.merge_env(FAKE_MERGE_PR=json.dumps(skipped)), clear=False
        ):
            runner = self.make_runner()
            with self.assertRaisesRegex(RunnerError, r"pending.*version-check.*--no-wait"):
                runner.merge("16", wait=False)
            with self.assertRaisesRegex(RunnerError, r"timed out.*version-check"):
                runner.merge("16", timeout_minutes=0.0, poll_seconds=0, sleep=lambda _s: None)
        self.assertFalse(any(cmd[:2] == ["pr", "merge"] for cmd in self.gh_commands()))

    def test_draft_ready_empty_rollup_still_awaits_version_check(self) -> None:
        skipped = self.pr_json(isDraft=True, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check",
             "status": "COMPLETED", "conclusion": "SKIPPED"},
        ])
        empty = self.pr_json(isDraft=False, statusCheckRollup=[])
        self.write_queue([skipped, empty])
        with mock.patch.dict(
            os.environ,
            self.merge_env(FAKE_MERGE_VIEW_QUEUE=str(self.view_queue)),
            clear=False,
        ):
            with self.assertRaisesRegex(RunnerError, r"timed out.*version-check"):
                self.make_runner().merge(
                    "16", timeout_minutes=0.0, poll_seconds=0, sleep=lambda _s: None
                )
        self.assertFalse(any(cmd[:2] == ["pr", "merge"] for cmd in self.gh_commands()))

    def test_draft_ready_with_workflow_file_requires_fresh_version_check(self) -> None:
        workflow = self.repo / ".github" / "workflows" / "version-bump.yml"
        workflow.parent.mkdir(parents=True, exist_ok=True)
        workflow.write_text("name: Version bump\n", encoding="utf-8")
        draft_empty = self.pr_json(isDraft=True, statusCheckRollup=[])
        still_empty = self.pr_json(isDraft=False, statusCheckRollup=[])
        skipped = self.pr_json(isDraft=False, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check",
             "status": "COMPLETED", "conclusion": "SKIPPED"},
        ])
        passed = self.pr_json(isDraft=False)
        self.write_queue([draft_empty, still_empty, skipped, passed])
        sleeps: list[float] = []
        with mock.patch.dict(
            os.environ,
            self.merge_env(FAKE_MERGE_VIEW_QUEUE=str(self.view_queue)),
            clear=False,
        ):
            outcome = self.make_runner().merge(
                "16", timeout_minutes=1, poll_seconds=5, sleep=lambda s: sleeps.append(s)
            )
        self.assertTrue(outcome.was_draft)
        self.assertEqual(sleeps, [5.0, 5.0])
        self.assertEqual(len([c for c in self.gh_commands() if c[:2] == ["pr", "merge"]]), 1)

    def test_draft_ready_fresh_failing_version_check_refuses_merge(self) -> None:
        skipped = self.pr_json(isDraft=True, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check",
             "status": "COMPLETED", "conclusion": "SKIPPED"},
        ])
        failing = self.pr_json(isDraft=False, statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check",
             "status": "COMPLETED", "conclusion": "FAILURE"},
        ])
        self.write_queue([skipped, failing])
        with mock.patch.dict(
            os.environ,
            self.merge_env(FAKE_MERGE_VIEW_QUEUE=str(self.view_queue)),
            clear=False,
        ):
            with self.assertRaisesRegex(RunnerError, r"failed.*version-check"):
                self.make_runner().merge(
                    "16", timeout_minutes=1, poll_seconds=5, sleep=lambda _s: None
                )
        self.assertFalse(any(cmd[:2] == ["pr", "merge"] for cmd in self.gh_commands()))

    def test_waits_for_pending_checks_until_success(self) -> None:
        pending = self.pr_json(statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check", "status": "IN_PROGRESS", "conclusion": None}
        ])
        passed = self.pr_json()
        self.write_queue([pending, pending, passed])
        sleeps: list[float] = []
        with mock.patch.dict(
            os.environ,
            self.merge_env(
                FAKE_MERGE_PR=json.dumps(passed),
                FAKE_MERGE_VIEW_QUEUE=str(self.view_queue),
            ),
            clear=False,
        ):
            outcome = self.make_runner().merge(
                "16", timeout_minutes=1, poll_seconds=5, sleep=lambda s: sleeps.append(s)
            )
        self.assertEqual(outcome.pr_number, 16)
        self.assertEqual(sleeps, [5.0])
        self.assertEqual(len([c for c in self.gh_commands() if c[:2] == ["pr", "merge"]]), 1)

    def test_failing_check_refuses_merge_with_check_name(self) -> None:
        failing = self.pr_json(statusCheckRollup=[
            {"__typename": "CheckRun", "name": "version-check", "status": "COMPLETED", "conclusion": "FAILURE"}
        ])
        with mock.patch.dict(
            os.environ, self.merge_env(FAKE_MERGE_PR=json.dumps(failing)), clear=False
        ):
            with self.assertRaisesRegex(RunnerError, r"failed.*version-check"):
                self.make_runner().merge("16")
        commands = self.gh_commands()
        self.assertFalse(any(cmd[:2] == ["pr", "merge"] for cmd in commands))
        self.assertFalse(any(cmd[:2] == ["pr", "ready"] for cmd in commands))

    def test_pending_checks_no_wait_and_timeout_paths(self) -> None:
        pending = self.pr_json(statusCheckRollup=[
            {"__typename": "StatusContext", "context": "ci/build", "state": "PENDING"}
        ])
        env = self.merge_env(FAKE_MERGE_PR=json.dumps(pending))
        with mock.patch.dict(os.environ, env, clear=False):
            runner = self.make_runner()
            with self.assertRaisesRegex(RunnerError, r"pending.*ci/build.*--no-wait"):
                runner.merge("16", wait=False)
            with self.assertRaisesRegex(RunnerError, r"timed out.*ci/build"):
                runner.merge("16", timeout_minutes=0.0, poll_seconds=0, sleep=lambda _s: None)
        self.assertFalse(any(cmd[:2] == ["pr", "merge"] for cmd in self.gh_commands()))

    def test_no_checks_reported_still_merges(self) -> None:
        no_checks = self.pr_json(statusCheckRollup=[])
        with mock.patch.dict(
            os.environ, self.merge_env(FAKE_MERGE_PR=json.dumps(no_checks)), clear=False
        ):
            outcome = self.make_runner().merge("16", wait=False)
        self.assertEqual(outcome.pr_number, 16)
        self.assertTrue(any(cmd[:2] == ["pr", "merge"] for cmd in self.gh_commands()))

    def test_merge_command_args_success_output_and_no_admin(self) -> None:
        output = io.StringIO()
        with mock.patch.dict(
            os.environ, self.merge_env(FAKE_MERGE_PR=json.dumps(self.pr_json())), clear=False
        ):
            with contextlib.redirect_stdout(output):
                outcome = self.make_runner().merge("16", wait=False)
        self.assertEqual(outcome.merge_commit, "abc123def4567890abc123def4567890abc123de")
        self.assertEqual(outcome.url, "https://example.test/pull/16")
        self.assertEqual(outcome.branch, "local/issue-16-feature")
        self.assertIn("merged PR #16", output.getvalue())
        self.assertIn("abc123def4567890abc123def4567890abc123de", output.getvalue())
        commands = self.gh_commands()
        merges = [cmd for cmd in commands if cmd[:2] == ["pr", "merge"]]
        self.assertEqual(merges, [["pr", "merge", "16", "--merge", "--delete-branch"]])
        flat = [arg for cmd in commands for arg in cmd]
        self.assertNotIn("--admin", flat)
        self.assertNotIn("--force", flat)

    def test_squash_merge_option(self) -> None:
        with mock.patch.dict(
            os.environ, self.merge_env(FAKE_MERGE_PR=json.dumps(self.pr_json())), clear=False
        ):
            outcome = self.make_runner().merge("16", squash=True, wait=False)
        self.assertTrue(outcome.squash)
        merges = [c for c in self.gh_commands() if c[:2] == ["pr", "merge"]]
        self.assertEqual(merges, [["pr", "merge", "16", "--squash", "--delete-branch"]])

    def test_guard_refuses_task_mode_marker(self) -> None:
        with mock.patch.dict(
            os.environ,
            self.merge_env(
                FAKE_MERGE_PR=json.dumps(self.pr_json()),
                AUTOPILOT_TASK_MODE="1",
            ),
            clear=False,
        ):
            with self.assertRaisesRegex(RunnerError, r"task mode"):
                self.make_runner().merge("16")
        self.assertEqual(self.gh_commands(), [])

    def test_legacy_job_id_env_is_ignored_by_merge(self) -> None:
        with mock.patch.dict(
            os.environ,
            self.merge_env(
                FAKE_MERGE_PR=json.dumps(self.pr_json()),
                AUTOPILOT_JOB_ID="job-123",
            ),
            clear=False,
        ):
            outcome = self.make_runner().merge("16", wait=False)
        self.assertEqual(outcome.pr_number, 16)

    def test_runner_sets_task_mode_marker_for_agent(self) -> None:
        env_log = self.root / "opencode-env.json"
        with mock.patch.dict(
            os.environ, self.merge_env(FAKE_OPENCODE_ENV=str(env_log)), clear=False
        ):
            outcome = self.make_runner().worktree("Do the thing")
        self.assertEqual(outcome.status, "changed")
        data = json.loads(env_log.read_text())
        self.assertEqual(data["AUTOPILOT_TASK_MODE"], "1")
        self.assertNotIn("AUTOPILOT_JOB_ID", data)

    def test_refuses_fork_closed_merged_and_non_default_base(self) -> None:
        cases = [
            (self.pr_json(isCrossRepository=True), "fork"),
            (self.pr_json(state="MERGED", mergedAt="2026-12-23T00:00:00Z"), "already merged"),
            (self.pr_json(state="CLOSED"), "closed without being merged"),
            (self.pr_json(baseRefName="develop"), "not 'main'"),
        ]
        for pr_data, pattern in cases:
            self.gh_log.unlink(missing_ok=True)
            self.view_queue.unlink(missing_ok=True)
            with mock.patch.dict(
                os.environ,
                self.merge_env(FAKE_MERGE_PR=json.dumps(pr_data)),
                clear=False,
            ):
                with self.assertRaisesRegex(RunnerError, pattern):
                    self.make_runner().merge("16")
            self.assertFalse(
                any(c[:2] == ["pr", "merge"] for c in self.gh_commands()),
                f"unexpected merge for {pattern}",
            )
            self.assertFalse(any(c[:2] == ["pr", "ready"] for c in self.gh_commands()))

        with mock.patch.dict(
            os.environ,
            self.merge_env(FAKE_MERGE_PR=json.dumps(self.pr_json(baseRefName="develop"))),
            clear=False,
        ):
            outcome = self.make_runner().merge("16", base="develop", wait=False)
        self.assertEqual(outcome.pr_number, 16)

    def test_not_a_git_repository_refused(self) -> None:
        plain = self.root / "not-a-repo"
        plain.mkdir()
        runner = LocalRunner(plain, gh_bin=str(self.fake_gh))
        with self.assertRaisesRegex(RunnerError, r"not a git repository"):
            runner.merge("16")

    def test_repeat_on_merged_refuses_already_merged(self) -> None:
        open_pr = self.pr_json()
        merged_pr = self.pr_json(state="MERGED", mergedAt="2026-12-23T00:00:00Z")
        self.write_queue([open_pr, open_pr, merged_pr])
        with mock.patch.dict(
            os.environ,
            self.merge_env(
                FAKE_MERGE_PR=json.dumps(open_pr),
                FAKE_MERGE_VIEW_QUEUE=str(self.view_queue),
            ),
            clear=False,
        ):
            runner = self.make_runner()
            first = runner.merge("16", wait=False)
            self.assertEqual(first.pr_number, 16)
            with self.assertRaisesRegex(RunnerError, r"already merged"):
                runner.merge("16", wait=False)
        merges = [c for c in self.gh_commands() if c[:2] == ["pr", "merge"]]
        self.assertEqual(len(merges), 1)

    def test_branch_with_multiple_open_prs_fails_clearly(self) -> None:
        payload = json.dumps([
            {"number": 16, "state": "OPEN"},
            {"number": 17, "state": "OPEN"},
        ])
        with mock.patch.dict(
            os.environ,
            self.merge_env(FAKE_MERGE_LIST=payload, FAKE_MERGE_PR=json.dumps(self.pr_json())),
            clear=False,
        ):
            with self.assertRaisesRegex(RunnerError, r"multiple open pull requests.*#16, #17"):
                self.make_runner().merge("feature/merge-me")
        self.assertFalse(any(c[:2] == ["pr", "merge"] for c in self.gh_commands()))

    def test_gh_merge_failure_is_reported(self) -> None:
        with mock.patch.dict(
            os.environ,
            self.merge_env(
                FAKE_MERGE_PR=json.dumps(self.pr_json()),
                FAKE_MERGE_FAIL="pull request is blocked by branch protection",
            ),
            clear=False,
        ):
            with self.assertRaisesRegex(RunnerError, r"blocked by branch protection"):
                self.make_runner().merge("16", wait=False)

    def test_cli_returns_nonzero_on_refusal_and_zero_on_success(self) -> None:
        err = io.StringIO()
        with mock.patch.dict(
            os.environ, self.merge_env(AUTOPILOT_TASK_MODE="1"), clear=False
        ):
            with contextlib.redirect_stderr(err):
                code = runner_main([
                    "--repo", str(self.repo), "--gh-bin", str(self.fake_gh),
                    "merge", "16",
                ])
        self.assertEqual(code, 2)
        self.assertIn("task mode", err.getvalue())

        out = io.StringIO()
        with mock.patch.dict(
            os.environ, self.merge_env(FAKE_MERGE_PR=json.dumps(self.pr_json())), clear=False
        ):
            with contextlib.redirect_stdout(out):
                code = runner_main([
                    "--repo", str(self.repo), "--gh-bin", str(self.fake_gh),
                    "merge", "16", "--no-wait",
                ])
        self.assertEqual(code, 0)
        self.assertIn("merged PR #16", out.getvalue())
        self.assertIn("abc123def4567890abc123def4567890abc123de", out.getvalue())

    def test_dry_run_lock_active_and_argument_validation_refuse_before_gh(self) -> None:
        env = self.merge_env(FAKE_MERGE_PR=json.dumps(self.pr_json()))
        with mock.patch.dict(os.environ, env, clear=False):
            dry = self.make_runner(dry_run=True)
            with self.assertRaisesRegex(RunnerError, r"dry-run"):
                dry.merge("16")
            runner = self.make_runner()
            with self.assertRaisesRegex(RunnerError, r"base branch must not be empty"):
                runner.merge("16", base="")
            with self.assertRaisesRegex(RunnerError, r"timeout minutes must be >= 0"):
                runner.merge("16", timeout_minutes=-1)
            with self.assertRaisesRegex(RunnerError, r"poll seconds must be >= 0"):
                runner.merge("16", poll_seconds=-1)
            with run_lock(runner.lock_path, "task"):
                with self.assertRaisesRegex(RunnerError, r"task run is active"):
                    runner.merge("16")
        self.assertEqual(self.gh_commands(), [])

    def test_ready_failure_is_reported_without_merge(self) -> None:
        self.merge_state.write_text(json.dumps(self.pr_json(isDraft=True)), encoding="utf-8")
        with mock.patch.dict(
            os.environ,
            self.merge_env(
                FAKE_MERGE_STATE=str(self.merge_state),
                FAKE_MERGE_READY_FAIL="1",
            ),
            clear=False,
        ):
            with self.assertRaisesRegex(RunnerError, r"simulated ready failure"):
                self.make_runner().merge("16", wait=False)
        self.assertFalse(any(c[:2] == ["pr", "merge"] for c in self.gh_commands()))

    def test_merge_commit_falls_back_to_gh_merge_output_when_final_view_fails(self) -> None:
        with mock.patch.dict(
            os.environ,
            self.merge_env(
                FAKE_MERGE_PR=json.dumps(self.pr_json()),
                FAKE_MERGE_FINAL_FAIL="1",
            ),
            clear=False,
        ):
            outcome = self.make_runner().merge("16", wait=False)
        self.assertEqual(outcome.merge_commit, "abc123def4567890abc123def4567890abc123de")
        self.assertEqual(outcome.url, "https://example.test/pull/16")

    def test_fork_head_repository_mismatch_and_pr_url_origin_mismatch_refused(self) -> None:
        original = git(self.repo, "remote", "get-url", "origin").stdout.strip()
        git(self.repo, "remote", "set-url", "origin", "https://github.com/acme/repo.git")
        try:
            fork_head = self.pr_json(
                isCrossRepository=False,
                headRepository={"name": "other"},
                headRepositoryOwner={"login": "acme"},
            )
            with mock.patch.dict(
                os.environ, self.merge_env(FAKE_MERGE_PR=json.dumps(fork_head)), clear=False
            ):
                with self.assertRaisesRegex(RunnerError, r"fork"):
                    self.make_runner().merge("16", wait=False)
            with mock.patch.dict(
                os.environ, self.merge_env(FAKE_MERGE_PR=json.dumps(self.pr_json())), clear=False
            ):
                with self.assertRaisesRegex(RunnerError, r"not this repository's origin"):
                    self.make_runner().merge("https://github.com/other/repo/pull/16", wait=False)
        finally:
            git(self.repo, "remote", "set-url", "origin", original)
        self.assertFalse(any(c[:2] == ["pr", "merge"] for c in self.gh_commands()))


if __name__ == "__main__":
    unittest.main()
