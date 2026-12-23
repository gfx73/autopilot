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

from autopilot_lane.local_runner import LocalRunner, main
from autopilot_lane.notifications import JobNotifier
from autopilot_lane.opencode_server import (
    DEFAULT_SERVER_URL,
    OpenCodeServerError,
    OpenCodeV2Client,
    ServerConfig,
    V2EventTranslator,
    parse_model_ref,
    parse_sse_lines,
    resolve_server_config,
    resolve_transport,
    run_server_agent,
)


class FakeResponse:
    def __init__(self, body: bytes = b"") -> None:
        self._body = body
        self.closed = False

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        self.closed = True


class FakeStreamResponse:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)
        self.closed = False

    def readline(self) -> bytes:
        if self._lines:
            return self._lines.pop(0)
        return b""

    def close(self) -> None:
        self.closed = True


class ServerDiscoveryTests(unittest.TestCase):
    def test_discovers_state_service_file_and_hides_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = home / ".local" / "state" / "opencode"
            state.mkdir(parents=True)
            (state / "service.json").write_text(json.dumps({
                "id": "abc",
                "version": "2.2.5",
                "url": "http://127.0.0.1:49374",
                "pid": 123,
                "password": "SECRET_PASSWORD_123",
            }), encoding="utf-8")
            cfg = resolve_server_config({}, env={}, home=home)
            self.assertIsNotNone(cfg)
            self.assertEqual(cfg.url, "http://127.0.0.1:49374")
            self.assertEqual(cfg.username, "opencode")
            self.assertEqual(cfg.password, "SECRET_PASSWORD_123")
            self.assertNotIn("SECRET_PASSWORD_123", repr(cfg))
            self.assertEqual(cfg.secrets, ("SECRET_PASSWORD_123",))

    def test_env_and_config_overrides_and_xdg_legacy_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            xdg = root / "xdg"
            (xdg / "opencode").mkdir(parents=True)
            (xdg / "opencode" / "service.json").write_text(json.dumps({
                "url": "http://127.0.0.1:55555",
                "password": "XDG_PASSWORD",
            }), encoding="utf-8")
            cfg = resolve_server_config({}, env={"XDG_STATE_HOME": str(xdg)}, home=home)
            self.assertEqual(cfg.url, "http://127.0.0.1:55555")
            self.assertEqual(cfg.password, "XDG_PASSWORD")

            # Env overrides everything.
            env_cfg = resolve_server_config(
                {"url": "http://127.0.0.1:1111"},
                env={
                    "XDG_STATE_HOME": str(xdg),
                    "AUTOPILOT_OPENCODE_URL": "http://127.0.0.1:2222",
                    "AUTOPILOT_OPENCODE_PASSWORD": "ENV_SECRET",
                    "AUTOPILOT_OPENCODE_USERNAME": "custom",
                },
                home=home,
            )
            self.assertEqual(env_cfg.url, "http://127.0.0.1:2222")
            self.assertEqual(env_cfg.password, "ENV_SECRET")
            self.assertEqual(env_cfg.username, "custom")

            # Config password file and service file.
            (home / "pw.txt").write_text("FILE_SECRET\n", encoding="utf-8")
            (home / "svc.json").write_text(json.dumps({
                "url": "http://127.0.0.1:3333",
                "password": "SVC_SECRET",
            }), encoding="utf-8")
            file_cfg = resolve_server_config(
                {"password_file": "~/pw.txt", "service_file": "~/svc.json"},
                env={},
                home=home,
            )
            self.assertEqual(file_cfg.url, "http://127.0.0.1:3333")
            self.assertEqual(file_cfg.password, "FILE_SECRET")

            # Legacy ~/.config/opencode/service.json with password only uses the default URL.
            legacy = home / ".config" / "opencode"
            legacy.mkdir(parents=True)
            (legacy / "service.json").write_text(json.dumps({"password": "LEGACY_SECRET"}), encoding="utf-8")
            legacy_cfg = resolve_server_config({}, env={}, home=home)
            self.assertEqual(legacy_cfg.url, DEFAULT_SERVER_URL)
            self.assertEqual(legacy_cfg.password, "LEGACY_SECRET")

            # Missing credentials -> None.
            empty_home = root / "empty-home"
            empty_home.mkdir()
            self.assertIsNone(resolve_server_config({}, env={}, home=empty_home))

    def test_transport_and_model_ref_helpers(self) -> None:
        self.assertEqual(resolve_transport({}, env={}), "auto")
        self.assertEqual(resolve_transport({"transport": "cli"}, env={}), "cli")
        self.assertEqual(resolve_transport({}, env={"AUTOPILOT_OPENCODE_TRANSPORT": "SERVER"}), "server")
        self.assertEqual(resolve_transport({"transport": "cli"}, env={"AUTOPILOT_OPENCODE_TRANSPORT": "bad"}), "auto")
        self.assertEqual(
            parse_model_ref("opencode-go/deepseek-v4.1-flash"),
            {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"},
        )
        self.assertEqual(
            parse_model_ref("provider/model#high"),
            {"providerID": "provider", "id": "model", "variant": "high"},
        )
        self.assertIsNone(parse_model_ref("no-slash"))
        self.assertIsNone(parse_model_ref(""))


class SseAndClientTests(unittest.TestCase):
    def test_parse_sse_lines_handles_framing_comments_and_bad_json(self) -> None:
        activity = []
        lines = [
            b": keepalive\n",
            b"event: message\n",
            b'data: {"id": "1", "type": "server.connected", "data": {}}\n',
            b"\n",
            b"data: {\"id\": \"2\",\n",
            b"data:  \"type\": \"session.text.delta\"}\n",
            b"\n",
            b"data: not-json\n",
            b"\n",
            b'data: {"id": "3", "type": "session.execution.succeeded", "data": {}}\n',
        ]
        events = list(parse_sse_lines(lines, on_activity=lambda: activity.append(1)))
        self.assertEqual([event["id"] for event in events], ["1", "2", "3"])
        self.assertEqual(events[1]["type"], "session.text.delta")
        self.assertEqual(activity, [1])

    def test_client_requests_auth_paths_and_safe_errors(self) -> None:
        calls: list[dict] = []
        responses: list[object] = []

        def fake_urlopen(request, timeout=None):
            calls.append({
                "method": request.get_method(),
                "url": request.full_url,
                "headers": dict(request.header_items()),
                "body": json.loads(request.data.decode("utf-8")) if request.data else None,
                "timeout": timeout,
            })
            result = responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        server = ServerConfig(
            url="http://127.0.0.1:49374",
            username="opencode",
            password="SECRET_SERVER_PASSWORD",
        )
        client = OpenCodeV2Client(server, urlopen=fake_urlopen, timeout=3.0)
        self.assertNotIn("SECRET_SERVER_PASSWORD", repr(client))

        responses.append(FakeResponse(json.dumps({"version": "2.2.5", "pid": 1}).encode()))
        self.assertEqual(client.health()["version"], "2.2.5")
        self.assertEqual(calls[-1]["method"], "GET")
        self.assertEqual(calls[-1]["url"], "http://127.0.0.1:49374/api/info")
        self.assertIn("Authorization", calls[-1]["headers"])
        self.assertTrue(calls[-1]["headers"]["Authorization"].startswith("Basic "))

        responses.append(FakeResponse(json.dumps({"data": {"id": "ses_abc", "location": {"directory": "/tmp/wt"}}}).encode()))
        session_id = client.create_session(
            "/tmp/wt",
            agent="autopilot",
            model="opencode-go/deepseek-v4.1-flash",
            title="Task title",
        )
        self.assertEqual(session_id, "ses_abc")
        create_call = calls[-1]
        self.assertEqual(create_call["method"], "POST")
        self.assertEqual(create_call["url"], "http://127.0.0.1:49374/api/session")
        self.assertEqual(create_call["body"]["location"], {"directory": "/tmp/wt"})
        self.assertEqual(create_call["body"]["agent"], "autopilot")
        self.assertEqual(create_call["body"]["model"], {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"})
        self.assertEqual(create_call["body"]["title"], "Task title")

        responses.append(FakeResponse(b""))
        client.switch_agent("ses_abc", "autopilot")
        self.assertEqual(calls[-1]["url"], "http://127.0.0.1:49374/api/session/ses_abc/agent")
        self.assertEqual(calls[-1]["body"], {"agent": "autopilot"})

        responses.append(FakeResponse(b""))
        client.switch_model("ses_abc", "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(calls[-1]["url"], "http://127.0.0.1:49374/api/session/ses_abc/model")
        self.assertEqual(calls[-1]["body"]["model"]["providerID"], "opencode-go")

        responses.append(FakeResponse(json.dumps({"data": {"id": "inbox_1"}}).encode()))
        self.assertEqual(client.send_prompt("ses_abc", "do it"), {"id": "inbox_1"})
        prompt_call = calls[-1]
        self.assertEqual(prompt_call["url"], "http://127.0.0.1:49374/api/session/ses_abc/prompt")
        self.assertEqual(prompt_call["body"], {"text": "do it", "delivery": "queue"})

        responses.append(FakeResponse(b""))
        self.assertTrue(client.interrupt_session("ses_abc"))
        self.assertEqual(calls[-1]["url"], "http://127.0.0.1:49374/api/session/ses_abc/interrupt")
        self.assertIsNone(calls[-1]["body"])

        responses.append(FakeResponse(b""))
        self.assertTrue(client.reply_permission("ses_abc", "perm_1", "once"))
        self.assertEqual(
            calls[-1]["url"],
            "http://127.0.0.1:49374/api/session/ses_abc/permission/perm_1/reply",
        )
        self.assertEqual(calls[-1]["body"], {"decision": "once"})

        # HTTP errors are safe (no password/url credentials in the message).
        responses.append(urllib.error.HTTPError(
            "http://127.0.0.1:49374/api/session",
            404,
            "Not Found",
            {},
            io.BytesIO(json.dumps({
                "_tag": "SessionNotFoundError",
                "message": "session missing SECRET_SERVER_PASSWORD",
            }).encode()),
        ))
        with self.assertRaises(OpenCodeServerError) as ctx:
            client.create_session("/tmp/wt")
        message = str(ctx.exception)
        self.assertIn("HTTP 404", message)
        self.assertNotIn("SECRET_SERVER_PASSWORD", message)

        responses.append(urllib.error.URLError("boom http://127.0.0.1:49374"))
        with self.assertRaises(OpenCodeServerError) as ctx:
            client.health()
        self.assertNotIn("SECRET_SERVER_PASSWORD", str(ctx.exception))

    def test_client_stream_events_parses_sse_and_closes(self) -> None:
        response = FakeStreamResponse([
            b'data: {"id":"1","type":"server.connected","data":{}}\n',
            b"\n",
            b'data: {"id":"2","type":"session.text.delta","data":{"sessionID":"s"}}\n',
            b"\n",
        ])
        opened: list[object] = []

        def fake_urlopen(request, timeout=None):
            opened.append(request)
            return response

        client = OpenCodeV2Client(
            ServerConfig(url="http://127.0.0.1:49374", password="pw"),
            urlopen=fake_urlopen,
            sleep=lambda _seconds: None,
            reconnect_delay=0,
        )
        stop = threading.Event()
        generator = client.stream_events(stop_event=stop)
        first = next(generator)
        second = next(generator)
        self.assertEqual(first["type"], "server.connected")
        self.assertEqual(second["type"], "session.text.delta")
        self.assertTrue(client.stream_opened.is_set())
        self.assertEqual(opened[0].full_url, "http://127.0.0.1:49374/api/event")
        stop.set()
        generator.close()

    def test_client_stream_events_reports_errors_and_reconnects(self) -> None:
        responses: list[object] = [
            urllib.error.URLError("down"),
            FakeStreamResponse([
                b'data: {"id":"1","type":"server.connected","data":{}}\n',
                b"\n",
            ]),
        ]

        def fake_urlopen(request, timeout=None):
            item = responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        client = OpenCodeV2Client(
            ServerConfig(url="http://127.0.0.1:49374", password="pw"),
            urlopen=fake_urlopen,
            sleep=lambda _seconds: None,
            reconnect_delay=0,
        )
        stop = threading.Event()
        generator = client.stream_events(stop_event=stop)
        error = next(generator)
        self.assertEqual(error["type"], "client.stream_error")
        self.assertEqual(error["data"]["error"], "URLError")
        reconnect = next(generator)
        self.assertEqual(reconnect["type"], "server.connected")
        self.assertIs(reconnect["data"]["reconnected"], True)
        raw = next(generator)
        self.assertEqual(raw["id"], "1")
        stop.set()
        generator.close()


def _text_event_text(translator: V2EventTranslator, message_id: str, ordinal: int, deltas: list[str]) -> list[dict]:
    events: list[dict] = []
    events.extend(translator.feed({
        "id": f"s{ordinal}",
        "type": "session.text.started",
        "data": {"sessionID": "ses_1", "assistantMessageID": message_id, "ordinal": ordinal},
    }))
    for index, delta in enumerate(deltas):
        events.extend(translator.feed({
            "id": f"d{ordinal}-{index}",
            "type": "session.text.delta",
            "data": {"sessionID": "ses_1", "assistantMessageID": message_id, "ordinal": ordinal, "delta": delta},
        }))
    events.extend(translator.feed({
        "id": f"e{ordinal}",
        "type": "session.text.ended",
        "data": {
            "sessionID": "ses_1",
            "assistantMessageID": message_id,
            "ordinal": ordinal,
            "text": "".join(deltas),
        },
    }))
    return events


class V2EventTranslatorTests(unittest.TestCase):
    def test_text_and_reasoning_deltas_order_and_completion(self) -> None:
        translator = V2EventTranslator("ses_1")
        connected = translator.feed({"id": "c", "type": "server.connected", "data": {}})
        self.assertEqual(connected, [{"kind": "connected", "reconnected": False}])
        self.assertEqual(
            translator.feed({"id": "c2", "type": "server.connected", "data": {}}),
            [{"kind": "connected", "reconnected": True}],
        )

        events = []
        events.extend(translator.feed({
            "id": "r0", "type": "session.reasoning.started",
            "data": {"sessionID": "ses_1", "assistantMessageID": "msg_1", "ordinal": 0},
        }))
        events.extend(translator.feed({
            "id": "r1", "type": "session.reasoning.delta",
            "data": {"sessionID": "ses_1", "assistantMessageID": "msg_1", "ordinal": 0, "delta": "Think "},
        }))
        events.extend(translator.feed({
            "id": "r2", "type": "session.reasoning.delta",
            "data": {"sessionID": "ses_1", "assistantMessageID": "msg_1", "ordinal": 0, "delta": "more"},
        }))
        events.extend(translator.feed({
            "id": "r3", "type": "session.reasoning.ended",
            "data": {"sessionID": "ses_1", "assistantMessageID": "msg_1", "ordinal": 0, "text": "Think more"},
        }))
        events.extend(_text_event_text(translator, "msg_1", 0, ["Hello", " world"]))
        events.extend(translator.feed({
            "id": "t-end", "type": "session.text.ended",
            "data": {"sessionID": "ses_1", "assistantMessageID": "msg_1", "ordinal": 0, "text": "Hello world"},
        }))
        events.extend(translator.feed({
            "id": "done", "type": "session.execution.succeeded", "data": {"sessionID": "ses_1"},
        }))
        kinds = [event["kind"] for event in events]
        self.assertEqual(
            kinds,
            [
                "reasoning_start",
                "reasoning_delta",
                "reasoning_delta",
                "reasoning_end",
                "text_start",
                "text_delta",
                "text_delta",
                "text_end",
                "idle",
            ],
        )
        reasoning_end = next(event for event in events if event["kind"] == "reasoning_end")
        self.assertEqual(reasoning_end["text"], "Think more")
        text_end = next(event for event in events if event["kind"] == "text_end")
        self.assertEqual(text_end["text"], "Hello world")
        self.assertEqual(translator.final_text, "Hello world")
        self.assertEqual(translator.idle_outcome, "succeeded")
        # Repeated terminal event is ignored (idle only once).
        self.assertEqual(
            translator.feed({"id": "done2", "type": "session.execution.succeeded", "data": {"sessionID": "ses_1"}}),
            [],
        )

    def test_end_without_deltas_emits_start_and_end_only(self) -> None:
        translator = V2EventTranslator("ses_1")
        events = translator.feed({
            "id": "t0", "type": "session.text.started",
            "data": {"sessionID": "ses_1", "assistantMessageID": "m", "ordinal": 0},
        })
        events += translator.feed({
            "id": "t1", "type": "session.text.ended",
            "data": {"sessionID": "ses_1", "assistantMessageID": "m", "ordinal": 0, "text": "Complete answer"},
        })
        self.assertEqual([event["kind"] for event in events], ["text_start", "text_end"])
        self.assertEqual(events[-1]["text"], "Complete answer")
        self.assertEqual(translator.final_text, "Complete answer")

    def test_synthetic_text_parts_and_deltas_are_ignored(self) -> None:
        translator = V2EventTranslator("ses_1")
        self.assertEqual(translator.feed({
            "id": "s0", "type": "session.synthetic",
            "data": {"sessionID": "ses_1", "text": "SECRET_SYNTHETIC"},
        }), [])
        part_event = {
            "id": "p0", "type": "message.part.updated",
            "properties": {
                "sessionID": "ses_1",
                "part": {
                    "id": "m:text:0",
                    "sessionID": "ses_1",
                    "messageID": "m",
                    "type": "text",
                    "text": "SYNTHETIC_FILE_DUMP",
                    "synthetic": True,
                },
            },
        }
        self.assertEqual(translator.feed(part_event), [])
        # Later deltas for the known synthetic part are dropped too.
        self.assertEqual(translator.feed({
            "id": "p1", "type": "message.part.delta",
            "properties": {"sessionID": "ses_1", "messageID": "m", "partID": "m:text:0", "delta": "SYNTHETIC"},
        }), [])
        ignored_part = {
            "id": "p2", "type": "message.part.updated",
            "properties": {
                "sessionID": "ses_1",
                "part": {
                    "id": "m:text:1",
                    "sessionID": "ses_1",
                    "messageID": "m",
                    "type": "text",
                    "text": "IGNORED",
                    "ignored": True,
                },
            },
        }
        self.assertEqual(translator.feed(ignored_part), [])

    def test_v1_snapshots_and_deltas_are_deduplicated(self) -> None:
        translator = V2EventTranslator("ses_1")

        def part_updated(text: str, part_id: str = "m:text:0", extra: dict | None = None) -> list[dict]:
            part = {
                "id": part_id,
                "sessionID": "ses_1",
                "messageID": "m",
                "type": "text",
                "text": text,
            }
            if extra:
                part.update(extra)
            return translator.feed({
                "id": f"u-{text}",
                "type": "message.part.updated",
                "properties": {"sessionID": "ses_1", "part": part},
            })

        first = part_updated("Hello")
        self.assertEqual([event["kind"] for event in first], ["text_start", "text_delta"])
        self.assertEqual(first[-1]["delta"], "Hello")
        # Identical snapshot repeated -> no duplicate event.
        self.assertEqual(part_updated("Hello"), [])
        # Grown snapshot -> only the new suffix as delta.
        grown = part_updated("Hello world")
        self.assertEqual([event["kind"] for event in grown], ["text_delta"])
        self.assertEqual(grown[0]["delta"], " world")
        # Delta event appends without duplicating snapshot content.
        delta_event = translator.feed({
            "id": "d1", "type": "message.part.delta",
            "properties": {"sessionID": "ses_1", "messageID": "m", "partID": "m:text:0", "delta": "!"},
        })
        self.assertEqual(delta_event, [{"kind": "text_delta", "id": "m:text:0", "delta": "!"}])
        # Part update carrying both delta and full text applies only the delta.
        with_delta = translator.feed({
            "id": "u2",
            "type": "message.part.updated",
            "properties": {
                "sessionID": "ses_1",
                "delta": "?",
                "part": {
                    "id": "m:text:0",
                    "sessionID": "ses_1",
                    "messageID": "m",
                    "type": "text",
                    "text": "Hello world!?",
                },
            },
        })
        self.assertEqual(with_delta, [{"kind": "text_delta", "id": "m:text:0", "delta": "?"}])
        # Step finish closes the open block with the final accumulated text (no duplicate delta).
        finished = translator.feed({
            "id": "f",
            "type": "message.part.updated",
            "properties": {
                "sessionID": "ses_1",
                "part": {"id": "m:step-finish", "sessionID": "ses_1", "messageID": "m", "type": "step-finish"},
            },
        })
        self.assertEqual(finished, [{"kind": "text_end", "id": "m:text:0", "text": "Hello world!?"}])
        self.assertEqual(translator.final_text, "Hello world!?")
        # Late updates after end are ignored.
        self.assertEqual(part_updated("Hello world!? later"), [])

        # Divergent snapshot replaces content with a snapshot event.
        translator2 = V2EventTranslator("ses_1")
        translator2.feed({
            "id": "x0", "type": "message.part.updated",
            "properties": {
                "sessionID": "ses_1",
                "part": {"id": "m2:text:0", "sessionID": "ses_1", "messageID": "m2", "type": "text", "text": "abc"},
            },
        })
        replaced = translator2.feed({
            "id": "x1", "type": "message.part.updated",
            "properties": {
                "sessionID": "ses_1",
                "part": {"id": "m2:text:0", "sessionID": "ses_1", "messageID": "m2", "type": "text", "text": "xyz"},
            },
        })
        self.assertEqual(replaced, [{"kind": "text_snapshot", "id": "m2:text:0", "text": "xyz"}])

    def test_v1_reasoning_part_deltas_and_end(self) -> None:
        translator = V2EventTranslator("ses_1")
        events = translator.feed({
            "id": "r0", "type": "message.part.updated",
            "properties": {
                "sessionID": "ses_1",
                "part": {
                    "id": "m:reasoning:0",
                    "sessionID": "ses_1",
                    "messageID": "m",
                    "type": "reasoning",
                    "text": "Why",
                },
            },
        })
        self.assertEqual([event["kind"] for event in events], ["reasoning_start", "reasoning_delta"])
        events = translator.feed({
            "id": "r1", "type": "message.part.delta",
            "properties": {
                "sessionID": "ses_1", "messageID": "m", "partID": "m:reasoning:0", "delta": " not",
            },
        })
        self.assertEqual(events, [{"kind": "reasoning_delta", "id": "m:reasoning:0", "delta": " not"}])
        events = translator.feed({
            "id": "r2", "type": "message.part.updated",
            "properties": {
                "sessionID": "ses_1",
                "part": {
                    "id": "m:reasoning:0",
                    "sessionID": "ses_1",
                    "messageID": "m",
                    "type": "reasoning",
                    "text": "Why not",
                    "time": {"end": 5},
                },
            },
        })
        self.assertEqual(events, [{"kind": "reasoning_end", "id": "m:reasoning:0", "text": "Why not"}])
        # Reasoning never becomes the final answer.
        self.assertEqual(translator.final_text, "")

    def test_tool_events_compact_without_content_output_or_patch_leaks(self) -> None:
        translator = V2EventTranslator("ses_1")
        events = translator.feed({
            "id": "t0", "type": "session.tool.input.started",
            "data": {
                "sessionID": "ses_1", "assistantMessageID": "m", "id": "call_1", "name": "read",
            },
        })
        self.assertEqual(events, [])
        events = translator.feed({
            "id": "t1", "type": "session.tool.called",
            "data": {
                "sessionID": "ses_1",
                "assistantMessageID": "m",
                "id": "call_1",
                "input": {"filePath": "/home/user/private/widget.py"},
                "executed": True,
            },
        })
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], "tool")
        self.assertEqual(events[0]["line"], "📖 read private/widget.py")
        self.assertEqual(events[0]["action"], "tool: read widget.py")
        # Repeated identical update is deduplicated; completion with metadata diff updates line.
        self.assertEqual(translator.feed({
            "id": "t2", "type": "session.tool.progress",
            "data": {
                "sessionID": "ses_1", "assistantMessageID": "m", "id": "call_1", "metadata": {},
            },
        }), [])
        # Edit tool with secret content/diff/output in inputs/metadata/content.
        translator.feed({
            "id": "e0", "type": "session.tool.input.started",
            "data": {"sessionID": "ses_1", "assistantMessageID": "m", "id": "call_2", "name": "edit"},
        })
        edit_events = translator.feed({
            "id": "e1", "type": "session.tool.called",
            "data": {
                "sessionID": "ses_1",
                "assistantMessageID": "m",
                "id": "call_2",
                "input": {
                    "filePath": "/repo/src/foo.py",
                    "oldString": "SECRET_OLD",
                    "newString": "SECRET_NEW",
                },
            },
        })
        self.assertEqual(edit_events[0]["line"], "✏️ edit src/foo.py")
        completed = translator.feed({
            "id": "e2", "type": "session.tool.success",
            "data": {
                "sessionID": "ses_1",
                "assistantMessageID": "m",
                "id": "call_2",
                "content": [{"type": "text", "text": "SECRET_TOOL_OUTPUT"}],
                "metadata": {
                    "diff": "--- a/src/foo.py\n+++ b/src/foo.py\n@@\n-old\n+new\n+SECRET_ADDED_LINE\n+another\n",
                    "output": "SECRET_TOOL_OUTPUT",
                },
            },
        })
        self.assertEqual(completed[0]["line"], "✏️ edit src/foo.py (+3 -1)")
        serialized = json.dumps(events + edit_events + completed)
        for secret in (
            "SECRET_OLD",
            "SECRET_NEW",
            "SECRET_TOOL_OUTPUT",
            "SECRET_ADDED_LINE",
            "/repo/src",
            "/home/user",
        ):
            self.assertNotIn(secret, serialized)

        # Shell command sanitization and unknown-tool fallback.
        translator.feed({
            "id": "s0", "type": "session.tool.input.started",
            "data": {"sessionID": "ses_1", "assistantMessageID": "m", "id": "call_3", "name": "shell"},
        })
        shell_events = translator.feed({
            "id": "s1", "type": "session.tool.called",
            "data": {
                "sessionID": "ses_1",
                "assistantMessageID": "m",
                "id": "call_3",
                "input": {"command": "pytest -k token=SECRET_CMD"},
            },
        })
        self.assertEqual(shell_events[0]["line"], "🖥 shell: pytest -k token=[redacted]")
        self.assertEqual(shell_events[0]["action"], "tool: bash pytest")
        self.assertNotIn("SECRET_CMD", json.dumps(shell_events))

        translator.feed({
            "id": "u0", "type": "session.tool.input.started",
            "data": {"sessionID": "ses_1", "assistantMessageID": "m", "id": "call_4", "name": "frobnicate"},
        })
        unknown = translator.feed({
            "id": "u1", "type": "session.tool.called",
            "data": {
                "sessionID": "ses_1",
                "assistantMessageID": "m",
                "id": "call_4",
                "input": {"filePath": "/a/b/x.py", "content": "SECRET_UNKNOWN_CONTENT"},
            },
        })
        self.assertEqual(unknown[0]["line"], "🔧 frobnicate b/x.py")
        self.assertNotIn("SECRET_UNKNOWN_CONTENT", json.dumps(unknown))

    def test_errors_steps_interrupts_and_session_filtering(self) -> None:
        translator = V2EventTranslator("ses_main")
        self.assertEqual(translator.feed({
            "id": "o0", "type": "session.text.delta",
            "data": {"sessionID": "ses_other", "assistantMessageID": "m", "ordinal": 0, "delta": "other"},
        }), [])
        self.assertEqual(translator.feed({
            "id": "p0", "type": "permission.asked",
            "data": {"id": "perm_1", "sessionID": "ses_main", "action": "shell", "resources": ["x"]},
        }), [{
            "kind": "permission",
            "request_id": "perm_1",
            "session_id": "ses_main",
            "action": "shell",
        }])
        steps = translator.feed({
            "id": "st0", "type": "session.step.started",
            "data": {"sessionID": "ses_main", "assistantMessageID": "m"},
        })
        self.assertEqual(steps, [{"kind": "step", "step": 1}])
        failure = translator.feed({
            "id": "f0", "type": "session.execution.failed",
            "data": {
                "sessionID": "ses_main",
                "error": {"type": "unknown", "message": "boom 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"},
            },
        })
        self.assertEqual([event["kind"] for event in failure], ["error", "idle"])
        self.assertEqual(failure[-1]["outcome"], "failed")
        self.assertNotIn("123456789:", failure[0]["message"])
        self.assertEqual(translator.last_error, failure[0]["message"])

        interrupted = V2EventTranslator("ses_1")
        events = interrupted.feed({
            "id": "i0", "type": "session.execution.interrupted",
            "data": {"sessionID": "ses_1", "reason": "user"},
        })
        self.assertEqual(events, [{"kind": "idle", "outcome": "interrupted"}])
        idle_v1 = V2EventTranslator("ses_1")
        events = idle_v1.feed({
            "id": "i1", "type": "session.idle",
            "properties": {"sessionID": "ses_1", "interrupted": True},
        })
        self.assertEqual(events, [{"kind": "idle", "outcome": "interrupted"}])
        error_v1 = idle_v1.feed({
            "id": "e1", "type": "session.error",
            "properties": {"sessionID": "ses_1", "error": {"name": "UnknownError", "data": {"message": "bad"}}},
        })
        self.assertEqual(error_v1, [{"kind": "error", "message": "bad"}])


class FakeServerClient:
    def __init__(self, *, events: list[dict] | None = None, mode: str = "changed",
                 hang: bool = False, fail_create: bool = False,
                 secrets: tuple[str, ...] = ()) -> None:
        self.events = events if events is not None else []
        self.mode = mode
        self.hang = hang
        self.fail_create = fail_create
        self.created: dict | None = None
        self.prompt_text: str | None = None
        self.interrupted = False
        self.permissions: list[tuple] = []
        self.health_called = 0
        self.secrets = tuple(secrets)
        self.directory: Path | None = None
        self.session_info: dict = {}

    def get_session(self, session_id: str) -> dict:
        return dict(self.session_info)

    def health(self) -> dict:
        self.health_called += 1
        return {"version": "2.2.5-fake", "pid": 1}

    def create_session(self, directory, *, agent=None, model=None, title=None, permissions=None) -> str:
        if self.fail_create:
            raise OpenCodeServerError("create failed")
        self.created = {
            "directory": str(directory),
            "agent": agent,
            "model": model,
            "title": title,
            "permissions": permissions,
        }
        self.directory = Path(directory)
        return "ses_fake_123"

    def stream_events(self, stop_event=None):
        yield {"id": "e0", "type": "server.connected", "data": {}}
        if self.hang:
            while not (stop_event is not None and stop_event.is_set()):
                time.sleep(0.02)
            return
        for event in self.events:
            if stop_event is not None and stop_event.is_set():
                break
            yield event

    def send_prompt(self, session_id: str, text: str, *, delivery: str = "queue") -> dict:
        self.prompt_text = text
        repo = self.directory
        assert repo is not None
        if self.mode == "changed":
            (repo / "src").mkdir(exist_ok=True)
            (repo / "src" / "widget.py").write_text("def widget():\n    return 'ok'\n", encoding="utf-8")
            (repo / "tests").mkdir(exist_ok=True)
            (repo / "tests" / "test_widget_extra.py").write_text(
                "def test_widget():\n    assert True\n", encoding="utf-8",
            )
            result = {"status": "changed", "title": "Add widget helper", "summary": "Added widget and tests."}
        elif self.mode == "noop":
            result = {"status": "noop", "title": "Nothing to do", "summary": "No changes were needed."}
        elif self.mode == "blocked":
            result = {"status": "blocked", "title": "Blocked", "summary": "Need owner decision."}
        else:
            result = {"status": "changed", "title": "Done", "summary": "Done."}
        (repo / ".autopilot").mkdir(exist_ok=True)
        (repo / ".autopilot" / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return {"id": "inbox_1"}

    def interrupt_session(self, session_id: str) -> bool:
        self.interrupted = True
        return True

    def reply_permission(self, session_id: str, request_id: str, decision: str = "once") -> bool:
        self.permissions.append((session_id, request_id, decision))
        return True


def server_events(session_id: str = "ses_fake_123", *, fail: bool = False) -> list[dict]:
    events = [
        {"id": "e1", "type": "session.execution.started", "data": {"sessionID": session_id}},
        {"id": "e2", "type": "session.step.started", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "agent": "autopilot",
            "model": {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"}, "started": 1,
        }},
        {"id": "e3", "type": "session.reasoning.started", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 0,
        }},
        {"id": "e4", "type": "session.reasoning.delta", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 0,
            "delta": "SECRET_REASONING <x> token=SECRET_VALUE",
        }},
        {"id": "e5", "type": "session.reasoning.ended", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 0,
            "text": "SECRET_REASONING <x> token=SECRET_VALUE",
        }},
        {"id": "e6", "type": "session.text.started", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 0,
        }},
        {"id": "e7", "type": "session.text.delta", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 0,
            "delta": "Inspecting widget files",
        }},
        {"id": "e8", "type": "session.text.ended", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 0,
            "text": "Inspecting widget files",
        }},
        {"id": "e9", "type": "session.tool.input.started", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "id": "call_1", "name": "read",
        }},
        {"id": "e10", "type": "session.tool.called", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "id": "call_1",
            "input": {"filePath": "/very/secret/path/widget.py"}, "executed": True,
        }},
        {"id": "e11", "type": "session.tool.success", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "id": "call_1",
            "content": [{"type": "text", "text": "SECRET_FILE_CONTENT_OUTPUT"}],
            "metadata": {"content": "SECRET_FILE_CONTENT_OUTPUT"}, "executed": True,
        }},
        {"id": "e12", "type": "permission.asked", "data": {
            "id": "perm_1", "sessionID": session_id, "action": "shell", "resources": ["pytest"],
        }},
        {"id": "e13", "type": "session.tool.input.started", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "id": "call_2", "name": "shell",
        }},
        {"id": "e14", "type": "session.tool.called", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "id": "call_2",
            "input": {"command": "pytest -k token=SECRET_CMD_TOKEN"}, "executed": True,
        }},
        {"id": "e15", "type": "session.tool.success", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "id": "call_2",
            "content": [{"type": "text", "text": "SECRET_TOOL_OUTPUT"}], "metadata": {}, "executed": True,
        }},
        {"id": "e16", "type": "session.text.started", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 1,
        }},
        {"id": "e17", "type": "session.text.delta", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 1,
            "delta": "Final answer text",
        }},
        {"id": "e18", "type": "session.text.ended", "data": {
            "sessionID": session_id, "assistantMessageID": "msg_1", "ordinal": 1,
            "text": "Final answer text",
        }},
    ]
    if fail:
        events.append({
            "id": "e_fail", "type": "session.execution.failed",
            "data": {
                "sessionID": session_id,
                "error": {"type": "unknown", "message": "boom 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"},
            },
        })
    else:
        events.append({"id": "e_done", "type": "session.execution.succeeded", "data": {"sessionID": session_id}})
    return events


class RunServerAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.worktree = Path(self.tmp.name) / "worktree"
        self.worktree.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_run_server_agent_streams_events_auto_approves_and_completes(self) -> None:
        client = FakeServerClient(events=server_events())
        safe_events: list[dict] = []
        raw_events: list[dict] = []
        session_ids: list[str] = []
        ticks = [0]
        result = run_server_agent(
            client,
            directory=str(self.worktree),
            prompt="Do the task",
            agent="autopilot",
            model="opencode-go/deepseek-v4.1-flash",
            timeout_seconds=5.0,
            on_session_id=session_ids.append,
            on_raw_event=raw_events.append,
            on_event=safe_events.append,
            on_tick=lambda: ticks.__setitem__(0, ticks[0] + 1),
        )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.outcome, "succeeded")
        self.assertFalse(result.timed_out)
        self.assertEqual(result.session_id, "ses_fake_123")
        self.assertEqual(result.final_text, "Final answer text")
        self.assertGreaterEqual(result.events, len(client.events))
        self.assertEqual(session_ids, ["ses_fake_123"])
        self.assertEqual(client.prompt_text, "Do the task")
        self.assertEqual(client.created["directory"], str(self.worktree))
        self.assertEqual(client.created["agent"], "autopilot")
        self.assertEqual(client.created["model"], "opencode-go/deepseek-v4.1-flash")
        self.assertEqual(client.permissions, [("ses_fake_123", "perm_1", "once")])
        self.assertTrue(any(event["kind"] == "reasoning_delta" for event in safe_events))
        self.assertTrue(any(event["kind"] == "text_end" and event["text"] == "Final answer text" for event in safe_events))
        self.assertTrue(any(event["kind"] == "tool" and "read path/widget.py" in event["line"] for event in safe_events))
        self.assertTrue(any(event["kind"] == "idle" for event in safe_events))
        self.assertTrue(raw_events)
        self.assertGreaterEqual(ticks[0], 1)

    def test_run_server_agent_failure_reports_sanitized_error(self) -> None:
        client = FakeServerClient(events=server_events(fail=True))
        result = run_server_agent(
            client,
            directory=str(self.worktree),
            prompt="Fail",
            timeout_seconds=5.0,
        )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.outcome, "failed")
        self.assertIsNotNone(result.error)
        self.assertIn("boom", result.error)
        self.assertNotIn("123456789:", result.error)

    def test_run_server_agent_timeout_interrupts_cleanly(self) -> None:
        client = FakeServerClient(hang=True)
        started = time.monotonic()
        result = run_server_agent(
            client,
            directory=str(self.worktree),
            prompt="Hang",
            timeout_seconds=0.08,
            poll_interval=0.01,
        )
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3.0)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.outcome, "timeout")
        self.assertTrue(client.interrupted)
        self.assertEqual(result.session_id, "ses_fake_123")

    def test_run_server_agent_create_error_returns_error_without_stream(self) -> None:
        client = FakeServerClient(fail_create=True)
        result = run_server_agent(client, directory="/tmp/worktree", prompt="x", timeout_seconds=1.0)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.outcome, "error")
        self.assertIn("create failed", result.error)

    def test_run_server_agent_reconnect_catches_up_terminal_session_outcome(self) -> None:
        class CatchupClient(FakeServerClient):
            def stream_events(self, stop_event=None):
                yield {"id": "c0", "type": "server.connected", "data": {}}
                yield {"id": "err", "type": "client.stream_error", "data": {"error": "URLError"}}
                while not (stop_event is not None and stop_event.is_set()):
                    time.sleep(0.01)

        client = CatchupClient(events=[])
        client.session_info = {"outcome": "succeeded"}
        started = time.monotonic()
        result = run_server_agent(
            client,
            directory=str(self.worktree),
            prompt="Do it",
            timeout_seconds=2.0,
            poll_interval=0.01,
        )
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.outcome, "succeeded")
        self.assertEqual(result.session_id, "ses_fake_123")

    def test_run_server_agent_external_stop_interrupts_session(self) -> None:
        client = FakeServerClient(hang=True)
        stop = threading.Event()
        stop.set()
        result = run_server_agent(
            client,
            directory=str(self.worktree),
            prompt="Stop me",
            timeout_seconds=2.0,
            stop_event=stop,
        )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.outcome, "interrupted")
        self.assertFalse(result.timed_out)
        self.assertTrue(client.interrupted)

    def test_run_server_agent_errors_when_event_stream_never_opens(self) -> None:
        class NoOpenClient(FakeServerClient):
            def __init__(self) -> None:
                super().__init__(events=[])
                self.stream_opened = threading.Event()
                self.prompt_called = False

            def send_prompt(self, session_id: str, text: str, *, delivery: str = "queue") -> dict:
                self.prompt_called = True
                return {"id": "inbox_1"}

        client = NoOpenClient()
        result = run_server_agent(
            client,
            directory=str(self.worktree),
            prompt="Do it",
            timeout_seconds=0.1,
        )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.outcome, "error")
        self.assertIn("did not open", result.error or "")
        self.assertFalse(client.prompt_called)
        self.assertEqual(result.session_id, "ses_fake_123")


