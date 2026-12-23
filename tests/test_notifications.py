import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from autopilot_lane import notifications as notif
from autopilot_lane.config import ConfigError, load_config, template_variables
from autopilot_lane.local_runner import LocalRunner, build_parser, main
from autopilot_lane.notifications import (
    AgentOutputParser,
    HttpTelegramTransport,
    JobNotifier,
    ProgressState,
    format_elapsed,
    format_progress_message,
    normalize_notify_mode,
    phase_label,
    resolve_telegram_credentials,
    safe_log_tail,
    safe_tool_action,
    sanitize_text,
    short_title,
)


FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")
if args[:2] == ["issue", "view"]:
    print(json.dumps({
        "number": int(args[2]),
        "title": "Add widget tests",
        "body": "Add tests for the widget.",
        "labels": [{"name": "approved"}, {"name": "local"}],
        "comments": [],
        "state": "OPEN",
    }))
elif args[:2] in (["issue", "edit"], ["issue", "comment"]):
    print("")
elif args[:2] == ["issue", "create"]:
    print("https://example.test/issues/42")
elif args[:2] == ["pr", "create"]:
    print("https://example.test/pull/99")
elif args[:2] == ["auth", "status"]:
    print("ok")
else:
    print("unexpected gh args: " + " ".join(args), file=sys.stderr)
    sys.exit(1)
'''

FAKE_OPENCODE = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("opencode v2.2.5-fake")
    sys.exit(0)
with open(os.environ["FAKE_OPENCODE_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\n")

def emit(payload):
    print(json.dumps(payload), flush=True)

mode = os.environ.get("FAKE_OPENCODE_MODE", "changed")
repo = Path.cwd()
emit({"type": "step_start", "timestamp": 1, "sessionID": "s", "part": {"type": "step-start"}})
emit({"type": "reasoning", "timestamp": 2, "sessionID": "s",
      "part": {"type": "reasoning", "text": "SECRET_REASONING_CHAIN_OF_THOUGHT"}})
emit({"type": "text", "timestamp": 3, "sessionID": "s",
      "part": {"type": "text", "text": "SECRET_ASSISTANT_TEXT"}})
emit({"type": "tool_use", "timestamp": 4, "sessionID": "s",
      "part": {"type": "tool", "tool": "read",
               "state": {"status": "completed",
                         "input": {"filePath": "/very/secret/path/widget.py"},
                         "title": "read"}}})
emit({"type": "tool_use", "timestamp": 5, "sessionID": "s",
      "part": {"type": "tool", "tool": "bash",
               "state": {"status": "completed",
                         "input": {"command": "pytest -k token=SECRET_CMD_TOKEN"},
                         "title": "bash"}}})

if mode == "changed":
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "widget.py").write_text("def widget():\n    return 'ok'\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_widget_extra.py").write_text("def test_widget():\n    assert True\n", encoding="utf-8")
    result = {"status": "changed", "title": "Add widget helper", "summary": "Added widget and tests."}
elif mode == "slow":
    time.sleep(1.0)
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "widget.py").write_text("def widget():\n    return 'slow'\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_widget_extra.py").write_text("def test_widget():\n    assert True\n", encoding="utf-8")
    result = {"status": "changed", "title": "Add widget helper", "summary": "Added widget and tests."}
elif mode == "noop":
    result = {"status": "noop", "title": "Nothing to do", "summary": "No changes were needed."}
elif mode == "blocked":
    result = {"status": "blocked", "title": "Blocked", "summary": "Need owner decision."}
elif mode == "fail":
    emit({"type": "error", "timestamp": 6, "sessionID": "s",
          "error": {"message": "boom 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345 token leaked"}})
    print("simulated agent failure", file=sys.stderr, flush=True)
    sys.exit(3)
else:
    raise SystemExit(f"unknown FAKE_OPENCODE_MODE={mode}")

(repo / ".autopilot").mkdir(exist_ok=True)
(repo / ".autopilot" / "result.json").write_text(json.dumps(result), encoding="utf-8")
emit({"type": "step_finish", "timestamp": 7, "sessionID": "s",
      "part": {"type": "step-finish", "reason": "stop"}})
'''


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        text=True,
        capture_output=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        },
        check=True,
    )


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        return None


class RecordingTransport:
    def __init__(self, *, fail_send: bool = False, fail_edit: bool = False) -> None:
        self.sent: list[str] = []
        self.edits: list[tuple[int, str]] = []
        self.fail_send = fail_send
        self.fail_edit = fail_edit

    def send_message(self, text: str) -> int | None:
        if self.fail_send:
            return None
        self.sent.append(text)
        return 100 + len(self.sent)

    def edit_message(self, message_id: int, text: str) -> bool:
        if self.fail_edit:
            return False
        self.edits.append((message_id, text))
        return True

    @property
    def texts(self) -> list[str]:
        return self.sent + [text for _mid, text in self.edits]


