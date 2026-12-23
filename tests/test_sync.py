import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autopilot_lane import sync as sync_mod
from autopilot_lane.config import ConfigError, load_config, template_variables
from autopilot_lane.local_runner import LocalRunner

ROOT = Path(__file__).resolve().parents[1]

CONSUMER_CONFIG = {
    "version": 1,
    "project": {"name": "Demo Project", "slug": "demo-project"},
    "upstream": {"repo": "example/autopilot", "ref": "main"},
    "launchd": {"label_prefix": "com.demo-project"},
    "commands": {"test": ["scripts/autopilot check", "make test"]},
    "docs": {"read": ["AGENTS.md", "docs/VISION.md"]},
}

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def copy_framework(dst: Path) -> None:
    root = ROOT.resolve()

    def ignore(dirpath: str, names: list[str]) -> set[str]:
        rel = Path(dirpath).resolve().relative_to(root).as_posix()
        ignored = {
            name
            for name in names
            if name in {".git", "__pycache__", ".autopilot", ".DS_Store"} or name.endswith(".pyc")
        }
        if rel == ".":
            ignored.update(name for name in names if name in {"autopilot", "autopilot.lock.json"})
        return ignored

    shutil.copytree(ROOT, dst, ignore=ignore)


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=repo, text=True, capture_output=True, env={**os.environ, **GIT_ENV}, check=True
    )
    return proc.stdout.strip()


def init_git(repo: Path) -> None:
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "snapshot")


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def run_capture(func, *args, **kwargs):
    lines: list[str] = []
    result = func(*args, out=lines.append, **kwargs)
    return result, "\n".join(lines)


class SyncTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.upstream = self.root / "upstream-framework"
        copy_framework(self.upstream)
        init_git(self.upstream)
        self.consumer = self.root / "consumer"
        self.consumer.mkdir()
        (self.consumer / "AGENTS.md").write_text("# Demo\n", encoding="utf-8")
        (self.consumer / "docs").mkdir()
        (self.consumer / "docs" / "VISION.md").write_text("# Vision\n", encoding="utf-8")
        self.write_config(CONSUMER_CONFIG)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write_config(self, data: dict) -> None:
        (self.consumer / "autopilot.config.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def bootstrap(self):
        return run_capture(sync_mod.update_repo, self.consumer, source=self.upstream)

    def read_lock(self) -> dict:
        return json.loads((self.consumer / "autopilot.lock.json").read_text(encoding="utf-8"))


class VendorAndSyncTests(SyncTestBase):
    def test_update_vendors_framework_and_syncs_generated_files(self) -> None:
        code, out = self.bootstrap()
        self.assertEqual(code, 0, out)
        head = git(self.upstream, "rev-parse", "HEAD")

        lock = self.read_lock()
        self.assertEqual(lock["framework"]["repo"], "example/autopilot")
        self.assertEqual(lock["framework"]["commit"], head)
        self.assertEqual(lock["framework"]["version"], "0.2.1")
        self.assertEqual(lock["framework"]["vendored_at"], "autopilot")
        self.assertEqual(lock["framework"]["tree_sha256"], sync_mod.tree_sha256(self.consumer / "autopilot"))

        # Vendored framework is present without VCS data or upstream-only config.
        self.assertTrue((self.consumer / "autopilot" / "VERSION").is_file())
        self.assertFalse((self.consumer / "autopilot" / ".git").exists())
        self.assertFalse((self.consumer / "autopilot" / "autopilot.lock.json").exists())
        # The vendored snapshot is self-contained (includes the framework's own config/docs).
        self.assertTrue((self.consumer / "autopilot" / "autopilot.config.json").is_file())
        # The project's generated files are rendered from the project's config, not the vendored one.
        self.assertIn("Demo Project", (self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8"))

        expected = {
            ".github/workflows/repo-assist.md",
            ".github/workflows/repo-assist.lock.yml",
            ".github/workflows/shared/opencode.md",
            ".github/aw/actions-lock.json",
            ".github/ISSUE_TEMPLATE/autopilot-upstream.md",
            ".opencode/agents/autopilot.md",
            ".opencode/agents/autopilot-researcher.md",
            ".opencode/agents/autopilot-engineer.md",
            ".opencode/agents/autopilot-reviewer.md",
            "prompts/local_cycle.md",
            "prompts/local_issue.md",
            "prompts/local_research.md",
            "prompts/local_task.md",
            "prompts/dispatch_issue.md",
            "scripts/autopilot",
            "scripts/autopilot-local",
            "scripts/install-launchd.sh",
            "scripts/uninstall-launchd.sh",
            "scripts/setup-telegram-bot.sh",
            "scripts/setup-labels.sh",
            "ops/launchd/com.demo-project.queue.plist.template",
            "ops/launchd/com.demo-project.cycle.plist.template",
            "ops/launchd/com.demo-project.telegram-bot.plist.template",
        }
        self.assertEqual(set(lock["generated"]), expected)
        for target in expected:
            self.assertTrue((self.consumer / target).is_file(), target)
            self.assertIn(target, lock["generated"])
            self.assertIn("sha256", lock["generated"][target])

        agent = (self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8")
        self.assertTrue(agent.startswith("---\n# DO NOT EDIT:"))
        self.assertIn("Demo Project", agent)
        self.assertIn(f"example/autopilot@{head[:12]}", agent)
        self.assertNotIn("{{PROTECTED_PATHS_DENY}}", agent)
        self.assertIn('resource: "autopilot/**"', agent)
        self.assertIn('resource: "docs/VISION.md"', agent)
        self.assertIn('resource: "docs/ROADMAP.md"', agent)
        self.assertIn("scripts/autopilot-local dispatch", agent)
        self.assertIn("/ship", agent)
        self.assertIn("--route queue", agent)
        self.assertIn("--route cloud", agent)

        prompt = (self.consumer / "prompts" / "local_cycle.md").read_text(encoding="utf-8")
        self.assertTrue(prompt.startswith("<!-- DO NOT EDIT:"))
        self.assertIn("Demo Project", prompt)
        self.assertIn("`scripts/autopilot check`", prompt)
        self.assertIn("`make test`", prompt)
        self.assertIn("{{repo}}", prompt)  # runtime placeholders stay intact
        self.assertNotIn("{{PROJECT_NAME}}", prompt)
        self.assertNotIn("{{TEST_COMMANDS}}", prompt)

        dispatch_prompt = (self.consumer / "prompts" / "dispatch_issue.md").read_text(encoding="utf-8")
        self.assertTrue(dispatch_prompt.startswith("<!-- DO NOT EDIT:"))
        self.assertIn("scripts/autopilot-local dispatch", dispatch_prompt)
        self.assertIn("{{instructions}}", dispatch_prompt)  # runtime placeholders stay intact
        self.assertIn("{{route}}", dispatch_prompt)
        self.assertNotIn("{{DISPATCH_COMMAND}}", dispatch_prompt)

        issue_template = (self.consumer / ".github" / "ISSUE_TEMPLATE" / "autopilot-upstream.md").read_text(encoding="utf-8")
        self.assertTrue(issue_template.startswith("---\n"))
        self.assertIn("labels: autopilot-upstream", issue_template)
        self.assertIn("<!-- DO NOT EDIT:", issue_template)
        self.assertIn("example/autopilot", issue_template)

        workflow = (self.consumer / ".github" / "workflows" / "repo-assist.md").read_text(encoding="utf-8")
        self.assertTrue(workflow.startswith("---\n# DO NOT EDIT:"))
        self.assertNotIn("gfx73/autopilot@", workflow.splitlines()[1])  # static marker keeps lock portable
        self.assertNotIn("Autopilot Lab", workflow)
        self.assertNotIn("Game Trader", workflow)

        launchd = (self.consumer / "ops" / "launchd" / "com.demo-project.queue.plist.template").read_text(encoding="utf-8")
        self.assertIn("com.demo-project.queue", launchd)
        self.assertIn("StartInterval", launchd)
        self.assertIn("<!-- DO NOT EDIT:", launchd)

        setup_labels = (self.consumer / "scripts" / "setup-labels.sh").read_text(encoding="utf-8")
        self.assertIn("create autopilot-upstream", setup_labels)
        self.assertTrue(os.access(self.consumer / "scripts" / "autopilot", os.X_OK))

        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)
        self.assertIn("check passed", out)

        code, out = run_capture(sync_mod.sync_repo, self.consumer)
        self.assertEqual(code, 0, out)
        self.assertIn("0 updated", out)

    def test_scripts_wrapper_runs_check_in_consumer(self) -> None:
        self.bootstrap()
        proc = subprocess.run(
            [str(self.consumer / "scripts" / "autopilot"), "check"],
            cwd=self.consumer, text=True, capture_output=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("check passed", proc.stdout)

        (self.consumer / "prompts" / "local_task.md").unlink()
        proc = subprocess.run(
            [str(self.consumer / "scripts" / "autopilot"), "check"],
            cwd=self.consumer, text=True, capture_output=True, check=False,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("missing generated file", proc.stdout)

    def test_runner_reads_config_and_renders_prompts(self) -> None:
        self.bootstrap()
        cfg = load_config(self.consumer)
        cfg["agent"]["model"] = "custom-provider/custom-model"
        cfg["branches"]["local_prefix"] = "lane/"
        cfg["labels"]["wip"] = "lane-wip"
        self.write_config(cfg)
        runner = LocalRunner(self.consumer)
        self.assertEqual(runner.model, "custom-provider/custom-model")
        self.assertEqual(runner.branch_prefix, "lane/")
        self.assertEqual(runner.wip_label, "lane-wip")
        self.assertEqual(runner.framework_dir, (self.consumer / "autopilot").resolve())
        prompt = runner.render_prompt("local_cycle.md", repo="/tmp/x", branch="lane/cycle-1", date="2026-01-01")
        self.assertIn("Demo Project", prompt)
        self.assertIn("`make test`", prompt)
        self.assertIn("lane/cycle-1", prompt)
        self.assertIn("/tmp/x", prompt)
        self.assertNotIn("{{", prompt)

    def test_template_variables_cover_expected_placeholders(self) -> None:
        cfg = load_config(self.consumer)
        cfg["launchd"]["label_prefix"] = "com.demo-project"
        variables = template_variables(cfg, self.upstream)
        self.assertEqual(variables["PROJECT_SLUG"], "demo-project")
        self.assertEqual(variables["UPSTREAM_REPO"], "example/autopilot")
        self.assertEqual(variables["LABEL_PREFIX"], "com.demo-project")
        self.assertEqual(variables["MODEL_PROVIDER"], "opencode-go")
        self.assertEqual(variables["MODEL_ID"], "deepseek-v4.1-flash")
        self.assertEqual(variables["AGENT_STEPS_ORCHESTRATOR"], "120")
        self.assertEqual(variables["UPSTREAM_LABEL"], "autopilot-upstream")
        self.assertEqual(variables["DISPATCH_COMMAND"], "scripts/autopilot-local")
        self.assertEqual(variables["DISPATCH_INTENT_PREFIX"], "/ship")
        self.assertEqual(variables["DISPATCH_DEFAULT_ROUTE"], "local")
        self.assertEqual(variables["DISPATCH_WORKTREE_ROOT"], ".autopilot/worktrees")
        self.assertEqual(variables["DISPATCH_AUTO_ISSUE"], "true")
        self.assertIn("`make test`", variables["TEST_COMMANDS"])
        self.assertIn("autopilot/**", variables["PROTECTED_PATHS_DENY"])


class DriftDetectionTests(SyncTestBase):
    def test_check_fails_on_stale_or_missing_generated_files_and_sync_repairs(self) -> None:
        self.bootstrap()
        agent_path = self.consumer / ".opencode" / "agents" / "autopilot.md"
        original = agent_path.read_text(encoding="utf-8")
        agent_path.write_text(original + "\nhand edit\n", encoding="utf-8")

        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 1)
        self.assertIn("stale generated file", out)
        self.assertIn(".opencode/agents/autopilot.md", out)

        (self.consumer / "prompts" / "local_cycle.md").unlink()
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 1)
        self.assertIn("missing generated file", out)

        code, out = run_capture(sync_mod.sync_repo, self.consumer)
        self.assertEqual(code, 0, out)
        self.assertEqual(agent_path.read_text(encoding="utf-8"), original)
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def test_check_fails_when_vendored_framework_is_tampered(self) -> None:
        self.bootstrap()
        template = self.consumer / "autopilot" / "agents" / "autopilot.md"
        original = template.read_text(encoding="utf-8")
        template.write_text(original + "\nlocal tweak\n", encoding="utf-8")

        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 1)
        self.assertIn("tree hash", out)
        self.assertIn("does not match lock", out)

        with self.assertRaises(sync_mod.SyncError):
            run_capture(sync_mod.sync_repo, self.consumer)

        # Removing the stray edit restores the pinned tree and check passes again.
        template.write_text(original, encoding="utf-8")
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def test_check_fails_when_lock_entry_is_missing(self) -> None:
        self.bootstrap()
        lock = self.read_lock()
        del lock["generated"]["scripts/setup-labels.sh"]
        (self.consumer / "autopilot.lock.json").write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 1)
        self.assertIn("missing generated entry", out)
        run_capture(sync_mod.sync_repo, self.consumer)
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def test_invalid_config_is_rejected(self) -> None:
        self.write_config({"version": 1, "project": {"name": "", "slug": "Bad Slug"}, "launchd": {"label_prefix": ""}})
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 1)
        self.assertIn("invalid autopilot.config.json", out)
        with self.assertRaises(ConfigError):
            run_capture(sync_mod.sync_repo, self.consumer)

    def test_invalid_dispatch_config_is_rejected(self) -> None:
        bad = {
            **CONSUMER_CONFIG,
            "dispatch": {
                "default_route": "nowhere",
                "worktree_root": "/tmp/absolute",
                "worktree_ttl_hours": -1,
                "auto_issue": "yes",
            },
        }
        self.write_config(bad)
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.consumer)
        message = str(ctx.exception)
        self.assertIn("dispatch.default_route", message)
        self.assertIn("dispatch.worktree_root", message)
        self.assertIn("dispatch.worktree_ttl_hours", message)
        self.assertIn("dispatch.auto_issue", message)


