import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from autopilot_lane.config import (
    ConfigError,
    DEFAULT_TELEGRAM_BOT_REF,
    DEFAULT_TELEGRAM_BOT_REPO,
    load_config,
    template_variables,
)
from autopilot_lane.job_events import (
    DEFAULT_NOTIFY_MODE,
    EVENT_LINE_MAX_BYTES,
    JOURNAL_SCHEMA,
    MAX_TEXT_CHARS,
    NOTIFY_MODES,
    TEXT_EVENT_MAX_LENGTH,
    TOOL_LINE_MAX,
    AgentOutputParser,
    JobJournal,
    NotifyConfigError,
    format_elapsed,
    format_tool_info,
    normalize_notify_mode,
    phase_label,
    read_events,
    safe_log_tail,
    safe_tool_action,
    sanitize_text,
    short_title,
)
from autopilot_lane.local_runner import LocalRunner, RunnerError, build_parser, main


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

    def test_notify_modes_validation(self) -> None:
        self.assertEqual(NOTIFY_MODES, ("full", "compact", "slim", "off"))
        self.assertEqual(DEFAULT_NOTIFY_MODE, "full")
        self.assertEqual(normalize_notify_mode(None), "full")
        self.assertEqual(normalize_notify_mode("FULL"), "full")
        self.assertEqual(normalize_notify_mode("compact"), "compact")
        self.assertEqual(normalize_notify_mode("SLIM"), "slim")
        self.assertEqual(normalize_notify_mode("OFF"), "off")
        for legacy in ("messages", "quiet", "progress", "verbose"):
            with self.assertRaises(NotifyConfigError):
                normalize_notify_mode(legacy)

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

    def test_parser_redacts_custom_secrets_in_tool_lines_and_actions(self) -> None:
        parser = AgentOutputParser(secrets=("CUSTOM_SECRET",))
        event = parser.feed(json.dumps({
            "type": "tool_use",
            "part": {
                "type": "tool",
                "tool": "read",
                "state": {"input": {"filePath": "/x/CUSTOM_SECRET/widget.py"}},
            },
        }))
        self.assertIsNotNone(event)
        self.assertNotIn("CUSTOM_SECRET", event["line"])
        self.assertNotIn("CUSTOM_SECRET", event["action"])
        self.assertIn("[redacted]", event["line"])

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


class JobJournalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / ".autopilot" / "jobs" / "20261223-120000-task.events.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_appends_sanitized_schema_envelope_and_resumes_seq(self) -> None:
        journal = JobJournal(
            "20261223-120000-task",
            self.path,
            secrets=("SERVER_PW_VALUE",),
            clock=lambda: 1700000000.5,
            now=lambda: "2026-12-23T12:00:00.500Z",
        )
        journal.phase("queued", status="queued", elapsed_seconds=0.0, detail="background job queued")
        events = journal.block_delta(
            "text", "text-1", "hello token=secret SERVER_PW_VALUE",
            session_id="ses_1",
        )
        self.assertEqual(events[0]["schema"], JOURNAL_SCHEMA)
        self.assertEqual(events[0]["seq"], 2)
        self.assertEqual(events[0]["id"], "20261223-120000-task:2")
        self.assertEqual(events[0]["job_id"], "20261223-120000-task")
        self.assertEqual(events[0]["time"], "2026-12-23T12:00:00.500Z")
        self.assertEqual(events[0]["ts"], 1700000000.5)
        self.assertEqual(events[0]["kind"], "block_delta")
        self.assertEqual(events[0]["session_id"], "ses_1")
        self.assertEqual(events[0]["data"]["session_id"], "ses_1")
        self.assertIn("[redacted]", events[0]["data"]["delta"])
        self.assertNotIn("SERVER_PW_VALUE", self.path.read_text(encoding="utf-8"))

        lines = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines[0]["phase"], "queued")
        self.assertEqual(lines[0]["kind"], "phase")
        self.assertEqual(lines[0]["data"]["phase"], "queued")
        self.assertEqual(lines[0]["seq"], 1)

        # A second writer (detached child) resumes after the last complete line.
        resumed = JobJournal(
            "20261223-120000-task",
            self.path,
            secrets=("SERVER_PW_VALUE",),
        )
        events = resumed.final(
            status="changed",
            phase="pr_opened",
            elapsed_seconds=12.5,
            summary="Added widget and tests.",
            answer="Final answer",
            url="https://example.test/pull/99",
            log_lines=["line1 token=SECRET_VALUE", "line2", "line1 token=SECRET_VALUE", "line3", "line4"],
            branch="local/x",
            report="/tmp/report.md",
        )
        self.assertEqual(events[0]["seq"], 3)
        final_event = events[0]
        self.assertEqual(final_event["kind"], "final")
        self.assertEqual(final_event["data"]["status"], "changed")
        self.assertEqual(final_event["data"]["answer"], "Final answer")
        self.assertEqual(len(final_event["data"]["log_lines"]), 3)
        self.assertNotIn("SECRET_VALUE", json.dumps(final_event))
        self.assertEqual(len(final_event["data"]["log_lines"]), 3)

        read_back = read_events(self.path)
        self.assertEqual([event["seq"] for event in read_back], [1, 2, 3])

    def test_torn_corrupt_lines_and_long_deltas_are_safe(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"schema": 1, "seq": 5, "kind": "phase", "phase": "queued"}) + "\n"
            + "not json\n"
            + '{"schema": 1, "seq": 6, "kind": "phase"'  # torn line, no newline
            ,
            encoding="utf-8",
        )
        journal = JobJournal("20261223-120000-task", self.path)
        self.assertEqual(journal.seq, 5)
        events = journal.block_delta(
            "text", "t", "a" * 10000, session_id="ses_1"
        )
        self.assertGreaterEqual(len(events), 3)
        self.assertEqual([event["seq"] for event in events], [6, 7, 8])
        self.assertEqual("".join(event["data"]["delta"] for event in events), "a" * 10000)
        for event in events:
            raw = json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n"
            self.assertLessEqual(len(raw), EVENT_LINE_MAX_BYTES)

    def test_torn_tail_is_repaired_before_append_and_no_seq_collision(self) -> None:
        journal = JobJournal("job-torn", self.path)
        journal.phase("queued", status="queued", elapsed_seconds=0.0)
        # Simulate a crashed writer that left a partial second line.
        with self.path.open("ab") as handle:
            handle.write(b'{"schema": 1, "seq": 2, "kind": "phase"')
        resumed = JobJournal("job-torn", self.path)
        events = resumed.phase("agent_running", status="running", elapsed_seconds=1.0)
        self.assertEqual(events[0]["seq"], 2)
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual([json.loads(line)["seq"] for line in lines], [1, 2])

        # A stale cached writer that did not see another writer's event
        # reconciles on disk before assigning its next seq.
        writer_a = JobJournal("job-concurrent", self.root / "concurrent.events.jsonl")
        writer_b = JobJournal("job-concurrent", self.root / "concurrent.events.jsonl")
        writer_a.phase("queued", status="queued", elapsed_seconds=0.0)
        writer_b.phase("agent_running", status="running", elapsed_seconds=1.0)
        final_events = writer_a.final(
            status="changed", phase="pr_opened", elapsed_seconds=2.0
        )
        self.assertEqual(final_events[0]["seq"], 3)
        records = read_events(self.root / "concurrent.events.jsonl")
        self.assertEqual([record["seq"] for record in records], [1, 2, 3])
        self.assertEqual(len({record["id"] for record in records}), 3)

    def test_subagent_tool_and_error_events_are_bounded(self) -> None:
        journal = JobJournal("job-1", self.path)
        start = journal.subagent_start(
            subagent_id="ses_child",
            parent_session_id="ses_root",
            root_session_id="ses_root",
            description="Review the diff",
            agent="autopilot-reviewer",
            model="opencode-go/deepseek-v4.1-flash",
            depth=1,
        )
        self.assertEqual(start[0]["kind"], "subagent_start")
        self.assertEqual(start[0]["subagent_id"], "ses_child")
        tool = journal.tool(
            call_id="call_1",
            line="📖 read " + "x" * 500,
            action="tool: read x.py",
            state="completed",
            session_id="ses_child",
            subagent_id="ses_child",
        )
        self.assertLessEqual(len(tool[0]["data"]["line"]), TOOL_LINE_MAX)
        error = journal.error("boom token=SECRET", session_id="ses_child", subagent_id="ses_child")
        self.assertNotIn("SECRET", json.dumps(error))
        end = journal.subagent_end(
            subagent_id="ses_child",
            status="error",
            error="boom",
            elapsed_seconds=3.2,
        )
        self.assertEqual(end[0]["data"]["status"], "error")
        self.assertEqual(end[0]["data"]["elapsed_seconds"], 3.2)

    def test_final_answer_and_text_are_capped(self) -> None:
        journal = JobJournal("job-2", self.path, secrets=("SECRET_TOKEN",))
        events = journal.final(
            status="changed",
            phase="pr_opened",
            elapsed_seconds=1,
            answer="v" * 7000 + " SECRET_TOKEN",
            summary="s" * 2000,
            error="e" * 2000,
        )
        data = events[0]["data"]
        self.assertLessEqual(len(data["answer"]), MAX_TEXT_CHARS)
        self.assertTrue(data["answer"].endswith("…"))
        self.assertLessEqual(len(data["summary"]), 600)
        self.assertLessEqual(len(data["error"]), 400)
        self.assertNotIn("SECRET_TOKEN", json.dumps(events))

    def test_error_event_is_capped_at_400_and_final_event_is_findable(self) -> None:
        journal = JobJournal("job-err", self.path)
        events = journal.error("e" * 1000 + " token=SECRET")
        self.assertLessEqual(len(events[0]["data"]["message"]), 400)
        self.assertNotIn("SECRET", json.dumps(events))
        self.assertIsNone(journal.final_event())
        final = journal.final(status="failed", phase="failed", elapsed_seconds=1.0, error="x")
        self.assertEqual(journal.final_event()["seq"], final[0]["seq"])

    def test_append_legacy_supports_phase_and_kind_payloads(self) -> None:
        journal = JobJournal("job-3", self.path)
        events = journal.append_legacy({"phase": "queued", "status": "queued", "elapsed_seconds": 0.0})
        self.assertEqual(events[0]["kind"], "phase")
        events = journal.append_legacy({"kind": "error", "message": "oops"})
        self.assertEqual(events[0]["kind"], "error")
        self.assertEqual(events[0]["data"]["message"], "oops")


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
            self.assertNotIn("token_file", cfg["telegram"])
            self.assertNotIn("chat_id_file", cfg["telegram"])
            self.assertEqual(cfg["telegram"]["bot_repo"], DEFAULT_TELEGRAM_BOT_REPO)
            self.assertEqual(cfg["telegram"]["bot_ref"], DEFAULT_TELEGRAM_BOT_REF)
            self.assertEqual(cfg["telegram"]["job_catchup_minutes"], 60)
            self.assertTrue(cfg["telegram"]["merge_confirmation"])
            self.assertEqual(cfg["telegram"]["merge_timeout_minutes"], 25)
            self.assertEqual(cfg["telegram"]["merge_poll_seconds"], 15)
            self.assertEqual(cfg["opencode"]["transport"], "auto")

            # Legacy consumer keys are tolerated and ignored (not validated/exported).
            self.make_config(root, {"token_file": "", "chat_id_file": 5})
            cfg = load_config(root)
            self.assertNotIn("token_file", cfg["telegram"])
            self.assertNotIn("chat_id_file", cfg["telegram"])

            self.make_config(root, {
                "notifications": "loud",
                "heartbeat_seconds": 0,
                "bot_repo": "not a repo",
                "bot_ref": "bad ref",
                "job_catchup_minutes": -1,
                "merge_timeout_minutes": -1,
                "merge_poll_seconds": -1,
                "merge_confirmation": "yes",
            })
            with self.assertRaises(ConfigError) as ctx:
                load_config(root)
            message = str(ctx.exception)
            for key in (
                "telegram.notifications",
                "telegram.heartbeat_seconds",
                "telegram.bot_repo",
                "telegram.bot_ref",
                "telegram.job_catchup_minutes",
                "telegram.merge_timeout_minutes",
                "telegram.merge_poll_seconds",
                "telegram.merge_confirmation",
            ):
                self.assertIn(key, message)
            self.assertNotIn("token_file", message)
            self.assertNotIn("chat_id_file", message)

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
            self.make_config(root, {"notifications": "compact", "bot_ref": "v0.31.1-autopilot.2"})
            cfg = load_config(root)
            self.assertEqual(cfg["telegram"]["notifications"], "compact")
            (root / "VERSION").write_text("0.0.0\n", encoding="utf-8")
            variables = template_variables(cfg, root)
            self.assertEqual(variables["TELEGRAM_NOTIFICATIONS"], "compact")
            self.assertEqual(variables["TELEGRAM_BOT_REPO"], DEFAULT_TELEGRAM_BOT_REPO)
            self.assertEqual(variables["TELEGRAM_BOT_REF"], "v0.31.1-autopilot.2")
            self.assertEqual(variables["TELEGRAM_HEARTBEAT_SECONDS"], "45.0")
            self.assertEqual(variables["TELEGRAM_JOB_CATCHUP_MINUTES"], "60")
            self.assertEqual(variables["TELEGRAM_MERGE_CONFIRMATION"], "true")
            self.assertEqual(variables["TELEGRAM_MERGE_TIMEOUT_MINUTES"], "25")
            self.assertEqual(variables["TELEGRAM_MERGE_POLL_SECONDS"], "15")
            self.make_config(root)
            cfg = load_config(root)
            variables = template_variables(cfg, root)
            self.assertEqual(variables["TELEGRAM_NOTIFICATIONS"], "full")
            self.assertEqual(variables["TELEGRAM_BOT_REF"], DEFAULT_TELEGRAM_BOT_REF)

    def test_runner_notify_env_override_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_config(root, {"notifications": "full"})
            self.assertEqual(LocalRunner(root).notify_mode, "full")
            with mock.patch.dict(os.environ, {"AUTOPILOT_NOTIFY": "slim"}, clear=False):
                self.assertEqual(LocalRunner(root).notify_mode, "slim")
            with mock.patch.dict(os.environ, {"AUTOPILOT_NOTIFY_MODE": "compact"}, clear=False):
                self.assertEqual(LocalRunner(root).notify_mode, "compact")
            with mock.patch.dict(os.environ, {"AUTOPILOT_NOTIFY": "", "AUTOPILOT_NOTIFY_MODE": "compact"}, clear=False):
                self.assertEqual(LocalRunner(root).notify_mode, "compact")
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


