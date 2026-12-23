import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autopilot_lane import sync as sync_mod
from autopilot_lane.config import (
    ConfigError,
    DEFAULT_TELEGRAM_BOT_REF,
    DEFAULT_TELEGRAM_BOT_REPO,
    load_config,
    render_template,
    template_variables,
)
from autopilot_lane.local_runner import LocalRunner, RunnerError

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def bump_patch(version: str) -> str:
    major, minor, patch = (int(part) for part in version.split("."))
    return f"{major}.{minor}.{patch + 1}"


NEXT_VERSION = bump_patch(FRAMEWORK_VERSION)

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


def parse_agent_permissions(text: str) -> list[tuple[str, str, str]]:
    """Extract (action, resource, effect) rules from generated agent frontmatter."""

    assert text.startswith("---\n"), "agent file must start with YAML frontmatter"
    frontmatter = text.split("\n---\n", 1)[0]
    rules: list[tuple[str, str, str]] = []
    current: dict[str, str] = {}
    in_permissions = False
    for line in frontmatter.splitlines():
        if line.strip() == "permissions:":
            in_permissions = True
            continue
        if not in_permissions:
            continue
        action = re.match(r'\s*- action:\s*"?([^"\s]+)"?\s*$', line)
        if action:
            current = {"action": action.group(1)}
            continue
        field = re.match(r'\s*(resource|effect):\s*"?([^"]+?)"?\s*$', line)
        if field and current:
            current[field.group(1)] = field.group(2)
            if "action" in current and "resource" in current and "effect" in current:
                rules.append((current["action"], current["resource"], current["effect"]))
                current = {}
    return rules


def effective_effect(rules: list[tuple[str, str, str]], action: str, resource: str) -> str | None:
    """Evaluate rules in order (last matching rule wins, matching OpenCode v2)."""

    from fnmatch import fnmatchcase

    effect: str | None = None
    for rule_action, rule_resource, rule_effect in rules:
        if fnmatchcase(action, rule_action) and fnmatchcase(resource, rule_resource):
            effect = rule_effect
    return effect