class UpdateTests(SyncTestBase):
    def add_new_framework_feature(self, version: str = "0.3.0") -> str:
        """Simulate an upstream update with a new template variable and file."""

        (self.upstream / "VERSION").write_text(version + "\n", encoding="utf-8")
        config = self.upstream / "src" / "autopilot_lane" / "config.py"
        text = config.read_text(encoding="utf-8")
        anchor = '        "DISPATCH_AUTO_ISSUE": "true" if dispatch.get("auto_issue", True) else "false",\n'
        self.assertIn(anchor, text)
        text = text.replace(anchor, anchor + '        "UPSTREAM_NEW_VARIABLE": "from-new-framework",\n', 1)
        config.write_text(text, encoding="utf-8")
        helper = self.upstream / "templates" / "scripts" / "new-helper.sh"
        helper.write_text('#!/bin/sh\necho "{{UPSTREAM_NEW_VARIABLE}}"\n', encoding="utf-8")
        return commit_all(self.upstream, "add new template variable and generated helper")

    def test_update_pulls_new_upstream_commit_and_dry_run_does_not_write(self) -> None:
        self.bootstrap()
        old_lock = self.read_lock()
        old_agent = (self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8")

        (self.upstream / "VERSION").write_text("0.3.0\n", encoding="utf-8")
        template = self.upstream / "agents" / "autopilot.md"
        template.write_text(template.read_text(encoding="utf-8") + "\n- New upstream rule.\n", encoding="utf-8")
        new_head = commit_all(self.upstream, "bump to 0.3.0")

        code, out = run_capture(sync_mod.update_repo, self.consumer, source=self.upstream, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("dry-run", out)
        self.assertIn("0.3.0", out)
        self.assertEqual((self.consumer / "autopilot" / "VERSION").read_text(encoding="utf-8").strip(), "0.2.1")
        self.assertEqual(self.read_lock()["framework"]["commit"], old_lock["framework"]["commit"])
        self.assertEqual((self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8"), old_agent)

        code, out = self.bootstrap()
        self.assertEqual(code, 0, out)
        lock = self.read_lock()
        self.assertEqual(lock["framework"]["commit"], new_head)
        self.assertEqual(lock["framework"]["version"], "0.3.0")
        agent = (self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8")
        self.assertIn("New upstream rule.", agent)
        self.assertIn(f"example/autopilot@{new_head[:12]}", agent)
        self.assertIn("v0.3.0", agent)
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def test_update_remote_resolves_commit_and_clones_with_gh(self) -> None:
        self.bootstrap()
        (self.upstream / "VERSION").write_text("0.4.0\n", encoding="utf-8")
        new_head = commit_all(self.upstream, "bump to 0.4.0")

        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        fake_gh = bin_dir / "gh"
        fake_gh.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = \"api\" ]; then printf '%s\\n' \"$FAKE_SHA\"; exit 0; fi\n"
            "if [ \"$1\" = \"repo\" ] && [ \"$2\" = \"clone\" ]; then\n"
            "  dest=\"$4\"\n"
            "  git clone -q \"$FAKE_UPSTREAM\" \"$dest\"\n"
            "  exit 0\n"
            "fi\n"
            "echo \"unexpected gh args: $*\" >&2\n"
            "exit 1\n",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)
        env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "FAKE_SHA": new_head,
            "FAKE_UPSTREAM": str(self.upstream),
        }
        with mock.patch.dict(os.environ, env, clear=False):
            code, out = run_capture(sync_mod.update_repo, self.consumer, upstream="example/autopilot", ref="main")
        self.assertEqual(code, 0, out)
        self.assertIn("example/autopilot@" + new_head[:12], out)
        lock = self.read_lock()
        self.assertEqual(lock["framework"]["commit"], new_head)
        self.assertEqual(lock["framework"]["version"], "0.4.0")
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def test_update_with_no_sync_leaves_generated_files_stale(self) -> None:
        self.bootstrap()
        (self.upstream / "VERSION").write_text("0.3.0\n", encoding="utf-8")
        commit_all(self.upstream, "bump to 0.3.0")
        code, out = run_capture(sync_mod.update_repo, self.consumer, source=self.upstream, no_sync=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read_lock()["framework"]["version"], "0.3.0")
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 1)
        run_capture(sync_mod.sync_repo, self.consumer)
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def run_consumer_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.consumer / "scripts" / "autopilot"), *args],
            cwd=self.consumer,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_update_syncs_with_newly_vendored_template_variable_and_file(self) -> None:
        self.bootstrap()
        new_head = self.add_new_framework_feature()

        code, out = run_capture(sync_mod.update_repo, self.consumer, source=self.upstream)
        self.assertEqual(code, 0, out)
        self.assertIn("updated: scripts/new-helper.sh", out)
        self.assertIn("sync:", out)

        helper = self.consumer / "scripts" / "new-helper.sh"
        self.assertTrue(helper.is_file())
        content = helper.read_text(encoding="utf-8")
        self.assertIn("from-new-framework", content)
        self.assertNotIn("{{UPSTREAM_NEW_VARIABLE}}", content)
        self.assertTrue(os.access(helper, os.X_OK))

        lock = self.read_lock()
        self.assertEqual(lock["framework"]["commit"], new_head)
        self.assertEqual(lock["framework"]["version"], "0.3.0")
        self.assertIn("scripts/new-helper.sh", lock["generated"])

        # Fresh consumer CLI uses the newly vendored framework for check too.
        proc = self.run_consumer_cli("check")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("check passed", proc.stdout)

    def test_update_no_sync_with_new_framework_defers_generation_to_new_cli(self) -> None:
        self.bootstrap()
        new_head = self.add_new_framework_feature()

        code, out = run_capture(sync_mod.update_repo, self.consumer, source=self.upstream, no_sync=True)
        self.assertEqual(code, 0, out)
        self.assertIn("skipping sync (--no-sync)", out)
        self.assertEqual(self.read_lock()["framework"]["commit"], new_head)
        self.assertEqual(self.read_lock()["framework"]["version"], "0.3.0")
        self.assertFalse((self.consumer / "scripts" / "new-helper.sh").exists())

        proc = self.run_consumer_cli("check")
        self.assertEqual(proc.returncode, 1)

        proc = self.run_consumer_cli("sync")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        helper = (self.consumer / "scripts" / "new-helper.sh").read_text(encoding="utf-8")
        self.assertIn("from-new-framework", helper)
        self.assertNotIn("{{UPSTREAM_NEW_VARIABLE}}", helper)

        proc = self.run_consumer_cli("check")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("check passed", proc.stdout)

    def test_update_sync_failure_reports_recovery_guidance(self) -> None:
        self.bootstrap()
        (self.upstream / "VERSION").write_text("0.3.0\n", encoding="utf-8")
        bad = self.upstream / "templates" / "scripts" / "bad-new.sh"
        bad.write_text('#!/bin/sh\necho "{{UNDEFINED_UPSTREAM_VARIABLE}}"\n', encoding="utf-8")
        new_head = commit_all(self.upstream, "add template with unknown variable")

        with self.assertRaises(sync_mod.SyncError) as ctx:
            run_capture(sync_mod.update_repo, self.consumer, source=self.upstream)
        message = str(ctx.exception)
        self.assertIn("sync failed after updating", message)
        self.assertIn("UNDEFINED_UPSTREAM_VARIABLE", message)
        self.assertIn("scripts/autopilot sync", message)
        self.assertIn("restore autopilot/ and autopilot.lock.json", message)
        # The vendor tree and lock were updated before sync failed; recovery is explicit.
        self.assertEqual(self.read_lock()["framework"]["commit"], new_head)
        self.assertFalse((self.consumer / "scripts" / "bad-new.sh").exists())

    def test_update_already_up_to_date_runs_sync_with_vendored_framework(self) -> None:
        head = self.add_new_framework_feature()
        code, out = self.bootstrap()
        self.assertEqual(code, 0, out)
        missing = self.consumer / "prompts" / "local_task.md"
        missing.unlink()

        bin_dir = self.root / "bin-uptodate"
        bin_dir.mkdir()
        fake_gh = bin_dir / "gh"
        fake_gh.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = \"api\" ]; then printf '%s\\n' \"$FAKE_SHA\"; exit 0; fi\n"
            "echo \"unexpected gh args: $*\" >&2\n"
            "exit 1\n",
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)
        env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "FAKE_SHA": head,
        }
        with mock.patch.dict(os.environ, env, clear=False):
            code, out = run_capture(sync_mod.update_repo, self.consumer, upstream="example/autopilot", ref="main")
        self.assertEqual(code, 0, out)
        self.assertIn("already up to date", out)
        self.assertIn("updated: prompts/local_task.md", out)
        self.assertTrue(missing.is_file())


