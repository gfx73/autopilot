"""Safe job journal events and durable journal writer (stdlib only).

The local runner no longer talks to the Telegram Bot API.  It emits a
sanitized, append-only job journal under ``.autopilot/jobs/``:

* ``<job_id>.json`` — atomic status/lifecycle snapshot (written by the runner),
* ``<job_id>.events.jsonl`` — append-only normalized events (this module),
* ``<job_id>.md`` — local human-readable report (written by the runner).

Every journal line is one JSON object with the common envelope ``schema``,
``seq``, ``id``, ``time``, ``ts``, ``job_id``, ``kind`` and ``data``.  Event
texts are sanitized (control characters stripped, tokens/secrets redacted) and
bounded so a line always fits comfortably below 64 KiB.  See
``docs/JOB_JOURNAL.md`` for the shared contract with the Telegram bot fork.

Notification preset names (``full``/``compact``/``slim``/``off``) are still
validated here because they are persisted in job JSON for the bot to render;
all Telegram transport, credentials, HTML formatting, throttling and message
delivery live in the bot fork instead.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

try:  # POSIX advisory lock; absent on non-POSIX platforms.
    import fcntl
except ImportError:  # pragma: no cover - environments without fcntl
    fcntl = None  # type: ignore[assignment]

NOTIFY_MODES = ("full", "compact", "slim", "off")
DEFAULT_NOTIFY_MODE = "full"
DEFAULT_HEARTBEAT_SECONDS = 45.0
JOURNAL_SCHEMA = 1

MAX_TEXT_CHARS = 4096
TEXT_EVENT_MAX_LENGTH = MAX_TEXT_CHARS - 200
TOOL_FIELD_MAX = 128
TOOL_LINE_MAX = 160
MAX_LOG_LINES = 3
EVENT_LINE_MAX_BYTES = 64 * 1024
DELTA_CHUNK_CHARS = 4096
FINAL_ANSWER_MAX_LENGTH = MAX_TEXT_CHARS

PHASE_LABELS: dict[str, str] = {
    "queued": "Queued",
    "worktree_created": "Worktree ready",
    "agent_running": "Agent working",
    "agent_finished": "Agent finished",
    "pr_opened": "Draft PR opened",
    "noop": "No changes",
    "blocked": "Blocked",
    "failed": "Failed",
    "timeout": "Timed out",
    "dry_run": "Dry run",
    "issue_created": "Issue created",
}

PHASE_EMOJI: dict[str, str] = {
    "queued": "⏳",
    "worktree_created": "🌿",
    "agent_running": "🤖",
    "agent_finished": "✅",
    "pr_opened": "✅",
    "noop": "⚪",
    "blocked": "⛔",
    "failed": "❌",
    "timeout": "⏰",
    "dry_run": "🧪",
    "issue_created": "📝",
}


class NotifyConfigError(ValueError):
    """Invalid notification mode or setting."""


def normalize_notify_mode(value: Any, default: str = DEFAULT_NOTIFY_MODE) -> str:
    """Return a validated notification mode (full/compact/slim/off)."""

    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if not isinstance(value, str):
        raise NotifyConfigError(
            f"invalid notify mode {value!r}; use one of {', '.join(NOTIFY_MODES)}"
        )
    mode = value.strip().lower()
    if mode not in NOTIFY_MODES:
        raise NotifyConfigError(
            f"unknown notify mode {value!r}; use one of {', '.join(NOTIFY_MODES)}"
        )
    return mode


# -- sanitization / formatting ----------------------------------------------

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Telegram BotFather tokens
    re.compile(r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b"),
    # GitHub tokens
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    # OpenAI-style API keys
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
_SECRET_KV_RE = re.compile(
    r"(?i)([\"']?)"
    r"([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|CHAT[_-]?ID)|authorization)"
    r"([\"']?\s*[=:]\s*)([\"']?)([^\s,;\"']+)"
)
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def sanitize_text(
    text: Any,
    *,
    max_length: int | None = MAX_TEXT_CHARS,
    secrets: tuple[str, ...] | list[str] | Iterable[str] = (),
    preserve_whitespace: bool = False,
) -> str:
    """Remove control characters, redact likely secrets, and truncate.

    With ``preserve_whitespace=True`` streamed block text/deltas keep their
    original spacing/newlines so the bot can concatenate them faithfully.
    """

    value = "" if text is None else str(text)
    value = _ANSI_RE.sub("", value)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = _CONTROL_RE.sub("", value).replace("\t", " ")
    for secret in secrets:
        if secret:
            value = value.replace(str(secret), "[redacted]")
    for pattern in _TOKEN_PATTERNS:
        value = pattern.sub("[redacted]", value)
    value = _BEARER_RE.sub("Bearer [redacted]", value)
    value = _SECRET_KV_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{match.group(3)}{match.group(4)}[redacted]",
        value,
    )
    if preserve_whitespace:
        if max_length is not None and max_length >= 0 and len(value) > max_length:
            if max_length <= 1:
                value = value[:max_length]
            else:
                value = value[: max_length - 1] + "…"
        return value
    value = re.sub(r"[ \u00a0]+", " ", value)
    value = re.sub(r" *\n *", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    if max_length is not None and max_length >= 0 and len(value) > max_length:
        if max_length <= 1:
            value = value[:max_length]
        else:
            value = value[: max_length - 1].rstrip() + "…"
    return value


def truncate_text(text: str, max_length: int) -> str:
    """Truncate *text* to *max_length* characters (sanitized)."""

    return sanitize_text(text, max_length=max_length)


def short_title(text: Any, max_length: int = 60) -> str:
    """Return a short, single-line, sanitized task title."""

    for line in str(text or "").splitlines():
        cleaned = sanitize_text(line, max_length=max_length)
        if cleaned:
            return cleaned
    return "Autopilot task"


def format_elapsed(seconds: Any) -> str:
    """Human-friendly elapsed duration (``12s``, ``1m 05s``, ``1h 02m``)."""

    try:
        total = max(0, int(round(float(seconds or 0))))
    except (TypeError, ValueError):
        total = 0
    if total < 60:
        return f"{total}s"
    minutes, sec = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def phase_label(phase: Any) -> str:
    value = str(phase or "working")
    return PHASE_LABELS.get(value, value.replace("_", " ").capitalize() or "Working")


def phase_emoji(phase: Any) -> str:
    return PHASE_EMOJI.get(str(phase or ""), "•")


def safe_log_tail(
    lines: Iterable[str],
    *,
    limit: int = MAX_LOG_LINES,
    max_length: int = 160,
    secrets: Iterable[str] = (),
) -> list[str]:
    """Return up to *limit* sanitized, de-duplicated log lines."""

    result: list[str] = []
    for line in lines:
        cleaned = sanitize_text(line, max_length=max_length, secrets=secrets)
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result[-limit:]


# -- safe tool-call formatting (compact lines, no outputs/content) -----------


_SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_.:-]+")
_FILE_TOOL_NAMES = ("read", "write", "edit", "patch", "apply_patch", "multiedit", "view")
_SHELL_TOOL_NAMES = ("bash", "shell")
_EDIT_TOOL_NAMES = ("edit", "patch", "apply_patch", "multiedit")


def _safe_token(value: Any, max_length: int) -> str:
    return _SAFE_TOKEN_RE.sub("", str(value or ""))[:max_length]


def _clean_field(value: Any, max_length: int = TOOL_FIELD_MAX) -> str:
    if value is None:
        return ""
    return sanitize_text(value, max_length=max_length)


def _short_path(value: Any, max_length: int = TOOL_FIELD_MAX) -> str:
    raw = str(value or "").replace("\\", "/").strip()
    if not raw:
        return ""
    parts = [part for part in raw.split("/") if part not in ("", ".", "..")]
    if not parts:
        return ""
    short = "/".join(parts[-2:]) if len(parts) > 2 else "/".join(parts)
    return _clean_field(short, max_length)


def _first_input_value(tool_input: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _diff_counts(metadata: Mapping[str, Any]) -> tuple[int, int] | None:
    """Compute (+added, -removed) line counts from metadata patch/diff text."""

    diff = ""
    for key in ("diff", "patch"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            diff = value
            break
    if not diff:
        files = metadata.get("files")
        if isinstance(files, list):
            for item in files:
                if not isinstance(item, dict):
                    continue
                additions = item.get("additions")
                deletions = item.get("deletions")
                if isinstance(additions, int) and isinstance(deletions, int):
                    return max(0, additions), max(0, deletions)
                patch = item.get("patch")
                if isinstance(patch, str) and patch.strip():
                    diff = patch
                    break
    if not diff:
        return None
    added = 0
    removed = 0
    saw_change = False
    for line in diff.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
            saw_change = True
        elif line.startswith("-"):
            removed += 1
            saw_change = True
    if not saw_change:
        return None
    return added, removed


def _content_line_count(input_data: Mapping[str, Any], metadata: Mapping[str, Any]) -> int | None:
    for source in (input_data, metadata):
        value = source.get("content")
        if isinstance(value, str):
            return len(value.splitlines())
    return None


def format_tool_info(part: Any) -> str:
    """Build a compact, chat-style line for a tool part/call.

    Only safe, short input fields (short path, truncated command/pattern/
    description) and line counts derived from metadata patches/content are
    included.  File contents, patches/diffs, tool output, raw inputs and
    provider metadata are never included.
    """

    if not isinstance(part, dict):
        return ""
    tool = _safe_token(part.get("tool") or part.get("name") or "", 32) or "tool"
    state = part.get("state")
    state_dict = state if isinstance(state, dict) else {}
    raw_input = state_dict.get("input")
    if not isinstance(raw_input, dict):
        raw_input = part.get("input") if isinstance(part.get("input"), dict) else {}
    tool_input: Mapping[str, Any] = raw_input if isinstance(raw_input, dict) else {}
    raw_metadata = state_dict.get("metadata")
    metadata: Mapping[str, Any] = raw_metadata if isinstance(raw_metadata, dict) else {}

    if tool in ("read", "view"):
        path = _short_path(_first_input_value(tool_input, ("filePath", "path", "file_path")))
        line = f"📖 read {path}".strip()
    elif tool in _EDIT_TOOL_NAMES:
        path = _short_path(_first_input_value(tool_input, ("filePath", "path", "file_path")))
        line = f"✏️ edit {path}".strip()
        counts = _diff_counts(metadata)
        if counts is not None:
            line = f"{line} (+{counts[0]} -{counts[1]})"
    elif tool == "write":
        path = _short_path(_first_input_value(tool_input, ("filePath", "path", "file_path")))
        line = f"📝 write {path}".strip()
        count = _content_line_count(tool_input, metadata)
        if count is not None:
            line = f"{line} (+{count} lines)"
    elif tool in _SHELL_TOOL_NAMES:
        command = _first_input_value(tool_input, ("command", "cmd", "script"))
        command_text = _clean_field(command, TOOL_FIELD_MAX)
        line = f"🖥 shell: {command_text}".rstrip()
    elif tool == "grep":
        pattern = _clean_field(_first_input_value(tool_input, ("pattern", "query")), TOOL_FIELD_MAX)
        path = _short_path(_first_input_value(tool_input, ("path", "filePath", "file_path", "include")))
        line = f"🔎 grep {pattern}".strip()
        if path:
            line = f"{line} {path}"
    elif tool in ("task", "subagent"):
        description = _clean_field(
            _first_input_value(tool_input, ("description", "title", "subagent_type")),
            TOOL_FIELD_MAX,
        )
        line = f"🤖 task: {description}".rstrip()
    else:
        target = ""
        path = _first_input_value(tool_input, ("filePath", "path", "file_path"))
        if path:
            target = _short_path(path)
        if not target:
            for key in ("pattern", "command", "description", "query", "url", "name"):
                candidate = _clean_field(tool_input.get(key), 64)
                if candidate:
                    target = candidate
                    break
        line = f"🔧 {tool} {target}".rstrip()
    return sanitize_text(line, max_length=TOOL_LINE_MAX)


def safe_tool_action(part: Any) -> str | None:
    """Build a safe compact ``last_action`` summary for job JSON.

    Only the tool name and, for file tools, the basename or, for shell tools,
    the first simple command token are included.  Arguments, prompts, file
    contents, and tool output are deliberately excluded.
    """

    if not isinstance(part, dict):
        return None
    tool = _safe_token(part.get("tool") or part.get("name") or "", 32)
    if not tool:
        tool = "tool"
    target = ""
    state = part.get("state")
    tool_input = state.get("input") if isinstance(state, dict) else None
    if not isinstance(tool_input, dict):
        tool_input = part.get("input") if isinstance(part.get("input"), dict) else None
    if isinstance(tool_input, dict):
        if tool in _FILE_TOOL_NAMES:
            for key in ("filePath", "path", "file_path"):
                value = tool_input.get(key)
                if isinstance(value, str) and value.strip():
                    base = value.replace("\\", "/").rstrip("/").split("/")[-1]
                    target = _safe_token(base, 40)
                    break
        elif tool in _SHELL_TOOL_NAMES:
            command = tool_input.get("command")
            if isinstance(command, str):
                first = command.strip().split()[0] if command.strip() else ""
                if first and "=" not in first and "$" not in first and not first.startswith("-"):
                    target = _safe_token(first, 24)
        elif tool == "grep":
            pattern = tool_input.get("pattern")
            if isinstance(pattern, str) and pattern.strip():
                target = _safe_token(pattern.strip().split()[0], 24)
    return f"tool: {tool}" + (f" {target}" if target else "")


def _text_event_action(text: str, max_length: int = 80) -> str:
    concise = short_title(text, max_length=max_length)
    if not concise or concise == "Autopilot task":
        return ""
    return sanitize_text(f"text: {concise}", max_length=100)


class AgentOutputParser:
    """Parse OpenCode ``run --format json`` lines into safe job events.

    Used only by the documented CLI fallback when the OpenCode v2 server route
    is unavailable. The CLI stream does not emit reasoning deltas; completed
    assistant ``text`` blocks and compact ``tool_use`` lines are still
    forwarded safely.
    """

    def __init__(
        self,
        *,
        secrets: tuple[str, ...] | list[str] = (),
        max_text_length: int = TEXT_EVENT_MAX_LENGTH,
    ) -> None:
        self.step = 0
        self.last_error: str | None = None
        self.session_id: str | None = None
        self.secrets = tuple(str(secret) for secret in secrets if secret)
        self.max_text_length = max(1, min(int(max_text_length), MAX_TEXT_CHARS))

    def feed(self, line: str) -> dict[str, Any] | None:
        text = (line or "").strip()
        if not text:
            return None
        if not text.startswith("{"):
            return {
                "kind": "log",
                "line": sanitize_text(text, max_length=200, secrets=self.secrets),
            }
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        session_id = data.get("sessionID")
        if isinstance(session_id, str) and session_id and self.session_id is None:
            self.session_id = session_id
        event_type = str(data.get("type") or "")
        if event_type == "reasoning" or event_type == "step_finish":
            # The CLI does not stream reasoning; never expose chain-of-thought.
            return None
        if event_type == "text":
            part = data.get("part")
            raw_text = part.get("text") if isinstance(part, dict) else None
            if isinstance(raw_text, str) and isinstance(part, dict) and (
                part.get("synthetic") is True or part.get("ignored") is True
            ):
                return None
            if not isinstance(raw_text, str):
                raw_text = data.get("text") if isinstance(data.get("text"), str) else ""
            cleaned = sanitize_text(
                raw_text,
                max_length=self.max_text_length,
                secrets=self.secrets,
            )
            if not cleaned:
                return None
            return {
                "kind": "text",
                "text": cleaned,
                "action": _text_event_action(cleaned),
                "step": self.step,
            }
        if event_type == "step_start":
            self.step += 1
            return {"kind": "step", "step": self.step}
        if event_type == "tool_use":
            part = data.get("part")
            line_text = sanitize_text(
                format_tool_info(part),
                max_length=TOOL_LINE_MAX,
                secrets=self.secrets,
            )
            action = sanitize_text(
                safe_tool_action(part) or "",
                max_length=160,
                secrets=self.secrets,
            )
            call_id = None
            if isinstance(part, dict):
                if isinstance(part.get("callID"), str):
                    call_id = part["callID"]
                elif isinstance(part.get("id"), str):
                    call_id = part["id"]
            if not line_text and not action:
                return None
            return {
                "kind": "tool",
                "call_id": call_id,
                "line": line_text or action or "tool",
                "action": action or line_text or "tool",
                "step": self.step,
            }
        if event_type == "error":
            error = data.get("error")
            if isinstance(error, dict):
                message = error.get("message") or error.get("name") or ""
            elif isinstance(error, str):
                message = error
            else:
                message = data.get("message") or ""
            cleaned = sanitize_text(message, max_length=200, secrets=self.secrets) or "agent error"
            self.last_error = cleaned
            return {"kind": "error", "message": cleaned}
        return None


# -- durable job journal -----------------------------------------------------


def utc_now() -> str:
    now = datetime.now(timezone.utc)
    return f"{now.strftime('%Y-%m-%dT%H:%M:%S')}.{now.microsecond // 1000:03d}Z"


def _sanitize_value(value: Any, *, secrets: Iterable[str], max_string: int = MAX_TEXT_CHARS) -> Any:
    if isinstance(value, str):
        return sanitize_text(value, max_length=max_string, secrets=secrets)
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, Mapping):
        return {
            str(key): _sanitize_value(item, secrets=secrets, max_string=max_string)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [
            _sanitize_value(item, secrets=secrets, max_string=max_string)
            for item in value
        ]
    return sanitize_text(str(value), max_length=max_string, secrets=secrets)


_FIELD_LIMITS: dict[str, int] = {
    "phase": 60,
    "status": 60,
    "action": 160,
    "last_action": 200,
    "detail": 1000,
    "message": 1000,
    "error": 400,
    "summary": 600,
    "answer": FINAL_ANSWER_MAX_LENGTH,
    "final_answer": FINAL_ANSWER_MAX_LENGTH,
    "url": 500,
    "branch": 300,
    "worktree": 500,
    "report": 500,
    "description": 200,
    "agent": 80,
    "model": 120,
    "line": TOOL_LINE_MAX,
    "delta": DELTA_CHUNK_CHARS,
    "text": MAX_TEXT_CHARS,
    "call_id": 120,
    "block_id": 200,
    "subagent_id": 160,
    "parent_session_id": 160,
    "root_session_id": 160,
    "session_id": 160,
    "job_id": 160,
    "issue_number": 120,
}


def _limit_for_field(key: str) -> int:
    if key == "log_lines":
        return 160
    return _FIELD_LIMITS.get(key, MAX_TEXT_CHARS)


def sanitize_event_data(
    data: Mapping[str, Any] | None,
    *,
    secrets: Iterable[str] = (),
) -> dict[str, Any]:
    """Recursively sanitize/bound an event payload."""

    result: dict[str, Any] = {}
    for key, value in (data or {}).items():
        key_str = str(key)
        if key_str == "log_lines":
            lines: list[str] = []
            if isinstance(value, (list, tuple)):
                for item in value:
                    cleaned = sanitize_text(item, max_length=160, secrets=secrets)
                    if cleaned and cleaned not in lines:
                        lines.append(cleaned)
            result[key_str] = lines[-MAX_LOG_LINES:]
            continue
        if key_str == "elapsed_seconds":
            try:
                result[key_str] = round(max(0.0, float(value)), 1)
            except (TypeError, ValueError):
                result[key_str] = 0.0
            continue
        if key_str == "step":
            try:
                result[key_str] = max(0, int(value))
            except (TypeError, ValueError):
                pass
            continue
        if isinstance(value, (list, tuple)):
            limit = _limit_for_field(key_str)
            result[key_str] = [
                sanitize_text(item, max_length=limit, secrets=secrets)
                if not isinstance(item, Mapping)
                else _sanitize_value(item, secrets=secrets, max_string=limit)
                for item in value
            ]
            continue
        if isinstance(value, Mapping):
            result[key_str] = _sanitize_value(
                value, secrets=secrets, max_string=_limit_for_field(key_str)
            )
            continue
        if isinstance(value, str) and key_str in ("delta", "text", "answer", "final_answer"):
            result[key_str] = sanitize_text(
                value,
                max_length=_limit_for_field(key_str),
                secrets=secrets,
                preserve_whitespace=True,
            )
            continue
        result[key_str] = _sanitize_value(
            value, secrets=secrets, max_string=_limit_for_field(key_str)
        )
    return result


def _last_complete_seq(path: Path) -> int:
    """Return the highest ``seq`` in a journal file (tolerating torn lines)."""

    if not path.is_file():
        return 0
    highest = 0
    try:
        with path.open("rb") as handle:
            while True:
                line = handle.readline(EVENT_LINE_MAX_BYTES * 2)
                if not line:
                    break
                if not line.endswith(b"\n"):
                    # Partial trailing line from a crashed writer; ignore.
                    break
                try:
                    record = json.loads(line.decode("utf-8", errors="strict"))
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(record, dict):
                    seq = record.get("seq")
                    if isinstance(seq, int) and not isinstance(seq, bool) and seq > highest:
                        highest = seq
    except OSError:
        return 0
    return highest


class JobJournal:
    """Append-only sanitized event journal for one runner job.

    ``seq`` is monotonic per job starting at 1 and resumes after the last
    complete line when a child runner process opens an existing journal.
    """

    def __init__(
        self,
        job_id: str,
        path: Path,
        *,
        secrets: Iterable[str] = (),
        clock: Any | None = None,
        now: Any | None = None,
    ) -> None:
        if not isinstance(job_id, str) or not job_id or not _JOB_ID_RE.match(job_id) or ".." in job_id:
            raise ValueError(f"invalid job id: {job_id!r}")
        self.job_id = job_id
        self.path = Path(path)
        self.secrets = tuple(str(secret) for secret in secrets if secret)
        self._clock = clock or time.time
        self._now = now or utc_now
        self._lock = threading.Lock()
        self._seq = _last_complete_seq(self.path)
        try:
            self._known_size = self.path.stat().st_size
        except OSError:
            self._known_size = 0

    @property
    def events_path(self) -> Path:
        return self.path

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    def add_secrets(self, secrets: Iterable[str]) -> None:
        current = list(self.secrets)
        for secret in secrets or ():
            text = str(secret or "")
            if text and text not in current:
                current.append(text)
        self.secrets = tuple(current)

    @staticmethod
    def _repair_torn_tail(fd: int) -> int:
        """Truncate an incomplete trailing line left by a crashed writer."""

        size = os.lseek(fd, 0, os.SEEK_END)
        if size <= 0:
            return 0
        os.lseek(fd, size - 1, os.SEEK_SET)
        if os.read(fd, 1) == b"\n":
            return size
        position = size
        chunk = 4096
        new_size = 0
        while position > 0:
            start = max(0, position - chunk)
            os.lseek(fd, start, os.SEEK_SET)
            data = os.read(fd, position - start)
            index = data.rfind(b"\n")
            if index != -1:
                new_size = start + index + 1
                break
            position = start
        os.ftruncate(fd, new_size)
        return new_size

    def append(
        self,
        kind: str,
        data: Mapping[str, Any] | None = None,
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Append one event (splitting long deltas) and return written records."""

        kind = str(kind or "")
        if not kind:
            return []
        base_data = dict(data or {})
        raw_deltas: list[str] | None = None
        if kind == "block_delta" and isinstance(base_data.get("delta"), str):
            sanitized_delta = sanitize_text(
                base_data["delta"],
                max_length=None,
                secrets=self.secrets,
                preserve_whitespace=True,
            )
            if len(sanitized_delta) > DELTA_CHUNK_CHARS:
                raw_deltas = [
                    sanitized_delta[index:index + DELTA_CHUNK_CHARS]
                    for index in range(0, len(sanitized_delta), DELTA_CHUNK_CHARS)
                ]
            else:
                base_data["delta"] = sanitized_delta

        chunks: list[dict[str, Any]] = []
        source_chunks = raw_deltas if raw_deltas is not None else [None]
        for piece in source_chunks:
            chunk_input = dict(base_data)
            if piece is not None:
                chunk_input["delta"] = piece
            payload = sanitize_event_data(chunk_input, secrets=self.secrets)
            if session_id is not None:
                payload.setdefault(
                    "session_id",
                    sanitize_text(session_id, max_length=160, secrets=self.secrets),
                )
            if subagent_id is not None:
                payload.setdefault(
                    "subagent_id",
                    sanitize_text(subagent_id, max_length=160, secrets=self.secrets),
                )
            if kind == "error" and isinstance(payload.get("message"), str):
                payload["message"] = sanitize_text(
                    payload["message"], max_length=400, secrets=self.secrets
                )
            chunks.append(payload)

        written: list[dict[str, Any]] = []
        with self._lock:
            flags = os.O_RDWR | os.O_CREAT | os.O_APPEND
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(str(self.path), flags, 0o644)
            except OSError:
                return []
            try:
                if fcntl is not None:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX)
                    except OSError:
                        pass
                try:
                    repaired_size = self._repair_torn_tail(fd)
                    try:
                        current_size = os.fstat(fd).st_size
                    except OSError:
                        current_size = repaired_size
                    if current_size != self._known_size or repaired_size != current_size:
                        disk_seq = _last_complete_seq(self.path)
                        if disk_seq > self._seq:
                            self._seq = disk_seq
                    for chunk in chunks:
                        seq = self._seq + 1
                        ts = float(self._clock())
                        record: dict[str, Any] = {
                            "schema": JOURNAL_SCHEMA,
                            "seq": seq,
                            "id": f"{self.job_id}:{seq}",
                            "time": str(self._now()),
                            "ts": round(ts, 3),
                            "job_id": self.job_id,
                            "kind": kind,
                            "data": chunk,
                        }
                        if "session_id" in chunk:
                            record["session_id"] = chunk["session_id"]
                        if "subagent_id" in chunk:
                            record["subagent_id"] = chunk["subagent_id"]
                        if kind == "phase":
                            # Keep legacy top-level phase fields for compatibility.
                            for key in ("phase", "status", "elapsed_seconds", "detail", "action", "url"):
                                if key in chunk:
                                    record[key] = chunk[key]
                        raw = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
                        if len(raw) > EVENT_LINE_MAX_BYTES:
                            break
                        try:
                            start_size = os.fstat(fd).st_size
                        except OSError:
                            start_size = None
                        try:
                            view = memoryview(raw)
                            while view:
                                written_bytes = os.write(fd, view)
                                if written_bytes <= 0:
                                    raise OSError("short write")
                                view = view[written_bytes:]
                        except OSError:
                            if start_size is not None:
                                try:
                                    os.ftruncate(fd, start_size)
                                except OSError:
                                    pass
                            break
                        self._seq = seq
                        written.append(record)
                    try:
                        self._known_size = os.fstat(fd).st_size
                    except OSError:
                        pass
                finally:
                    if fcntl is not None:
                        try:
                            fcntl.flock(fd, fcntl.LOCK_UN)
                        except OSError:
                            pass
            except OSError:
                return written
            finally:
                os.close(fd)
        return written

    def phase(
        self,
        phase: str,
        *,
        status: str | None = None,
        elapsed_seconds: float | None = None,
        detail: str | None = None,
        action: str | None = None,
        url: str | None = None,
    ) -> list[dict[str, Any]]:
        data: dict[str, Any] = {"phase": phase}
        if status is not None:
            data["status"] = status
        if elapsed_seconds is not None:
            data["elapsed_seconds"] = elapsed_seconds
        if detail is not None:
            data["detail"] = detail
        if action is not None:
            data["action"] = action
        if url is not None:
            data["url"] = url
        return self.append("phase", data)

    def block_start(
        self,
        block_kind: str,
        block_id: str,
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        data: dict[str, Any] = {"block_kind": block_kind, "block_id": block_id}
        return self.append(
            "block_start", data, session_id=session_id, subagent_id=subagent_id
        )

    def block_delta(
        self,
        block_kind: str,
        block_id: str,
        delta: str,
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.append(
            "block_delta",
            {"block_kind": block_kind, "block_id": block_id, "delta": delta},
            session_id=session_id,
            subagent_id=subagent_id,
        )

    def block_snapshot(
        self,
        block_kind: str,
        block_id: str,
        text: str,
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.append(
            "block_snapshot",
            {"block_kind": block_kind, "block_id": block_id, "text": text},
            session_id=session_id,
            subagent_id=subagent_id,
        )

    def block_end(
        self,
        block_kind: str,
        block_id: str,
        text: str,
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.append(
            "block_end",
            {"block_kind": block_kind, "block_id": block_id, "text": text},
            session_id=session_id,
            subagent_id=subagent_id,
        )

    def tool(
        self,
        *,
        call_id: str | None,
        line: str,
        action: str | None = None,
        state: str = "completed",
        session_id: str | None = None,
        subagent_id: str | None = None,
        step: int | None = None,
    ) -> list[dict[str, Any]]:
        data: dict[str, Any] = {
            "call_id": call_id,
            "line": line,
            "action": action or line,
            "state": state if state in ("running", "completed", "error") else "completed",
        }
        if step is not None:
            data["step"] = step
        return self.append("tool", data, session_id=session_id, subagent_id=subagent_id)

    def step(self, step: int, *, session_id: str | None = None, subagent_id: str | None = None) -> list[dict[str, Any]]:
        return self.append("step", {"step": step}, session_id=session_id, subagent_id=subagent_id)

    def error(
        self,
        message: str,
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.append(
            "error",
            {"message": message},
            session_id=session_id,
            subagent_id=subagent_id,
        )

    def subagent_start(
        self,
        *,
        subagent_id: str,
        parent_session_id: str | None,
        root_session_id: str | None,
        description: str = "",
        agent: str | None = None,
        model: str | None = None,
        depth: int | None = None,
    ) -> list[dict[str, Any]]:
        data: dict[str, Any] = {
            "subagent_id": subagent_id,
            "parent_session_id": parent_session_id,
            "root_session_id": root_session_id,
            "description": description,
        }
        if agent:
            data["agent"] = agent
        if model:
            data["model"] = model
        if depth is not None:
            data["depth"] = depth
        return self.append("subagent_start", data, session_id=root_session_id, subagent_id=subagent_id)

    def subagent_end(
        self,
        *,
        subagent_id: str,
        status: str,
        error: str | None = None,
        elapsed_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        data: dict[str, Any] = {"subagent_id": subagent_id, "status": status}
        if error:
            data["error"] = error
        if elapsed_seconds is not None:
            data["elapsed_seconds"] = elapsed_seconds
        return self.append("subagent_end", data, subagent_id=subagent_id)

    def final(
        self,
        *,
        status: str,
        phase: str,
        elapsed_seconds: float,
        summary: str | None = None,
        answer: str | None = None,
        url: str | None = None,
        error: str | None = None,
        log_lines: Iterable[str] | None = None,
        branch: str | None = None,
        worktree: str | None = None,
        report: str | None = None,
        issue_number: int | None = None,
        session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        data: dict[str, Any] = {
            "status": status,
            "phase": phase,
            "elapsed_seconds": elapsed_seconds,
        }
        for key, value in (
            ("summary", summary),
            ("answer", answer),
            ("url", url),
            ("error", error),
            ("branch", branch),
            ("worktree", worktree),
            ("report", report),
            ("issue_number", issue_number),
        ):
            if value is not None and value != "":
                data[key] = value
        if log_lines is not None:
            data["log_lines"] = list(log_lines)
        return self.append("final", data, session_id=session_id)

    def append_legacy(self, event: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Append a legacy event dict (phase fields or explicit kind/data)."""

        payload = dict(event or {})
        if "kind" in payload and isinstance(payload.get("data"), Mapping):
            kind = str(payload.get("kind") or "")
            data = dict(payload.get("data") or {})
            return self.append(
                kind,
                data,
                session_id=payload.get("session_id"),
                subagent_id=payload.get("subagent_id"),
            )
        if "phase" in payload:
            return self.phase(
                str(payload.get("phase") or ""),
                status=payload.get("status"),
                elapsed_seconds=payload.get("elapsed_seconds"),
                detail=payload.get("detail"),
                action=payload.get("action"),
                url=payload.get("url"),
            )
        kind = str(payload.pop("kind", "event") or "event")
        return self.append(kind, payload)

    def final_event(self) -> dict[str, Any] | None:
        """Return the already-written ``final`` event, if any."""

        for event in reversed(read_events(self.path)):
            if event.get("kind") == "final":
                return event
        return None


def read_events(path: Path) -> list[dict[str, Any]]:
    """Read complete JSON event lines from *path*, skipping torn/corrupt lines."""

    events: list[dict[str, Any]] = []
    if not Path(path).is_file():
        return events
    try:
        with Path(path).open("rb") as handle:
            for line in handle:
                if not line.endswith(b"\n"):
                    break
                try:
                    record = json.loads(line.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(record, dict):
                    events.append(record)
    except OSError:
        return events
    return events