class SanitizeAndFormatTests(unittest.TestCase):
    def test_sanitize_redacts_secrets_and_truncates(self) -> None:
        raw = (
            "token 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345 "
            "AUTOPILOT_TELEGRAM_BOT_TOKEN=secretvalue "
            "Authorization: Bearer abc.def ghp_abcdefghijklmnopqrstuvwxyz012345 "
            '{"token":"jsonsecret"} '
            "chat 987654321\n\x1b[31mred\x1b[0m\x00"
        )
        cleaned = sanitize_text(raw, secrets=("987654321",))
        self.assertNotIn("123456789:", cleaned)
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUVWXYZ012345", cleaned)
        self.assertNotIn("secretvalue", cleaned)
        self.assertNotIn("abc.def", cleaned)
        self.assertNotIn("ghp_", cleaned)
        self.assertNotIn("jsonsecret", cleaned)
        self.assertNotIn("987654321", cleaned)
        self.assertIn("[redacted]", cleaned)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\x00", cleaned)
        short = sanitize_text("x" * 50, max_length=12)
        self.assertLessEqual(len(short), 12)
        self.assertTrue(short.endswith("…"))

    def test_short_title_elapsed_and_phase_labels(self) -> None:
        self.assertEqual(short_title("\n  First line here  \nsecond"), "First line here")
        self.assertEqual(short_title(""), "Autopilot task")
        self.assertEqual(short_title("a" * 100, max_length=20), "a" * 19 + "…")
        self.assertEqual(format_elapsed(0), "0s")
        self.assertEqual(format_elapsed(65), "1m 05s")
        self.assertEqual(format_elapsed(3660), "1h 01m")
        self.assertEqual(phase_label("agent_running"), "Agent working")
        self.assertEqual(phase_label("custom_phase"), "Custom phase")

    def test_format_progress_message_and_final_failure(self) -> None:
        state = ProgressState(
            title="Implement widget",
            phase="agent_running",
            job_id="job-1",
            elapsed_seconds=65,
            last_action="tool: read widget.py",
            mode="verbose",
            step=2,
        )
        text = format_progress_message(state)
        self.assertIn("Implement widget", text)
        self.assertIn("Agent working", text)
        self.assertIn("1m 05s", text)
        self.assertIn("job-1", text)
        self.assertIn("tool: read widget.py", text)
        self.assertIn("Step 2", text)

        final_state = ProgressState(
            title="Implement widget",
            phase="failed",
            mode="progress",
            elapsed_seconds=10,
            error="agent failed with exit code 3",
            log_lines=["simulated failure " + "z" * 300, "token=supersecret"],
            finished=True,
        )
        final_text = format_progress_message(final_state)
        self.assertIn("Failed", final_text)
        self.assertIn("simulated failure", final_text)
        self.assertIn("Log tail:", final_text)
        self.assertNotIn("supersecret=", final_text)
        self.assertIn("[redacted]", final_text)
        truncated = format_progress_message(final_state, max_length=200)
        self.assertLessEqual(len(truncated), 200)
        self.assertTrue(truncated.endswith("…"))

        success_state = ProgressState(
            title="Task",
            phase="pr_opened",
            mode="progress",
            elapsed_seconds=5,
            summary="Done",
            url="https://example.test/pull/99",
            finished=True,
        )
        success = format_progress_message(success_state)
        self.assertIn("Draft PR opened", success)
        self.assertIn("https://example.test/pull/99", success)
        self.assertIn("Done", success)
        self.assertNotIn("Step", success)

    def test_agent_output_parser_extracts_only_safe_progress(self) -> None:
        parser = AgentOutputParser()
        self.assertEqual(parser.feed(json.dumps({"type": "step_start"})), {"kind": "step", "step": 1})
        self.assertIsNone(parser.feed(json.dumps({"type": "text", "part": {"text": "SECRET"}})))
        self.assertIsNone(parser.feed(json.dumps({"type": "reasoning", "part": {"text": "SECRET"}})))
        read_event = parser.feed(json.dumps({
            "type": "tool_use",
            "part": {
                "type": "tool",
                "tool": "read",
                "state": {"input": {"filePath": "/home/user/private/widget.py"}},
            },
        }))
        self.assertEqual(read_event, {"kind": "tool", "action": "tool: read widget.py", "step": 1})
        bash_event = parser.feed(json.dumps({
            "type": "tool_use",
            "part": {"type": "tool", "tool": "bash", "state": {"input": {"command": "pytest -k secret"}}},
        }))
        self.assertEqual(bash_event, {"kind": "tool", "action": "tool: bash pytest", "step": 1})
        self.assertEqual(
            parser.feed("403 Forbidden: bad token 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"),
            {"kind": "log", "line": "403 Forbidden: bad token [redacted]"},
        )
        error_event = parser.feed(json.dumps({
            "type": "error",
            "error": {"message": "boom 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"},
        }))
        self.assertEqual(error_event["kind"], "error")
        self.assertNotIn("123456789:", error_event["message"])
        self.assertEqual(parser.last_error, error_event["message"])
        self.assertIsNone(parser.feed("{not json"))
        self.assertEqual(safe_tool_action({"tool": "write", "state": {"input": {"path": "a/b/c.py"}}}), "tool: write c.py")

    def test_safe_log_tail_sanitizes_and_limits(self) -> None:
        tail = safe_log_tail(
            ["first", "token=secret", "first", "x" * 300],
            limit=2,
            max_length=40,
            secrets=("chatid123",),
        )
        self.assertEqual(len(tail), 2)
        self.assertIn("[redacted]", tail[0])
        self.assertLessEqual(len(tail[1]), 40)