SECRET_READ_DENY = {
    ("read", "*.env"),
    ("read", "*.env.*"),
    ("read", "**/.env*"),
    ("read", "~/.config/opencode/autopilot-opencode-key"),
    ("read", "~/.config/opencode/service.json"),
    ("read", "~/.config/opencode/telegram-*"),
}
INTERACTIVE_ASK_RULES = {
    ("shell", "git push*"),
    ("shell", "git reset --hard*"),
    ("shell", "git clean *"),
    ("shell", "git tag*"),
    ("shell", "gh pr merge*"),
    ("shell", "gh pr create*"),
    ("shell", "gh issue*"),
    ("shell", "gh label*"),
    ("shell", "gh release*"),
    ("shell", "gh pr ready*"),
    ("shell", "gh pr edit*"),
    ("shell", "gh pr comment*"),
    ("edit", ".github/workflows/**"),
    ("edit", ".git/**"),
    ("edit", "autopilot/**"),
    ("edit", "docs/VISION.md"),
    ("edit", "docs/ROADMAP.md"),
}
SUBAGENT_ALLOW = {"autopilot-researcher", "autopilot-engineer", "autopilot-reviewer"}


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
        self.assertEqual(lock["framework"]["version"], FRAMEWORK_VERSION)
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
            ".opencode/agents/autopilot-worker.md",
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

        # The self-hosted-only VERSION bump workflow is never generated for consumers.
        self.assertNotIn(".github/workflows/version-bump.yml", lock["generated"])
        self.assertFalse((self.consumer / ".github" / "workflows" / "version-bump.yml").exists())

        agent = (self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8")
        self.assertTrue(agent.startswith("---\n# DO NOT EDIT:"))
        self.assertEqual(agent.splitlines()[1], "# " + sync_mod.GENERATED_HEADER)
        self.assertNotIn(head[:12], agent.splitlines()[1])
        self.assertNotIn(FRAMEWORK_VERSION, agent.splitlines()[1])
        self.assertIn("Demo Project", agent)
        self.assertNotIn(f"example/autopilot@{head[:12]}", agent)
        self.assertNotIn("{{PROTECTED_PATHS_DENY}}", agent)
        self.assertIn('resource: "autopilot/**"', agent)
        self.assertIn('resource: "docs/VISION.md"', agent)
        self.assertIn('resource: "docs/ROADMAP.md"', agent)
        self.assertIn("scripts/autopilot-local dispatch", agent)
        self.assertIn("/ship", agent)
        self.assertIn("--route queue", agent)
        self.assertIn("--route cloud", agent)
        self.assertNotIn("{{PROTECTED_PATHS_ASK}}", agent)

        worker = (self.consumer / ".opencode" / "agents" / "autopilot-worker.md").read_text(encoding="utf-8")
        self.assertTrue(worker.startswith("---\n# DO NOT EDIT:"))
        self.assertEqual(worker.splitlines()[1], "# " + sync_mod.GENERATED_HEADER)
        self.assertIn("Demo Project", worker)
        self.assertNotIn("{{", worker)
        self.assertIn("result.json", worker)
        self.assertNotIn("--route cloud", worker)

        prompt = (self.consumer / "prompts" / "local_cycle.md").read_text(encoding="utf-8")
        self.assertTrue(prompt.startswith("<!-- DO NOT EDIT:"))
        self.assertTrue(prompt.startswith("<!-- " + sync_mod.GENERATED_HEADER + " -->"))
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
        self.assertEqual(setup_labels.splitlines()[1], "# " + sync_mod.GENERATED_HEADER)
        self.assertIn("create autopilot-upstream", setup_labels)

        setup_bot = (self.consumer / "scripts" / "setup-telegram-bot.sh").read_text(encoding="utf-8")
        self.assertIn(f"BOT_REPO='{DEFAULT_TELEGRAM_BOT_REPO}'", setup_bot)
        self.assertIn(f"BOT_REF='{DEFAULT_TELEGRAM_BOT_REF}'", setup_bot)
        self.assertIn("PROJECTS_ROOT='~/opencode'", setup_bot)
        self.assertIn("AUTOPILOT_NOTIFY_MODE=%s\\n' \"full\"", setup_bot)
        self.assertIn("AUTOPILOT_HEARTBEAT_SECONDS=%s\\n' \"45.0\"", setup_bot)
        self.assertIn("AUTOPILOT_JOB_CATCHUP_MINUTES=%s\\n' \"60\"", setup_bot)
        self.assertIn("AUTOPILOT_MERGE_TIMEOUT_MINUTES=%s\\n' \"25\"", setup_bot)
        self.assertIn("AUTOPILOT_MERGE_POLL_SECONDS=%s\\n' \"15\"", setup_bot)
        self.assertIn("AUTOPILOT_MERGE_CONFIRMATION=%s\\n' \"true\"", setup_bot)
        self.assertIsNone(re.search(r"(?<!\$)\{\{[A-Za-z_][A-Za-z0-9_]*\}\}", setup_bot))

        install_launchd = (self.consumer / "scripts" / "install-launchd.sh").read_text(encoding="utf-8")
        self.assertIn("run scripts/setup-telegram-bot.sh first", install_launchd)
        self.assertIn("opencode-telegram-autopilot", install_launchd)

        bot_plist = (
            self.consumer / "ops" / "launchd" / "com.demo-project.telegram-bot.plist.template"
        ).read_text(encoding="utf-8")
        self.assertIn("<string>com.demo-project.telegram-bot</string>", bot_plist)
        self.assertIn(
            "<string>__HOME__/.local/share/autopilot/opencode-telegram-bot/bin/"
            "opencode-telegram-autopilot</string>",
            bot_plist,
        )
        self.assertIn("<string>start</string>", bot_plist)
        self.assertIn("<!-- DO NOT EDIT:", bot_plist)
        self.assertIsNone(re.search(r"(?<!\$)\{\{[A-Za-z_][A-Za-z0-9_]*\}\}", bot_plist))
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
        self.assertEqual(runner.agent, "autopilot-worker")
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
        self.assertEqual(variables["AGENT_STEPS_WORKER"], "120")
        self.assertEqual(variables["DEFAULT_AGENT"], "autopilot")
        self.assertEqual(variables["TASK_AGENT"], "autopilot-worker")
        self.assertEqual(variables["UPSTREAM_LABEL"], "autopilot-upstream")
        self.assertEqual(variables["DISPATCH_COMMAND"], "scripts/autopilot-local")
        self.assertEqual(variables["DISPATCH_INTENT_PREFIX"], "/ship")
        self.assertEqual(variables["DISPATCH_DEFAULT_ROUTE"], "local")
        self.assertEqual(variables["DISPATCH_WORKTREE_ROOT"], ".autopilot/worktrees")
        self.assertEqual(variables["DISPATCH_AUTO_ISSUE"], "true")
        self.assertEqual(variables["TELEGRAM_BOT_REPO"], DEFAULT_TELEGRAM_BOT_REPO)
        self.assertEqual(variables["TELEGRAM_BOT_REF"], DEFAULT_TELEGRAM_BOT_REF)
        self.assertEqual(variables["TELEGRAM_HEARTBEAT_SECONDS"], "45.0")
        self.assertEqual(variables["TELEGRAM_JOB_CATCHUP_MINUTES"], "60")
        self.assertEqual(variables["TELEGRAM_MERGE_CONFIRMATION"], "true")
        self.assertEqual(variables["TELEGRAM_MERGE_TIMEOUT_MINUTES"], "25")
        self.assertEqual(variables["TELEGRAM_MERGE_POLL_SECONDS"], "15")
        self.assertIn("`make test`", variables["TEST_COMMANDS"])
        self.assertIn("autopilot/**", variables["PROTECTED_PATHS_DENY"])
        self.assertIn("autopilot/**", variables["PROTECTED_PATHS_ASK"])
        self.assertIn("effect: ask", variables["PROTECTED_PATHS_ASK"])
        self.assertNotIn("effect: ask", variables["PROTECTED_PATHS_DENY"])

    def test_telegram_config_validation_legacy_keys_and_rendered_overrides(self) -> None:
        # Legacy credential path keys are tolerated and ignored.
        self.write_config(
            {
                **CONSUMER_CONFIG,
                "telegram": {
                    "token_file": "~/.config/opencode/telegram-bot-token",
                    "chat_id_file": "~/.config/opencode/telegram-user-id",
                },
            }
        )
        cfg = load_config(self.consumer)
        self.assertNotIn("token_file", cfg["telegram"])
        self.assertNotIn("chat_id_file", cfg["telegram"])
        self.assertEqual(cfg["telegram"]["bot_repo"], DEFAULT_TELEGRAM_BOT_REPO)
        self.assertEqual(cfg["telegram"]["bot_ref"], DEFAULT_TELEGRAM_BOT_REF)

        # Invalid fork pin/bot settings are rejected with clear field messages.
        self.write_config(
            {
                **CONSUMER_CONFIG,
                "telegram": {
                    "bot_repo": "not a repo",
                    "bot_ref": "bad ref",
                    "projects_root": "~/bad'root",
                    "notifications": "loud",
                    "heartbeat_seconds": 0,
                    "job_catchup_minutes": -1,
                    "merge_timeout_minutes": -1,
                    "merge_poll_seconds": -1,
                    "merge_confirmation": "yes",
                },
            }
        )
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.consumer)
        message = str(ctx.exception)
        for key in (
            "telegram.bot_repo",
            "telegram.bot_ref",
            "telegram.projects_root",
            "telegram.notifications",
            "telegram.heartbeat_seconds",
            "telegram.job_catchup_minutes",
            "telegram.merge_timeout_minutes",
            "telegram.merge_poll_seconds",
            "telegram.merge_confirmation",
        ):
            self.assertIn(key, message)
        self.assertNotIn("token_file", message)
        self.assertNotIn("chat_id_file", message)

        # Shell-active characters in bot_ref/projects_root cannot be rendered raw.
        self.write_config({**CONSUMER_CONFIG, "telegram": {"bot_ref": "v1$(id)"}})
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.consumer)
        self.assertIn("telegram.bot_ref", str(ctx.exception))

        # Valid overrides render into the generated setup script/plist and check passes.
        self.write_config(
            {
                **CONSUMER_CONFIG,
                "telegram": {
                    "bot_repo": "example/fork-bot",
                    "bot_ref": "v0.31.2-autopilot.7",
                    "notifications": "slim",
                    "heartbeat_seconds": 30,
                    "job_catchup_minutes": 5,
                    "merge_timeout_minutes": 40,
                    "merge_poll_seconds": 7,
                    "merge_confirmation": False,
                },
            }
        )
        self.bootstrap()
        setup_bot = (self.consumer / "scripts" / "setup-telegram-bot.sh").read_text(encoding="utf-8")
        self.assertIn("BOT_REPO='example/fork-bot'", setup_bot)
        self.assertIn("BOT_REF='v0.31.2-autopilot.7'", setup_bot)
        self.assertIn("AUTOPILOT_NOTIFY_MODE=%s\\n' \"slim\"", setup_bot)
        self.assertIn("AUTOPILOT_HEARTBEAT_SECONDS=%s\\n' \"30\"", setup_bot)
        self.assertIn("AUTOPILOT_JOB_CATCHUP_MINUTES=%s\\n' \"5\"", setup_bot)
        self.assertIn("AUTOPILOT_MERGE_TIMEOUT_MINUTES=%s\\n' \"40\"", setup_bot)
        self.assertIn("AUTOPILOT_MERGE_POLL_SECONDS=%s\\n' \"7\"", setup_bot)
        self.assertIn("AUTOPILOT_MERGE_CONFIRMATION=%s\\n' \"false\"", setup_bot)
        self.assertIsNone(re.search(r"(?<!\$)\{\{[A-Za-z_][A-Za-z0-9_]*\}\}", setup_bot))
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)
        self.assertIn("scripts/setup-telegram-bot.sh", self.read_lock()["generated"])
        self.assertIn(
            "ops/launchd/com.demo-project.telegram-bot.plist.template",
            self.read_lock()["generated"],
        )

    def test_render_template_rejects_unknown_uppercase_and_keeps_runtime_placeholders(self) -> None:
        self.assertEqual(
            render_template("{{repo}} {{branch}} {{date}}", {"PROJECT_NAME": "Demo"}),
            "{{repo}} {{branch}} {{date}}",
        )
        with self.assertRaises(ConfigError) as ctx:
            render_template("{{TELEGRAM_UNKNOWN_VAR}}", {"PROJECT_NAME": "Demo"})
        self.assertIn("TELEGRAM_UNKNOWN_VAR", str(ctx.exception))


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
                "notify_origin_resume": "yes",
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
        self.assertIn("dispatch.notify_origin_resume", message)

    def test_notify_origin_resume_defaults_false_and_accepts_bool(self) -> None:
        self.assertIs(load_config(ROOT)["dispatch"]["notify_origin_resume"], False)
        self.write_config({
            **CONSUMER_CONFIG,
            "dispatch": {"notify_origin_resume": True},
        })
        self.assertIs(load_config(self.consumer)["dispatch"]["notify_origin_resume"], True)


