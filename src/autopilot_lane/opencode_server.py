"""Minimal stdlib client for the OpenCode v2 local server + event stream.

The interactive OpenCode Telegram bot talks to a local OpenCode v2 HTTP server
(discovered through the per-user service registry and authenticated with HTTP
Basic ``opencode:<password>``) and subscribes to ``/api/event`` as an SSE
stream. This module implements the small subset the local runner needs:

* server discovery/configuration (service registry, config, env overrides;
  credentials are never printed or logged),
* session creation in the active worktree directory with agent/model
  selection and prompt submission,
* SSE parsing, session abort/interrupt, and deterministic headless permission
  auto-approval (reply ``once`` to ``permission.asked``, mirroring ``--auto``
  without widening explicitly denied rules),
* parsing raw v2 events (and v1-style part snapshots) into safe internal
  events: assistant text and reasoning blocks, compact tool calls with inputs
  only (never outputs/content/patches), steps, errors and completion/idle.

Stdlib only. See ``docs/AUTOPILOT.md`` for usage and conventions.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from .agent_output import (
    format_tool_info,
    safe_tool_action,
    sanitize_text,
)

DEFAULT_SERVER_URL = "http://127.0.0.1:49374"
DEFAULT_USERNAME = "opencode"
DEFAULT_TRANSPORT = "auto"
TRANSPORTS = ("auto", "server", "cli")

SESSION_ID_RE = re.compile(r"^ses_[A-Za-z0-9_-]{1,64}$")
SESSION_UI_NAMESPACE = "sessionUi"
MAX_SESSION_TAGS = 8
MAX_SESSION_TAG_LENGTH = 32


def is_valid_session_id(value: Any) -> bool:
    """Return True for a short safe OpenCode session id (``ses_...``)."""

    return isinstance(value, str) and bool(SESSION_ID_RE.fullmatch(value))


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def sanitize_session_metadata(metadata: Any) -> dict[str, Any]:
    """Validate untrusted session metadata against the ``sessionUi`` contract.

    Optional generic metadata shape::

        {"sessionUi": {"origin"?: "ses_...", "interactive"?: false,
                       "tags"?: ["queue", "issue:16", "research", "cli"]}}

    Unknown namespaces/fields and invalid values are ignored; an empty result
    means no metadata should be sent (ordinary session).
    """

    if not isinstance(metadata, Mapping):
        return {}
    session_ui = metadata.get(SESSION_UI_NAMESPACE)
    if not isinstance(session_ui, Mapping):
        return {}
    cleaned: dict[str, Any] = {}
    origin = session_ui.get("origin")
    if is_valid_session_id(origin):
        cleaned["origin"] = origin
    interactive = session_ui.get("interactive")
    if isinstance(interactive, bool):
        cleaned["interactive"] = interactive
    raw_tags = session_ui.get("tags")
    if isinstance(raw_tags, (list, tuple)):
        tags: list[str] = []
        for tag in raw_tags:
            if len(tags) >= MAX_SESSION_TAGS:
                break
            if (
                isinstance(tag, str)
                and 0 < len(tag) <= MAX_SESSION_TAG_LENGTH
                and tag.strip()
                and not _has_control_chars(tag)
                and tag not in tags
            ):
                tags.append(tag)
        if tags:
            cleaned["tags"] = tags
    if not cleaned:
        return {}
    return {SESSION_UI_NAMESPACE: cleaned}


class OpenCodeServerError(RuntimeError):
    """Safe, user-facing OpenCode server error (never contains secrets)."""


@dataclass(frozen=True)
class ServerConfig:
    url: str
    username: str = DEFAULT_USERNAME
    password: str = field(repr=False, default="")
    source: str = ""

    def __repr__(self) -> str:
        host = self.url
        try:
            parsed = urllib.parse.urlsplit(self.url)
            host = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
        except ValueError:
            host = "<url>"
        return f"ServerConfig(url={host!r}, username={self.username!r}, password=<redacted>)"

    @property
    def secrets(self) -> tuple[str, ...]:
        return (self.password,) if self.password else ()


def _expand_path(value: Any, home: Path) -> Path:
    raw = str(value)
    if raw == "~":
        return home
    if raw.startswith("~/"):
        return home / raw[2:]
    return Path(raw).expanduser()


def _read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _first_line(path: Path) -> str:
    for line in _read_text_file(path).splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _load_service_file(path: Path) -> dict[str, Any]:
    text = _read_text_file(path)
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def resolve_transport(
    opencode_cfg: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve server-vs-CLI transport (auto/server/cli)."""

    cfg = opencode_cfg or {}
    env_map = os.environ if env is None else env
    raw = (
        env_map.get("AUTOPILOT_OPENCODE_TRANSPORT")
        or cfg.get("transport")
        or DEFAULT_TRANSPORT
    )
    value = str(raw or DEFAULT_TRANSPORT).strip().lower()
    return value if value in TRANSPORTS else DEFAULT_TRANSPORT