class CredentialsAndTransportTests(unittest.TestCase):
    def test_resolve_credentials_env_priority_and_file_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cfg_dir = home / ".config" / "opencode"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "telegram-bot-token").write_text("111111:FILE_TOKEN_aaaaaaaaaaaaaaaaaaaa\n", encoding="utf-8")
            (cfg_dir / "telegram-user-id").write_text("222222\n", encoding="utf-8")

            creds = resolve_telegram_credentials({}, env={}, home=home)
            self.assertIsNotNone(creds)
            self.assertEqual(creds.token, "111111:FILE_TOKEN_aaaaaaaaaaaaaaaaaaaa")
            self.assertEqual(creds.chat_id, "222222")
            self.assertNotIn("FILE_TOKEN", repr(creds))
            self.assertNotIn("111111", repr(creds))
            self.assertNotIn("222222", repr(creds))

            env_creds = resolve_telegram_credentials(
                {},
                env={
                    "AUTOPILOT_TELEGRAM_BOT_TOKEN": "333333:ENV_TOKEN_bbbbbbbbbbbbbbbbbbbb",
                    "AUTOPILOT_TELEGRAM_CHAT_ID": "444444",
                },
                home=home,
            )
            self.assertEqual(env_creds.token, "333333:ENV_TOKEN_bbbbbbbbbbbbbbbbbbbb")
            self.assertEqual(env_creds.chat_id, "444444")

            custom_dir = home / "custom"
            custom_dir.mkdir()
            (custom_dir / "tok").write_text("555555:CUSTOM_TOKEN_cccccccccccccccccc\n", encoding="utf-8")
            (custom_dir / "chat").write_text("666666\n", encoding="utf-8")
            custom = resolve_telegram_credentials(
                {"token_file": "~/custom/tok", "chat_id_file": "~/custom/chat"},
                env={},
                home=home,
            )
            self.assertEqual(custom.token, "555555:CUSTOM_TOKEN_cccccccccccccccccc")
            self.assertEqual(custom.chat_id, "666666")

            self.assertIsNone(resolve_telegram_credentials({"token_file": "~/missing"}, env={}, home=home))
            self.assertIsNone(
                resolve_telegram_credentials(
                    {},
                    env={
                        "AUTOPILOT_TELEGRAM_BOT_TOKEN": "bad token with spaces",
                        "AUTOPILOT_TELEGRAM_CHAT_ID": "123",
                    },
                    home=home,
                )
            )

    def test_http_transport_send_edit_retry_and_errors(self) -> None:
        calls: list[dict] = []
        responses: list[object] = []
        sleeps: list[float] = []
        warnings: list[str] = []

        def fake_urlopen(request, timeout=None):
            calls.append({
                "url": request.full_url,
                "payload": json.loads(request.data.decode("utf-8")),
            })
            result = responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        transport = HttpTelegramTransport(
            "123456:SECRET_TOKEN_abcdefghijklmnop",
            "987654321",
            urlopen=fake_urlopen,
            sleep=sleeps.append,
            warn=warnings.append,
            max_retries=1,
            retry_delay_cap=1.0,
        )
        self.assertNotIn("SECRET_TOKEN", repr(transport))

        responses.append(FakeResponse(json.dumps({"ok": True, "result": {"message_id": 77}}).encode()))
        self.assertEqual(transport.send_message("hello"), 77)
        self.assertIn("/bot123456:SECRET_TOKEN_abcdefghijklmnop/sendMessage", calls[0]["url"])
        self.assertEqual(calls[0]["payload"]["chat_id"], "987654321")
        self.assertEqual(calls[0]["payload"]["text"], "hello")

        responses.append(FakeResponse(json.dumps({"ok": True, "result": {"message_id": 77}}).encode()))
        self.assertTrue(transport.edit_message(77, "updated"))
        self.assertIn("/editMessageText", calls[1]["url"])
        self.assertEqual(calls[1]["payload"]["message_id"], 77)

        # "message is not modified" is a successful no-op edit (normal and HTTP 400).
        responses.append(FakeResponse(json.dumps({
            "ok": False, "description": "Bad Request: message is not modified",
        }).encode()))
        self.assertTrue(transport.edit_message(77, "updated"))
        responses.append(urllib.error.HTTPError(
            "https://api.telegram.org/bot123456:SECRET_TOKEN_abcdefghijklmnop/editMessageText",
            400,
            "Bad Request",
            {},
            io.BytesIO(json.dumps({
                "ok": False, "description": "Bad Request: message is not modified",
            }).encode()),
        ))
        self.assertTrue(transport.edit_message(77, "updated"))
        self.assertEqual(warnings, [])

        # 429 with retry_after is retried once, then succeeds.
        too_many = urllib.error.HTTPError(
            "https://api.telegram.org/bot123456:SECRET_TOKEN_abcdefghijklmnop/sendMessage",
            429,
            "Too Many Requests",
            {},
            io.BytesIO(json.dumps({
                "ok": False,
                "description": "Too Many Requests",
                "parameters": {"retry_after": 5},
            }).encode()),
        )
        responses.append(too_many)
        responses.append(FakeResponse(json.dumps({"ok": True, "result": {"message_id": 88}}).encode()))
        self.assertEqual(transport.send_message("retry"), 88)
        self.assertEqual(sleeps, [1.0])
        self.assertEqual(warnings, [])

        # Network errors warn safely without leaking token/chat id.
        responses.append(urllib.error.URLError("failed for https://api.telegram.org/bot123456:SECRET_TOKEN_abcdefghijklmnop"))
        self.assertIsNone(transport.send_message("broken"))
        self.assertTrue(warnings)
        for warning in warnings:
            self.assertNotIn("SECRET_TOKEN", warning)
            self.assertNotIn("987654321", warning)
            self.assertNotIn("123456:", warning)