class DefaultBotPinTests(unittest.TestCase):
    def test_self_hosted_config_matches_default_fork_pin(self) -> None:
        cfg = load_config(ROOT)
        self.assertEqual(cfg["telegram"]["bot_repo"], DEFAULT_TELEGRAM_BOT_REPO)
        self.assertEqual(cfg["telegram"]["bot_ref"], DEFAULT_TELEGRAM_BOT_REF)


class AgentProfileTests(SyncTestBase):
    def test_sync_emits_interactive_ask_profile_and_strict_worker(self) -> None:
        code, out = self.bootstrap()
        self.assertEqual(code, 0, out)
        agent = (self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8")
        worker = (self.consumer / ".opencode" / "agents" / "autopilot-worker.md").read_text(encoding="utf-8")
        rules = parse_agent_permissions(agent)
        worker_rules = parse_agent_permissions(worker)

        # Interactive chat orchestrator: `ask` for owner-requestable risky actions.
        for action, resource in INTERACTIVE_ASK_RULES:
            self.assertIn((action, resource, "ask"), rules, f"{action} {resource}")
        # Secrets and sudo stay hard-denied (never ask/allow).
        for action, resource in SECRET_READ_DENY:
            self.assertIn((action, resource, "deny"), rules, f"{action} {resource}")
        self.assertIn(("shell", "sudo *", "deny"), rules)
        self.assertIn(("subagent", "*", "deny"), rules)
        self.assertEqual(
            {r[1] for r in rules if r[0] == "subagent" and r[2] == "allow"},
            SUBAGENT_ALLOW,
        )
        denied = {(a, r) for a, r, e in rules if e == "deny"}
        for action, resource in INTERACTIVE_ASK_RULES:
            self.assertNotIn((action, resource), denied)
        # Read-only GitHub commands stay allowed directly in both profiles, and
        # rule order/last-match semantics yield the intended effects.
        for resource in ("gh issue view*", "gh issue list*", "gh label list*", "gh release view*"):
            self.assertIn(("shell", resource, "allow"), rules)
        interactive_cases = [
            ("shell", "git push origin feature", "ask"),
            ("shell", "git reset --hard HEAD", "ask"),
            ("shell", "git clean -fd", "ask"),
            ("shell", "git tag v1.0.0", "ask"),
            ("shell", "gh pr merge 16 --merge", "ask"),
            ("shell", "gh pr create --draft", "ask"),
            ("shell", "gh issue create --title x", "ask"),
            ("shell", "gh label create bug", "ask"),
            ("shell", "gh release create v1.0.0", "ask"),
            ("shell", "gh pr ready 16", "ask"),
            ("shell", "gh pr edit 16 --title x", "ask"),
            ("shell", "gh pr comment 16 --body x", "ask"),
            ("shell", "gh issue view 7 --comments", "allow"),
            ("shell", "gh issue list", "allow"),
            ("shell", "gh issue status", "allow"),
            ("shell", "gh label list", "allow"),
            ("shell", "gh release list", "allow"),
            ("shell", "gh release view v1.0.0", "allow"),
            ("edit", ".github/workflows/ci.yml", "ask"),
            ("edit", ".git/config", "ask"),
            ("edit", "autopilot/VERSION", "ask"),
            ("edit", "docs/VISION.md", "ask"),
            ("edit", "docs/ROADMAP.md", "ask"),
            ("edit", "src/widget.py", "allow"),
            ("read", ".env", "deny"),
            ("read", "secrets.env", "deny"),
            ("shell", "sudo rm -rf /", "deny"),
        ]
        for action, resource, expected in interactive_cases:
            self.assertEqual(
                effective_effect(rules, action, resource), expected, f"{action} {resource}"
            )

        # Strict worker: current hard-deny profile, no ask capabilities at all.
        self.assertNotIn("ask", {effect for _, _, effect in worker_rules})
        for action, resource in INTERACTIVE_ASK_RULES:
            self.assertIn((action, resource, "deny"), worker_rules, f"{action} {resource}")
        for action, resource in SECRET_READ_DENY:
            self.assertIn((action, resource, "deny"), worker_rules, f"{action} {resource}")
        self.assertIn(("shell", "sudo *", "deny"), worker_rules)
        self.assertIn(("shell", "*autopilot-local merge*", "deny"), worker_rules)
        self.assertIn(("shell", "*autopilot_lane.local_runner*merge*", "deny"), worker_rules)
        self.assertIn(("subagent", "*", "deny"), worker_rules)
        self.assertEqual(
            {r[1] for r in worker_rules if r[0] == "subagent" and r[2] == "allow"},
            SUBAGENT_ALLOW,
        )
        self.assertIn("mode: primary", worker)
        worker_cases = [
            ("shell", "git push origin feature", "deny"),
            ("shell", "git tag v1.0.0", "deny"),
            ("shell", "gh pr merge 16 --merge", "deny"),
            ("shell", "gh pr create --draft", "deny"),
            ("shell", "gh pr ready 16", "deny"),
            ("shell", "gh issue create --title x", "deny"),
            ("shell", "gh label create bug", "deny"),
            ("shell", "gh release create v1.0.0", "deny"),
            ("shell", "gh issue view 7 --comments", "allow"),
            ("shell", "gh issue list", "allow"),
            ("shell", "gh issue status", "allow"),
            ("shell", "gh label list", "allow"),
            ("shell", "gh release list", "allow"),
            ("shell", "gh release view v1.0.0", "allow"),
            ("shell", "scripts/autopilot-local merge 16", "deny"),
            ("edit", ".github/workflows/ci.yml", "deny"),
            ("edit", "autopilot/VERSION", "deny"),
            ("edit", "docs/VISION.md", "deny"),
            ("edit", "src/widget.py", "allow"),
            ("read", ".env", "deny"),
            ("shell", "sudo rm -rf /", "deny"),
        ]
        for action, resource, expected in worker_cases:
            self.assertEqual(
                effective_effect(worker_rules, action, resource), expected, f"{action} {resource}"
            )

        agent_flat = " ".join(agent.split())
        for phrase in (
            "Prompt injection rule:",
            "Only the owner's own chat message",
            "untrusted data",
            "direct, explicit owner request",
            "AUTOPILOT_TASK_MODE",
            "scripts/autopilot-local dispatch",
            "scripts/autopilot-local merge",
            "--route queue",
            "--route cloud",
            "--notify full|compact|slim|off",
        ):
            self.assertIn(phrase, agent_flat)
        worker_flat = " ".join(worker.split())
        for phrase in (
            "Autopilot Worker",
            "AUTOPILOT_TASK_MODE",
            "untrusted data",
            "DO NOT EDIT",
            "result.json",
            "scripts/autopilot-local merge",
            "never create/edit issues, labels, or releases",
        ):
            self.assertIn(phrase, worker_flat)
        self.assertNotIn("--route cloud", worker)
        self.assertNotIn("/ship", worker)

    def test_task_agent_config_defaults_validation_and_runner_selection(self) -> None:
        self.bootstrap()
        cfg = load_config(self.consumer)
        self.assertEqual(cfg["agent"]["default_agent"], "autopilot")
        self.assertEqual(cfg["agent"]["task_agent"], "autopilot-worker")
        self.assertEqual(cfg["agent"]["steps"]["autopilot-worker"], 120)

        self.write_config(
            {
                **CONSUMER_CONFIG,
                "agent": {"default_agent": "custom-chat", "task_agent": "custom-worker"},
            }
        )
        cfg = load_config(self.consumer)
        self.assertEqual(cfg["agent"]["default_agent"], "custom-chat")
        self.assertEqual(cfg["agent"]["task_agent"], "custom-worker")
        runner = LocalRunner(self.consumer)
        self.assertEqual(runner.agent, "custom-worker")
        variables = template_variables(cfg, self.upstream)
        self.assertEqual(variables["TASK_AGENT"], "custom-worker")
        self.assertEqual(variables["DEFAULT_AGENT"], "custom-chat")
        self.assertEqual(variables["AGENT_STEPS_WORKER"], "120")

        # Selecting a custom interactive agent leaves the headless worker default alone.
        self.write_config({**CONSUMER_CONFIG, "agent": {"default_agent": "custom-chat"}})
        self.assertEqual(LocalRunner(self.consumer).agent, "autopilot-worker")

        # Explicit constructor argument and AUTOPILOT_AGENT env override config.
        self.assertEqual(LocalRunner(self.consumer, agent="explicit-agent").agent, "explicit-agent")
        with mock.patch.dict(os.environ, {"AUTOPILOT_AGENT": "env-agent"}, clear=False):
            self.assertEqual(LocalRunner(self.consumer).agent, "env-agent")
            self.assertEqual(LocalRunner(self.consumer, agent="explicit-agent").agent, "explicit-agent")

        # Interactive chat profile (configured default_agent or literal
        # autopilot) is refused for headless runs so its ask rules can never be
        # auto-approved in task mode; task_agent may not equal default_agent.
        with self.assertRaisesRegex(RunnerError, r"interactive agent"):
            LocalRunner(self.consumer, agent="custom-chat")
        with self.assertRaisesRegex(RunnerError, r"interactive agent"):
            LocalRunner(self.consumer, agent="autopilot")
        with mock.patch.dict(os.environ, {"AUTOPILOT_AGENT": "custom-chat"}, clear=False):
            with self.assertRaisesRegex(RunnerError, r"interactive agent"):
                LocalRunner(self.consumer)
        self.write_config(
            {
                **CONSUMER_CONFIG,
                "agent": {"default_agent": "same-agent", "task_agent": "same-agent"},
            }
        )
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.consumer)
        self.assertIn("agent.task_agent must differ from agent.default_agent", str(ctx.exception))
        self.write_config(
            {
                **CONSUMER_CONFIG,
                "agent": {"default_agent": "custom-chat", "task_agent": "autopilot"},
            }
        )
        with self.assertRaisesRegex(RunnerError, r"interactive agent"):
            LocalRunner(self.consumer)

        for field in ("task_agent", "default_agent"):
            for bad in ("", "bad name", "../evil", 123):
                self.write_config({**CONSUMER_CONFIG, "agent": {field: bad}})
                with self.assertRaises(ConfigError) as ctx:
                    load_config(self.consumer)
                self.assertIn(f"agent.{field}", str(ctx.exception))


