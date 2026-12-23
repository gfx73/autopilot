import contextlib
import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from autopilot_lane.config import ConfigError, load_config, template_variables
from autopilot_lane.local_runner import LocalRunner, RunnerError, build_parser, main
from autopilot_lane.notifications import (
    DEFAULT_NOTIFY_MODE,
    NOTIFY_MODES,
    TEXT_EVENT_MAX_LENGTH,
    TOOL_LINE_MAX,
    AgentOutputParser,
    HttpTelegramTransport,
    JobNotifier,
    NotifyConfigError,
    ProgressState,
    SerializedOperationQueue,
    edit_throttle_seconds,
    format_elapsed,
    format_final_message,
    format_phase_message,
    format_progress_message,
    format_reasoning_html,
    format_tool_group,
    format_tool_info,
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
      "part": {"type": "text", "text": "Inspecting widget files"}})
emit({"type": "tool_use", "timestamp": 4, "sessionID": "s",
      "part": {"type": "tool", "tool": "read",
               "state": {"status": "completed",
                         "input": {"filePath": "/very/secret/path/widget.py"},
                         "output": "SECRET_FILE_CONTENT_OUTPUT",
                         "metadata": {"content": "SECRET_FILE_CONTENT_OUTPUT"},
                         "title": "read"}}})
emit({"type": "tool_use", "timestamp": 5, "sessionID": "s",
      "part": {"type": "tool", "tool": "bash",
               "state": {"status": "completed",
                         "input": {"command": "pytest -k token=SECRET_CMD_TOKEN"},
                         "output": "SECRET_TOOL_OUTPUT",
                         "title": "bash"}}})