class JobNotifierTests(unittest.TestCase):
    def test_off_mode_and_missing_transport_do_nothing(self) -> None:
        transport = RecordingTransport()
        off = JobNotifier(mode="off", transport=transport, title="Task", clock=lambda: 0.0)
        self.assertFalse(off.phase("queued", now=0))
        self.assertFalse(off.tick(now=100))
        self.assertFalse(off.finish("pr_opened", url="https://example.test/pull/1", now=5))
        self.assertEqual(transport.texts, [])

        disabled = JobNotifier(mode="progress", transport=None, title="Task", clock=lambda: 0.0)
        self.assertFalse(disabled.phase("queued", now=0))
        self.assertFalse(disabled.finish("failed", error="boom", now=1))
        self.assertEqual(disabled.state.phase, "failed")

    def test_quiet_mode_sends_start_and_final_only(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="quiet",
            transport=transport,
            title="Quiet task",
            clock=lambda: 0.0,
            heartbeat_seconds=10,
        )
        self.assertTrue(notifier.phase("queued", now=0))
        self.assertFalse(notifier.phase("worktree_created", now=5))
        self.assertFalse(notifier.phase("agent_running", now=6))
        self.assertFalse(notifier.tick(now=100))
        self.assertTrue(
            notifier.finish(
                "pr_opened",
                summary="Added tests",
                url="https://example.test/pull/99",
                now=20,
            )
        )
        self.assertEqual(len(transport.sent), 1)
        self.assertEqual(len(transport.edits), 1)
        final_text = transport.edits[0][1]
        self.assertIn("Draft PR opened", final_text)
        self.assertIn("https://example.test/pull/99", final_text)
        self.assertIn("Added tests", final_text)
        self.assertIn("20s", final_text)

    def test_progress_mode_phase_changes_and_heartbeat_throttling(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="progress",
            transport=transport,
            job_id="job-123",
            title="Progress task",
            clock=lambda: 0.0,
            heartbeat_seconds=45,
            verbose_update_seconds=10,
        )
        self.assertTrue(notifier.phase("queued", now=0))
        self.assertTrue(notifier.phase("worktree_created", now=5))
        self.assertTrue(notifier.phase("agent_running", now=10))
        notifier.action("tool: read widget.py", step=1, now=12)
        # Not a heartbeat yet (last update at t=10, interval 45s).
        self.assertFalse(notifier.tick(now=20))
        self.assertFalse(notifier.tick(now=54))
        self.assertTrue(notifier.tick(now=55))
        self.assertIn("tool: read widget.py", transport.edits[-1][1])
        self.assertIn("55s", transport.edits[-1][1])
        # Throttled again right after the heartbeat.
        self.assertFalse(notifier.tick(now=60))
        self.assertTrue(
            notifier.finish(
                "pr_opened",
                summary="Opened draft PR",
                url="https://example.test/pull/99",
                now=80,
            )
        )
        self.assertEqual(len(transport.sent), 1)
        self.assertGreaterEqual(len(transport.edits), 4)
        final_text = transport.edits[-1][1]
        self.assertIn("Draft PR opened", final_text)
        self.assertIn("https://example.test/pull/99", final_text)
        self.assertNotIn("Step", final_text)

    def test_verbose_mode_tool_updates_are_rate_limited_with_steps(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="verbose",
            transport=transport,
            title="Verbose task",
            clock=lambda: 0.0,
            heartbeat_seconds=45,
            verbose_update_seconds=10,
        )
        self.assertTrue(notifier.phase("queued", now=0))
        notifier.action("tool: read a.py", step=1, now=1)
        self.assertFalse(notifier.tick(now=5))
        self.assertTrue(notifier.tick(now=11))
        self.assertIn("Step 1", transport.edits[-1][1])
        self.assertIn("tool: read a.py", transport.edits[-1][1])
        notifier.action("tool: edit b.py", step=2, now=12)
        self.assertFalse(notifier.tick(now=15))
        self.assertTrue(notifier.tick(now=21))
        self.assertIn("Step 2", transport.edits[-1][1])
        self.assertIn("tool: edit b.py", transport.edits[-1][1])
        edits_after_tools = len(transport.edits)
        self.assertFalse(notifier.tick(now=25))
        self.assertEqual(len(transport.edits), edits_after_tools)

    def test_messages_mode_sends_new_message_for_phases_ticks_and_finish(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="messages",
            transport=transport,
            job_id="job-msg",
            title="Messages task",
            clock=lambda: 0.0,
            heartbeat_seconds=45,
            verbose_update_seconds=10,
        )
        self.assertTrue(notifier.phase("queued", now=0))
        self.assertTrue(notifier.phase("worktree_created", now=5))
        self.assertTrue(notifier.phase("agent_running", now=10))
        self.assertEqual(len(transport.sent), 3)
        self.assertEqual(transport.edits, [])
        # message_id tracks the most recently sent message (never reused for edits).
        self.assertEqual(notifier.message_id, 103)

        # Heartbeats use heartbeat_seconds and arrive as new messages.
        self.assertFalse(notifier.tick(now=30))
        self.assertTrue(notifier.tick(now=55))
        self.assertIn("55s", transport.sent[-1])
        self.assertFalse(notifier.tick(now=60))

        # finish() is a new message too, even when the rendered text repeats.
        self.assertTrue(
            notifier.finish(
                "pr_opened",
                summary="Opened draft PR",
                url="https://example.test/pull/99",
                now=80,
            )
        )
        self.assertTrue(
            notifier.finish(
                "pr_opened",
                summary="Opened draft PR",
                url="https://example.test/pull/99",
                now=80,
            )
        )
        self.assertEqual(len(transport.sent), 6)
        self.assertEqual(transport.edits, [])
        self.assertEqual(notifier.message_id, 106)
        final_text = transport.sent[-1]
        self.assertIn("Draft PR opened", final_text)
        self.assertIn("https://example.test/pull/99", final_text)
        self.assertIn("Opened draft PR", final_text)

    def test_messages_mode_rate_limits_action_updates_as_new_messages(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="messages",
            transport=transport,
            title="Messages action task",
            clock=lambda: 0.0,
            heartbeat_seconds=45,
            verbose_update_seconds=10,
        )
        self.assertTrue(notifier.phase("agent_running", now=0))
        notifier.action("tool: read a.py", step=1, now=1)
        self.assertFalse(notifier.tick(now=5))
        self.assertTrue(notifier.tick(now=11))
        self.assertIn("tool: read a.py", transport.sent[-1])
        notifier.action("tool: edit b.py", step=2, now=12)
        self.assertFalse(notifier.tick(now=15))
        self.assertTrue(notifier.tick(now=21))
        self.assertIn("tool: edit b.py", transport.sent[-1])
        self.assertEqual(len(transport.sent), 3)
        self.assertEqual(transport.edits, [])

    def test_messages_mode_transport_errors_warn_without_secrets_or_edits(self) -> None:
        warnings: list[str] = []

        class BrokenTransport:
            def __init__(self) -> None:
                self.sends = 0
                self.edits = 0

            def send_message(self, text: str) -> int | None:
                self.sends += 1
                if self.sends == 1:
                    return None
                raise RuntimeError("network failed token=SECRET_TOKEN_VALUE")

            def edit_message(self, message_id: int, text: str) -> bool:
                self.edits += 1
                raise AssertionError("edit_message must not be called in messages mode")

        transport = BrokenTransport()
        notifier = JobNotifier(
            mode="messages",
            transport=transport,
            title="Broken messages",
            clock=lambda: 0.0,
            secrets=("SECRET_TOKEN_VALUE",),
            warn=warnings.append,
        )
        self.assertFalse(notifier.phase("queued", now=0))
        self.assertFalse(notifier.finish("failed", error="boom", now=5))
        self.assertEqual(transport.sends, 2)
        self.assertEqual(transport.edits, 0)
        self.assertIn("telegram send failed", "\n".join(warnings))
        for warning in warnings:
            self.assertNotIn("SECRET_TOKEN_VALUE", warning)

    def test_final_failure_includes_error_and_sanitized_log_tail(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="progress",
            transport=transport,
            title="Failing task",
            clock=lambda: 0.0,
            secrets=("supersecret-token",),
        )
        self.assertTrue(notifier.phase("agent_running", now=0))
        self.assertTrue(
            notifier.finish(
                "failed",
                error="agent failed with exit code 3: supersecret-token boom",
                log_lines=[
                    "simulated agent failure",
                    "token=123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345",
                    "x" * 500,
                ],
                now=9,
            )
        )
        text = transport.edits[-1][1]
        self.assertIn("Failed", text)
        self.assertIn("agent failed with exit code 3", text)
        self.assertIn("Log tail:", text)
        self.assertIn("simulated agent failure", text)
        self.assertNotIn("supersecret-token", text)
        self.assertNotIn("123456789:", text)
        self.assertIn("[redacted]", text)

    def test_transport_errors_are_warned_without_secrets_and_no_crash(self) -> None:
        warnings: list[str] = []

        class BrokenTransport:
            def send_message(self, text: str) -> int | None:
                raise RuntimeError("network failed token=SECRET_TOKEN_VALUE")

            def edit_message(self, message_id: int, text: str) -> bool:
                raise RuntimeError("edit failed")

        notifier = JobNotifier(
            mode="progress",
            transport=BrokenTransport(),
            title="Broken",
            clock=lambda: 0.0,
            secrets=("SECRET_TOKEN_VALUE",),
            warn=warnings.append,
        )
        self.assertFalse(notifier.phase("queued", now=0))
        self.assertTrue(warnings)
        self.assertNotIn("SECRET_TOKEN_VALUE", warnings[0])

        failing_edit = RecordingTransport(fail_edit=True)
        n2 = JobNotifier(mode="progress", transport=failing_edit, title="Edit fail", clock=lambda: 0.0, warn=warnings.append)
        self.assertTrue(n2.phase("queued", now=0))
        self.assertFalse(n2.finish("noop", summary="done", now=2))
        self.assertEqual(len(failing_edit.sent), 1)
        self.assertGreaterEqual(len(warnings), 2)

    def test_message_truncation_respects_configured_limit(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="progress",
            transport=transport,
            title="Long",
            clock=lambda: 0.0,
            max_length=120,
        )
        notifier.phase("queued", now=0)
        notifier.finish("failed", error="e" * 400, log_lines=["l" * 400], now=1)
        self.assertLessEqual(len(transport.edits[-1][1]), 120)
        self.assertTrue(transport.edits[-1][1].endswith("…"))