class RunnerServerIntegrationTests(unittest.TestCase):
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
        self._git(self.repo, "add", "-A")
        self._git(self.repo, "commit", "-q", "-m", "initial")
        self._git(self.repo, "remote", "add", "origin", str(self.remote))
        self._git(self.repo, "push", "-q", "-u", "origin", "main")
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.fake_gh = self.bin_dir / "gh"
        self.fake_gh.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "args = sys.argv[1:]\n"
            "if args[:2] == ['pr', 'create']:\n"
            "    print('https://example.test/pull/77')\n"
            "elif args[:2] == ['issue', 'view']:\n"
            "    print('{}')\n"
            "elif args[:2] in (['issue', 'edit'], ['issue', 'comment']):\n"
            "    print('')\n"
            "elif args[:2] == ['auth', 'status']:\n"
            "    print('ok')\n"
            "else:\n"
            "    print('unexpected gh args: ' + ' '.join(args), file=sys.stderr)\n"
            "    sys.exit(1)\n",
            encoding="utf-8",
        )
        self.fake_gh.chmod(0o755)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _git(self, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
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

    def make_runner(self, client: FakeServerClient, transport=None, **kwargs) -> LocalRunner:
        kwargs.setdefault("timeout_minutes", 1)
        return LocalRunner(
            self.repo,
            opencode_bin="opencode-not-used",
            gh_bin=str(self.fake_gh),
            telegram_transport=transport,
            opencode_client=client,
            **kwargs,
        )

    def env(self, **extra: str) -> dict[str, str]:
        return {
            "HOME": str(self.home),
            "AUTOPILOT_OPENCODE_TRANSPORT": "server",
            "AUTOPILOT_TELEGRAM_BOT_TOKEN": "",
            "AUTOPILOT_TELEGRAM_CHAT_ID": "",
            "TELEGRAM_BOT_TOKEN": "",
            "TELEGRAM_ALLOWED_USER_ID": "",
            **extra,
        }

    def test_server_full_streaming_job_state_report_and_raw_log(self) -> None:
        from tests.test_notifications import RecordingTransport

        client = FakeServerClient(events=server_events())
        transport = RecordingTransport()
        runner = self.make_runner(client, transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", job_id="server-job-1", notify="full")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(outcome.url, "https://example.test/pull/77")
        self.assertEqual(outcome.session_id, "ses_fake_123")
        self.assertEqual(client.health_called, 1)
        self.assertEqual(client.created["agent"], "autopilot")
        self.assertEqual(client.created["model"], "opencode-go/deepseek-v4.1-flash")
        self.assertTrue(client.created["directory"].endswith("autopilot/worktrees/" + Path(client.created["directory"]).name))
        self.assertNotEqual(Path(client.created["directory"]).resolve(), self.repo.resolve())
        self.assertEqual(client.permissions, [("ses_fake_123", "perm_1", "once")])

        all_text = transport.join_all
        # Reasoning is streamed as an escaped expandable HTML quote.
        reasoning_sends = [item for item in transport.sent if item["parse_mode"] == "HTML"]
        self.assertTrue(reasoning_sends)
        self.assertIn("<blockquote expandable>", reasoning_sends[0]["text"])
        self.assertIn("&lt;x&gt;", reasoning_sends[0]["text"])
        self.assertIn("token=[redacted]", reasoning_sends[0]["text"])
        self.assertIn("Inspecting widget files", all_text)
        self.assertIn("📖 read path/widget.py", all_text)
        self.assertIn("🖥 shell: pytest -k token=[redacted]", all_text)
        self.assertIn("Final answer text", all_text)
        final = transport.sent[-1]
        self.assertFalse(final["disable_notification"])
        self.assertIn("Draft PR opened", final["text"])
        self.assertIn("https://example.test/pull/77", final["text"])
        self.assertIn("Added widget and tests.", final["text"])
        self.assertIn("server-job-1", final["text"])
        self.assertTrue(all(item["disable_notification"] for item in transport.sent[:-1]))
        self.assertEqual(sum(1 for item in transport.sent if not item["disable_notification"]), 1)
        for secret in (
            "SECRET_FILE_CONTENT_OUTPUT",
            "SECRET_CMD_TOKEN",
            "SECRET_TOOL_OUTPUT",
            "SECRET_VALUE",
            "/very/secret/path",
        ):
            self.assertNotIn(secret, all_text)

        job = runner.job_status("server-job-1")
        self.assertEqual(job["status"], "changed")
        self.assertEqual(job["phase"], "pr_opened")
        self.assertEqual(job["session_id"], "ses_fake_123")
        self.assertEqual(job["url"], "https://example.test/pull/77")
        self.assertEqual(job["last_action"], "text: Final answer text")
        report_path = Path(job["report"])
        self.assertTrue(report_path.is_file())
        report = report_path.read_text(encoding="utf-8")
        self.assertIn("# Autopilot job server-job-1", report)
        self.assertIn("**Session:** ses_fake_123", report)
        self.assertIn("## Phase timeline", report)
        self.assertIn("📖 read path/widget.py", report)
        self.assertIn("🖥 shell: pytest -k token=[redacted]", report)
        self.assertIn("## Tests / checks", report)
        self.assertIn("`pytest -k token=[redacted]`", report)
        self.assertIn("tests/test_widget_extra.py", report)
        self.assertIn("https://example.test/pull/77", report)
        run_log = Path(job["run_log"]).read_text(encoding="utf-8")
        self.assertIn("session: ses_fake_123", run_log)
        self.assertIn('"type": "session.text.delta"', run_log)
        self.assertIn('"type": "session.execution.succeeded"', run_log)

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main([
                "--repo", str(self.repo),
                "--gh-bin", str(self.fake_gh),
                "job", "server-job-1",
            ])
        self.assertEqual(code, 0)
        output = stdout.getvalue()
        self.assertIn("session: ses_fake_123", output)
        self.assertIn(f"report: {report_path}", output)

    def test_server_compact_mode_streams_text_only(self) -> None:
        from tests.test_notifications import RecordingTransport

        client = FakeServerClient(events=server_events())
        transport = RecordingTransport()
        runner = self.make_runner(client, transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="compact")
        self.assertEqual(outcome.status, "changed")
        all_text = transport.join_all
        self.assertIn("Inspecting widget files", all_text)
        self.assertIn("Final answer text", all_text)
        final = transport.sent[-1]
        self.assertFalse(final["disable_notification"])
        self.assertIn("https://example.test/pull/77", final["text"])
        self.assertTrue(all(item["disable_notification"] for item in transport.sent[:-1]))
        self.assertTrue(all(item["parse_mode"] is None for item in transport.sent))
        for hidden in (
            "SECRET_REASONING",
            "📖 read path/widget.py",
            "🖥 shell: pytest",
            "SECRET_FILE_CONTENT_OUTPUT",
            "SECRET_CMD_TOKEN",
        ):
            self.assertNotIn(hidden, all_text)

    def test_server_slim_mode_sends_only_final_with_final_answer(self) -> None:
        from tests.test_notifications import RecordingTransport

        client = FakeServerClient(events=server_events())
        transport = RecordingTransport()
        runner = self.make_runner(client, transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", notify="slim")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(len(transport.sent), 1)
        self.assertEqual(transport.edits, [])
        final = transport.sent[0]
        self.assertFalse(final["disable_notification"])
        self.assertIn("Final answer text", final["text"])
        self.assertIn("Added widget and tests.", final["text"])
        self.assertIn("https://example.test/pull/77", final["text"])
        self.assertNotIn("SECRET_REASONING", final["text"])
        self.assertNotIn("📖 read path/widget.py", final["text"])

    def test_server_off_mode_silent_but_job_and_report_written(self) -> None:
        from tests.test_notifications import RecordingTransport

        client = FakeServerClient(events=server_events())
        transport = RecordingTransport()
        runner = self.make_runner(client, transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Implement widget tests", job_id="server-off-job", notify="off")
        self.assertEqual(outcome.status, "changed")
        self.assertEqual(transport.texts, [])
        job = runner.job_status("server-off-job")
        self.assertEqual(job["session_id"], "ses_fake_123")
        self.assertEqual(job["notify"], "off")
        self.assertTrue(Path(job["report"]).is_file())

    def test_server_timeout_interrupts_and_notifies_final(self) -> None:
        from tests.test_notifications import RecordingTransport

        client = FakeServerClient(hang=True)
        transport = RecordingTransport()
        runner = self.make_runner(client, transport=transport, timeout_minutes=0.002)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Hanging server task", job_id="server-timeout-job", notify="full")
        self.assertEqual(outcome.status, "timeout")
        self.assertTrue(client.interrupted)
        self.assertTrue(Path(outcome.worktree).is_dir())
        final = transport.sent[-1]
        self.assertFalse(final["disable_notification"])
        self.assertIn("Timed out", final["text"])
        self.assertIn("timed out", final["text"])
        job = runner.job_status("server-timeout-job")
        self.assertEqual(job["status"], "timeout")
        self.assertEqual(job["session_id"], "ses_fake_123")
        self.assertTrue(Path(job["report"]).is_file())

    def test_server_failure_notifies_concise_error(self) -> None:
        from tests.test_notifications import RecordingTransport

        client = FakeServerClient(events=server_events(fail=True))
        transport = RecordingTransport()
        runner = self.make_runner(client, transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree("Failing server task", notify="full")
        self.assertEqual(outcome.status, "failed")
        final = transport.sent[-1]
        self.assertFalse(final["disable_notification"])
        self.assertIn("Failed", final["text"])
        self.assertIn("boom", final["text"])
        self.assertNotIn("123456789:", transport.join_all)

    def test_server_secrets_are_redacted_in_messages_report_job_and_raw_log(self) -> None:
        from tests.test_notifications import RecordingTransport

        events = json.loads(json.dumps(server_events()))
        for event in events:
            if event.get("type") in ("session.reasoning.delta", "session.reasoning.ended"):
                event["data"]["delta" if "delta" in event["data"] else "text"] = (
                    "Thinking SERVER_PW_VALUE"
                )
            if event.get("type") == "session.text.delta":
                event["data"]["delta"] = "Final answer SERVER_PW_VALUE"
            if event.get("type") == "session.text.ended":
                event["data"]["text"] = "Final answer SERVER_PW_VALUE"

        class SecretEchoClient(FakeServerClient):
            def send_prompt(self, session_id: str, text: str, *, delivery: str = "queue") -> dict:
                result = super().send_prompt(session_id, text, delivery=delivery)
                assert self.directory is not None
                (self.directory / ".autopilot" / "result.json").write_text(
                    json.dumps({
                        "status": "changed",
                        "title": "Secret echo",
                        "summary": "Done SERVER_PW_VALUE",
                    }),
                    encoding="utf-8",
                )
                return result

        client = SecretEchoClient(events=events, secrets=("SERVER_PW_VALUE",))
        transport = RecordingTransport()
        runner = self.make_runner(client, transport=transport)
        with mock.patch.dict(os.environ, self.env(), clear=False):
            outcome = runner.worktree(
                "Implement widget tests", job_id="server-secret-job", notify="full"
            )
        self.assertEqual(outcome.status, "changed")
        all_text = transport.join_all
        self.assertNotIn("SERVER_PW_VALUE", all_text)
        self.assertIn("[redacted]", all_text)
        job = runner.job_status("server-secret-job")
        self.assertNotIn("SERVER_PW_VALUE", json.dumps(job))
        self.assertIn("[redacted]", job.get("last_action", "") + job.get("message", ""))
        report = Path(job["report"]).read_text(encoding="utf-8")
        self.assertNotIn("SERVER_PW_VALUE", report)
        run_log = Path(job["run_log"]).read_text(encoding="utf-8")
        self.assertNotIn("SERVER_PW_VALUE", run_log)
        self.assertIn("[redacted]", run_log)

    def test_server_transport_missing_config_fails_instead_of_cli(self) -> None:
        runner = LocalRunner(
            self.repo,
            opencode_bin="opencode-not-used",
            gh_bin=str(self.fake_gh),
            timeout_minutes=1,
        )
        empty_home = self.root / "empty-home"
        empty_home.mkdir()
        env = {
            "HOME": str(empty_home),
            "AUTOPILOT_OPENCODE_TRANSPORT": "server",
            "AUTOPILOT_TELEGRAM_BOT_TOKEN": "",
            "AUTOPILOT_TELEGRAM_CHAT_ID": "",
            "TELEGRAM_BOT_TOKEN": "",
            "TELEGRAM_ALLOWED_USER_ID": "",
        }
        for key in (
            "AUTOPILOT_OPENCODE_URL", "OPENCODE_API_URL",
            "AUTOPILOT_OPENCODE_PASSWORD", "OPENCODE_SERVER_PASSWORD",
            "XDG_STATE_HOME",
        ):
            env[key] = ""
        with mock.patch.dict(os.environ, env, clear=False):
            outcome = runner.worktree("Task without server")
        self.assertEqual(outcome.status, "failed")
        self.assertIn("not configured", runner._last_agent_error or "")
        if outcome.report:
            self.assertIn("not configured", Path(outcome.report).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