emit({"type": "tool_use", "timestamp": 5, "sessionID": "s",
      "part": {"type": "tool", "tool": "edit",
               "state": {"status": "completed",
                         "input": {"filePath": "/very/secret/path/widget.py"},
                         "output": "SECRET_TOOL_OUTPUT",
                         "metadata": {"diff": "--- a/src/widget.py\n+++ b/src/widget.py\n@@\n-old line\n+new line\n+SECRET_DIFF_LINE\n"},
                         "title": "edit"}}})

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
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.fail_send = fail_send
        self.fail_edit = fail_edit

    def send_message(self, text: str, *, disable_notification: bool = False, parse_mode=None) -> int | None:
        if self.fail_send:
            return None
        message_id = 100 + len(self.sent) + 1
        self.sent.append({
            "id": message_id,
            "text": text,
            "disable_notification": disable_notification,
            "parse_mode": parse_mode,
        })
        return message_id

    def edit_message(self, message_id: int, text: str, *, parse_mode=None) -> bool:
        if self.fail_edit:
            return False
        self.edits.append({"message_id": message_id, "text": text, "parse_mode": parse_mode})
        return True

    @property
    def texts(self) -> list[str]:
        return [item["text"] for item in self.sent] + [item["text"] for item in self.edits]

    @property
    def join_all(self) -> str:
        return "\n".join(self.texts)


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

    def test_progressive_throttle_schedule(self) -> None:
        self.assertEqual(edit_throttle_seconds(0), 1.0)
        self.assertEqual(edit_throttle_seconds(59.9), 1.0)
        self.assertEqual(edit_throttle_seconds(60), 2.0)
        self.assertEqual(edit_throttle_seconds(299), 2.0)
        self.assertEqual(edit_throttle_seconds(300), 5.0)
        self.assertEqual(edit_throttle_seconds(899), 5.0)
        self.assertEqual(edit_throttle_seconds(900), 10.0)
        self.assertEqual(edit_throttle_seconds(7200), 10.0)

    def test_reasoning_html_expandable_escaping_and_windowing(self) -> None:
        rendered = format_reasoning_html(
            "check 1 < 2 & <script>alert(1)</script> token=SECRET_KV",
            secrets=("SECRET_VALUE",),
        )
        self.assertTrue(rendered.startswith("<blockquote expandable>"))
        self.assertTrue(rendered.endswith("</blockquote>"))
        self.assertIn("&lt;script&gt;", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&amp;", rendered)
        self.assertIn("token=[redacted]", rendered)
        self.assertNotIn("SECRET_KV", rendered)
        self.assertEqual(format_reasoning_html("  \n "), "")

        long_text = "HEAD_MARKER " + ("x" * 6000) + " TAIL_MARKER"
        bounded = format_reasoning_html(long_text, max_length=300)
        self.assertLessEqual(len(bounded), 300)
        self.assertTrue(bounded.startswith("<blockquote expandable>"))
        self.assertTrue(bounded.endswith("</blockquote>"))
        self.assertIn("TAIL_MARKER", bounded)
        self.assertIn("…", bounded)
        self.assertNotIn("HEAD_MARKER", bounded)

        escaped = format_reasoning_html("<" * 2000, max_length=200, secrets=("secret",))
        self.assertLessEqual(len(escaped), 200)
        self.assertTrue(escaped.endswith("</blockquote>"))

    def test_tool_group_bounds_and_formatting(self) -> None:
        group = format_tool_group(["📖 read a.py", "✏️ edit b.py (+1 -0)", "🖥 shell: pytest"])
        self.assertEqual(group, "📖 read a.py\n✏️ edit b.py (+1 -0)\n🖥 shell: pytest")
        long_group = format_tool_group([f"📖 read file{i}.py" for i in range(300)], max_length=200)
        self.assertLessEqual(len(long_group), 200)
        self.assertIn("file299.py", long_group)
        self.assertTrue(long_group.startswith("…\n"))
        self.assertEqual(format_tool_group([]), "")

    def test_compact_card_and_message_formatters(self) -> None:
        state = ProgressState(
            title="Implement widget",
            phase="agent_running",
            job_id="job-1",
            elapsed_seconds=65,
            last_action="tool: read widget.py",
            activity="📖 read widget.py",
            mode="compact",
            step=2,
        )
        card = format_progress_message(state)
        self.assertIn("Implement widget", card)
        self.assertIn("Agent working", card)
        self.assertIn("1m 05s", card)
        self.assertIn("job-1", card)
        self.assertIn("📖 read widget.py", card)

        phase_text = format_phase_message(state, detail="branch local/x")
        self.assertEqual(phase_text, "🤖 Agent working — branch local/x")
        start_state = ProgressState(title="Implement widget", phase="queued", elapsed_seconds=0)
        self.assertEqual(format_phase_message(start_state), "🛠 Implement widget\n⏳ Queued")

        failed = ProgressState(
            title="Implement widget",
            phase="failed",
            mode="full",
            job_id="job-2",
            elapsed_seconds=10,
            error="agent failed with exit code 3",
            log_lines=["simulated failure " + "z" * 300, "token=supersecret"],
            finished=True,
        )
        final_text = format_final_message(failed)
        self.assertIn("Failed", final_text)
        self.assertIn("10s", final_text)
        self.assertIn("🆔 job-2", final_text)
        self.assertIn("simulated failure", final_text)
        self.assertIn("Log tail:", final_text)
        self.assertNotIn("supersecret", final_text)
        self.assertIn("[redacted]", final_text)
        truncated = format_final_message(failed, max_length=160)
        self.assertLessEqual(len(truncated), 160)
        self.assertTrue(truncated.endswith("…"))

        success = ProgressState(
            title="Task",
            phase="pr_opened",
            mode="slim",
            elapsed_seconds=5,
            summary="Done",
            answer="Full final answer",
            url="https://example.test/pull/99",
            finished=True,
        )
        slim_final = format_final_message(success, include_answer=True)
        self.assertIn("Draft PR opened", slim_final)
        self.assertIn("https://example.test/pull/99", slim_final)
        self.assertIn("Done", slim_final)
        self.assertIn("Full final answer", slim_final)
        self.assertIn("5s", slim_final)
        plain_final = format_final_message(success)
        self.assertNotIn("Full final answer", plain_final)

    def test_text_event_parsing_sanitizes_redacts_and_caps(self) -> None:
        parser = AgentOutputParser(secrets=("chat-id-secret",))
        event = parser.feed(json.dumps({
            "type": "text",
            "part": {"type": "text", "text": "Checking things token=chat-id-secret\n123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"},
        }))
        self.assertIsNotNone(event)
        self.assertEqual(event["kind"], "text")
        self.assertIn("Checking things", event["text"])
        self.assertNotIn("chat-id-secret", event["text"])
        self.assertNotIn("123456789:", event["text"])
        self.assertIn("[redacted]", event["text"])
        self.assertTrue(event["action"].startswith("text:"))
        self.assertIsNone(parser.feed(json.dumps({"type": "text", "part": {"text": "   "}})))
        self.assertIsNone(parser.feed(json.dumps({
            "type": "text", "part": {"type": "text", "text": "synthetic", "synthetic": True},
        })))

        long_event = parser.feed(json.dumps({"type": "text", "part": {"text": "x" * 6000}}))
        self.assertIsNotNone(long_event)
        self.assertLessEqual(len(long_event["text"]), TEXT_EVENT_MAX_LENGTH)
        self.assertTrue(long_event["text"].endswith("…"))

    def test_reasoning_and_step_finish_are_ignored_by_cli_parser(self) -> None:
        parser = AgentOutputParser()
        self.assertIsNone(parser.feed(json.dumps({
            "type": "reasoning",
            "part": {"type": "reasoning", "text": "SECRET_CHAIN_OF_THOUGHT"},
        })))
        self.assertIsNone(parser.feed(json.dumps({
            "type": "step_finish",
            "part": {"type": "step-finish", "reason": "stop"},
        })))

    def test_tool_use_compact_formatting(self) -> None:
        parser = AgentOutputParser()

        def tool_event(tool: str, state: dict) -> dict:
            event = parser.feed(json.dumps({
                "type": "tool_use",
                "part": {"type": "tool", "tool": tool, "state": state},
            }))
            self.assertIsNotNone(event)
            self.assertEqual(event["kind"], "tool")
            return event

        read = tool_event("read", {
            "input": {"filePath": "/home/user/private/widget.py"},
            "output": "SECRET_OUTPUT",
            "metadata": {"content": "SECRET_CONTENT"},
            "rawInput": {"filePath": "/secret/raw"},
        })
        self.assertEqual(read["line"], "📖 read private/widget.py")
        self.assertEqual(read["action"], "tool: read widget.py")
        for secret in ("SECRET_OUTPUT", "SECRET_CONTENT", "/home/user", "/secret/raw"):
            self.assertNotIn(secret, json.dumps(read))

        agents_read = tool_event("read", {"input": {"filePath": "AGENTS.md"}})
        self.assertEqual(agents_read["line"], "📖 read AGENTS.md")

        edit = tool_event("edit", {
            "input": {"filePath": "/repo/src/foo.py", "oldString": "SECRET_OLD", "newString": "SECRET_NEW"},
            "output": "SECRET_TOOL_OUTPUT",
            "metadata": {"diff": "--- a/src/foo.py\n+++ b/src/foo.py\n@@ -1 +1,2 @@\n-old\n+new\n+SECRET_ADDED_LINE\n"},
        })
        self.assertEqual(edit["line"], "✏️ edit src/foo.py (+2 -1)")
        self.assertEqual(edit["action"], "tool: edit foo.py")
        self.assertNotIn("SECRET_ADDED_LINE", json.dumps(edit))
        self.assertNotIn("SECRET_TOOL_OUTPUT", json.dumps(edit))
        self.assertNotIn("SECRET_OLD", json.dumps(edit))

        no_counts_edit = tool_event("edit", {"input": {"path": "src/bar.py"}})
        self.assertEqual(no_counts_edit["line"], "✏️ edit src/bar.py")

        write = tool_event("write", {
            "input": {"path": "src/out.py", "content": "line1\nSECRET_WRITE_CONTENT\nline3\n"},
            "output": "SECRET_OUTPUT",
        })
        self.assertEqual(write["line"], "📝 write src/out.py (+3 lines)")
        self.assertNotIn("SECRET_WRITE_CONTENT", json.dumps(write))

        shell = tool_event("bash", {
            "input": {"command": "pytest -k token=SECRET_CMD_TOKEN"},
            "output": "SECRET_TOOL_OUTPUT",
        })
        self.assertEqual(shell["line"], "🖥 shell: pytest -k token=[redacted]")
        self.assertEqual(shell["action"], "tool: bash pytest")
        self.assertNotIn("SECRET_CMD_TOKEN", json.dumps(shell))

        long_shell = tool_event("shell", {
            "input": {"command": "python3 " + "a" * 400 + " --flag value"},
        })
        self.assertTrue(long_shell["line"].startswith("🖥 shell: python3 "))
        self.assertLessEqual(len(long_shell["line"]), TOOL_LINE_MAX)
        self.assertTrue(long_shell["line"].endswith("…"))

        grep = tool_event("grep", {
            "input": {"pattern": "def widget", "path": "/repo/src"},
            "output": "SECRET_GREP_OUTPUT",
        })
        self.assertEqual(grep["line"], "🔎 grep def widget repo/src")
        self.assertNotIn("SECRET_GREP_OUTPUT", json.dumps(grep))

        task = tool_event("task", {
            "input": {"description": "Run the test suite", "prompt": "SECRET_SUBAGENT_PROMPT"},
        })
        self.assertEqual(task["line"], "🤖 task: Run the test suite")
        self.assertEqual(task["action"], "tool: task")
        self.assertNotIn("SECRET_SUBAGENT_PROMPT", json.dumps(task))

        subagent = tool_event("subagent", {"input": {"description": "Review the diff"}})
        self.assertEqual(subagent["line"], "🤖 task: Review the diff")

        unknown = tool_event("frobnicate", {
            "input": {"filePath": "/a/b/x.py", "content": "SECRET_UNKNOWN_CONTENT"},
            "output": "SECRET_UNKNOWN_OUTPUT",
        })
        self.assertEqual(unknown["line"], "🔧 frobnicate b/x.py")
        self.assertNotIn("SECRET_UNKNOWN_CONTENT", json.dumps(unknown))
        self.assertNotIn("SECRET_UNKNOWN_OUTPUT", json.dumps(unknown))

        no_target = tool_event("mystery", {"input": {"content": "SECRET_ONLY_CONTENT"}})
        self.assertEqual(no_target["line"], "🔧 mystery")
        self.assertNotIn("SECRET_ONLY_CONTENT", json.dumps(no_target))

    def test_parser_logs_errors_and_safe_tool_action(self) -> None:
        parser = AgentOutputParser()
        self.assertEqual(parser.feed(json.dumps({"type": "step_start"})), {"kind": "step", "step": 1})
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
        self.assertIsNone(safe_tool_action("not a part"))
        self.assertEqual(format_tool_info("not a part"), "")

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

    def test_http_transport_send_edit_flags_retry_and_errors(self) -> None:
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

        # Interim messages are silent.
        responses.append(FakeResponse(json.dumps({"ok": True, "result": {"message_id": 77}}).encode()))
        self.assertEqual(transport.send_message("hello", disable_notification=True), 77)
        self.assertIn("/bot123456:SECRET_TOKEN_abcdefghijklmnop/sendMessage", calls[0]["url"])
        self.assertEqual(calls[0]["payload"]["chat_id"], "987654321")
        self.assertEqual(calls[0]["payload"]["text"], "hello")
        self.assertIs(calls[0]["payload"].get("disable_notification"), True)
        self.assertNotIn("parse_mode", calls[0]["payload"])

        # Final message notifies normally (flag absent/false).
        responses.append(FakeResponse(json.dumps({"ok": True, "result": {"message_id": 78}}).encode()))
        self.assertEqual(transport.send_message("done", disable_notification=False), 78)
        self.assertFalse(calls[1]["payload"].get("disable_notification", False))

        # Reasoning HTML uses parse_mode=HTML.
        responses.append(FakeResponse(json.dumps({"ok": True, "result": {"message_id": 79}}).encode()))
        self.assertEqual(
            transport.send_message("<blockquote expandable>x</blockquote>", disable_notification=True, parse_mode="HTML"),
            79,
        )
        self.assertEqual(calls[2]["payload"]["parse_mode"], "HTML")

        responses.append(FakeResponse(json.dumps({"ok": True, "result": {"message_id": 77}}).encode()))
        self.assertTrue(transport.edit_message(77, "updated"))
        self.assertIn("/editMessageText", calls[3]["url"])
        self.assertEqual(calls[3]["payload"]["message_id"], 77)
        self.assertNotIn("disable_notification", calls[3]["payload"])

        responses.append(FakeResponse(json.dumps({"ok": True, "result": {"message_id": 77}}).encode()))
        self.assertTrue(transport.edit_message(77, "<blockquote expandable>y</blockquote>", parse_mode="HTML"))
        self.assertEqual(calls[4]["payload"]["parse_mode"], "HTML")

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
        self.assertEqual(transport.send_message("retry", disable_notification=True), 88)
        self.assertEqual(sleeps, [1.0])
        self.assertEqual(warnings, [])

        # Network errors warn safely without leaking token/chat id.
        responses.append(urllib.error.URLError("failed for https://api.telegram.org/bot123456:SECRET_TOKEN_abcdefghijklmnop"))
        self.assertIsNone(transport.send_message("broken", disable_notification=True))
        self.assertTrue(warnings)
        for warning in warnings:
            self.assertNotIn("SECRET_TOKEN", warning)
            self.assertNotIn("987654321", warning)
            self.assertNotIn("123456:", warning)


class JobNotifierTests(unittest.TestCase):
    def test_default_mode_full_and_legacy_modes_rejected(self) -> None:
        self.assertEqual(NOTIFY_MODES, ("full", "compact", "slim", "off"))
        self.assertEqual(DEFAULT_NOTIFY_MODE, "full")
        self.assertEqual(JobNotifier().mode, "full")
        self.assertEqual(normalize_notify_mode(None), "full")
        self.assertEqual(normalize_notify_mode("FULL"), "full")
        self.assertEqual(normalize_notify_mode("compact"), "compact")
        self.assertEqual(normalize_notify_mode("SLIM"), "slim")
        self.assertEqual(normalize_notify_mode("OFF"), "off")
        for legacy in ("messages", "quiet", "progress", "verbose", "loud"):
            with self.assertRaises(NotifyConfigError):
                normalize_notify_mode(legacy)

    def test_full_mode_streams_reasoning_text_tools_and_one_notifying_final(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="full",
            transport=transport,
            job_id="job-full",
            title="Full mode task",
            clock=lambda: 0.0,
            secrets=("SECRET_VALUE",),
        )
        # Phases never send intermediate chat messages.
        self.assertFalse(notifier.phase("queued", now=0))
        self.assertFalse(notifier.phase("agent_running", now=0))
        self.assertEqual(transport.texts, [])

        # Active reasoning block: send once (HTML, silent), throttled edits, final flush.
        self.assertFalse(notifier.start_block("reasoning", "r1", now=0))
        self.assertEqual(transport.texts, [])
        self.assertTrue(notifier.update_block(
            "reasoning", "r1", delta="Thinking <1 & 2> token=SECRET_VALUE", now=0.1,
        ))
        self.assertEqual(len(transport.sent), 1)
        first = transport.sent[0]
        self.assertEqual(first["parse_mode"], "HTML")
        self.assertTrue(first["disable_notification"])
        self.assertIn("<blockquote expandable>", first["text"])
        self.assertIn("&lt;1 &amp; 2&gt;", first["text"])
        self.assertIn("token=[redacted]", first["text"])
        self.assertNotIn("SECRET_VALUE", first["text"])
        reasoning_id = first["id"]

        self.assertFalse(notifier.update_block("reasoning", "r1", delta=" more", now=0.5))
        self.assertEqual(len(transport.edits), 0)
        self.assertTrue(notifier.update_block("reasoning", "r1", delta="!", now=1.1))
        self.assertEqual(transport.edits[-1]["message_id"], reasoning_id)
        self.assertEqual(transport.edits[-1]["parse_mode"], "HTML")
        self.assertIn("more!", transport.edits[-1]["text"])
        # End flushes final content immediately even inside the throttle window.
        self.assertTrue(notifier.end_block("reasoning", "r1", text="Thinking final", now=1.2))
        self.assertEqual(transport.edits[-1]["message_id"], reasoning_id)
        self.assertIn("Thinking final", transport.edits[-1]["text"])
        self.assertEqual(len(transport.sent), 1)

        # Assistant text block: plain text message, edited in place, final flush.
        notifier.start_block("text", "t1", now=2)
        self.assertTrue(notifier.update_block("text", "t1", delta="Hello", now=2.0))
        self.assertEqual(len(transport.sent), 2)
        text_send = transport.sent[1]
        self.assertIsNone(text_send["parse_mode"])
        self.assertTrue(text_send["disable_notification"])
        self.assertEqual(text_send["text"], "Hello")
        self.assertTrue(notifier.end_block("text", "t1", text="Hello world", now=2.1))
        self.assertEqual(transport.edits[-1]["message_id"], text_send["id"])
        self.assertEqual(transport.edits[-1]["text"], "Hello world")

        # Consecutive tool calls group into one editable editable message.
        self.assertTrue(notifier.tool_event("📖 read a.py", action="tool: read a.py", call_id="c1", now=3))
        self.assertEqual(len(transport.sent), 3)
        tool_send = transport.sent[2]
        self.assertTrue(tool_send["disable_notification"])
        self.assertEqual(tool_send["text"], "📖 read a.py")
        self.assertFalse(notifier.tool_event("✏️ edit b.py (+1 -0)", action="tool: edit b.py", call_id="c2", now=3.1))
        self.assertEqual(len(transport.edits), 3)  # no new edit yet
        self.assertTrue(notifier.tool_event(
            "✏️ edit b.py (+2 -1)", action="tool: edit b.py", call_id="c2", now=4.2,
        ))
        grouped = transport.edits[-1]
        self.assertEqual(grouped["message_id"], tool_send["id"])
        self.assertIn("📖 read a.py", grouped["text"])
        self.assertIn("✏️ edit b.py (+2 -1)", grouped["text"])
        self.assertEqual(len(transport.sent), 3)

        # Final: one notifying message; open blocks/groups are flushed silently first.
        self.assertTrue(notifier.finish(
            "pr_opened",
            summary="Opened draft PR",
            url="https://example.test/pull/99",
            now=10,
        ))
        final_send = transport.sent[-1]
        self.assertFalse(final_send["disable_notification"])
        self.assertIn("Draft PR opened", final_send["text"])
        self.assertIn("https://example.test/pull/99", final_send["text"])
        self.assertIn("Opened draft PR", final_send["text"])
        self.assertIn("job-full", final_send["text"])
        self.assertTrue(all(item["disable_notification"] for item in transport.sent[:-1]))
        # No double final and no operations after finish.
        self.assertFalse(notifier.finish("pr_opened", summary="again", now=11))
        self.assertFalse(notifier.phase("agent_finished", now=12))
        self.assertFalse(notifier.text_event("late", now=13))
        self.assertFalse(notifier.tool_event("📖 read late.py", call_id="c3", now=14))
        self.assertEqual(sum(1 for item in transport.sent if not item["disable_notification"]), 1)

    def test_long_elapsed_uses_progressive_throttle(self) -> None:
        now = [0.0]
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="full",
            transport=transport,
            title="Throttle task",
            clock=lambda: now[0],
        )
        notifier.phase("queued", now=0)
        notifier.start_block("text", "t1", now=0)
        self.assertTrue(notifier.update_block("text", "t1", delta="a", now=0))
        self.assertEqual(len(transport.sent), 1)
        now[0] = 60.0
        self.assertTrue(notifier.update_block("text", "t1", delta="b", now=60.0))
        self.assertEqual(len(transport.edits), 1)
        # At 61s elapsed the interval is 2s, so an update 1s later is throttled.
        now[0] = 61.0
        self.assertFalse(notifier.update_block("text", "t1", delta="c", now=61.0))
        self.assertEqual(len(transport.edits), 1)
        now[0] = 62.0
        self.assertTrue(notifier.update_block("text", "t1", delta="d", now=62.0))
        self.assertEqual(len(transport.edits), 2)
        self.assertIn("abcd", transport.edits[-1]["text"])

    def test_one_active_block_at_a_time(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(mode="full", transport=transport, title="Blocks", clock=lambda: 0.0)
        notifier.start_block("text", "t1", now=0)
        notifier.update_block("text", "t1", delta="first", now=0)
        first_id = transport.sent[0]["id"]
        # Starting a reasoning block flushes/ends the previous text block first.
        notifier.start_block("reasoning", "r1", now=1)
        self.assertTrue(notifier.update_block("reasoning", "r1", delta="second", now=1))
        second = transport.sent[-1]
        self.assertNotEqual(second["id"], first_id)
        self.assertEqual(second["parse_mode"], "HTML")
        # The preempted text block can still end; it updates its original message.
        self.assertTrue(notifier.end_block("text", "t1", text="first final", now=2))
        self.assertEqual(transport.edits[-1]["message_id"], first_id)
        self.assertEqual(transport.edits[-1]["text"], "first final")
        # Updates for the explicitly ended text block are ignored (dedup).
        self.assertFalse(notifier.update_block("text", "t1", delta="late", now=3))
        self.assertFalse(notifier.end_block("text", "t1", text="late", now=3))
        self.assertTrue(notifier.end_block("reasoning", "r1", text="second final", now=3))
        self.assertFalse(notifier.update_block("reasoning", "r1", delta="late", now=4))

    def test_compact_mode_streams_text_only_and_silent_heartbeat(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="compact",
            transport=transport,
            job_id="compact-1",
            title="Compact task",
            clock=lambda: 0.0,
            heartbeat_seconds=45,
        )
        notifier.phase("queued", now=0)
        self.assertEqual(transport.texts, [])
        self.assertFalse(notifier.start_block("reasoning", "r1", now=0))
        self.assertFalse(notifier.update_block("reasoning", "r1", delta="secret thinking", now=1))
        self.assertFalse(notifier.end_block("reasoning", "r1", text="secret thinking", now=2))
        self.assertFalse(notifier.tool_event("📖 read a.py", action="tool: read a.py", call_id="c1", now=2))
        self.assertEqual(transport.texts, [])
        self.assertEqual(notifier.state.last_action, "tool: read a.py")

        notifier.start_block("text", "t1", now=3)
        self.assertTrue(notifier.update_block("text", "t1", delta="Hel", now=3))
        self.assertEqual(len(transport.sent), 1)
        self.assertTrue(transport.sent[0]["disable_notification"])
        self.assertEqual(transport.sent[0]["parse_mode"], None)
        self.assertTrue(notifier.update_block("text", "t1", delta="lo", now=4.2))
        self.assertEqual(transport.edits[-1]["text"], "Hello")
        self.assertTrue(notifier.end_block("text", "t1", text="Hello!", now=4.3))
        self.assertEqual(transport.edits[-1]["text"], "Hello!")

        # Silent heartbeat after heartbeat_seconds of silence (not while a block is active).
        self.assertFalse(notifier.tick(now=10))
        self.assertFalse(notifier.tick(now=46))
        self.assertTrue(notifier.tick(now=50))
        heartbeat = transport.sent[-1]
        self.assertIn("⏳ still working…", heartbeat["text"])
        self.assertTrue(heartbeat["disable_notification"])
        self.assertFalse(notifier.tick(now=51))

        self.assertTrue(notifier.finish(
            "pr_opened",
            summary="Opened draft PR",
            url="https://example.test/pull/99",
            now=60,
        ))
        final = transport.sent[-1]
        self.assertFalse(final["disable_notification"])
        self.assertIn("Draft PR opened", final["text"])
        self.assertIn("https://example.test/pull/99", final["text"])
        self.assertIn("compact-1", final["text"])
        all_text = transport.join_all
        self.assertNotIn("secret thinking", all_text)
        self.assertNotIn("📖 read a.py", all_text)
        self.assertEqual(sum(1 for item in transport.sent if not item["disable_notification"]), 1)

    def test_slim_mode_sends_only_one_notifying_final_with_answer(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="slim",
            transport=transport,
            job_id="slim-1",
            title="Slim task",
            clock=lambda: 0.0,
        )
        notifier.phase("queued", now=0)
        notifier.start_block("reasoning", "r1", now=1)
        notifier.update_block("reasoning", "r1", delta="private thinking", now=1)
        notifier.end_block("reasoning", "r1", text="private thinking", now=2)
        notifier.tool_event("📖 read a.py", action="tool: read a.py", call_id="c1", now=3)
        notifier.start_block("text", "t1", now=4)
        notifier.update_block("text", "t1", delta="Final answer text", now=4)
        notifier.end_block("text", "t1", text="Final answer text", now=5)
        self.assertEqual(transport.texts, [])

        self.assertTrue(notifier.finish(
            "pr_opened",
            summary="Opened draft PR",
            url="https://example.test/pull/99",
            now=10,
        ))
        self.assertEqual(len(transport.sent), 1)
        self.assertEqual(transport.edits, [])
        final = transport.sent[0]
        self.assertFalse(final["disable_notification"])
        self.assertIn("Final answer text", final["text"])
        self.assertIn("Opened draft PR", final["text"])
        self.assertIn("https://example.test/pull/99", final["text"])
        self.assertIn("slim-1", final["text"])
        self.assertNotIn("private thinking", final["text"])
        self.assertNotIn("read a.py", final["text"])
        self.assertFalse(notifier.finish("pr_opened", summary="again", now=11))
        self.assertEqual(len(transport.sent), 1)

    def test_off_mode_and_missing_transport_send_nothing(self) -> None:
        transport = RecordingTransport()
        off = JobNotifier(mode="off", transport=transport, title="Task", clock=lambda: 0.0)
        self.assertFalse(off.phase("queued", now=0))
        self.assertFalse(off.start_block("reasoning", "r", now=1))
        self.assertFalse(off.update_block("reasoning", "r", delta="x", now=1))
        self.assertFalse(off.end_block("reasoning", "r", text="x", now=2))
        self.assertFalse(off.tool_event("📖 read AGENTS.md", call_id="c1", now=1))
        self.assertFalse(off.start_block("text", "t", now=1))
        self.assertFalse(off.update_block("text", "t", delta="hello", now=2))
        self.assertFalse(off.end_block("text", "t", text="hello", now=2))
        self.assertFalse(off.tick(now=100))
        self.assertFalse(off.finish("pr_opened", url="https://example.test/pull/1", now=5))
        self.assertEqual(transport.texts, [])

        disabled = JobNotifier(mode="full", transport=None, title="Task", clock=lambda: 0.0)
        self.assertFalse(disabled.phase("queued", now=0))
        self.assertFalse(disabled.start_block("reasoning", "r", now=0))
        self.assertFalse(disabled.update_block("reasoning", "r", delta="x", now=1))
        self.assertFalse(disabled.end_block("reasoning", "r", text="x", now=2))
        self.assertFalse(disabled.tool_event("📖 read AGENTS.md", now=1))
        self.assertFalse(disabled.text_event("hello", now=2))
        self.assertFalse(disabled.finish("failed", error="boom", now=3))
        self.assertEqual(disabled.state.phase, "failed")

    def test_text_event_convenience_sends_single_silent_block(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(mode="full", transport=transport, title="Task", clock=lambda: 0.0)
        self.assertTrue(notifier.text_event("Checking things", action="text: Checking things", now=0))
        self.assertEqual(len(transport.sent), 1)
        self.assertTrue(transport.sent[0]["disable_notification"])
        self.assertIsNone(transport.sent[0]["parse_mode"])
        self.assertEqual(transport.sent[0]["text"], "Checking things")
        self.assertEqual(notifier.final_text, "Checking things")

    def test_failed_send_and_edit_calls_are_throttled(self) -> None:
        class SendFailTransport:
            def __init__(self) -> None:
                self.sends = 0

            def send_message(self, text: str, *, disable_notification: bool = False, parse_mode=None) -> int | None:
                self.sends += 1
                return None

            def edit_message(self, message_id: int, text: str, *, parse_mode=None) -> bool:
                raise AssertionError("edit_message must not be called")

        transport = SendFailTransport()
        notifier = JobNotifier(mode="full", transport=transport, title="Send fail", clock=lambda: 0.0)
        notifier.phase("queued", now=0)
        notifier.start_block("text", "t1", now=0)
        self.assertFalse(notifier.update_block("text", "t1", delta="a", now=0))
        self.assertEqual(transport.sends, 1)
        for moment in (0.1, 0.2, 0.3, 0.4, 0.5):
            self.assertFalse(notifier.update_block("text", "t1", delta="x", now=moment))
        self.assertEqual(transport.sends, 1)
        self.assertFalse(notifier.update_block("text", "t1", delta="y", now=1.1))
        self.assertEqual(transport.sends, 2)

        class EditFailTransport:
            def __init__(self) -> None:
                self.sends = 0
                self.edits = 0

            def send_message(self, text: str, *, disable_notification: bool = False, parse_mode=None) -> int | None:
                self.sends += 1
                return 100

            def edit_message(self, message_id: int, text: str, *, parse_mode=None) -> bool:
                self.edits += 1
                return False

        edit_transport = EditFailTransport()
        edit_notifier = JobNotifier(
            mode="full", transport=edit_transport, title="Edit fail", clock=lambda: 0.0,
        )
        edit_notifier.phase("queued", now=0)
        edit_notifier.start_block("text", "t1", now=0)
        self.assertTrue(edit_notifier.update_block("text", "t1", delta="a", now=0))
        self.assertEqual(edit_transport.edits, 0)
        self.assertFalse(edit_notifier.update_block("text", "t1", delta="b", now=1.1))
        self.assertEqual(edit_transport.edits, 1)
        for moment in (1.2, 1.3, 1.4):
            self.assertFalse(edit_notifier.update_block("text", "t1", delta="c", now=moment))
        self.assertEqual(edit_transport.edits, 1)
        self.assertFalse(edit_notifier.update_block("text", "t1", delta="d", now=2.2))
        self.assertEqual(edit_transport.edits, 2)

    def test_tool_event_pause_preserves_later_text_end_and_final_answer(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(mode="full", transport=transport, title="Paused", clock=lambda: 0.0)
        notifier.start_block("text", "t1", now=0)
        self.assertTrue(notifier.update_block("text", "t1", delta="Part", now=0))
        text_message = transport.sent[0]
        self.assertEqual(text_message["text"], "Part")
        self.assertTrue(notifier.tool_event("📖 read a.py", call_id="c1", now=0.5))
        # A late end for the preempted text block still updates its message and
        # the final answer instead of being dropped.
        self.assertTrue(notifier.end_block("text", "t1", text="Part final", now=1.0))
        self.assertEqual(notifier.final_text, "Part final")
        self.assertEqual(transport.edits[-1]["message_id"], text_message["id"])
        self.assertEqual(transport.edits[-1]["text"], "Part final")
        self.assertEqual(sum(1 for item in transport.sent if item["text"] == "Part"), 1)

    def test_updates_after_finish_are_ignored_without_crashing(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(mode="full", transport=transport, title="Finished", clock=lambda: 0.0)
        notifier.start_block("text", "t1", now=0)
        notifier.update_block("text", "t1", delta="done", now=0)
        self.assertTrue(notifier.finish("noop", now=1))
        count = len(transport.texts)
        self.assertFalse(notifier.update_block("text", None, delta="late", now=2))
        self.assertFalse(notifier.update_block("text", "t1", delta="late", now=2))
        self.assertFalse(notifier.start_block("text", "t2", now=2))
        self.assertFalse(notifier.end_block("text", "t2", text="late", now=2))
        self.assertFalse(notifier.end_block("text", None, text="late", now=2))
        self.assertFalse(notifier.tool_event("📖 read a.py", call_id="c1", now=2))
        self.assertFalse(notifier.tick(now=100))
        self.assertEqual(len(transport.texts), count)

    def test_tick_updates_elapsed_in_all_modes(self) -> None:
        for mode in ("full", "compact", "slim", "off"):
            notifier = JobNotifier(
                mode=mode, transport=RecordingTransport(), title="Elapsed", clock=lambda: 0.0,
            )
            notifier.phase("queued", now=0)
            notifier.tick(now=12)
            self.assertAlmostEqual(notifier.state.elapsed_seconds, 12.0)
            notifier.tick(now=25)
            self.assertAlmostEqual(notifier.state.elapsed_seconds, 25.0)

    def test_transport_errors_warn_safely_without_secrets(self) -> None:
        warnings: list[str] = []

        class BrokenTransport:
            def __init__(self) -> None:
                self.sends = 0
                self.edits = 0

            def send_message(self, text: str, *, disable_notification: bool = False, parse_mode=None) -> int | None:
                self.sends += 1
                if self.sends == 1:
                    return 100
                raise RuntimeError("network failed token=SECRET_TOKEN_VALUE")

            def edit_message(self, message_id: int, text: str, *, parse_mode=None) -> bool:
                self.edits += 1
                raise RuntimeError("edit failed token=SECRET_TOKEN_VALUE")

        transport = BrokenTransport()
        notifier = JobNotifier(
            mode="full",
            transport=transport,
            title="Broken task",
            clock=lambda: 0.0,
            secrets=("SECRET_TOKEN_VALUE",),
            warn=warnings.append,
        )
        notifier.start_block("text", "t1", now=0)
        self.assertTrue(notifier.update_block("text", "t1", delta="hello", now=0))
        self.assertFalse(notifier.update_block("text", "t1", delta=" world", now=2))
        self.assertFalse(notifier.finish("failed", error="boom token=SECRET_TOKEN_VALUE", now=5))
        self.assertGreaterEqual(transport.sends, 2)
        self.assertGreaterEqual(transport.edits, 1)
        joined = "\n".join(warnings)
        self.assertIn("telegram send failed", joined)
        self.assertIn("telegram edit failed", joined)
        for warning in warnings:
            self.assertNotIn("SECRET_TOKEN_VALUE", warning)

    def test_messages_never_exceed_limit_including_long_reasoning_and_text(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="full",
            transport=transport,
            title="Long",
            clock=lambda: 0.0,
        )
        notifier.start_block("reasoning", "r1", now=0)
        notifier.update_block("reasoning", "r1", delta="HEAD " + ("r" * 9000) + " TAIL", now=0)
        notifier.end_block("reasoning", "r1", now=1)
        notifier.start_block("text", "t1", now=2)
        notifier.update_block("text", "t1", delta="t" * 9000, now=2)
        notifier.end_block("text", "t1", now=3)
        for index in range(400):
            notifier.tool_event(f"📖 read file{index}.py", call_id=f"c{index}", now=4 + index)
        notifier.finish("failed", error="e" * 9000, log_lines=["l" * 900], now=500)
        self.assertTrue(transport.texts)
        for text in transport.texts:
            self.assertLessEqual(len(text), 4096, text[:60])
        reasoning_texts = [
            item["text"] for item in transport.sent if item.get("parse_mode") == "HTML"
        ]
        self.assertTrue(reasoning_texts)
        self.assertTrue(reasoning_texts[0].startswith("<blockquote expandable>"))
        self.assertTrue(reasoning_texts[0].endswith("</blockquote>"))
        self.assertEqual(sum(1 for item in transport.sent if not item["disable_notification"]), 1)

    def test_small_max_length_truncates_safely(self) -> None:
        transport = RecordingTransport()
        notifier = JobNotifier(
            mode="full",
            transport=transport,
            title="Long",
            clock=lambda: 0.0,
            max_length=120,
        )
        notifier.start_block("reasoning", "r1", now=0)
        notifier.update_block("reasoning", "r1", delta="r" * 400, now=0)
        notifier.end_block("reasoning", "r1", now=1)
        notifier.start_block("text", "t1", now=2)
        notifier.update_block("text", "t1", delta="t" * 400, now=2)
        notifier.finish("failed", error="e" * 400, log_lines=["l" * 400], now=3)
        self.assertTrue(all(len(text) <= 120 for text in transport.texts))

    def test_serialized_operation_queue_is_fifo_and_non_overlapping(self) -> None:
        queue = SerializedOperationQueue()
        lock = threading.Lock()
        active = 0
        max_active = 0
        results: list[int] = []

        def make_op(index: int):
            def operation() -> int:
                nonlocal active, max_active
                with lock:
                    active += 1
                    max_active = max(max_active, active)
                time.sleep(0.001)
                with lock:
                    results.append(index)
                    active -= 1
                return index
            return operation

        threads = [
            threading.Thread(target=lambda i=i: queue.run(make_op(i)))
            for i in range(12)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(max_active, 1)
        self.assertEqual(sorted(results), list(range(12)))


class ConfigAndCliTests(unittest.TestCase):
    def make_config(self, root: Path, telegram: dict | None = None, opencode: dict | None = None) -> None:
        cfg = {
            "version": 1,
            "project": {"name": "Demo", "slug": "demo"},
            "upstream": {"repo": "example/autopilot", "ref": "main"},
            "launchd": {"label_prefix": "com.demo"},
            "agent": {"model": "provider/model"},
        }
        if telegram is not None:
            cfg["telegram"] = telegram
        if opencode is not None:
            cfg["opencode"] = opencode
        (root / "autopilot.config.json").write_text(json.dumps(cfg), encoding="utf-8")

    def test_config_defaults_and_telegram_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_config(root)
            cfg = load_config(root)
            self.assertEqual(cfg["telegram"]["notifications"], "full")
            self.assertEqual(cfg["telegram"]["heartbeat_seconds"], 45)
            self.assertNotIn("verbose_update_seconds", cfg["telegram"])
            self.assertEqual(cfg["telegram"]["token_file"], "~/.config/opencode/telegram-bot-token")
            self.assertEqual(cfg["telegram"]["chat_id_file"], "~/.config/opencode/telegram-user-id")
            self.assertEqual(cfg["opencode"]["transport"], "auto")
            self.assertEqual(cfg["opencode"]["username"], "opencode")

            self.make_config(root, {
                "notifications": "loud",
                "heartbeat_seconds": 0,
                "token_file": "",
                "chat_id_file": "   ",
            })
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            message = str(ctx.exception)
            self.assertIn("telegram.notifications", message)
            self.assertIn("telegram.heartbeat_seconds", message)
            self.assertIn("telegram.token_file", message)
            self.assertIn("telegram.chat_id_file", message)
            self.assertIn("full, compact, slim, off", message)

    def test_config_rejects_legacy_modes_and_accepts_new_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for legacy in ("messages", "quiet", "progress", "verbose"):
                self.make_config(root, {"notifications": legacy})
                with self.assertRaises(ConfigError) as ctx:
                    load_config(root)
                self.assertIn("telegram.notifications", str(ctx.exception))
            for mode in NOTIFY_MODES:
                self.make_config(root, {"notifications": mode})
                cfg = load_config(root)
                self.assertEqual(cfg["telegram"]["notifications"], mode)

    def test_opencode_config_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_config(root, opencode={"transport": "bogus", "username": "", "url": 123})
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            message = str(ctx.exception)
            self.assertIn("opencode.transport", message)
            self.assertIn("opencode.username", message)
            self.assertIn("opencode.url", message)
            for transport in ("auto", "server", "cli"):
                self.make_config(root, opencode={"transport": transport, "url": "http://127.0.0.1:49374"})
                self.assertEqual(load_config(root)["opencode"]["transport"], transport)

    def test_config_accepts_full_notifications_and_env_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_config(root, {"notifications": "compact"})
            cfg = load_config(root)
            self.assertEqual(cfg["telegram"]["notifications"], "compact")
            (root / "VERSION").write_text("0.0.0\n", encoding="utf-8")
            variables = template_variables(cfg, root)
            self.assertEqual(variables["TELEGRAM_NOTIFICATIONS"], "compact")
            self.make_config(root)
            cfg = load_config(root)
            variables = template_variables(cfg, root)
            self.assertEqual(variables["TELEGRAM_NOTIFICATIONS"], "full")

    def test_runner_notify_env_override_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_config(root, {"notifications": "full"})
            self.assertEqual(LocalRunner(root).notify_mode, "full")
            with mock.patch.dict(os.environ, {"AUTOPILOT_NOTIFY": "slim"}, clear=False):
                self.assertEqual(LocalRunner(root).notify_mode, "slim")
            with mock.patch.dict(os.environ, {"AUTOPILOT_NOTIFY": "messages"}, clear=False):
                with self.assertRaises(RunnerError):
                    LocalRunner(root)
            with mock.patch.dict(os.environ, {"AUTOPILOT_NOTIFY": ""}, clear=False):
                self.assertEqual(LocalRunner(root, notify="compact").notify_mode, "compact")

    def test_cli_notify_parsing(self) -> None:
        parser = build_parser()
        for mode in ("full", "compact", "slim", "off"):
            args = parser.parse_args(["--repo", ".", "worktree", "--notify", mode, "Do the task"])
            self.assertEqual(args.command, "worktree")
            self.assertEqual(args.notify, mode)
            self.assertEqual(args.instructions, "Do the task")
            dispatch_args = parser.parse_args(["--repo", ".", "dispatch", "--notify", mode, "Do the task"])
            self.assertEqual(dispatch_args.command, "dispatch")
            self.assertEqual(dispatch_args.notify, mode)
        default_args = parser.parse_args(["--repo", ".", "worktree", "Do the task"])
        self.assertIsNone(default_args.notify)
        for legacy in ("messages", "quiet", "progress", "verbose"):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    parser.parse_args(["--repo", ".", "worktree", "--notify", legacy, "Do the task"])
                with self.assertRaises(SystemExit):
                    parser.parse_args(["--repo", ".", "dispatch", "--notify", legacy, "Do the task"])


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
            "AUTOPILOT_OPENCODE_TRANSPORT": "cli",
            "AUTOPILOT_TELEGRAM_BOT_TOKEN": "",
            "AUTOPILOT_TELEGRAM_CHAT_ID": "",
            "TELEGRAM_BOT_TOKEN": "",
            "TELEGRAM_ALLOWED_USER_ID": "",
            **extra,
        }

    def test_default_full_mode_streams_silently_and_notifies_final(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        self.assertEqual(runner.notify_mode, "full")
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        all_text = transport.join_all
        self.assertIn("Inspecting widget files", all_text)
        self.assertIn("📖 read path/widget.py", all_text)
        self.assertIn("🖥 shell: pytest -k token=[redacted]", all_text)
        self.assertIn("✏️ edit path/widget.py (+2 -1)", all_text)
        final = transport.sent[-1]
        self.assertIn("Draft PR opened", final["text"])
        self.assertIn("https://example.test/pull/99", final["text"])
        self.assertFalse(final["disable_notification"])
        self.assertTrue(all(item["disable_notification"] for item in transport.sent[:-1]))
        self.assertEqual(sum(1 for item in transport.sent if not item["disable_notification"]), 1)
        for secret in (
            "SECRET_REASONING_CHAIN_OF_THOUGHT",
            "SECRET_CMD_TOKEN",
            "SECRET_FILE_CONTENT_OUTPUT",
            "SECRET_TOOL_OUTPUT",
            "SECRET_DIFF_LINE",
            "/very/secret/path",
        ):
            self.assertNotIn(secret, all_text)
        self.assertEqual(outcome.branch is not None, True)
        self.assertFalse(Path(outcome.worktree).exists())

    def test_compact_mode_sends_text_blocks_and_final_only(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="compact")
        self.assertEqual(outcome.status, "changed")
        final = transport.sent[-1]
        self.assertFalse(final["disable_notification"])
        self.assertIn("Draft PR opened", final["text"])
        self.assertIn("https://example.test/pull/99", final["text"])
        self.assertTrue(all(item["disable_notification"] for item in transport.sent[:-1]))
        all_text = transport.join_all
        self.assertIn("Inspecting widget files", all_text)
        for hidden in (
            "SECRET_REASONING_CHAIN_OF_THOUGHT",
            "📖 read path/widget.py",
            "🖥 shell: pytest",
            "✏️ edit path/widget.py",
            "SECRET_CMD_TOKEN",
        ):
            self.assertNotIn(hidden, all_text)

    def test_slim_mode_sends_only_final_message(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="slim")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(len(transport.sent), 1)
        self.assertEqual(transport.edits, [])
        final = transport.sent[0]
        self.assertFalse(final["disable_notification"])
        self.assertIn("Draft PR opened", final["text"])
        self.assertIn("https://example.test/pull/99", final["text"])
        self.assertIn("Inspecting widget files", final["text"])
        self.assertNotIn("📖 read path/widget.py", final["text"])
        self.assertNotIn("SECRET_REASONING_CHAIN_OF_THOUGHT", final["text"])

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
            outcome = runner.worktree("Failing task")
        self.assertEqual(outcome.status, "failed")
        final = transport.sent[-1]
        self.assertFalse(final["disable_notification"])
        self.assertEqual(sum(1 for item in transport.sent if not item["disable_notification"]), 1)
        self.assertIn("Failed", final["text"])
        self.assertIn("failed with exit code 3", final["text"])
        self.assertIn("Log tail:", final["text"])
        self.assertIn("simulated agent failure", final["text"])
        all_text = transport.join_all
        self.assertNotIn("123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345", all_text)
        self.assertNotIn("SECRET_REASONING_CHAIN_OF_THOUGHT", all_text)
        self.assertNotIn("SECRET_CMD_TOKEN", all_text)

    def test_missing_credentials_skip_notifications_without_network(self) -> None:
        runner = self.make_runner()
        stdout = io.StringIO()
        with mock.patch.dict(os.environ, self.env(), clear=False), \
                mock.patch("autopilot_lane.notifications.urllib.request.urlopen", side_effect=AssertionError("network")), \
                contextlib.redirect_stdout(stdout):
            outcome = runner.worktree("Implement widget tests")
        self.assertEqual(outcome.status, "changed")
        self.assertIn("telegram notifications skipped", stdout.getvalue())

    def test_compact_idle_heartbeat_is_silent_while_agent_runs(self) -> None:
        transport = RecordingTransport()
        runner = self.make_runner(telegram_transport=transport)
        runner.heartbeat_seconds = 0.05
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="slow"), clear=False):
            outcome = runner.worktree("Slow task", notify="compact")
        self.assertEqual(outcome.status, "changed")
        self.assertTrue(
            any("⏳ still working…" in item["text"] for item in transport.sent),
            transport.sent,
        )
        self.assertTrue(all(item["disable_notification"] for item in transport.sent[:-1]))
        self.assertFalse(transport.sent[-1]["disable_notification"])

    def test_detached_job_persists_notify_phase_events_session_and_report(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", detach=True, notify="compact")
            self.assertEqual(outcome.status, "detached")
            job_id = outcome.job_id
            deadline = time.time() + 30
            data = runner.job_status(job_id)
            while data.get("status") in ("queued", "running") and time.time() < deadline:
                time.sleep(0.1)
                data = runner.job_status(job_id)
        self.assertEqual(data.get("status"), "changed")
        self.assertEqual(data.get("url"), "https://example.test/pull/99")
        self.assertEqual(data.get("notify"), "compact")
        self.assertEqual(data.get("phase"), "pr_opened")
        self.assertEqual(data.get("session_id"), "s")
        self.assertIsInstance(data.get("elapsed_seconds"), (int, float))
        self.assertGreaterEqual(data.get("elapsed_seconds", -1), 0)
        report_path = Path(data["report"])
        self.assertTrue(report_path.is_file())
        self.assertEqual(report_path.parent, runner.job_dir)
        report = report_path.read_text(encoding="utf-8")
        self.assertIn(f"# Autopilot job {job_id}", report)
        self.assertIn("**Session:** s", report)
        self.assertIn("📖 read path/widget.py", report)
        self.assertIn("## Phase timeline", report)
        self.assertIn("agent_running", report)
        self.assertIn("https://example.test/pull/99", report)
        self.assertIn("tests/test_widget_extra.py", report)
        self.assertIn("pytest -k token=[redacted]", report)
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
        self.assertEqual(data.get("last_action"), "tool: edit widget.py")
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
        self.assertIn("notify: compact", job_output)
        self.assertIn("elapsed:", job_output)
        self.assertIn("last action: tool: edit widget.py", job_output)
        self.assertIn("session: s", job_output)
        self.assertIn(f"report: {report_path}", job_output)

    def test_detached_failed_job_records_failed_phase_report(self) -> None:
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
        self.assertTrue(Path(data["report"]).is_file())
        events = [
            json.loads(line)
            for line in Path(data["events_file"]).read_text(encoding="utf-8").splitlines()
        ]
        self.assertIn("failed", [event["phase"] for event in events])


if __name__ == "__main__":
    unittest.main()