class ConfigAndCliTests(unittest.TestCase):
    def make_config(self, root: Path, telegram: dict | None = None) -> None:
        cfg = {
            "version": 1,
            "project": {"name": "Demo", "slug": "demo"},
            "upstream": {"repo": "example/autopilot", "ref": "main"},
            "launchd": {"label_prefix": "com.demo"},
            "agent": {"model": "provider/model"},
        }
        if telegram is not None:
            cfg["telegram"] = telegram
        (root / "autopilot.config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def test_config_defaults_and_telegram_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_config(root)
            cfg = load_config(root)
            self.assertEqual(cfg["telegram"]["notifications"], "progress")
            self.assertEqual(cfg["telegram"]["heartbeat_seconds"], 45)
            self.assertEqual(cfg["telegram"]["verbose_update_seconds"], 10)
            self.assertEqual(cfg["telegram"]["token_file"], "~/.config/opencode/telegram-bot-token")
            self.assertEqual(cfg["telegram"]["chat_id_file"], "~/.config/opencode/telegram-user-id")

            self.make_config(root, {
                "notifications": "loud",
                "heartbeat_seconds": 0,
                "verbose_update_seconds": -1,
                "token_file": "",
                "chat_id_file": "   ",
            })
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            message = str(ctx.exception)
            self.assertIn("telegram.notifications", message)
            self.assertIn("telegram.heartbeat_seconds", message)
            self.assertIn("telegram.verbose_update_seconds", message)
            self.assertIn("telegram.token_file", message)
            self.assertIn("telegram.chat_id_file", message)

    def test_config_accepts_messages_notifications_and_env_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_config(root, {"notifications": "messages"})
            cfg = load_config(root)
            self.assertEqual(cfg["telegram"]["notifications"], "messages")
            (root / "VERSION").write_text("0.0.0\n", encoding="utf-8")
            variables = template_variables(cfg, root)
            self.assertEqual(variables["TELEGRAM_NOTIFICATIONS"], "messages")

    def test_cli_notify_parsing(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--repo", ".", "worktree", "--notify", "quiet", "Do the task"])
        self.assertEqual(args.command, "worktree")
        self.assertEqual(args.notify, "quiet")
        self.assertEqual(args.instructions, "Do the task")
        dispatch_args = parser.parse_args(["--repo", ".", "dispatch", "--notify", "verbose", "Do the task"])
        self.assertEqual(dispatch_args.command, "dispatch")
        self.assertEqual(dispatch_args.notify, "verbose")
        messages_args = parser.parse_args(["--repo", ".", "worktree", "--notify", "messages", "Do the task"])
        self.assertEqual(messages_args.notify, "messages")
        dispatch_messages = parser.parse_args(["--repo", ".", "dispatch", "--notify", "messages", "Do the task"])
        self.assertEqual(dispatch_messages.notify, "messages")
        default_args = parser.parse_args(["--repo", ".", "worktree", "Do the task"])
        self.assertIsNone(default_args.notify)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(["--repo", ".", "worktree", "--notify", "loud", "Do the task"])
        self.assertEqual(normalize_notify_mode("QUIET"), "quiet")
        self.assertEqual(normalize_notify_mode("MESSAGES"), "messages")
        self.assertIn("messages", notif.NOTIFY_MODES)
        self.assertEqual(notif.DEFAULT_NOTIFY_MODE, "progress")
        with self.assertRaises(ValueError):
            normalize_notify_mode("loud")


class RunnerNotificationIntegrationTests(unittest.TestCase):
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

        self.home = self.root / "home"
        self.home.mkdir()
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
            "HOME": str(self.home),
            "AUTOPILOT_TELEGRAM_BOT_TOKEN": "",
            "AUTOPILOT_TELEGRAM_CHAT_ID": "",
            "TELEGRAM_BOT_TOKEN": "",
            "TELEGRAM_ALLOWED_USER_ID": "",
            **extra,
        }

    def test_foreground_progress_message_flow_and_sanitization(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="progress")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        self.assertEqual(len(transport.sent), 1)
        self.assertGreaterEqual(len(transport.edits), 3)
        self.assertGreaterEqual(len(transport.edits), 4)
        all_text = "\n".join(transport.texts)
        self.assertIn("Implement widget tests", all_text)
        self.assertIn("tool: bash pytest", all_text)
        self.assertIn("Draft PR opened", all_text)
        self.assertIn("https://example.test/pull/99", all_text)
        self.assertNotIn("SECRET_REASONING_CHAIN_OF_THOUGHT", all_text)
        self.assertNotIn("SECRET_ASSISTANT_TEXT", all_text)
        self.assertNotIn("SECRET_CMD_TOKEN", all_text)
        self.assertNotIn("/very/secret/path", all_text)
        self.assertEqual(outcome.branch is not None, True)
        self.assertFalse(Path(outcome.worktree).exists())

    def test_quiet_mode_only_start_and_final(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="quiet")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(len(transport.sent), 1)
        self.assertEqual(len(transport.edits), 1)
        self.assertIn("Queued", transport.sent[0])
        self.assertIn("https://example.test/pull/99", transport.edits[0][1])

    def test_verbose_mode_includes_step_and_tool_detail(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        runner.verbose_update_seconds = 0.0
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="verbose")
        self.assertEqual(outcome.status, "changed")
        all_text = "\n".join(transport.texts)
        self.assertIn("Step 1", all_text)
        self.assertIn("tool: bash pytest", all_text)
        self.assertNotIn("SECRET_REASONING_CHAIN_OF_THOUGHT", all_text)

    def test_messages_mode_sends_new_messages_only(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="messages")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(transport.edits, [])
        self.assertGreaterEqual(len(transport.sent), 4)
        all_text = "\n".join(transport.sent)
        self.assertIn("Implement widget tests", all_text)
        self.assertIn("Queued", transport.sent[0])
        self.assertIn("Draft PR opened", transport.sent[-1])
        self.assertIn("https://example.test/pull/99", transport.sent[-1])
        self.assertNotIn("SECRET_REASONING_CHAIN_OF_THOUGHT", all_text)
        self.assertNotIn("SECRET_ASSISTANT_TEXT", all_text)
        self.assertNotIn("SECRET_CMD_TOKEN", all_text)

    def test_dispatch_messages_reaches_notifier_and_detached_persists_notify(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.dispatch("Implement widget tests", notify="messages")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(transport.edits, [])
        self.assertGreaterEqual(len(transport.sent), 4)
        self.assertIn("Draft PR opened", transport.sent[-1])

        with mock.patch.dict(os.environ, self.env(), clear=False):
            detached = runner.dispatch("Implement detached widget tests", detach=True, notify="messages")
            self.assertEqual(detached.status, "detached")
            job_id = detached.job_id
            deadline = time.time() + 30
            data = runner.job_status(job_id)
            while data.get("status") in ("queued", "running") and time.time() < deadline:
                time.sleep(0.1)
                data = runner.job_status(job_id)
        self.assertEqual(data.get("status"), "changed")
        self.assertEqual(data.get("notify"), "messages")

    def test_off_mode_sends_nothing(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="off")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(transport.texts, [])

    def test_failure_message_includes_concise_error_and_sanitized_log_tail(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="fail"), clear=False):
            outcome = runner.worktree("Failing task", notify="progress")
        self.assertEqual(outcome.status, "failed")
        final_text = transport.edits[-1][1]
        self.assertIn("Failed", final_text)
        self.assertIn("failed with exit code 3", final_text)
        self.assertIn("Log tail:", final_text)
        self.assertIn("simulated agent failure", final_text)
        all_text = "\n".join(transport.texts)
        self.assertNotIn("123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345", all_text)
        self.assertNotIn("SECRET_REASONING_CHAIN_OF_THOUGHT", all_text)
        self.assertNotIn("SECRET_ASSISTANT_TEXT", all_text)

    def test_missing_credentials_skip_notifications_without_network(self) -> None:
        runner = self.make_runner()
        stdout = io.StringIO()
        with mock.patch.dict(os.environ, self.env(), clear=False), \
                mock.patch("autopilot_lane.notifications.urllib.request.urlopen", side_effect=AssertionError("network")), \
                contextlib.redirect_stdout(stdout):
            outcome = runner.worktree("Implement widget tests", notify="progress")
        self.assertEqual(outcome.status, "changed")
        self.assertIn("telegram notifications skipped", stdout.getvalue())

    def test_heartbeat_updates_while_agent_runs(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        runner.heartbeat_seconds = 0.05
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="slow"), clear=False):
            outcome = runner.worktree("Slow task", notify="progress")
        self.assertEqual(outcome.status, "changed")
        # queued send + worktree_created, agent_running, agent_finished, final
        # edits plus at least one heartbeat during the 1s agent run.
        self.assertGreaterEqual(len(transport.edits), 5)
        self.assertIn("Agent working", "\n".join(transport.texts))

    def test_detached_job_persists_notify_and_phase_events(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", detach=True, notify="quiet")
            self.assertEqual(outcome.status, "detached")
            job_id = outcome.job_id
            deadline = time.time() + 30
            data = runner.job_status(job_id)
            while data.get("status") in ("queued", "running") and time.time() < deadline:
                time.sleep(0.1)
                data = runner.job_status(job_id)
        self.assertEqual(data.get("status"), "changed")
        self.assertEqual(data.get("url"), "https://example.test/pull/99")
        self.assertEqual(data.get("notify"), "quiet")
        self.assertEqual(data.get("phase"), "pr_opened")
        self.assertIsInstance(data.get("elapsed_seconds"), (int, float))
        self.assertGreaterEqual(data.get("elapsed_seconds", -1), 0)
        events_file = Path(data["events_file"])
        self.assertTrue(events_file.is_file())
        events = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()]
        phases = [event["phase"] for event in events]
        self.assertEqual(phases[0], "queued")
        for expected in ("worktree_created", "agent_running", "pr_opened"):
            self.assertIn(expected, phases)
        for event in events:
            self.assertIn("time", event)
            self.assertIn("elapsed_seconds", event)
        self.assertEqual(data.get("last_action"), "tool: bash pytest")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main([
                "--repo", str(self.repo),
                "--opencode-bin", str(self.fake_opencode),
                "--gh-bin", str(self.fake_gh),
                "job", job_id,
            ])
        self.assertEqual(code, 0)
        job_output = stdout.getvalue()
        self.assertIn("phase: pr_opened", job_output)
        self.assertIn("notify: quiet", job_output)
        self.assertIn("elapsed:", job_output)
        self.assertIn("last action: tool: bash pytest", job_output)

    def test_detached_failed_job_records_failed_phase(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="fail"), clear=False):
            outcome = runner.worktree("Failing detached task", detach=True, notify="off")
            self.assertEqual(outcome.status, "detached")
            job_id = outcome.job_id
            deadline = time.time() + 30
            data = runner.job_status(job_id)
            while data.get("status") in ("queued", "running") and time.time() < deadline:
                time.sleep(0.1)
                data = runner.job_status(job_id)
        self.assertEqual(data.get("status"), "failed")
        self.assertEqual(data.get("phase"), "failed")
        self.assertEqual(data.get("notify"), "off")
        self.assertIn("failed with exit code 3", data.get("message", ""))
        events = [
            json.loads(line)
            for line in Path(data["events_file"]).read_text(encoding="utf-8").splitlines()
        ]
        self.assertIn("failed", [event["phase"] for event in events])


if __name__ == "__main__":
    unittest.main()