class SelfHostedFrameworkTests(unittest.TestCase):
    def test_framework_repo_syncs_and_checks_without_lock_or_prompt_rewrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fw = Path(tmp) / "framework"
            copy_framework(fw)
            prompt_before = (fw / "prompts" / "local_cycle.md").read_text(encoding="utf-8")
            code, out = run_capture(sync_mod.check_repo, fw)
            self.assertEqual(code, 0, out)
            self.assertFalse((fw / "autopilot.lock.json").exists())

            # Editing a template without syncing is detected.
            template = fw / "templates" / "scripts" / "setup-labels.sh"
            template.write_text(template.read_text(encoding="utf-8") + "# extra label soon\n", encoding="utf-8")
            code, out = run_capture(sync_mod.check_repo, fw)
            self.assertEqual(code, 1)
            self.assertIn("stale generated file", out)

            code, out = run_capture(sync_mod.sync_repo, fw)
            self.assertEqual(code, 0, out)
            code, out = run_capture(sync_mod.check_repo, fw)
            self.assertEqual(code, 0, out)
            self.assertIn("# extra label soon", (fw / "scripts" / "setup-labels.sh").read_text(encoding="utf-8"))
            # prompts/ is the template source in the framework repo; no header is injected.
            self.assertEqual((fw / "prompts" / "local_cycle.md").read_text(encoding="utf-8"), prompt_before)
            self.assertFalse(prompt_before.startswith("<!-- DO NOT EDIT"))
            self.assertFalse((fw / "autopilot.lock.json").exists())

    def test_update_is_rejected_in_framework_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fw = Path(tmp) / "framework"
            copy_framework(fw)
            init_git(fw)
            with self.assertRaises(sync_mod.SyncError):
                run_capture(sync_mod.update_repo, fw, source=fw)


if __name__ == "__main__":
    unittest.main()