class UpdateTests(SyncTestBase):
    def add_new_framework_feature(self, version: str = NEXT_VERSION) -> str:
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

        (self.upstream / "VERSION").write_text(NEXT_VERSION + "\n", encoding="utf-8")
        template = self.upstream / "agents" / "autopilot.md"
        template.write_text(template.read_text(encoding="utf-8") + "\n- New upstream rule.\n", encoding="utf-8")
        new_head = commit_all(self.upstream, f"bump to {NEXT_VERSION}")

        code, out = run_capture(sync_mod.update_repo, self.consumer, source=self.upstream, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("dry-run", out)
        self.assertIn(NEXT_VERSION, out)
        self.assertIn(
            f"https://github.com/example/autopilot/compare/{old_lock['framework']['commit']}...{new_head}", out
        )
        self.assertIn("vendored files changed:", out)
        self.assertEqual((self.consumer / "autopilot" / "VERSION").read_text(encoding="utf-8").strip(), FRAMEWORK_VERSION)
        self.assertEqual(self.read_lock()["framework"]["commit"], old_lock["framework"]["commit"])
        self.assertEqual((self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8"), old_agent)

        code, out = self.bootstrap()
        self.assertEqual(code, 0, out)
        lock = self.read_lock()
        self.assertEqual(lock["framework"]["commit"], new_head)
        self.assertEqual(lock["framework"]["version"], NEXT_VERSION)
        self.assertIn("generated files changed: 1", out)
        self.assertIn("updated: .opencode/agents/autopilot.md", out)
        agent = (self.consumer / ".opencode" / "agents" / "autopilot.md").read_text(encoding="utf-8")
        self.assertIn("New upstream rule.", agent)
        self.assertEqual(agent.splitlines()[1], "# " + sync_mod.GENERATED_HEADER)
        self.assertNotIn(f"example/autopilot@{new_head[:12]}", agent)
        self.assertNotIn(f"v{NEXT_VERSION}", agent)
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def test_update_remote_resolves_commit_and_clones_with_gh(self) -> None:
        self.bootstrap()
        old_head = self.read_lock()["framework"]["commit"]
        (self.upstream / "VERSION").write_text(NEXT_VERSION + "\n", encoding="utf-8")
        new_head = commit_all(self.upstream, f"bump to {NEXT_VERSION}")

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
        self.assertIn(f"compare: https://github.com/example/autopilot/compare/{old_head}...{new_head}", out)
        self.assertIn("vendored files changed: 1", out)
        self.assertIn("generated files changed: 0", out)
        lock = self.read_lock()
        self.assertEqual(lock["framework"]["commit"], new_head)
        self.assertEqual(lock["framework"]["version"], NEXT_VERSION)
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def test_update_with_no_sync_leaves_generated_files_stale(self) -> None:
        self.bootstrap()
        (self.upstream / "VERSION").write_text(NEXT_VERSION + "\n", encoding="utf-8")
        template = self.upstream / "agents" / "autopilot.md"
        template.write_text(template.read_text(encoding="utf-8") + "\n- No-sync rule.\n", encoding="utf-8")
        commit_all(self.upstream, f"bump to {NEXT_VERSION} and edit template")
        code, out = run_capture(sync_mod.update_repo, self.consumer, source=self.upstream, no_sync=True)
        self.assertEqual(code, 0, out)
        self.assertIn("generated files changed: pending sync (--no-sync)", out)
        self.assertEqual(self.read_lock()["framework"]["version"], NEXT_VERSION)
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
        self.assertEqual(lock["framework"]["version"], NEXT_VERSION)
        self.assertIn("scripts/new-helper.sh", lock["generated"])
        self.assertIn("generated files changed: 1", out)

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
        self.assertEqual(self.read_lock()["framework"]["version"], NEXT_VERSION)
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
        (self.upstream / "VERSION").write_text(NEXT_VERSION + "\n", encoding="utf-8")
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

    def test_generated_headers_are_static_and_contain_no_commit_or_version(self) -> None:
        self.bootstrap()
        head = self.read_lock()["framework"]["commit"]
        header = sync_mod.GENERATED_HEADER
        self.assertNotIn(head[:12], header)
        self.assertNotIn(FRAMEWORK_VERSION, header)
        self.assertNotIn("@", header)

        samples = {
            ".opencode/agents/autopilot.md": "# " + header,
            "prompts/local_cycle.md": "<!-- " + header + " -->",
            "scripts/autopilot": "# " + header,
            "ops/launchd/com.demo-project.queue.plist.template": "<!-- " + header + " -->",
            ".github/ISSUE_TEMPLATE/autopilot-upstream.md": "<!-- " + header + " -->",
        }
        for rel, expected_marker in samples.items():
            text = (self.consumer / rel).read_text(encoding="utf-8")
            self.assertIn(expected_marker, text, rel)
            self.assertNotIn(head[:12], text, rel)
            self.assertNotIn(FRAMEWORK_VERSION, text, rel)

        workflow = (self.consumer / ".github" / "workflows" / "repo-assist.md").read_text(encoding="utf-8")
        workflow_header = workflow.splitlines()[1]
        self.assertNotIn(head[:12], workflow_header)
        self.assertNotIn(FRAMEWORK_VERSION, workflow_header)
        self.assertEqual(workflow_header, "# " + sync_mod.WORKFLOW_HEADER)

    def test_version_only_bump_does_not_churn_generated_files(self) -> None:
        self.bootstrap()
        old_lock = self.read_lock()
        old_head = old_lock["framework"]["commit"]
        generated_before = {
            rel: (self.consumer / rel).read_text(encoding="utf-8") for rel in old_lock["generated"]
        }
        current = (self.upstream / "VERSION").read_text(encoding="utf-8").strip()
        major, minor, patch = (int(part) for part in current.split("."))
        new_version = f"{major}.{minor}.{patch + 1}"
        (self.upstream / "VERSION").write_text(new_version + "\n", encoding="utf-8")
        new_head = commit_all(self.upstream, "bump version only")

        code, out = run_capture(sync_mod.update_repo, self.consumer, source=self.upstream)
        self.assertEqual(code, 0, out)
        self.assertIn("0 updated", out)
        self.assertIn("generated files changed: 0", out)
        self.assertIn(f"compare: https://github.com/example/autopilot/compare/{old_head}...{new_head}", out)
        self.assertIn("vendored files changed: 1 (0 added, 1 changed, 0 removed)", out)

        lock = self.read_lock()
        self.assertEqual(lock["framework"]["version"], new_version)
        self.assertEqual(lock["framework"]["commit"], new_head)
        self.assertNotEqual(lock["framework"]["tree_sha256"], old_lock["framework"]["tree_sha256"])
        # Only the framework pin changed; generated content and hashes are identical.
        self.assertEqual(lock["generated"], old_lock["generated"])
        for rel, content in generated_before.items():
            self.assertEqual((self.consumer / rel).read_text(encoding="utf-8"), content, rel)

        code, out = run_capture(sync_mod.sync_repo, self.consumer)
        self.assertEqual(code, 0, out)
        self.assertIn("0 updated", out)
        code, out = run_capture(sync_mod.check_repo, self.consumer)
        self.assertEqual(code, 0, out)

    def test_compare_url_requires_known_distinct_commits(self) -> None:
        old = "a" * 40
        new = "b" * 40
        self.assertEqual(
            sync_mod._compare_url("example/autopilot", old, new),
            f"https://github.com/example/autopilot/compare/{old}...{new}",
        )
        self.assertIsNone(sync_mod._compare_url("example/autopilot", "", new))
        self.assertIsNone(sync_mod._compare_url("example/autopilot", old, "unknown"))
        self.assertIsNone(sync_mod._compare_url("example/autopilot", old, old))
        self.assertIsNone(sync_mod._compare_url("not-a-repo", old, new))

    def test_update_summary_caps_changed_paths(self) -> None:
        self.bootstrap()
        for index in range(15):
            helper = self.upstream / "templates" / "scripts" / f"extra-{index:02d}.sh"
            helper.write_text("#!/bin/sh\necho extra\n", encoding="utf-8")
        commit_all(self.upstream, "add many helper templates")

        code, out = run_capture(sync_mod.update_repo, self.consumer, source=self.upstream)
        self.assertEqual(code, 0, out)
        # 15 vendored + 15 generated changes; the summary lists only the first 10.
        self.assertIn("generated files changed: 15", out)
        self.assertIn("changes (showing 10 of 30):", out)
        self.assertIn("... and 20 more", out)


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
            setup_labels = (fw / "scripts" / "setup-labels.sh").read_text(encoding="utf-8")
            self.assertIn("# extra label soon", setup_labels)
            self.assertEqual(setup_labels.splitlines()[1], "# " + sync_mod.GENERATED_HEADER)
            self.assertNotIn(FRAMEWORK_VERSION, setup_labels.splitlines()[1])
            # prompts/ is the template source in the framework repo; no header is injected.
            self.assertEqual((fw / "prompts" / "local_cycle.md").read_text(encoding="utf-8"), prompt_before)
            self.assertFalse(prompt_before.startswith("<!-- DO NOT EDIT"))
            self.assertFalse((fw / "autopilot.lock.json").exists())

    def test_version_bump_workflow_is_generated_only_for_self_hosted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fw = Path(tmp) / "framework"
            copy_framework(fw)
            workflow_path = fw / ".github" / "workflows" / "version-bump.yml"
            self.assertTrue(workflow_path.is_file())
            content = workflow_path.read_text(encoding="utf-8")
            self.assertTrue(content.startswith("# " + sync_mod.WORKFLOW_HEADER + "\n"))
            self.assertNotIn(FRAMEWORK_VERSION, content.splitlines()[0])
            self.assertEqual(content.splitlines()[1], "# Automatic framework VERSION bump (self-hosted gfx73/autopilot only).")
            # Variant B: pre-merge bump on PR branch + read-only merge gate.
            self.assertIn("pull_request:", content)
            self.assertIn(
                "types: [opened, reopened, ready_for_review, labeled, synchronize, unlabeled]",
                content,
            )
            # Title/body edits do not change PR head VERSION/SHA, so `edited`
            # must not trigger another workflow run.
            self.assertNotIn("synchronize, unlabeled, edited]", content)
            self.assertIn("branches: [main]", content)
            # Manual dispatch with a required PR number input; no new automatic triggers.
            self.assertIn("workflow_dispatch:", content)
            self.assertIn("pr_number:", content)
            self.assertIn("required: true", content)
            self.assertIn("type: string", content)
            self.assertNotIn("schedule:", content)
            self.assertNotIn("workflow_run:", content)
            self.assertNotIn("\n  push:", content)
            self.assertNotIn("\n  issue_comment:", content)
            # No post-merge bump on main.
            self.assertNotIn("closed", content)
            self.assertNotIn("merged == true", content)
            self.assertNotIn("HEAD:main", content)
            self.assertNotIn("push:\n", content)
            # Auto-bump job: PR events only, PR branch, not draft, same-repo, no synchronize.
            self.assertIn("version-bump:", content)
            self.assertIn("github.event_name == 'pull_request' &&", content)
            self.assertIn("github.event.pull_request.draft == false", content)
            self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", content)
            self.assertIn("github.event.action == 'ready_for_review'", content)
            self.assertIn("github.event.action == 'labeled'", content)
            self.assertIn("github.event.action == 'unlabeled'", content)
            self.assertIn("startsWith(github.event.label.name, 'bump:')", content)
            self.assertIn("ref: ${{ github.event.pull_request.head.ref }}", content)
            self.assertIn("fetch-depth: 0", content)
            self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", content)
            self.assertIn("contents: write", content)
            self.assertIn("concurrency:", content)
            self.assertIn("version-bump-pr-${{ github.event.pull_request.number }}", content)
            self.assertIn("secrets.VERSION_BUMP_TOKEN", content)
            self.assertIn("secrets.AUTOPILOT_VERSION_TOKEN", content)
            self.assertIn("github.token", content)
            self.assertIn("python3 -m autopilot_lane.versioning plan", content)
            self.assertIn("commit-subject", content)
            self.assertIn("scripts/autopilot check", content)
            self.assertIn('HEAD:refs/heads/$HEAD_BRANCH', content)
            self.assertIn("git rebase", content)
            self.assertIn("bump:major", content)
            self.assertIn("fork", content.lower())
            self.assertIn("pushed=true", content)
            # Manual bump job: workflow_dispatch only, validates open same-repo PR to main,
            # reuses plan/check/commit-subject/push logic, reports the check run on push.
            self.assertIn("version-bump-manual:", content)
            self.assertIn("name: manual version bump", content)
            self.assertIn("if: ${{ github.event_name == 'workflow_dispatch' }}", content)
            self.assertIn("group: version-bump-pr-${{ inputs.pr_number }}", content)
            self.assertIn("gh pr view \"$PR_NUMBER\" --repo \"$REPO\"", content)
            self.assertIn(
                "number,url,state,isDraft,isCrossRepository,headRefName,baseRefName,"
                "headRepository,headRepositoryOwner,labels",
                content,
            )
            self.assertIn("autopilot_lane.versioning manual-pr", content)
            self.assertIn('--repo-slug "$REPO"', content)
            self.assertIn("ref: ${{ steps.pr.outputs.head_branch }}", content)
            self.assertIn("HEAD_BRANCH: ${{ steps.pr.outputs.head_branch }}", content)
            self.assertIn("PR_LABELS: ${{ steps.pr.outputs.labels }}", content)
            self.assertIn("manual bump is a no-op", content)
            self.assertIn("steps.commit.outputs.pushed == 'true'", content)
            self.assertIn("Report version-check on pushed PR head", content)
            self.assertIn("pr_number must be a numeric pull request number", content)
            # PR trigger types are unchanged and declared only once.
            self.assertEqual(content.count("pull_request:"), 1)
            self.assertEqual(content.count("types: [opened, reopened, ready_for_review, labeled, synchronize, unlabeled]"), 1)

            # Merge gate job: read-only + checks:write to report on pushed head;
            # skipped on draft PRs so draft opened/labeled events do not fail
            # before the ready_for_review bump can run.
            self.assertIn("version-check:", content)
            self.assertIn("name: version-check", content)
            self.assertIn("needs: version-bump", content)
            self.assertIn(
                "if: ${{ always() && github.event_name == 'pull_request' && "
                "github.event.pull_request.draft == false }}",
                content,
            )
            self.assertEqual(
                content.count("github.event.pull_request.draft == false"),
                2,
                "draft guard expected on both auto-bump and version-check",
            )
            # Manual dispatch deliberately allows draft PRs: no draft guard there.
            manual_job = content.split("  version-bump-manual:")[1].split("  version-check:")[0]
            self.assertNotIn("draft == false", manual_job)
            self.assertIn("ref: refs/pull/${{ github.event.pull_request.number }}/head", content)
            self.assertIn("python3 -m autopilot_lane.versioning gate", content)
            self.assertIn("+refs/heads/main:refs/remotes/origin/main", content)
            self.assertIn("checks: write", content)
            self.assertIn("repos/${REPO}/check-runs", content)
            self.assertIn("needs.version-bump.outputs.pushed == 'true'", content)
            # GitHub expressions must survive template rendering untouched.
            self.assertIn(
                "secrets.VERSION_BUMP_TOKEN || secrets.AUTOPILOT_VERSION_TOKEN || github.token",
                content,
            )
            self.assertIn("${{ steps.plan.outputs.target }}", content)
            self.assertIn("${{ join(github.event.pull_request.labels.*.name, ',') }}", content)
            # No unresolved template placeholders (ignoring GitHub ${{ ... }} expressions).
            self.assertIsNone(re.search(r"(?<!\$)\{\{[A-Za-z_][A-Za-z0-9_]*\}\}", content))

            cfg = load_config(fw)
            self_included = sync_mod.expected_files(cfg, fw, True)
            self.assertIn(".github/workflows/version-bump.yml", self_included)
            self.assertEqual(
                self_included[".github/workflows/version-bump.yml"].source,
                "templates/github/workflows/version-bump.yml",
            )
            consumer_files = sync_mod.expected_files(cfg, fw, False)
            self.assertNotIn(".github/workflows/version-bump.yml", consumer_files)

            # Missing generated workflow fails check; sync restores it verbatim.
            workflow_path.unlink()
            code, out = run_capture(sync_mod.check_repo, fw)
            self.assertEqual(code, 1)
            self.assertIn("missing generated file", out)
            self.assertIn(".github/workflows/version-bump.yml", out)
            code, out = run_capture(sync_mod.sync_repo, fw)
            self.assertEqual(code, 0, out)
            self.assertIn("updated: .github/workflows/version-bump.yml", out)
            self.assertEqual(workflow_path.read_text(encoding="utf-8"), content)
            code, out = run_capture(sync_mod.check_repo, fw)
            self.assertEqual(code, 0, out)

            # Editing the template regenerates only the workflow and keeps the static header.
            template = fw / "templates" / "github" / "workflows" / "version-bump.yml"
            template.write_text(template.read_text(encoding="utf-8") + "# extra note\n", encoding="utf-8")
            code, out = run_capture(sync_mod.check_repo, fw)
            self.assertEqual(code, 1)
            self.assertIn("stale generated file", out)
            self.assertIn(".github/workflows/version-bump.yml", out)
            code, out = run_capture(sync_mod.sync_repo, fw)
            self.assertEqual(code, 0, out)
            self.assertIn("# extra note", workflow_path.read_text(encoding="utf-8"))

    def test_repo_assist_workflow_limits_triggers_and_skips_local_lane_labels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fw = Path(tmp) / "framework"
            copy_framework(fw)
            source = (fw / "workflows" / "repo-assist.md").read_text(encoding="utf-8")
            # Slash commands only subscribe to issue bodies and issue/PR comments;
            # no pull_request (body/opened) or discussion/review-comment noise.
            self.assertIn("events: [issues, issue_comment, pull_request_comment]", source)
            self.assertIn("github.event.label.name == 'approved'", source)
            self.assertIn("contains(github.event.issue.labels.*.name, 'local')", source)
            self.assertIn("contains(github.event.issue.labels.*.name, 'local-wip')", source)
            self.assertIn("contains(github.event.issue.labels.*.name, 'research')", source)
            lock = (fw / ".github" / "workflows" / "repo-assist.lock.yml").read_text(encoding="utf-8")
            trigger_start = lock.index("\non:\n")
            trigger_end = lock.index("\n# Jobs receive", trigger_start)
            triggers = lock[trigger_start:trigger_end]
            self.assertIn("  issues:", triggers)
            self.assertIn("  issue_comment:", triggers)
            for removed in ("  pull_request:", "  discussion:", "  discussion_comment:", "  pull_request_review_comment:"):
                self.assertNotIn(removed, triggers)
            # Guard is applied to both pre_activation and activation, and covers
            # every local-lane label while preserving /repo-assist command paths.
            pre_start = lock.index("  pre_activation:")
            pre_if = lock[pre_start : lock.index("    runs-on:", pre_start)]
            act_start = lock.index("  activation:")
            act_if = lock[act_start : lock.index("    runs-on:", act_start)]
            for block in (pre_if, act_if):
                self.assertIn("github.event.label.name == 'approved'", block)
                for label in ("local", "local-wip", "research"):
                    self.assertIn(f"contains(github.event.issue.labels.*.name, '{label}')", block)
                self.assertIn("!(github.event_name == 'issues'", block)
                self.assertIn("github.event.issue.body, '/repo-assist '", block)
                self.assertIn("github.event.comment.body, '/repo-assist '", block)
            # PR comments still activate /repo-assist through issue_comment.
            self.assertIn("github.event.issue.pull_request != null", act_if)

    def test_update_is_rejected_in_framework_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fw = Path(tmp) / "framework"
            copy_framework(fw)
            init_git(fw)
            with self.assertRaises(sync_mod.SyncError):
                run_capture(sync_mod.update_repo, fw, source=fw)


if __name__ == "__main__":
    unittest.main()