class RunnerJournalIntegrationTests(unittest.TestCase):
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
            "AUTOPILOT_NOTIFY": "",
            "AUTOPILOT_NOTIFY_MODE": "",
            **extra,
        }

    def test_worktree_job_emits_journal_final_answer_and_never_calls_telegram(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network")), \
                contextlib.redirect_stdout(io.StringIO()):
            outcome = runner.worktree("Implement widget tests", job_id="cli-job-1", notify="full")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/99")
        job = runner.job_status("cli-job-1")
        self.assertEqual(job["schema"], JOURNAL_SCHEMA)
        self.assertEqual(job["repo"], str(self.repo.resolve()))
        self.assertEqual(job["notify"], "full")
        self.assertTrue(job["journal_final_written"])
        self.assertIsInstance(job["final_seq"], int)
        self.assertEqual(job["final_answer"], "Inspecting widget files")
        self.assertEqual(job["last_action"], "tool: edit widget.py")
        self.assertNotIn("notify_finalized", job)

        events_path = Path(job["events_file"])
        events = read_events(events_path)
        self.assertTrue(events)
        self.assertEqual([event["seq"] for event in events], list(range(1, len(events) + 1)))
        for event in events:
            self.assertEqual(event["schema"], JOURNAL_SCHEMA)
            self.assertEqual(event["job_id"], "cli-job-1")
            self.assertEqual(event["id"], f"cli-job-1:{event['seq']}")
            self.assertIn("kind", event)
            self.assertIn("data", event)
        kinds = [event["kind"] for event in events]
        self.assertIn("phase", kinds)
        self.assertIn("step", kinds)
        self.assertIn("tool", kinds)
        self.assertIn("block_start", kinds)
        self.assertIn("block_end", kinds)
        self.assertEqual(kinds.count("final"), 1)
        phases = [event["phase"] for event in events if event["kind"] == "phase"]
        for expected in ("queued", "worktree_created", "agent_running", "agent_finished", "pr_opened"):
            self.assertIn(expected, phases)
        final = events[-1]
        self.assertEqual(final["kind"], "final")
        self.assertEqual(final["seq"], job["final_seq"])
        self.assertEqual(final["data"]["status"], "changed")
        self.assertEqual(final["data"]["phase"], "pr_opened")
        self.assertEqual(final["data"]["answer"], "Inspecting widget files")
        self.assertEqual(final["data"]["url"], "https://example.test/pull/99")
        self.assertEqual(final["data"]["branch"], outcome.branch)
        self.assertEqual(final["data"]["report"], str(Path(job["report"])))
        self.assertEqual(final["data"]["session_id"], "s")

        serialized = json.dumps(events)
        for secret in (
            "SECRET_REASONING_CHAIN_OF_THOUGHT",
            "SECRET_CMD_TOKEN",
            "SECRET_FILE_CONTENT_OUTPUT",
            "SECRET_TOOL_OUTPUT",
            "SECRET_DIFF_LINE",
            "/very/secret/path",
        ):
            self.assertNotIn(secret, serialized)

        report = Path(job["report"]).read_text(encoding="utf-8")
        self.assertIn("# Autopilot job cli-job-1", report)
        self.assertIn("**Session:** s", report)
        self.assertIn("📖 read path/widget.py", report)
        self.assertIn("pytest -k token=[redacted]", report)
        self.assertIn("## Subagents", report)
        self.assertIn("https://example.test/pull/99", report)
        self.assertIn("agent_running", report)

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main([
                "--repo", str(self.repo),
                "--opencode-bin", str(self.fake_opencode),
                "--gh-bin", str(self.fake_gh),
                "job", "cli-job-1",
            ])
        self.assertEqual(code, 0)
        output = stdout.getvalue()
        self.assertIn("phase: pr_opened", output)
        self.assertIn("notify: full", output)
        self.assertIn("session: s", output)
        self.assertIn(f"report: {Path(job['report'])}", output)
        self.assertNotIn("telegram", output.lower())

    def test_journal_has_no_telegram_modules_or_credentials_in_source(self) -> None:
        for relative in (
            "src/autopilot_lane/local_runner.py",
            "src/autopilot_lane/opencode_server.py",
            "src/autopilot_lane/job_events.py",
            "src/autopilot_lane/config.py",
        ):
            source = (Path(__file__).resolve().parents[1] / relative).read_text(encoding="utf-8")
            self.assertNotIn("api.telegram.org", source)
            self.assertNotIn("HttpTelegramTransport", source)
            self.assertNotIn("resolve_telegram_credentials", source)
            self.assertNotIn("DEFAULT_TOKEN_FILE", source)
            self.assertNotIn("DEFAULT_CHAT_ID_FILE", source)
            self.assertNotIn("JobNotifier", source)
        self.assertFalse((Path(__file__).resolve().parents[1] / "src" / "autopilot_lane" / "notifications.py").exists())

    def test_detached_job_resumes_journal_seq_and_persists_notify_and_report(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False), \
                contextlib.redirect_stdout(io.StringIO()):
            outcome = runner.worktree(
                "Implement widget tests token=123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345",
                detach=True,
                notify="compact",
            )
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
        self.assertNotIn("123456789:", data.get("instructions", ""))
        self.assertIn("[redacted]", data.get("instructions", ""))
        self.assertIsInstance(data.get("elapsed_seconds"), (int, float))
        self.assertGreaterEqual(data.get("elapsed_seconds", -1), 0)
        self.assertTrue(data.get("journal_final_written"))
        self.assertEqual(data.get("final_answer"), "Inspecting widget files")
        self.assertTrue(Path(data["report"]).is_file())
        report = Path(data["report"]).read_text(encoding="utf-8")
        self.assertIn(f"# Autopilot job {job_id}", report)
        self.assertIn("**Session:** s", report)
        self.assertIn("📖 read path/widget.py", report)
        self.assertIn("## Phase timeline", report)
        self.assertIn("agent_running", report)
        self.assertIn("https://example.test/pull/99", report)
        self.assertIn("tests/test_widget_extra.py", report)

        events = read_events(Path(data["events_file"]))
        self.assertEqual([event["seq"] for event in events], list(range(1, len(events) + 1)))
        # Parent wrote the queued event; detached child resumed at seq 2.
        self.assertEqual(events[0]["kind"], "phase")
        self.assertEqual(events[0]["phase"], "queued")
        self.assertEqual(events[1]["seq"], 2)
        phases = [event.get("phase") for event in events if event["kind"] == "phase"]
        for expected in ("queued", "worktree_created", "agent_running", "agent_finished", "pr_opened"):
            self.assertIn(expected, phases)
        finals = [event for event in events if event["kind"] == "final"]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["seq"], data["final_seq"])
        self.assertEqual(finals[0]["data"]["status"], "changed")
        self.assertEqual(finals[0]["data"]["phase"], "pr_opened")

    def test_detached_failed_job_records_final_once_even_when_notify_off(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(FAKE_OPENCODE_MODE="fail"), clear=False), \
                contextlib.redirect_stdout(io.StringIO()):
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
        self.assertTrue(data.get("journal_final_written"))
        self.assertTrue(Path(data["report"]).is_file())
        events = read_events(Path(data["events_file"]))
        finals = [event for event in events if event["kind"] == "final"]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["data"]["status"], "failed")
        self.assertEqual(finals[0]["data"]["phase"], "failed")
        self.assertIn("failed with exit code 3", finals[0]["data"]["error"])
        self.assertTrue(finals[0]["data"].get("log_lines"))
        self.assertTrue(any("simulated agent failure" in line for line in finals[0]["data"]["log_lines"]))
        for event in events:
            self.assertNotIn("123456789:", json.dumps(event))

    def test_old_config_token_file_keys_are_ignored_and_no_secret_files_read(self) -> None:
        cfg = {
            "version": 1,
            "project": {"name": "Demo", "slug": "demo"},
            "upstream": {"repo": "example/autopilot", "ref": "main"},
            "launchd": {"label_prefix": "com.demo"},
            "agent": {"model": "provider/model"},
            "telegram": {
                "notifications": "full",
                "token_file": "~/.config/opencode/telegram-bot-token",
                "chat_id_file": "~/.config/opencode/telegram-user-id",
            },
        }
        (self.repo / "autopilot.config.json").write_text(json.dumps(cfg), encoding="utf-8")
        (self.home / ".config" / "opencode").mkdir(parents=True)
        (self.home / ".config" / "opencode" / "telegram-bot-token").write_text(
            "123456:SHOULD_NOT_BE_READ\n", encoding="utf-8"
        )
        real_read_text = Path.read_text

        def guarded_read_text(path: Path, *args, **kwargs):
            if path.name in ("telegram-bot-token", "telegram-user-id"):
                raise AssertionError("runner must not read Telegram credentials")
            return real_read_text(path, *args, **kwargs)

        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False), \
                mock.patch.object(Path, "read_text", guarded_read_text), \
                contextlib.redirect_stdout(io.StringIO()):
            outcome = runner.worktree("Implement widget tests", job_id="no-telegram-job")
        self.assertEqual(outcome.status, "changed")
        job = runner.job_status("no-telegram-job")
        self.assertEqual(job["notify"], "full")
        self.assertNotIn("SHOULD_NOT_BE_READ", json.dumps(job))
        self.assertNotIn("SHOULD_NOT_BE_READ", Path(job["events_file"]).read_text(encoding="utf-8"))

    def test_final_append_failure_leaves_journal_final_written_unset(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False), \
                mock.patch("autopilot_lane.local_runner.JobJournal.final", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()):
            outcome = runner.worktree("Implement widget tests", job_id="final-fail-job")
        self.assertEqual(outcome.status, "changed")
        job = runner.job_status("final-fail-job")
        self.assertFalse(job.get("journal_final_written"))
        self.assertNotIn("final_seq", job)
        events = read_events(Path(job["events_file"]))
        self.assertFalse(any(event["kind"] == "final" for event in events))
        self.assertTrue(Path(job["report"]).is_file())

    def test_dead_pid_detection_writes_phase_final_and_report(self) -> None:
        runner = self.make_runner()
        runner.job_dir.mkdir(parents=True, exist_ok=True)
        job_id = "dead-pid-job"
        now = time.time() - 5
        runner._write_job(job_id, {
            "schema": JOURNAL_SCHEMA,
            "job_id": job_id,
            "status": "running",
            "phase": "agent_running",
            "pid": 99999999,
            "notify": "full",
            "created_ts": now,
            "started_ts": now,
            "created_at": "2026-12-23T00:00:00Z",
            "updated_at": "2026-12-23T00:00:00Z",
            "events_file": str(runner._events_path(job_id)),
            "repo": str(self.repo.resolve()),
            "instructions": "Do something",
        })
        runner._append_job_event(job_id, {"phase": "agent_running", "status": "running"})
        data = runner.job_status(job_id)
        self.assertEqual(data["status"], "failed")
        self.assertEqual(data["phase"], "failed")
        self.assertTrue(data["journal_final_written"])
        self.assertTrue(Path(data["report"]).is_file())
        self.assertIn("job process is not running", Path(data["report"]).read_text(encoding="utf-8"))
        events = read_events(Path(data["events_file"]))
        phases = [event["phase"] for event in events if event["kind"] == "phase"]
        self.assertIn("failed", phases)
        finals = [event for event in events if event["kind"] == "final"]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["seq"], data["final_seq"])
        self.assertEqual(finals[0]["data"]["status"], "failed")
        self.assertEqual(finals[0]["data"]["report"], data["report"])
        # Repeated status checks do not append another final.
        runner.job_status(job_id)
        events_again = read_events(Path(data["events_file"]))
        self.assertEqual(
            len([event for event in events_again if event["kind"] == "final"]), 1
        )

    def test_job_cli_mentions_no_telegram_and_final_answer_is_sanitized(self) -> None:
        runner = self.make_runner()
        with mock.patch.dict(os.environ, self.env(), clear=False), \
                contextlib.redirect_stdout(io.StringIO()):
            outcome = runner.worktree("Implement widget tests", job_id="job-cli-2")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(runner.job_status("job-cli-2")["final_answer"], "Inspecting widget files")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main([
                "--repo", str(self.repo),
                "--gh-bin", str(self.fake_gh),
                "job", "--json", "job-cli-2",
            ])
        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["status"], "changed")
        self.assertEqual(payload["schema"], JOURNAL_SCHEMA)
        self.assertNotIn("notify_finalized", payload)


if __name__ == "__main__":
    unittest.main()
