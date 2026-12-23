import json
import unittest

from autopilot_lane.agent_output import (
    MAX_TEXT_CHARS,
    TEXT_EVENT_MAX_LENGTH,
    TOOL_LINE_MAX,
    AgentOutputParser,
    format_elapsed,
    format_tool_info,
    safe_log_tail,
    safe_tool_action,
    sanitize_text,
    short_title,
    truncate_text,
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

    def test_short_title_and_elapsed(self) -> None:
        self.assertEqual(short_title("\n  First line here  \nsecond"), "First line here")
        self.assertEqual(short_title(""), "Autopilot task")
        self.assertEqual(short_title("a" * 100, max_length=20), "a" * 19 + "…")
        self.assertEqual(format_elapsed(0), "0s")
        self.assertEqual(format_elapsed(65), "1m 05s")
        self.assertEqual(format_elapsed(3660), "1h 01m")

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


