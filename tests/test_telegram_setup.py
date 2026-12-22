import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "setup-telegram-bot.sh"


class TelegramSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        cfg = self.home / ".config" / "opencode"
        cfg.mkdir(parents=True)
        (cfg / "telegram-bot-token").write_text("123456:FAKE_TOKEN_abc\n", encoding="utf-8")
        (cfg / "telegram-user-id").write_text("987654321\n", encoding="utf-8")
        self.fake_opencode = self.home / "fake-opencode"
        self.fake_opencode.write_text(
            "#!/bin/sh\n"
            "if [ \"$1 $2 $3\" = \"service get password\" ]; then echo fakeServerPassword123; exit 0; fi\n"
            "exit 1\n",
            encoding="utf-8",
        )
        self.fake_opencode.chmod(0o755)
        self.fake_bot = self.home / "fake-opencode-telegram"
        self.fake_bot.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.fake_bot.chmod(0o755)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_script(self, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update({
            "HOME": str(self.home),
            "OPENCODE_BIN": str(self.fake_opencode),
            "OPENCODE_TELEGRAM_BIN": str(self.fake_bot),
        })
        env.pop("TELEGRAM_BOT_TOKEN", None)
        env.pop("TELEGRAM_ALLOWED_USER_ID", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["/bin/sh", str(SCRIPT), *args],
            text=True, capture_output=True, env=env, check=False,
        )

    def test_writes_private_env_without_leaking_secrets(self) -> None:
        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("FAKE_TOKEN_abc", proc.stdout + proc.stderr)
        self.assertNotIn("fakeServerPassword123", proc.stdout + proc.stderr)
        env_file = self.home / "Library" / "Application Support" / "opencode-telegram-bot" / ".env"
        self.assertTrue(env_file.exists())
        self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)
        content = env_file.read_text(encoding="utf-8")
        self.assertIn("TELEGRAM_BOT_TOKEN=123456:FAKE_TOKEN_abc\n", content)
        self.assertIn("TELEGRAM_ALLOWED_USER_ID=987654321\n", content)
        self.assertIn("OPENCODE_SERVER_VERSION=v2\n", content)
        self.assertIn("OPENCODE_SERVER_PASSWORD=fakeServerPassword123\n", content)
        self.assertIn("OPENCODE_MODEL_PROVIDER=opencode-go\n", content)
        self.assertIn("OPENCODE_MODEL_ID=deepseek-v4.1-flash\n", content)
        self.assertIn(f"PROJECT_FOLDERS_INCLUDE={self.home}/opencode\n", content)

    def test_missing_token_fails_without_writing_env(self) -> None:
        (self.home / ".config" / "opencode" / "telegram-bot-token").unlink()
        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("Telegram bot token not set", proc.stderr)
        env_file = self.home / "Library" / "Application Support" / "opencode-telegram-bot" / ".env"
        self.assertFalse(env_file.exists())

    def test_non_numeric_user_id_is_rejected(self) -> None:
        (self.home / ".config" / "opencode" / "telegram-user-id").write_text("not-a-number\n", encoding="utf-8")
        proc = self.run_script("--no-install")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("must be numeric", proc.stderr)

    def test_env_variables_override_files(self) -> None:
        proc = self.run_script(
            "--no-install",
            extra_env={"TELEGRAM_BOT_TOKEN": "999:ENV_TOKEN", "TELEGRAM_ALLOWED_USER_ID": "111"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        env_file = self.home / "Library" / "Application Support" / "opencode-telegram-bot" / ".env"
        content = env_file.read_text(encoding="utf-8")
        self.assertIn("TELEGRAM_BOT_TOKEN=999:ENV_TOKEN\n", content)
        self.assertIn("TELEGRAM_ALLOWED_USER_ID=111\n", content)


if __name__ == "__main__":
    unittest.main()
