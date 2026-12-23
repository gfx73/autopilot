import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from autopilot_lane.config import (
    DEFAULT_TELEGRAM_BOT_REF,
    DEFAULT_TELEGRAM_BOT_REPO,
    load_config,
    render_template,
    template_variables,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "setup-telegram-bot.sh"
INSTALL_LAUNCHD = ROOT / "scripts" / "install-launchd.sh"
PLIST_TEMPLATE = ROOT / "templates" / "launchd" / "telegram-bot.plist.template"
LABEL = "com.autopilot.framework.telegram-bot"
FAKE_COMMIT = "0123456789abcdef0123456789abcdef01234567"


def write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


class TelegramSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.cfg_dir = self.home / ".config" / "opencode"
        self.cfg_dir.mkdir(parents=True)
        (self.cfg_dir / "telegram-bot-token").write_text("123456:FAKE_TOKEN_abc\n", encoding="utf-8")
        (self.cfg_dir / "telegram-user-id").write_text("987654321\n", encoding="utf-8")
        self.log = self.home / "calls.log"

        self.fake_bin = self.home / "fake-bin"
        self.fake_bin.mkdir()
        self.fake_opencode = self.home / "fake-opencode"
        write_executable(
            self.fake_opencode,
            "#!/bin/sh\n"
            'if [ "$1" = "service" ] && [ "$2" = "get" ] && [ "$3" = "password" ]; then\n'
            '  if [ "${FAKE_OPENCODE_NO_PASSWORD:-0}" = "1" ]; then exit 1; fi\n'
            '  printf \'%s\\n\' "${FAKE_SERVER_PASSWORD:-fakeServerPassword123}"\n'
            "  exit 0\n"
            "fi\n"
            "exit 1\n",
        )
        write_executable(
            self.fake_bin / "node",
            "#!/bin/sh\n"
            'printf \'node %s\\n\' "$*" >> "${FAKE_LOG:-/dev/null}"\n'
            'if [ "${1:-}" = "--version" ]; then\n'
            '  printf \'%s\\n\' "${FAKE_NODE_VERSION:-v26.15.1}"\n'
            "  exit 0\n"
            "fi\n"
            'if [ "${1:-}" = "-e" ]; then\n'
            '  if [ "${FAKE_NATIVE_FAIL:-0}" = "1" ]; then echo "better-sqlite3 load failed" >&2; exit 1; fi\n'
            "  exit 0\n"
            "fi\n"
            "exit 0\n",
        )
        write_executable(
            self.fake_bin / "npm",
            "#!/bin/sh\n"
            'printf \'npm %s\\n\' "$*" >> "${FAKE_LOG:-/dev/null}"\n'
            'case "${1:-}" in\n'
            "  ci)\n"
            '    if [ "${FAKE_NPM_CI_FAIL:-0}" = "1" ]; then echo "ci boom" >&2; exit 1; fi\n'
            '    if [ "${FAKE_CI_NO_DIST:-0}" != "1" ]; then mkdir -p dist; printf "// cli\\n" > dist/cli.js; fi\n'
            "    exit 0\n"
            "    ;;\n"
            "  run)\n"
            '    if [ "${FAKE_BUILD_FAIL:-0}" = "1" ]; then echo "build boom" >&2; exit 1; fi\n'
            '    mkdir -p dist; printf "// cli\\n" > dist/cli.js\n'
            "    exit 0\n"
            "    ;;\n"
            "esac\n"
            "exit 0\n",
        )
        write_executable(
            self.fake_bin / "git",
            "#!/bin/sh\n"
            'printf \'git %s\\n\' "$*" >> "${FAKE_LOG:-/dev/null}"\n'
            'case "${1:-}" in\n'
            "  clone)\n"
            '    if [ "${FAKE_GIT_CLONE_FAIL:-0}" = "1" ]; then echo "clone boom" >&2; exit 1; fi\n'
            '    if [ "${FAKE_SHALLOW_CLONE_FAIL:-0}" = "1" ]; then\n'
            '      for arg in "$@"; do\n'
            '        if [ "$arg" = "--branch" ]; then echo "remote branch not found" >&2; exit 1; fi\n'
            "      done\n"
            "    fi\n"
            "    last=\n"
            '    for arg in "$@"; do last=$arg; done\n'
            '    mkdir -p "$last"\n'
            '    printf \'{"name":"@gfx73/opencode-telegram-bot"}\\n\' > "$last/package.json"\n'
            "    exit 0\n"
            "    ;;\n"
            "  -C)\n"
            '    case "${3:-}" in\n'
            "      rev-parse) printf '%s\\n' \"${FAKE_BOT_COMMIT:-" + FAKE_COMMIT + "}\"; exit 0 ;;\n"
            "      checkout) exit 0 ;;\n"
            "    esac\n"
            "    exit 0\n"
            "    ;;\n"
            "esac\n"
            "exit 0\n",
        )
        write_executable(
            self.fake_bin / "pgrep",
            "#!/bin/sh\n"
            'printf \'pgrep %s\\n\' "$*" >> "${FAKE_LOG:-/dev/null}"\n'
            'if [ -n "${FAKE_OLD_BOT_PIDS:-}" ]; then printf \'%s\\n\' "${FAKE_OLD_BOT_PIDS}"; fi\n'
            "exit 0\n",
        )
        write_executable(
            self.fake_bin / "launchctl",
            "#!/bin/sh\n"
            'printf \'launchctl %s\\n\' "$*" >> "${FAKE_LOG:-/dev/null}"\n'
            "exit 0\n",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    @property
    def env_file(self) -> Path:
        return self.home / "Library" / "Application Support" / "opencode-telegram-bot" / ".env"

    @property
    def app_dir(self) -> Path:
        return self.env_file.parent

    @property
    def install_dir(self) -> Path:
        return self.home / ".local" / "share" / "autopilot" / "opencode-telegram-bot"

    @property
    def wrapper(self) -> Path:
        return self.install_dir / "bin" / "opencode-telegram-autopilot"

    def base_env(self, extra_env: dict[str, str] | None = None, path: str | None = None) -> dict[str, str]:
        env = os.environ.copy()
        for key in (
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_ALLOWED_USER_ID",
            "OPENCODE_TELEGRAM_INSTALL_DIR",
            "OPENCODE_TELEGRAM_HOME",
            "OPENCODE_BIN",
            "OPENCODE_TELEGRAM_BIN",
        ):
            env.pop(key, None)
        env.update(
            {
                "HOME": str(self.home),
                "PATH": path or f"{self.fake_bin}:/usr/bin:/bin:/usr/sbin:/sbin",
                "OPENCODE_BIN": str(self.fake_opencode),
                "FAKE_LOG": str(self.log),
            }
        )
        if extra_env:
            env.update(extra_env)
        return env

    def run_script(
        self,
        *args: str,
        extra_env: dict[str, str] | None = None,
        path: str | None = None,
        script: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/sh", str(script or SCRIPT), *args],
            text=True,
            capture_output=True,
            env=self.base_env(extra_env, path),
            check=False,
        )

    def log_text(self) -> str:
        return self.log.read_text(encoding="utf-8") if self.log.exists() else ""

    def clear_log(self) -> None:
        if self.log.exists():
            self.log.unlink()

    def assert_no_secrets(self, proc: subprocess.CompletedProcess[str]) -> None:
        output = proc.stdout + proc.stderr
        self.assertNotIn("FAKE_TOKEN_abc", output)
        self.assertNotIn("fakeServerPassword123", output)

    def test_installs_pinned_fork_and_writes_private_env_without_leaking_secrets(self) -> None:
        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)

        env_file = self.env_file
        self.assertTrue(env_file.exists())
        self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)
        content = env_file.read_text(encoding="utf-8")
        self.assertIn("TELEGRAM_BOT_TOKEN=123456:FAKE_TOKEN_abc\n", content)
        self.assertIn("TELEGRAM_ALLOWED_USER_ID=987654321\n", content)
        self.assertIn("OPENCODE_SERVER_VERSION=v2\n", content)
        self.assertIn("OPENCODE_SERVER_MODE=service\n", content)
        self.assertIn("OPENCODE_API_URL=http://127.0.0.1:49374\n", content)
        self.assertIn("OPENCODE_SERVER_USERNAME=opencode\n", content)
        self.assertIn("OPENCODE_SERVER_PASSWORD=fakeServerPassword123\n", content)
        self.assertIn(f"OPENCODE_BIN_PATH={self.fake_opencode}\n", content)
        self.assertIn("OPENCODE_MODEL_PROVIDER=opencode-go\n", content)
        self.assertIn("OPENCODE_MODEL_ID=deepseek-v4.1-flash\n", content)
        self.assertIn("OPENCODE_AUTO_RESTART_ENABLED=true\n", content)
        self.assertIn("OPENCODE_MONITOR_INTERVAL_SEC=300\n", content)
        self.assertIn("BOT_LOCALE=ru\n", content)
        self.assertIn(f"PROJECT_FOLDERS_INCLUDE={self.home}/opencode\n", content)
        self.assertIn("TASK_LIMIT=10\n", content)
        self.assertIn("SCHEDULED_TASK_EXECUTION_TIMEOUT_MINUTES=180\n", content)
        self.assertIn(f"AUTOPILOT_PROJECT_ROOTS={self.home}/opencode\n", content)
        self.assertIn("AUTOPILOT_NOTIFY_MODE=full\n", content)
        self.assertIn("AUTOPILOT_HEARTBEAT_SECONDS=45", content)
        self.assertIn("AUTOPILOT_POLL_MS=1000\n", content)
        self.assertIn("AUTOPILOT_JOB_CATCHUP_MINUTES=60\n", content)
        self.assertIn("AUTOPILOT_MERGE_TIMEOUT_MINUTES=25\n", content)
        self.assertIn("AUTOPILOT_MERGE_POLL_SECONDS=15\n", content)
        self.assertIn("AUTOPILOT_MERGE_CONFIRMATION=true\n", content)
        self.assertIn("AUTOPILOT_STATE_PRUNE_DAYS=14\n", content)

        self.assertTrue((self.install_dir / "dist" / "cli.js").is_file())
        stamp = (self.install_dir / ".installed-ref").read_text(encoding="utf-8")
        self.assertIn(f"repo={DEFAULT_TELEGRAM_BOT_REPO}\n", stamp)
        self.assertIn(f"ref={DEFAULT_TELEGRAM_BOT_REF}\n", stamp)
        self.assertIn(f"commit={FAKE_COMMIT}\n", stamp)
        self.assertRegex(stamp, r"date=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\n")
        self.assertFalse((self.install_dir.parent / "opencode-telegram-bot.prev").exists())

        self.assertTrue(self.wrapper.is_file())
        self.assertEqual(stat.S_IMODE(self.wrapper.stat().st_mode), 0o755)
        wrapper = self.wrapper.read_text(encoding="utf-8")
        self.assertTrue(wrapper.startswith("#!/bin/sh\n"))
        self.assertIn(f'exec "{self.fake_bin}/node" "{self.install_dir}/dist/cli.js" "$@"', wrapper)

        calls = self.log_text()
        self.assertIn("git clone", calls)
        self.assertIn(f"--branch {DEFAULT_TELEGRAM_BOT_REF}", calls)
        self.assertIn(f"https://github.com/{DEFAULT_TELEGRAM_BOT_REPO}.git", calls)
        self.assertIn("npm ci --no-audit --no-fund", calls)
        self.assertIn("npm run build", calls)
        self.assertNotIn("launchctl", calls)

    def test_env_merge_preserves_unknown_keys_backs_up_and_keeps_state(self) -> None:
        self.app_dir.mkdir(parents=True)
        original = (
            "CUSTOM_KEY=keep-me\n"
            "OPENCODE_MODEL_ID=old-model\n"
            "# user comment\n"
            "UPSTREAM_EXTRA=value\n"
        )
        self.env_file.write_text(original, encoding="utf-8")
        self.env_file.chmod(0o600)
        settings = self.app_dir / "settings.json"
        settings.write_text('{"showThinkingContent": false}\n', encoding="utf-8")

        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)

        backup = self.app_dir / ".env.bak"
        self.assertTrue(backup.is_file())
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual(backup.read_text(encoding="utf-8"), original)
        self.assertEqual(stat.S_IMODE(self.env_file.stat().st_mode), 0o600)
        content = self.env_file.read_text(encoding="utf-8")
        self.assertIn("CUSTOM_KEY=keep-me\n", content)
        self.assertIn("# user comment\n", content)
        self.assertIn("UPSTREAM_EXTRA=value\n", content)
        self.assertIn("OPENCODE_MODEL_ID=deepseek-v4.1-flash\n", content)
        self.assertNotIn("OPENCODE_MODEL_ID=old-model\n", content)
        self.assertEqual(content.count("OPENCODE_MODEL_ID="), 1)
        self.assertEqual(settings.read_text(encoding="utf-8"), '{"showThinkingContent": false}\n')
        leftovers = [p.name for p in self.app_dir.iterdir() if p.name.startswith(".env.") and p.name not in (".env.bak",)]
        self.assertEqual(leftovers, [])

    def test_idempotent_skip_and_reinstall_keeps_prev(self) -> None:
        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        self.clear_log()

        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        self.assertIn("already installed", proc.stdout)
        calls = self.log_text()
        self.assertNotIn("git clone", calls)
        self.assertNotIn("npm ci", calls)
        self.assertNotIn("npm run build", calls)

        self.clear_log()
        proc = self.run_script("--no-install", "--reinstall")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        calls = self.log_text()
        self.assertIn("git clone", calls)
        self.assertIn("npm ci", calls)
        self.assertIn("npm run build", calls)
        prev = self.install_dir.parent / "opencode-telegram-bot.prev"
        self.assertTrue(prev.is_dir())
        self.assertTrue((prev / ".installed-ref").is_file())
        self.assertTrue(self.wrapper.is_file())

    def test_changed_bot_ref_triggers_reinstall_without_reinstall_flag(self) -> None:
        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.clear_log()
        proc = self.run_script("--no-install", "--bot-ref", "v0.31.1-autopilot.2")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        calls = self.log_text()
        self.assertIn("--branch v0.31.1-autopilot.2", calls)
        stamp = (self.install_dir / ".installed-ref").read_text(encoding="utf-8")
        self.assertIn("ref=v0.31.1-autopilot.2\n", stamp)

    def test_missing_token_fails_without_writing_env(self) -> None:
        (self.cfg_dir / "telegram-bot-token").unlink()
        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("Telegram bot token not set", proc.stderr)
        self.assertFalse(self.env_file.exists())
        self.assertFalse(self.install_dir.exists())

    def test_non_numeric_user_id_is_rejected(self) -> None:
        (self.cfg_dir / "telegram-user-id").write_text("not-a-number\n", encoding="utf-8")
        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("must be numeric", proc.stderr)
        self.assertFalse(self.env_file.exists())

    def test_env_variables_override_files(self) -> None:
        proc = self.run_script(
            "--no-install",
            extra_env={"TELEGRAM_BOT_TOKEN": "999:ENV_TOKEN", "TELEGRAM_ALLOWED_USER_ID": "111"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        content = self.env_file.read_text(encoding="utf-8")
        self.assertIn("TELEGRAM_BOT_TOKEN=999:ENV_TOKEN\n", content)
        self.assertIn("TELEGRAM_ALLOWED_USER_ID=111\n", content)

    def test_missing_node_fails_clearly(self) -> None:
        proc = self.run_script("--no-install", path="/usr/bin:/bin:/usr/sbin:/sbin")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("node not found", proc.stderr)
        self.assertIn("22.14+", proc.stderr)
        self.assertFalse(self.env_file.exists())

    def test_node_version_rules_match_fork_engine_range(self) -> None:
        for version in ("v22.13.0", "v23.5.0", "v21.9.0"):
            with self.subTest(version=version):
                proc = self.run_script("--no-install", extra_env={"FAKE_NODE_VERSION": version})
                self.assertEqual(proc.returncode, 2)
                self.assertIn("too old", proc.stderr)
                self.assertIn("22.14+", proc.stderr)
                self.assertIn("23.6+", proc.stderr)
                self.assertIn("24+", proc.stderr)
                self.assertFalse(self.env_file.exists())

        for version in ("v22.14.0", "v23.6.0", "v24.0.0"):
            with self.subTest(version=version):
                proc = self.run_script("--no-install", extra_env={"FAKE_NODE_VERSION": version})
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_missing_password_fails_clearly(self) -> None:
        proc = self.run_script("--no-install", extra_env={"FAKE_OPENCODE_NO_PASSWORD": "1"})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("could not read the local OpenCode server password", proc.stderr)
        self.assertFalse(self.env_file.exists())

    def test_clone_npm_build_and_native_failures_are_clear(self) -> None:
        cases = [
            ("FAKE_GIT_CLONE_FAIL", "1", "failed to clone"),
            ("FAKE_NPM_CI_FAIL", "1", "npm ci failed"),
            ("FAKE_BUILD_FAIL", "1", "npm run build failed"),
            ("FAKE_NATIVE_FAIL", "1", "native module sanity check failed"),
        ]
        for key, value, expected in cases:
            with self.subTest(key=key):
                self.clear_log()
                proc = self.run_script("--no-install", extra_env={key: value})
                self.assertEqual(proc.returncode, 2)
                self.assertIn(expected, proc.stderr)
                self.assert_no_secrets(proc)
                if key == "FAKE_NATIVE_FAIL":
                    self.assertIn("npm rebuild better-sqlite3", proc.stderr)
                self.assertFalse(self.env_file.exists())
                self.assertFalse((self.install_dir / ".installed-ref").exists())
                parent = self.install_dir.parent
                if parent.is_dir():
                    leftovers = [p.name for p in parent.iterdir() if p.name.startswith(".install.")]
                    self.assertEqual(leftovers, [])

    def test_old_bot_warning_mentions_pids_without_command_lines(self) -> None:
        proc = self.run_script("--no-install", extra_env={"FAKE_OLD_BOT_PIDS": "4242\n5151"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        self.assertIn("warning:", proc.stderr)
        self.assertIn("old opencode-telegram process", proc.stderr)
        self.assertIn("4242", proc.stderr)
        self.assertIn("5151", proc.stderr)
        self.assertIn("dual polling", proc.stderr)
        calls = self.log_text()
        self.assertIn("pgrep -f", calls)
        self.assertIn("@grinev/opencode-telegram-bot", calls)
        self.assertIn("opencode-telegram( |$)", calls)

    def test_bot_repo_and_ref_flags_override_defaults(self) -> None:
        proc = self.run_script("--no-install", "--bot-repo", "custom/fork-bot", "--bot-ref", "v9.9.9")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        calls = self.log_text()
        self.assertIn("https://github.com/custom/fork-bot.git", calls)
        self.assertIn("--branch v9.9.9", calls)
        stamp = (self.install_dir / ".installed-ref").read_text(encoding="utf-8")
        self.assertIn("repo=custom/fork-bot\n", stamp)
        self.assertIn("ref=v9.9.9\n", stamp)

    def test_skip_build_skips_npm_run_build(self) -> None:
        proc = self.run_script("--no-install", "--skip-build")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        calls = self.log_text()
        self.assertIn("npm ci", calls)
        self.assertNotIn("npm run build", calls)
        self.assertTrue((self.install_dir / "dist" / "cli.js").is_file())

    def test_skip_build_fails_when_dist_is_missing(self) -> None:
        proc = self.run_script("--no-install", "--skip-build", extra_env={"FAKE_CI_NO_DIST": "1"})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("dist/cli.js missing after install", proc.stderr)
        self.assertFalse(self.env_file.exists())

    def test_restart_kickstarts_launchd_agent(self) -> None:
        proc = self.run_script("--no-install", "--restart")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        calls = self.log_text()
        self.assertIn("launchctl kickstart -k gui/", calls)
        self.assertIn(LABEL, calls)

    def test_unknown_flag_fails_with_usage(self) -> None:
        proc = self.run_script("--bogus")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown option", proc.stderr)
        self.assertIn("Usage:", proc.stderr)

    def test_invalid_bot_repo_and_ref_flags_are_rejected(self) -> None:
        proc = self.run_script("--no-install", "--bot-repo", "not a repo")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("OWNER/REPO", proc.stderr)
        for bad_ref in ("bad ref", "v1$(id)", "v1;rm"):
            with self.subTest(bad_ref=bad_ref):
                proc = self.run_script("--no-install", "--bot-ref", bad_ref)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("telegram.bot_ref/--bot-ref", proc.stderr)
        self.assertFalse(self.env_file.exists())

    def test_shallow_clone_failure_falls_back_to_full_clone_and_checkout(self) -> None:
        proc = self.run_script("--no-install", extra_env={"FAKE_SHALLOW_CLONE_FAIL": "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        calls = self.log_text()
        self.assertEqual(calls.count("git clone"), 2)
        self.assertIn("checkout", calls)
        self.assertTrue(self.wrapper.is_file())

    def test_relative_install_or_app_home_overrides_are_rejected(self) -> None:
        proc = self.run_script("--no-install", extra_env={"OPENCODE_TELEGRAM_INSTALL_DIR": "relative/install"})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("OPENCODE_TELEGRAM_INSTALL_DIR must be an absolute path", proc.stderr)
        proc = self.run_script("--no-install", extra_env={"OPENCODE_TELEGRAM_HOME": "relative/home"})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("OPENCODE_TELEGRAM_HOME must be an absolute path", proc.stderr)
        self.assertFalse(self.env_file.exists())

    def test_install_dir_and_app_home_overrides_with_plist_path(self) -> None:
        custom_home = self.home / "custom-bot-home"
        custom_app = self.home / "custom-app-home"
        proc = self.run_script(
            "--no-install",
            extra_env={
                "OPENCODE_TELEGRAM_INSTALL_DIR": str(custom_home),
                "OPENCODE_TELEGRAM_HOME": str(custom_app),
            },
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((custom_home / "bin" / "opencode-telegram-autopilot").is_file())
        self.assertTrue((custom_app / ".env").is_file())
        self.assertFalse(self.install_dir.exists())
        self.assertFalse(self.env_file.exists())

        repo = self._copy_repo_tooling()
        proc = subprocess.run(
            ["/bin/sh", str(repo / "scripts" / "install-launchd.sh"), "bot"],
            text=True,
            capture_output=True,
            env=self.base_env(
                {
                    "OPENCODE_TELEGRAM_INSTALL_DIR": str(custom_home),
                    "OPENCODE_TELEGRAM_HOME": str(custom_app),
                }
            ),
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        plist = self._find_plist()
        content = plist.read_text(encoding="utf-8")
        self.assertIn(
            f"<string>{custom_home}/bin/opencode-telegram-autopilot</string>",
            content,
        )
        lint = subprocess.run(["/usr/bin/plutil", "-lint", str(plist)], text=True, capture_output=True, check=False)
        self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)

    def _copy_repo_tooling(self) -> Path:
        repo = self.home / "temp-repo"
        (repo / "scripts").mkdir(parents=True)
        (repo / "ops" / "launchd").mkdir(parents=True)
        shutil.copy2(ROOT / "scripts" / "setup-telegram-bot.sh", repo / "scripts" / "setup-telegram-bot.sh")
        shutil.copy2(ROOT / "scripts" / "install-launchd.sh", repo / "scripts" / "install-launchd.sh")
        shutil.copy2(
            ROOT / "ops" / "launchd" / f"{LABEL}.plist.template",
            repo / "ops" / "launchd" / f"{LABEL}.plist.template",
        )
        return repo

    def _find_plist(self) -> Path:
        for base in (
            self.home / "Library" / "LaunchAgents",
            self.home / ".config" / "autopilot" / "launchd",
        ):
            path = base / f"{LABEL}.plist"
            if path.is_file():
                return path
        self.fail("installed plist not found")

    def test_install_launchd_verifies_wrapper_and_installs_valid_plist(self) -> None:
        repo = self._copy_repo_tooling()
        self.app_dir.mkdir(parents=True)
        self.env_file.write_text("TELEGRAM_BOT_TOKEN=x\n", encoding="utf-8")
        self.env_file.chmod(0o600)
        self.wrapper.parent.mkdir(parents=True)
        write_executable(self.wrapper, "#!/bin/sh\nexit 0\n")

        proc = subprocess.run(
            ["/bin/sh", str(repo / "scripts" / "install-launchd.sh"), "bot"],
            text=True,
            capture_output=True,
            env=self.base_env(),
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        plist = self._find_plist()
        content = plist.read_text(encoding="utf-8")
        self.assertIn(f"<string>{self.home}/.local/share/autopilot/opencode-telegram-bot/bin/opencode-telegram-autopilot</string>", content)
        self.assertIn("<string>start</string>", content)
        self.assertIn(f"<string>{LABEL}</string>", content)
        lint = subprocess.run(["/usr/bin/plutil", "-lint", str(plist)], text=True, capture_output=True, check=False)
        self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
        calls = self.log_text()
        self.assertIn("launchctl bootout gui/", calls)
        self.assertIn(f"launchctl bootstrap gui/", calls)
        self.assertIn(LABEL, calls)

        self.wrapper.unlink()
        proc = subprocess.run(
            ["/bin/sh", str(repo / "scripts" / "install-launchd.sh"), "bot"],
            text=True,
            capture_output=True,
            env=self.base_env(),
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("run scripts/setup-telegram-bot.sh first", proc.stderr)

    def test_setup_with_install_invokes_launchd_script_in_temp_repo(self) -> None:
        repo = self._copy_repo_tooling()
        proc = self.run_script(script=repo / "scripts" / "setup-telegram-bot.sh")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_no_secrets(proc)
        self.assertTrue(self.wrapper.is_file())
        plist = self._find_plist()
        content = plist.read_text(encoding="utf-8")
        self.assertIn(f"<string>{self.home}/.local/share/autopilot/opencode-telegram-bot/bin/opencode-telegram-autopilot</string>", content)
        lint = subprocess.run(["/usr/bin/plutil", "-lint", str(plist)], text=True, capture_output=True, check=False)
        self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
        calls = self.log_text()
        self.assertIn("launchctl bootstrap gui/", calls)
        self.assertIn(LABEL, calls)


class TemplateRenderingTests(unittest.TestCase):
    def test_setup_and_plist_templates_render_config_values_and_valid_plist(self) -> None:
        cfg = load_config(ROOT)
        cfg["telegram"].update(
            {
                "bot_repo": "example/fork-bot",
                "bot_ref": "v0.31.2-autopilot.7",
                "notifications": "slim",
                "heartbeat_seconds": 30,
                "job_catchup_minutes": 5,
                "merge_timeout_minutes": 40,
                "merge_poll_seconds": 7,
                "merge_confirmation": False,
            }
        )
        variables = template_variables(cfg, ROOT)
        self.assertEqual(variables["TELEGRAM_BOT_REPO"], "example/fork-bot")
        self.assertEqual(variables["TELEGRAM_BOT_REF"], "v0.31.2-autopilot.7")
        self.assertEqual(variables["TELEGRAM_HEARTBEAT_SECONDS"], "30")
        self.assertEqual(variables["TELEGRAM_JOB_CATCHUP_MINUTES"], "5")
        self.assertEqual(variables["TELEGRAM_MERGE_TIMEOUT_MINUTES"], "40")
        self.assertEqual(variables["TELEGRAM_MERGE_POLL_SECONDS"], "7")
        self.assertEqual(variables["TELEGRAM_MERGE_CONFIRMATION"], "false")

        script = render_template((ROOT / "templates" / "scripts" / "setup-telegram-bot.sh").read_text(encoding="utf-8"), variables)
        self.assertIn("BOT_REPO='example/fork-bot'", script)
        self.assertIn("BOT_REF='v0.31.2-autopilot.7'", script)
        self.assertIn("PROJECTS_ROOT='~/opencode'", script)
        self.assertIn("AUTOPILOT_NOTIFY_MODE=%s\\n' \"slim\"", script)
        self.assertIn("AUTOPILOT_HEARTBEAT_SECONDS=%s\\n' \"30\"", script)
        self.assertIn("AUTOPILOT_JOB_CATCHUP_MINUTES=%s\\n' \"5\"", script)
        self.assertIn("AUTOPILOT_MERGE_TIMEOUT_MINUTES=%s\\n' \"40\"", script)
        self.assertIn("AUTOPILOT_MERGE_POLL_SECONDS=%s\\n' \"7\"", script)
        self.assertIn("AUTOPILOT_MERGE_CONFIRMATION=%s\\n' \"false\"", script)
        self.assertIsNone(re.search(r"\{\{[A-Z_]+\}\}", script))

        plist = render_template(PLIST_TEMPLATE.read_text(encoding="utf-8"), variables)
        self.assertIsNone(re.search(r"\{\{[A-Z_]+\}\}", plist))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_home = Path(tmp)
            rendered = plist.replace("__HOME__", str(tmp_home)).replace("__REPO__", str(ROOT))
            plist_path = tmp_home / f"{LABEL}.plist"
            plist_path.write_text(rendered, encoding="utf-8")
            self.assertIn(f"<string>{tmp_home}/.local/share/autopilot/opencode-telegram-bot/bin/opencode-telegram-autopilot</string>", rendered)
            self.assertIn("<string>start</string>", rendered)
            self.assertIn(f"<string>{LABEL}</string>", rendered)
            lint = subprocess.run(["/usr/bin/plutil", "-lint", str(plist_path)], text=True, capture_output=True, check=False)
            self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)


if __name__ == "__main__":
    unittest.main()