def resolve_server_config(
    opencode_cfg: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> ServerConfig | None:
    """Discover the local OpenCode v2 server endpoint and credentials.

    Precedence: environment overrides, project config (``opencode.*``), then
    the registered service file (``$XDG_STATE_HOME/opencode/service.json`` or
    ``~/.local/state/opencode/service.json``), then the legacy
    ``~/.config/opencode/service.json``. Returns ``None`` when no usable
    endpoint/password is available (caller falls back to the CLI route).
    """

    cfg = opencode_cfg or {}
    env_map = os.environ if env is None else env
    if home is None:
        env_home = env_map.get("HOME")
        home = Path(env_home) if env_home else Path.home()

    state_home = env_map.get("XDG_STATE_HOME")
    state_dir = Path(state_home) if state_home else (home / ".local" / "state")
    service_paths: list[tuple[Path, str]] = []
    explicit_service = cfg.get("service_file")
    if isinstance(explicit_service, str) and explicit_service.strip():
        service_paths.append((_expand_path(explicit_service, home), "config"))
    else:
        service_paths.append((state_dir / "opencode" / "service.json", "state"))
        service_paths.append((home / ".config" / "opencode" / "service.json", "legacy"))

    service: dict[str, Any] = {}
    service_source = ""
    for path, source in service_paths:
        data = _load_service_file(path)
        if data:
            service = data
            service_source = source
            break

    url = ""
    for key in ("AUTOPILOT_OPENCODE_URL", "OPENCODE_API_URL"):
        value = env_map.get(key)
        if isinstance(value, str) and value.strip():
            url = value.strip()
            break
    if not url and isinstance(cfg.get("url"), str) and str(cfg.get("url")).strip():
        url = str(cfg.get("url")).strip()
    if not url and isinstance(service.get("url"), str) and service["url"].strip():
        url = service["url"].strip()
    if not url and service_source == "legacy" and service.get("password"):
        url = DEFAULT_SERVER_URL
    if not url:
        return None

    password = ""
    for key in ("AUTOPILOT_OPENCODE_PASSWORD", "OPENCODE_SERVER_PASSWORD"):
        value = env_map.get(key)
        if isinstance(value, str) and value.strip():
            password = value.strip()
            break
    if not password and isinstance(cfg.get("password_file"), str) and str(cfg.get("password_file")).strip():
        password = _first_line(_expand_path(cfg["password_file"], home))
    if not password and isinstance(service.get("password"), str):
        password = str(service["password"]).strip()
    if not password:
        return None

    username = ""
    for key in ("AUTOPILOT_OPENCODE_USERNAME", "OPENCODE_SERVER_USERNAME"):
        value = env_map.get(key)
        if isinstance(value, str) and value.strip():
            username = value.strip()
            break
    if not username and isinstance(cfg.get("username"), str) and str(cfg.get("username")).strip():
        username = str(cfg.get("username")).strip()
    if not username and isinstance(service.get("username"), str) and service["username"].strip():
        username = service["username"].strip()
    if not username:
        username = DEFAULT_USERNAME

    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in ("http", "https"):
        return None
    return ServerConfig(url=url.rstrip("/"), username=username, password=password, source=service_source or "env")


def parse_model_ref(model: Any) -> dict[str, str] | None:
    """Parse ``provider/model[#variant]`` into a v2 Model.Ref dict."""

    if not isinstance(model, str) or not model.strip():
        return None
    raw = model.strip()
    variant = ""
    if "#" in raw:
        raw, _, variant = raw.partition("#")
    provider, sep, model_id = raw.partition("/")
    if not sep or not provider or not model_id:
        return None
    ref: dict[str, str] = {"providerID": provider, "id": model_id}
    if variant:
        ref["variant"] = variant
    return ref


def parse_sse_lines(
    lines: Any,
    *,
    on_activity: Callable[[], None] | None = None,
) -> Iterator[dict[str, Any]]:
    """Parse an SSE line stream into JSON event objects."""

    data_lines: list[str] = []

    def flush() -> dict[str, Any] | None:
        if not data_lines:
            return None
        payload = "\n".join(data_lines)
        data_lines.clear()
        try:
            parsed = json.loads(payload)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    for raw in lines:
        if isinstance(raw, bytes):
            line = raw.decode("utf-8", errors="replace")
        else:
            line = str(raw)
        line = line.rstrip("\r\n")
        if line == "":
            event = flush()
            if event is not None:
                yield event
            continue
        if line.startswith(":"):
            if on_activity:
                on_activity()
            continue
        field, separator, value = line.partition(":")
        if separator and value.startswith(" "):
            value = value[1:]
        if field == "data":
            data_lines.append(value)
        # event/id/retry fields are metadata; ignore unknown fields.
    event = flush()
    if event is not None:
        yield event


class OpenCodeV2Client:
    """Small HTTP/SSE client for the OpenCode v2 local server API."""

    def __init__(
        self,
        server: ServerConfig,
        *,
        timeout: float = 10.0,
        stream_timeout: float = 600.0,
        urlopen: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] | None = None,
        reconnect_delay: float = 0.5,
    ) -> None:
        self.server = server
        self.timeout = float(timeout)
        self.stream_timeout = float(stream_timeout)
        self._urlopen = urlopen or urllib.request.urlopen
        self._sleep = sleep or time.sleep
        self.reconnect_delay = max(0.0, float(reconnect_delay))
        self._stream_lock = threading.Lock()
        self._active_response: Any = None
        self.stream_opened = threading.Event()

    def __repr__(self) -> str:  # never expose credentials
        return f"OpenCodeV2Client(server={self.server!r})"

    @property
    def secrets(self) -> tuple[str, ...]:
        return self.server.secrets

    def _auth_headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.server.password:
            raw = f"{self.server.username}:{self.server.password}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        if extra:
            headers.update(extra)
        return headers

    def _request(
        self,
        method: str,
        path: str,
        body: Any | None = None,
        *,
        query: Mapping[str, Any] | None = None,
        timeout: float | None = None,
        accept: str = "application/json",
    ) -> Any:
        url = self.server.url + path
        if query:
            filtered = {key: value for key, value in query.items() if value is not None}
            if filtered:
                url += "?" + urllib.parse.urlencode(filtered, doseq=True)
        headers = self._auth_headers({"Accept": accept})
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            response = self._urlopen(request, timeout=self.timeout if timeout is None else timeout)
            try:
                raw = response.read()
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                raw_error = exc.read()
                parsed_error = json.loads(raw_error.decode("utf-8")) if raw_error else {}
                if isinstance(parsed_error, dict):
                    error = parsed_error.get("error") if isinstance(parsed_error.get("error"), dict) else parsed_error
                    detail = str(error.get("message") or error.get("_tag") or parsed_error.get("message") or "")
            except Exception:
                detail = ""
            detail = sanitize_text(detail, max_length=160, secrets=self.secrets)
            raise OpenCodeServerError(
                f"OpenCode server HTTP {exc.code} for {method} {path}" + (f": {detail}" if detail else "")
            ) from None
        except Exception as exc:  # URLError/TimeoutError/OSError - never leak URL/credentials
            raise OpenCodeServerError(
                f"OpenCode server request failed for {method} {path}: {type(exc).__name__}"
            ) from None
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise OpenCodeServerError(f"OpenCode server returned invalid JSON for {method} {path}") from exc

    # -- API methods -----------------------------------------------------

    def health(self) -> dict[str, Any]:
        result = self._request("GET", "/api/info", timeout=min(self.timeout, 2.0))
        return result if isinstance(result, dict) else {}

    def create_session(
        self,
        directory: str | Path,
        *,
        agent: str | None = None,
        model: Any | None = None,
        title: str | None = None,
        permissions: Any | None = None,
        metadata: Any | None = None,
    ) -> str:
        body: dict[str, Any] = {"location": {"directory": str(directory)}}
        if agent:
            body["agent"] = agent
        if model:
            ref = model if isinstance(model, dict) else parse_model_ref(model)
            if ref:
                body["model"] = ref
        if title:
            body["title"] = title
        if permissions is not None:
            body["permissions"] = permissions
        if metadata is not None:
            cleaned_metadata = sanitize_session_metadata(metadata)
            if cleaned_metadata:
                body["metadata"] = cleaned_metadata
        result = self._request("POST", "/api/session", body=body)
        data = result.get("data") if isinstance(result, dict) and isinstance(result.get("data"), dict) else result
        session_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(session_id, str) or not session_id:
            raise OpenCodeServerError("OpenCode server did not return a session id")
        return session_id

    def switch_agent(self, session_id: str, agent: str) -> None:
        quoted = urllib.parse.quote(session_id, safe="")
        self._request("POST", f"/api/session/{quoted}/agent", body={"agent": agent})

    def switch_model(self, session_id: str, model: Any) -> None:
        ref = model if isinstance(model, dict) else parse_model_ref(model)
        if not ref:
            return
        quoted = urllib.parse.quote(session_id, safe="")
        self._request("POST", f"/api/session/{quoted}/model", body={"model": ref})

    def send_prompt(self, session_id: str, text: str, *, delivery: str = "queue") -> Any:
        quoted = urllib.parse.quote(session_id, safe="")
        result = self._request(
            "POST",
            f"/api/session/{quoted}/prompt",
            body={"text": text, "delivery": delivery},
        )
        if isinstance(result, dict) and "data" in result:
            return result["data"]
        return result

    def send_synthetic(
        self,
        session_id: str,
        text: str,
        *,
        metadata: Any | None = None,
        delivery: str | None = None,
        resume: bool | None = None,
    ) -> Any:
        quoted = urllib.parse.quote(session_id, safe="")
        body: dict[str, Any] = {"text": text}
        if metadata is not None:
            cleaned_metadata = sanitize_session_metadata(metadata)
            if cleaned_metadata:
                body["metadata"] = cleaned_metadata
        if delivery is not None:
            body["delivery"] = delivery
        if resume is not None:
            body["resume"] = bool(resume)
        result = self._request("POST", f"/api/session/{quoted}/synthetic", body=body)
        if isinstance(result, dict) and "data" in result:
            return result["data"]
        return result

    def interrupt_session(self, session_id: str) -> bool:
        quoted = urllib.parse.quote(session_id, safe="")
        try:
            self._request("POST", f"/api/session/{quoted}/interrupt")
            return True
        except OpenCodeServerError:
            return False

    def reply_permission(self, session_id: str, request_id: str, decision: str = "once") -> bool:
        quoted_session = urllib.parse.quote(session_id, safe="")
        quoted_request = urllib.parse.quote(request_id, safe="")
        self._request(
            "POST",
            f"/api/session/{quoted_session}/permission/{quoted_request}/reply",
            body={"decision": decision},
        )
        return True

    def get_session(self, session_id: str) -> dict[str, Any]:
        quoted = urllib.parse.quote(session_id, safe="")
        result = self._request("GET", f"/api/session/{quoted}")
        data = result.get("data") if isinstance(result, dict) and isinstance(result.get("data"), dict) else result
        return data if isinstance(data, dict) else {}

    # -- SSE event stream ------------------------------------------------

    def _open_event_response(self) -> Any:
        request = urllib.request.Request(
            self.server.url + "/api/event",
            headers=self._auth_headers({"Accept": "text/event-stream"}),
            method="GET",
        )
        response = self._urlopen(request, timeout=self.stream_timeout)
        with self._stream_lock:
            self._active_response = response
        return response

    def close_event_stream(self) -> None:
        with self._stream_lock:
            response = self._active_response
            self._active_response = None
        close = getattr(response, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    def stream_events(self, stop_event: threading.Event | None = None) -> Iterator[dict[str, Any]]:
        """Yield raw OpenCode v2 events, reconnecting until *stop_event* is set."""

        first = True
        while not (stop_event is not None and stop_event.is_set()):
            response = None
            try:
                response = self._open_event_response()
                self.stream_opened.set()
                if not first:
                    yield {
                        "id": f"client:reconnect:{time.time()}",
                        "type": "server.connected",
                        "data": {"reconnected": True},
                    }
                first = False
                lines = _iter_response_lines(response)
                for event in parse_sse_lines(lines):
                    if stop_event is not None and stop_event.is_set():
                        break
                    yield event
                if stop_event is not None and stop_event.is_set():
                    break
            except Exception as exc:
                if stop_event is not None and stop_event.is_set():
                    break
                first = False
                yield {
                    "id": f"client:stream-error:{time.time()}",
                    "type": "client.stream_error",
                    "data": {"error": type(exc).__name__},
                }
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
                with self._stream_lock:
                    if self._active_response is response:
                        self._active_response = None
            if stop_event is not None and stop_event.is_set():
                break
            if self.reconnect_delay > 0:
                self._sleep(self.reconnect_delay)


def _iter_response_lines(response: Any) -> Iterator[Any]:
    readline = getattr(response, "readline", None)
    if callable(readline):
        while True:
            line = readline()
            if not line:
                break
            yield line
        return
    for line in response:
        yield line


# -- v2 event translation into safe internal events -------------------------

_TOOL_NAME_MAP = {"shell": "bash", "subagent": "task", "patch": "apply_patch"}


def _map_tool_name(name: Any) -> str:
    raw = str(name or "").strip()
    return _TOOL_NAME_MAP.get(raw, raw)


def _normalize_tool_input(tool: str, input_data: Any) -> dict[str, Any]:
    if not isinstance(input_data, Mapping):
        return {}
    result = dict(input_data)
    if not isinstance(result.get("filePath"), str) and isinstance(result.get("path"), str):
        result["filePath"] = result["path"]
    if tool == "task" and not isinstance(result.get("subagent_type"), str):
        agent = result.get("agent") or result.get("subagent") or result.get("type")
        if isinstance(agent, str):
            result["subagent_type"] = agent
    if tool == "apply_patch" and not isinstance(result.get("patchText"), str):
        patch = result.get("patch") or result.get("text")
        if isinstance(patch, str):
            result["patchText"] = patch
    return result


def _extract_error_message(error: Any, *, secrets: tuple[str, ...] = ()) -> str:
    message = ""
    if isinstance(error, dict):
        data = error.get("data")
        if isinstance(data, dict):
            message = str(data.get("message") or "")
        if not message:
            message = str(error.get("message") or error.get("name") or error.get("type") or "")
    elif isinstance(error, str):
        message = error
    return sanitize_text(message, max_length=240, secrets=secrets) or "agent error"


class V2EventTranslator:
    """Translate raw OpenCode v2 (and v1-snapshot) events into safe events.

    Output event kinds consumed by the runner/journal:

    ``connected``, ``permission``, ``step``, ``text_start``/``text_delta``/
    ``text_snapshot``/``text_end``, ``reasoning_start``/``reasoning_delta``/
    ``reasoning_snapshot``/``reasoning_end``, ``tool``, ``error``,
    ``subagent_start``, ``subagent_end`` and ``idle``.

    Child sessions are linked from ``session.created`` (``parentID``) and task
    tool metadata (``metadata.sessionID``); known root/child events are relayed
    with ``session_id``/``subagent_id`` labels while unknown sessions are
    ignored (with a small pending buffer so a child event arriving before its
    link is not lost). Synthetic/ignored text parts are dropped; repeated full
    snapshots are deduplicated against streamed deltas; tool events never carry
    tool output, content, patches or raw provider metadata (only the compact
    line/action derived by :func:`format_tool_info` / :func:`safe_tool_action`).
    """

    MAX_PENDING_PER_SESSION = 100
    MAX_SUBAGENTS = 64

    def __init__(
        self,
        session_id: str | None = None,
        *,
        secrets: tuple[str, ...] | list[str] = (),
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.session_id = session_id
        self.secrets = tuple(str(secret) for secret in secrets if secret)
        self._clock = clock or time.time
        self.step = 0
        self.last_error: str | None = None
        self._connected = False
        self._blocks: dict[str, dict[str, Any]] = {}
        self._block_order: list[str] = []
        self._synthetic_parts: set[str] = set()
        self._part_kinds: dict[str, str] = {}
        self._tools: dict[str, dict[str, Any]] = {}
        self._last_text: str = ""
        self._idle_outcome: str | None = None
        self._idle_sent = False
        self._sessions: dict[str, dict[str, Any]] = {}
        self._pending_events: dict[str, list[dict[str, Any]]] = {}
        self._pending_creates: list[dict[str, Any]] = []

    @property
    def final_text(self) -> str:
        return self._last_text

    @property
    def idle_outcome(self) -> str | None:
        return self._idle_outcome

    @property
    def subagents(self) -> dict[str, dict[str, Any]]:
        return {key: dict(value) for key, value in self._sessions.items()}

    def belongs_to_job(self, session_id: str | None) -> bool:
        if not session_id or not self.session_id:
            return True
        return session_id == self.session_id or session_id in self._sessions

    def _data(self, event: Mapping[str, Any]) -> dict[str, Any]:
        data = event.get("data")
        if isinstance(data, dict):
            return data
        props = event.get("properties")
        if isinstance(props, dict):
            return props
        return {}

    def _event_session_id(self, event: Mapping[str, Any]) -> str | None:
        data = self._data(event)
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        part = data.get("part") if isinstance(data.get("part"), dict) else {}
        props = event.get("properties") if isinstance(event.get("properties"), dict) else {}
        for candidate in (
            data.get("sessionID"),
            data.get("sessionId"),
            info.get("sessionID"),
            info.get("id") if info else None,
            part.get("sessionID"),
            part.get("sessionId"),
            props.get("sessionID"),
            props.get("sessionId"),
        ):
            if isinstance(candidate, str) and candidate:
                return candidate
        return None

    def _belongs(self, event: Mapping[str, Any]) -> bool:
        if not self.session_id:
            return True
        sid = self._event_session_id(event)
        return sid is None or self.belongs_to_job(sid)

    def _sanitize(self, text: str, max_length: int = 200) -> str:
        return sanitize_text(text, max_length=max_length, secrets=self.secrets)

    def _block_key(self, kind: str, data: Mapping[str, Any]) -> str:
        message_id = str(data.get("assistantMessageID") or data.get("messageID") or "")
        ordinal = data.get("ordinal")
        if ordinal is None:
            ordinal = 0
        return f"{message_id}:{kind}:{ordinal}"

    @staticmethod
    def _context_fields(session_id: str | None, subagent_id: str | None) -> dict[str, Any]:
        fields: dict[str, Any] = {}
        if session_id:
            fields["session_id"] = session_id
        if subagent_id:
            fields["subagent_id"] = subagent_id
        return fields

    def _handle_block(
        self,
        kind: str,
        key: str,
        *,
        started: bool = False,
        delta: str | None = None,
        text: str | None = None,
        ended: bool = False,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        context = self._context_fields(session_id, subagent_id)
        block = self._blocks.get(key)
        if block is not None and block["ended"]:
            return events
        if block is None:
            if not started and delta is None and text is None and not ended:
                return events
            block = {
                "kind": kind,
                "id": key,
                "text": "",
                "ended": False,
                "session_id": session_id,
                "subagent_id": subagent_id,
            }
            self._blocks[key] = block
            self._block_order.append(key)
            events.append({"kind": f"{kind}_start", "id": key, **context})
        if delta is not None and isinstance(delta, str) and delta:
            block["text"] = str(block["text"]) + delta
            events.append({"kind": f"{kind}_delta", "id": key, "delta": delta, **context})
        if text is not None:
            full = str(text)
            if full != block["text"]:
                if block["text"] == "":
                    block["text"] = full
                    if not ended and full:
                        events.append({"kind": f"{kind}_delta", "id": key, "delta": full, **context})
                elif full.startswith(str(block["text"])):
                    suffix = full[len(str(block["text"])):]
                    block["text"] = full
                    if suffix:
                        events.append({"kind": f"{kind}_delta", "id": key, "delta": suffix, **context})
                else:
                    block["text"] = full
                    events.append({"kind": f"{kind}_snapshot", "id": key, "text": full, **context})
        if ended:
            block["ended"] = True
            events.append({"kind": f"{kind}_end", "id": key, "text": block["text"], **context})
            if (
                kind == "text"
                and not subagent_id
                and str(block["text"]).strip()
            ):
                self._last_text = str(block["text"])
        return events

    def _close_open_blocks(
        self,
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for key in self._block_order:
            block = self._blocks.get(key)
            if block is None or block["ended"]:
                continue
            if session_id is not None and block.get("session_id") != session_id:
                continue
            if subagent_id is not None and block.get("subagent_id") != subagent_id:
                continue
            block["ended"] = True
            kind = block["kind"]
            context = self._context_fields(
                block.get("session_id"), block.get("subagent_id")
            )
            events.append({"kind": f"{kind}_end", "id": key, "text": block["text"], **context})
            if (
                kind == "text"
                and not block.get("subagent_id")
                and str(block["text"]).strip()
            ):
                self._last_text = str(block["text"])
        return events

    @staticmethod
    def _tool_state(status: Any) -> str:
        value = str(status or "").lower()
        if value in ("failed", "error", "rejected"):
            return "error"
        if value in ("completed", "success", "succeeded", "done"):
            return "completed"
        return "running"

    def _emit_tool(
        self,
        call_id: str,
        name: str,
        input_data: Any,
        metadata: Any,
        status: str,
        *,
        raw_part: Mapping[str, Any] | None = None,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if raw_part is not None:
            part = raw_part
        else:
            tool = _map_tool_name(name)
            normalized = _normalize_tool_input(tool, input_data)
            meta = dict(metadata) if isinstance(metadata, Mapping) else {}
            part = {
                "tool": tool,
                "state": {
                    "status": status,
                    "input": normalized,
                    "metadata": meta,
                },
            }
        line = format_tool_info(part)
        action = safe_tool_action(part)
        if not line and not action:
            return []
        line = sanitize_text(line or action or "tool", max_length=160, secrets=self.secrets)
        action = sanitize_text(action or line, max_length=160, secrets=self.secrets)
        state = self._tool_state(status)
        previous = self._tools.get(call_id)
        if (
            previous is not None
            and previous.get("emitted_line") == line
            and previous.get("emitted_action") == action
            and previous.get("emitted_state") == state
        ):
            return []
        if previous is None:
            previous = {}
            self._tools[call_id] = previous
        previous["emitted_line"] = line
        previous["emitted_action"] = action
        previous["emitted_state"] = state
        previous["status"] = status
        event: dict[str, Any] = {
            "kind": "tool",
            "call_id": call_id,
            "line": line,
            "action": action,
            "state": state,
        }
        event.update(self._context_fields(session_id, subagent_id))
        return [event]

    def _finish(self, outcome: str, error: str | None = None) -> list[dict[str, Any]]:
        if self._idle_sent:
            return []
        events: list[dict[str, Any]] = []
        if error:
            cleaned = self._sanitize(error, 240) or "agent error"
            self.last_error = cleaned
            events.append({"kind": "error", "message": cleaned})
        events.extend(self._close_open_blocks())
        self._idle_sent = True
        self._idle_outcome = outcome
        events.append({"kind": "idle", "outcome": outcome})
        return events

    # -- child/subagent tracking ------------------------------------------

    def _register_child(
        self,
        child_id: Any,
        parent_id: Any,
        *,
        description: Any = "",
        agent: Any = None,
        model: Any = None,
        source: str = "",
    ) -> list[dict[str, Any]]:
        child = str(child_id or "").strip()
        parent = str(parent_id or "").strip()
        if not child or not parent or not self.session_id:
            return []
        if child == self.session_id or child in self._sessions:
            return []
        if len(self._sessions) >= self.MAX_SUBAGENTS:
            return []
        if parent != self.session_id and parent not in self._sessions:
            return []
        parent_info = self._sessions.get(parent) or {}
        root_id = str(parent_info.get("root_id") or self.session_id)
        depth = int(parent_info.get("depth") or 0) + 1 if parent != self.session_id else 1
        if parent == self.session_id:
            root_id = self.session_id
        agent_text = ""
        if isinstance(agent, str):
            agent_text = self._sanitize(agent, 80)
        elif isinstance(agent, Mapping):
            agent_text = self._sanitize(str(agent.get("name") or agent.get("id") or ""), 80)
        model_text = ""
        if isinstance(model, str):
            model_text = self._sanitize(model, 120)
        elif isinstance(model, Mapping):
            provider = str(model.get("providerID") or model.get("provider") or "")
            model_id = str(model.get("id") or model.get("modelID") or model.get("name") or "")
            model_text = self._sanitize(f"{provider}/{model_id}".strip("/"), 120)
        description_text = self._sanitize(str(description or ""), 200)
        if not description_text:
            description_text = agent_text or f"subagent {child[:12]}"
        started = float(self._clock())
        info = {
            "parent_id": parent,
            "root_id": root_id,
            "description": description_text,
            "agent": agent_text,
            "model": model_text,
            "depth": depth,
            "status": "running",
            "started_ts": started,
            "ended_ts": None,
            "source": source,
        }
        self._sessions[child] = info
        event: dict[str, Any] = {
            "kind": "subagent_start",
            "subagent_id": child,
            "parent_session_id": parent,
            "root_session_id": root_id,
            "description": description_text,
            "depth": depth,
            "session_id": root_id,
        }
        if agent_text:
            event["agent"] = agent_text
        if model_text:
            event["model"] = model_text
        events = [event]
        pending = self._pending_events.pop(child, [])
        for pending_event in pending:
            events.extend(self.feed(pending_event))
        if self._pending_creates:
            deferred: list[dict[str, Any]] = []
            ready: list[dict[str, Any]] = []
            for pending_data in self._pending_creates:
                info = (
                    pending_data.get("info")
                    if isinstance(pending_data.get("info"), Mapping)
                    else pending_data
                )
                pending_parent = (
                    info.get("parentID")
                    or info.get("parentId")
                    or info.get("parent_id")
                    or pending_data.get("parentID")
                    or pending_data.get("parentId")
                )
                if str(pending_parent or "") in ([self.session_id, child] + list(self._sessions)):
                    ready.append(pending_data)
                else:
                    deferred.append(pending_data)
            self._pending_creates = deferred
            for pending_data in ready:
                events.extend(self._handle_session_created(pending_data))
        return events

    def _handle_session_created(self, data: Mapping[str, Any]) -> list[dict[str, Any]]:
        info = data.get("info") if isinstance(data.get("info"), Mapping) else data
        child = info.get("id") or info.get("sessionID") or data.get("sessionID")
        parent = (
            info.get("parentID")
            or info.get("parentId")
            or info.get("parent_id")
            or data.get("parentID")
            or data.get("parentId")
        )
        if not child or not parent:
            return []
        if str(child) == str(self.session_id):
            return []
        parent_text = str(parent)
        if (
            parent_text != self.session_id
            and parent_text not in self._sessions
        ):
            if len(self._pending_creates) < self.MAX_SUBAGENTS:
                self._pending_creates.append(dict(data))
            return []
        return self._register_child(
            child,
            parent,
            description=info.get("title") or info.get("description") or data.get("title") or "",
            agent=info.get("agent") or data.get("agent"),
            model=info.get("model") or data.get("model"),
            source="session.created",
        )

    def _link_task_tool(
        self,
        name: Any,
        input_data: Any,
        metadata: Any,
        parent_session: str | None,
        data: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        tool_name = _map_tool_name(name)
        if tool_name not in ("task", "subagent"):
            return []
        meta = metadata if isinstance(metadata, Mapping) else {}
        info = input_data if isinstance(input_data, Mapping) else {}
        child = (
            meta.get("sessionID")
            or meta.get("sessionId")
            or meta.get("childSessionID")
            or meta.get("subagentSessionID")
            or (data or {}).get("childSessionID")
        )
        if not isinstance(child, str) or not child:
            return []
        normalized = _normalize_tool_input(tool_name, info)
        description = (
            normalized.get("description")
            or normalized.get("title")
            or meta.get("description")
            or normalized.get("subagent_type")
            or ""
        )
        agent = (
            normalized.get("subagent_type")
            or normalized.get("agent")
            or meta.get("agent")
            or ""
        )
        model = meta.get("model") or meta.get("modelID") or ""
        return self._register_child(
            child,
            parent_session or self.session_id,
            description=description,
            agent=agent,
            model=model,
            source="task.tool",
        )

    def _finish_child(self, session_id: str, outcome: str, error: str | None = None) -> list[dict[str, Any]]:
        info = self._sessions.get(session_id)
        if info is None or info.get("status") != "running":
            return []
        info["status"] = outcome
        closed = self._close_open_blocks(
            session_id=session_id, subagent_id=session_id
        )
        # Also close blocks recorded for the child with only subagent_id set.
        if not closed:
            closed = self._close_open_blocks(subagent_id=session_id)
        if outcome == "failed":
            status = "error"
        elif outcome == "interrupted":
            status = "interrupted"
        else:
            status = "completed"
        ended = float(self._clock())
        info["ended_ts"] = ended
        started = info.get("started_ts")
        elapsed = None
        if isinstance(started, (int, float)) and ended >= started:
            elapsed = round(max(0.0, ended - float(started)), 1)
        event: dict[str, Any] = {
            "kind": "subagent_end",
            "subagent_id": session_id,
            "status": status,
            "session_id": info.get("root_id") or self.session_id,
        }
        if status == "error":
            cleaned = self._sanitize(error or "subagent failed", 240) or "subagent failed"
            event["error"] = cleaned
        if elapsed is not None:
            event["elapsed_seconds"] = elapsed
        return [*closed, event]

    def _buffer_unknown(self, session_id: str, event: Mapping[str, Any]) -> None:
        if len(self._pending_events) >= self.MAX_SUBAGENTS * 4 and session_id not in self._pending_events:
            return
        pending = self._pending_events.setdefault(session_id, [])
        if len(pending) < self.MAX_PENDING_PER_SESSION:
            pending.append(dict(event))

    # -- feed -------------------------------------------------------------

    def feed(self, event: Mapping[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(event, Mapping):
            return []
        event_type = str(event.get("type") or "")
        if not event_type:
            return []
        data = self._data(event)
        if event_type == "session.created":
            return self._handle_session_created(data)
        if event_type not in ("server.connected", "server.heartbeat"):
            sid = self._event_session_id(event)
            if (
                self.session_id
                and sid
                and sid != self.session_id
                and sid not in self._sessions
                and (
                    event_type.startswith("session.")
                    or event_type.startswith("message.")
                    or event_type in ("permission.asked", "session.error")
                )
            ):
                self._buffer_unknown(sid, event)
                return []
            if not self._belongs(event):
                return []
        sid, subagent_id = self._detect_context(event)
        context = self._context_fields(sid, subagent_id)

        if event_type == "server.heartbeat":
            return []
        if event_type == "server.connected":
            reconnected = bool(self._connected) or bool(data.get("reconnected"))
            self._connected = True
            return [{"kind": "connected", "reconnected": reconnected}]
        if event_type == "permission.asked":
            request_id = data.get("id") or event.get("id")
            session_id = data.get("sessionID") or sid or self.session_id
            if not request_id:
                return []
            return [
                {
                    "kind": "permission",
                    "request_id": str(request_id),
                    "session_id": str(session_id or ""),
                    "action": str(data.get("action") or data.get("permission") or ""),
                }
            ]
        if event_type in ("session.text.started", "session.text.delta", "session.text.ended"):
            key = self._block_key("text", data)
            self._part_kinds[key] = "text"
            if event_type.endswith(".started"):
                return self._handle_block(
                    "text", key, started=True,
                    session_id=sid, subagent_id=subagent_id,
                )
            if event_type.endswith(".delta"):
                return self._handle_block(
                    "text", key, started=True, delta=data.get("delta"),
                    session_id=sid, subagent_id=subagent_id,
                )
            return self._handle_block(
                "text", key, started=True, text=data.get("text"), ended=True,
                session_id=sid, subagent_id=subagent_id,
            )
        if event_type in ("session.reasoning.started", "session.reasoning.delta", "session.reasoning.ended"):
            key = self._block_key("reasoning", data)
            self._part_kinds[key] = "reasoning"
            if event_type.endswith(".started"):
                return self._handle_block(
                    "reasoning", key, started=True,
                    session_id=sid, subagent_id=subagent_id,
                )
            if event_type.endswith(".delta"):
                return self._handle_block(
                    "reasoning", key, started=True, delta=data.get("delta"),
                    session_id=sid, subagent_id=subagent_id,
                )
            return self._handle_block(
                "reasoning", key, started=True, text=data.get("text"), ended=True,
                session_id=sid, subagent_id=subagent_id,
            )
        if event_type == "session.tool.input.started":
            call_id = str(data.get("id") or "")
            if call_id:
                self._tools[call_id] = {
                    "name": str(data.get("name") or data.get("tool") or ""),
                    "input": {},
                    "metadata": {},
                    "session_id": sid,
                    "subagent_id": subagent_id,
                }
            return []
        if event_type == "session.tool.input.delta":
            return []
        if event_type == "session.tool.input.ended":
            return []
        if event_type == "session.tool.called":
            call_id = str(data.get("id") or "")
            if not call_id:
                return []
            record = self._tools.get(call_id) or {}
            name = str(data.get("name") or record.get("name") or data.get("tool") or "")
            record["name"] = name
            record["input"] = data.get("input") if isinstance(data.get("input"), Mapping) else {}
            metadata = record.get("metadata") if isinstance(record.get("metadata"), Mapping) else {}
            incoming_metadata = data.get("metadata")
            if isinstance(incoming_metadata, Mapping):
                metadata = {**metadata, **incoming_metadata}
            record["metadata"] = metadata
            record.setdefault("session_id", sid)
            record.setdefault("subagent_id", subagent_id)
            self._tools[call_id] = record
            parent_session = record.get("session_id") or sid
            linked = self._link_task_tool(
                name, record.get("input"), record.get("metadata"), parent_session, data
            )
            return linked + self._emit_tool(
                call_id, name, record["input"], record["metadata"], "running",
                session_id=parent_session,
                subagent_id=record.get("subagent_id") or subagent_id,
            )
        if event_type in ("session.tool.progress", "session.tool.success", "session.tool.failed"):
            call_id = str(data.get("id") or "")
            record = self._tools.get(call_id)
            if not call_id or record is None or not record.get("name"):
                return []
            metadata = record.get("metadata") if isinstance(record.get("metadata"), Mapping) else {}
            incoming = data.get("metadata")
            if isinstance(incoming, Mapping):
                metadata = {**metadata, **incoming}
            record["metadata"] = metadata
            name = str(data.get("name") or record.get("name") or "")
            status = {
                "session.tool.progress": "running",
                "session.tool.success": "completed",
                "session.tool.failed": "failed",
            }[event_type]
            parent_session = record.get("session_id") or sid
            linked = self._link_task_tool(
                name, record.get("input"), metadata, parent_session, data
            )
            return linked + self._emit_tool(
                call_id,
                name,
                record.get("input") or {},
                metadata,
                status,
                session_id=parent_session,
                subagent_id=record.get("subagent_id") or subagent_id,
            )
        if event_type == "session.step.started":
            self.step += 1
            return [{"kind": "step", "step": self.step, **context}]
        if event_type == "session.step.ended":
            return []
        if event_type == "session.step.failed":
            error = _extract_error_message(data.get("error"), secrets=self.secrets)
            return [{"kind": "error", "message": error, **context}]
        if event_type in (
            "session.execution.succeeded",
            "session.execution.failed",
            "session.execution.interrupted",
            "session.idle",
        ):
            target_sid = sid or self.session_id
            if target_sid and target_sid in self._sessions:
                if event_type == "session.execution.failed":
                    outcome = "failed"
                    error = _extract_error_message(data.get("error"), secrets=self.secrets)
                elif event_type in ("session.execution.interrupted", "session.idle"):
                    interrupted = event_type == "session.execution.interrupted" or bool(
                        data.get("interrupted")
                    )
                    outcome = "interrupted" if interrupted else "succeeded"
                    error = None
                else:
                    outcome = "succeeded"
                    error = None
                return self._finish_child(target_sid, outcome, error)
            if event_type == "session.execution.failed":
                error = _extract_error_message(data.get("error"), secrets=self.secrets)
                return self._finish("failed", error)
            if event_type in ("session.execution.interrupted", "session.idle"):
                interrupted = event_type == "session.execution.interrupted" or bool(
                    data.get("interrupted")
                )
                return self._finish("interrupted" if interrupted else "succeeded")
            return self._finish("succeeded")
        if event_type == "session.status":
            return []
        if event_type == "session.error":
            error = _extract_error_message(data.get("error"), secrets=self.secrets)
            return [{"kind": "error", "message": error, **context}]
        if event_type == "session.synthetic":
            return []
        if event_type == "message.updated":
            info = data.get("info")
            if isinstance(info, dict) and info.get("error"):
                error = _extract_error_message(info.get("error"), secrets=self.secrets)
                return [{"kind": "error", "message": error, **context}]
            return []
        if event_type == "message.part.updated":
            return self._handle_v1_part_updated(
                data, session_id=sid, subagent_id=subagent_id
            )
        if event_type == "message.part.delta":
            return self._handle_v1_part_delta(
                data, session_id=sid, subagent_id=subagent_id
            )
        return []

    def _detect_context(self, event: Mapping[str, Any]) -> tuple[str | None, str | None]:
        sid = self._event_session_id(event)
        if not sid:
            sid = self.session_id
        subagent_id = sid if sid and sid in self._sessions else None
        return sid, subagent_id

    def _handle_v1_part_updated(
        self,
        props: Mapping[str, Any],
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        part = props.get("part")
        if not isinstance(part, dict):
            return []
        part_id = part.get("id")
        if isinstance(part_id, str) and part_id in self._synthetic_parts:
            return []
        if part.get("synthetic") is True or part.get("ignored") is True:
            if isinstance(part_id, str) and part_id:
                self._synthetic_parts.add(part_id)
            return []
        context = self._context_fields(session_id, subagent_id)
        ptype = str(part.get("type") or "")
        if ptype in ("text", "reasoning"):
            key = str(part_id or self._block_key(ptype, {
                "assistantMessageID": part.get("messageID"),
                "ordinal": 0,
            }))
            self._part_kinds[key] = ptype
            delta = props.get("delta") if isinstance(props.get("delta"), str) else None
            text = part.get("text") if isinstance(part.get("text"), str) else None
            ended = False
            if ptype == "reasoning":
                timing = part.get("time")
                if isinstance(timing, dict) and timing.get("end") is not None:
                    ended = True
            return self._handle_block(
                ptype,
                key,
                started=True,
                delta=delta if delta else None,
                text=text,
                ended=ended,
                session_id=session_id,
                subagent_id=subagent_id,
            )
        if ptype == "tool":
            state = part.get("state")
            state_dict = state if isinstance(state, dict) else {}
            status = str(state_dict.get("status") or "running")
            has_input = isinstance(state_dict.get("input"), Mapping) and bool(state_dict.get("input"))
            if status in ("pending", "streaming") and not has_input:
                return []
            call_id = str(part.get("callID") or part.get("id") or "")
            name = str(part.get("tool") or part.get("name") or "")
            if not call_id:
                call_id = name or "tool"
            events = self._emit_tool(
                call_id,
                name,
                {},
                {},
                status,
                raw_part=part,
                session_id=session_id,
                subagent_id=subagent_id,
            )
            if not events:
                return []
            return events
        if ptype == "step-start":
            self.step += 1
            return [{"kind": "step", "step": self.step, **context}]
        if ptype == "step-finish":
            return self._close_open_blocks(session_id=session_id)
        return []

    def _handle_v1_part_delta(
        self,
        props: Mapping[str, Any],
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        part = props.get("part") if isinstance(props.get("part"), dict) else {}
        part_id = part.get("id") or props.get("partID")
        if not isinstance(part_id, str) or not part_id:
            return []
        if part_id in self._synthetic_parts or part.get("synthetic") is True:
            if part.get("synthetic") is True:
                self._synthetic_parts.add(part_id)
            return []
        delta = props.get("delta")
        if not isinstance(delta, str) or not delta:
            return []
        kind = str(part.get("type") or props.get("type") or self._part_kinds.get(part_id) or "")
        if kind not in ("text", "reasoning"):
            kind = "reasoning" if ":reasoning:" in part_id else "text"
        self._part_kinds[part_id] = kind
        return self._handle_block(
            kind,
            part_id,
            started=True,
            delta=delta,
            session_id=session_id,
            subagent_id=subagent_id,
        )


@dataclass
class ServerRunResult:
    exit_code: int
    outcome: str
    timed_out: bool = False
    session_id: str | None = None
    error: str | None = None
    final_text: str | None = None
    events: int = 0


def run_server_agent(
    client: Any,
    *,
    directory: str | Path,
    prompt: str,
    agent: str | None = None,
    model: Any | None = None,
    title: str | None = None,
    metadata: Any | None = None,
    timeout_seconds: float = 180 * 60.0,
    on_session_id: Callable[[str], None] | None = None,
    on_raw_event: Callable[[dict[str, Any]], None] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    on_tick: Callable[[], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    on_permission: Callable[[str, str], Any] | None = None,
    stop_event: threading.Event | None = None,
    clock: Callable[[], float] | None = None,
    poll_interval: float = 0.05,
) -> ServerRunResult:
    """Create a session, send the prompt, stream events, and await idle.

    Handles ``permission.asked`` by replying ``once`` (headless auto-approval
    equivalent to ``--auto``), timeouts/interrupts cleanly, and never leaves a
    streaming thread hanging.
    """

    now_clock = clock or time.monotonic
    session_id: str | None = None
    try:
        create_kwargs: dict[str, Any] = {
            "agent": agent,
            "model": model,
            "title": title,
        }
        if metadata is not None:
            create_kwargs["metadata"] = metadata
        session_id = client.create_session(directory, **create_kwargs)
    except Exception as exc:
        message = _safe_exception_message(exc)
        return ServerRunResult(exit_code=1, outcome="error", error=message)
    if on_session_id is not None:
        try:
            on_session_id(session_id)
        except Exception:
            pass

    internal_stop = threading.Event()
    raw_queue: "queue.Queue[tuple[str, Any]]" = queue.Queue()

    def reader() -> None:
        try:
            for raw in client.stream_events(stop_event=internal_stop):
                if internal_stop.is_set():
                    break
                raw_queue.put(("event", raw))
        except Exception as exc:  # stream errors are logged; client reconnects normally
            if not internal_stop.is_set():
                raw_queue.put(("stream_error", type(exc).__name__))
        finally:
            raw_queue.put(("stream_done", None))

    thread = threading.Thread(target=reader, name="autopilot-v2-events", daemon=True)
    thread.start()

    def stop_stream() -> None:
        internal_stop.set()
        close = getattr(client, "close_event_stream", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        thread.join(timeout=1.0)

    stream_opened = getattr(client, "stream_opened", None)
    if isinstance(stream_opened, threading.Event):
        opened_timeout = min(2.0, max(0.05, float(timeout_seconds)))
        if not stream_opened.wait(timeout=opened_timeout):
            stop_stream()
            return ServerRunResult(
                exit_code=1,
                outcome="error",
                session_id=session_id,
                error="OpenCode event stream did not open",
            )

    try:
        client.send_prompt(session_id, prompt)
    except Exception as exc:
        message = _safe_exception_message(exc)
        stop_stream()
        return ServerRunResult(
            exit_code=1,
            outcome="error",
            session_id=session_id,
            error=message,
        )

    translator = V2EventTranslator(session_id, secrets=getattr(client, "secrets", ()))
    deadline = now_clock() + max(0.0, float(timeout_seconds))
    outcome: str | None = None
    error_message: str | None = None
    timed_out = False
    interrupted_externally = False
    event_count = 0
    catchup_requested = False
    stream_error_count = 0

    def log_line(message: str) -> None:
        if on_log is not None:
            try:
                on_log(message)
            except Exception:
                pass

    def handle_raw(raw: Mapping[str, Any]) -> bool:
        nonlocal outcome, error_message, event_count, catchup_requested
        if not isinstance(raw, Mapping):
            return False
        event_count += 1
        if on_raw_event is not None:
            try:
                on_raw_event(dict(raw))
            except Exception:
                pass
        for safe_event in translator.feed(raw):
            kind_name = safe_event.get("kind")
            if kind_name == "connected" and safe_event.get("reconnected"):
                catchup_requested = True
            if kind_name == "permission":
                request_id = str(safe_event.get("request_id") or "")
                session_for_permission = str(safe_event.get("session_id") or session_id)
                if request_id:
                    try:
                        if on_permission is not None:
                            on_permission(session_for_permission, request_id)
                        else:
                            client.reply_permission(session_for_permission, request_id, "once")
                    except Exception as exc:
                        log_line(f"permission auto-approval failed: {type(exc).__name__}")
                continue
            if kind_name == "error" and not safe_event.get("subagent_id"):
                error_message = str(safe_event.get("message") or error_message or "")
            if on_event is not None:
                try:
                    on_event(safe_event)
                except Exception:
                    pass
            if kind_name == "idle":
                outcome = str(safe_event.get("outcome") or "succeeded")
                if outcome == "failed" and not error_message:
                    error_message = translator.last_error or "agent error"
                break
        return outcome is not None

    def maybe_catch_up() -> bool:
        nonlocal catchup_requested
        if not catchup_requested:
            return False
        catchup_requested = False
        if translator.idle_outcome is not None:
            return outcome is not None
        getter = getattr(client, "get_session", None)
        if not callable(getter):
            return False
        try:
            info = getter(session_id)
        except Exception:
            return False
        if not isinstance(info, Mapping):
            return False
        session_outcome = info.get("outcome")
        if session_outcome not in ("succeeded", "failed", "interrupted"):
            return False
        event_type = {
            "succeeded": "session.execution.succeeded",
            "failed": "session.execution.failed",
            "interrupted": "session.execution.interrupted",
        }[session_outcome]
        data: dict[str, Any] = {"sessionID": session_id}
        if session_outcome == "failed" and isinstance(info.get("error"), (str, dict)):
            data["error"] = info["error"]
        synthetic = {
            "id": f"client:catchup:{time.time()}",
            "type": event_type,
            "data": data,
        }
        return handle_raw(synthetic)

    while outcome is None:
        if stop_event is not None and stop_event.is_set():
            interrupted_externally = True
            break
        if on_tick is not None:
            try:
                on_tick()
            except Exception:
                pass
        remaining = deadline - now_clock()
        if remaining <= 0:
            timed_out = True
            break
        wait = min(max(0.01, float(poll_interval)), remaining)
        try:
            kind, payload = raw_queue.get(timeout=wait)
        except queue.Empty:
            continue
        if kind == "stream_error":
            stream_error_count += 1
            log_line(f"OpenCode event stream error: {payload}")
            catchup_requested = True
            if maybe_catch_up() or outcome is not None:
                break
            if stream_error_count >= 10:
                error_message = f"OpenCode event stream failed repeatedly ({payload})"
                outcome = "error"
                break
            continue
        if kind == "stream_done":
            # The client reconnects internally; keep waiting until idle/timeout.
            continue
        raw = payload
        if not isinstance(raw, Mapping):
            continue
        if raw.get("type") == "client.stream_error":
            stream_error_count += 1
            detail = (raw.get("data") or {}).get("error") if isinstance(raw.get("data"), dict) else ""
            log_line(f"OpenCode event stream error: {detail or 'stream failed'}")
            catchup_requested = True
            if maybe_catch_up() or outcome is not None:
                break
            if stream_error_count >= 10:
                error_message = f"OpenCode event stream failed repeatedly ({detail or 'stream failed'})"
                outcome = "error"
                break
            continue
        stream_error_count = 0
        if handle_raw(raw):
            break
        if maybe_catch_up() or outcome is not None:
            break

    if timed_out or interrupted_externally:
        try:
            client.interrupt_session(session_id)
        except Exception:
            pass
    stop_stream()
    if outcome is None:
        outcome = "timeout" if timed_out else ("interrupted" if interrupted_externally else "error")
    if not error_message:
        error_message = translator.last_error
    exit_code = 0 if outcome == "succeeded" and not timed_out else 1
    return ServerRunResult(
        exit_code=exit_code,
        outcome=outcome,
        timed_out=timed_out,
        session_id=session_id,
        error=error_message if outcome != "succeeded" else None,
        final_text=translator.final_text or None,
        events=event_count,
    )


def _safe_exception_message(exc: Exception) -> str:
    if isinstance(exc, OpenCodeServerError):
        return sanitize_text(str(exc), max_length=240)
    return sanitize_text(f"OpenCode server request failed: {type(exc).__name__}", max_length=240)
