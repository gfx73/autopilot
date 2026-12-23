"""Telegram chat-style notifications and safe live event formatting (stdlib only).

The local runner calls :class:`JobNotifier` to keep Telegram in sync with a
dispatched job. Three modes exist:

* ``messages`` (default) — a chat-style live feed: phase/status updates,
  assistant ``text`` blocks, compact tool-call lines, idle heartbeats and the
  final result each arrive promptly as a new Telegram message (never edits).
* ``compact`` — one edited status card per job (latest safe activity and
  elapsed time) plus a separate final result message.
* ``off`` — no Telegram messages at all (silent/kill switch).

Messages are sanitized and truncated before they are sent; tokens and chat IDs
are resolved from the environment or private local files and are never printed
or stored in job state.

OpenCode's ``run --format json`` stream is parsed by
:class:`AgentOutputParser` into safe live events. Assistant ``text`` blocks are
forwarded (sanitized, capped) as chat commentary; ``reasoning`` /
chain-of-thought events are always ignored. ``tool_use`` events become compact
human-readable lines (e.g. ``✏️ edit src/foo.py (+12 -3)``) derived from safe
input fields and patch/content line counts only. File contents, patches/diffs,
tool outputs, raw JSON inputs, provider metadata and prompts are never sent.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

NOTIFY_MODES = ("messages", "compact", "off")
DEFAULT_NOTIFY_MODE = "messages"
DEFAULT_HEARTBEAT_SECONDS = 45.0
DEFAULT_TOKEN_FILE = "~/.config/opencode/telegram-bot-token"
DEFAULT_CHAT_ID_FILE = "~/.config/opencode/telegram-user-id"
TELEGRAM_MAX_TEXT = 4096
TEXT_EVENT_MAX_LENGTH = TELEGRAM_MAX_TEXT - 200
TOOL_FIELD_MAX = 128
TOOL_LINE_MAX = 160
MAX_LOG_LINES = 3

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
    """Return a validated notification mode (messages/compact/off)."""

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


def sanitize_text(
    text: Any,
    *,
    max_length: int | None = TELEGRAM_MAX_TEXT,
    secrets: tuple[str, ...] | list[str] = (),
) -> str:
    """Remove control characters, redact likely secrets, and truncate."""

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
    """Truncate *text* to *max_length* characters (kept for callers/tests)."""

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


@dataclass
class ProgressState:
    """Structured state rendered into status cards/chat messages."""

    title: str
    phase: str = "queued"
    mode: str = DEFAULT_NOTIFY_MODE
    job_id: str | None = None
    elapsed_seconds: float = 0.0
    last_action: str | None = None
    activity: str | None = None
    step: int | None = None
    summary: str | None = None
    url: str | None = None
    error: str | None = None
    log_lines: list[str] = field(default_factory=list)
    finished: bool = False


def format_progress_message(
    state: ProgressState,
    *,
    max_length: int = TELEGRAM_MAX_TEXT,
    secrets: tuple[str, ...] | list[str] = (),
) -> str:
    """Format the compact editable status card for ``compact`` mode."""

    title = sanitize_text(state.title, max_length=80, secrets=secrets) or "Autopilot task"
    lines = [
        f"🛠 {title}",
        f"{phase_emoji(state.phase)} {phase_label(state.phase)}",
        f"⏱ {format_elapsed(state.elapsed_seconds)}",
    ]
    if state.job_id:
        lines.append(f"🆔 {sanitize_text(state.job_id, max_length=80, secrets=secrets)}")
    if state.activity:
        activity = sanitize_text(state.activity, max_length=160, secrets=secrets)
        if activity:
            lines.append(activity)
    elif state.last_action:
        action = sanitize_text(state.last_action, max_length=100, secrets=secrets)
        if action:
            lines.append(f"🔧 {action}")
    return sanitize_text("\n".join(lines), max_length=max_length, secrets=secrets)


def format_phase_message(
    state: ProgressState,
    *,
    detail: str | None = None,
    max_length: int = TELEGRAM_MAX_TEXT,
    secrets: tuple[str, ...] | list[str] = (),
) -> str:
    """Format a concise status message for ``messages`` mode."""

    emoji = phase_emoji(state.phase)
    label = phase_label(state.phase)
    lines: list[str] = []
    if state.phase == "queued":
        title = sanitize_text(state.title, max_length=80, secrets=secrets) or "Autopilot task"
        lines.append(f"🛠 {title}")
    status_line = f"{emoji} {label}"
    if detail:
        cleaned_detail = sanitize_text(detail, max_length=120, secrets=secrets)
        if cleaned_detail:
            status_line = f"{status_line} — {cleaned_detail}"
    lines.append(status_line)
    return sanitize_text("\n".join(lines), max_length=max_length, secrets=secrets)


def format_final_message(
    state: ProgressState,
    *,
    max_length: int = TELEGRAM_MAX_TEXT,
    secrets: tuple[str, ...] | list[str] = (),
) -> str:
    """Format the separate final result message (outcome/PR/error/summary)."""

    lines = [
        f"{phase_emoji(state.phase)} {phase_label(state.phase)}",
        f"⏱ {format_elapsed(state.elapsed_seconds)}",
    ]
    summary = sanitize_text(state.summary, max_length=400, secrets=secrets) if state.summary else ""
    error = sanitize_text(state.error, max_length=300, secrets=secrets) if state.error else ""
    if summary and summary != error:
        lines.append(f"📝 {summary}")
    if state.url:
        lines.append(f"🔗 {sanitize_text(state.url, max_length=500, secrets=secrets)}")
    if error:
        lines.append(f"⚠️ {error}")
    tail: list[str] = []
    for raw_line in state.log_lines[:MAX_LOG_LINES]:
        cleaned = sanitize_text(raw_line, max_length=160, secrets=secrets)
        if cleaned and cleaned not in tail:
            tail.append(cleaned)
    if tail:
        lines.append("Log tail:")
        lines.extend(f"  {line}" for line in tail)
    return sanitize_text("\n".join(lines), max_length=max_length, secrets=secrets)


def safe_log_tail(
    lines: list[str] | tuple[str, ...],
    *,
    limit: int = MAX_LOG_LINES,
    max_length: int = 160,
    secrets: tuple[str, ...] | list[str] = (),
) -> list[str]:
    """Return up to *limit* sanitized, de-duplicated log lines."""

    result: list[str] = []
    for line in lines:
        cleaned = sanitize_text(line, max_length=max_length, secrets=secrets)
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result[-limit:]


# -- credential resolution --------------------------------------------------


@dataclass(frozen=True)
class TelegramCredentials:
    token: str = field(repr=False)
    chat_id: str = field(repr=False)

    def __repr__(self) -> str:  # never expose secrets in repr/logs
        return "TelegramCredentials(token=<redacted>, chat_id=<redacted>)"

    @property
    def secrets(self) -> tuple[str, str]:
        return (self.token, self.chat_id)


def _resolve_secret_path(value: Any, home: Path | None) -> Path:
    raw = str(value)
    if home is not None:
        if raw == "~":
            return home
        if raw.startswith("~/"):
            return home / raw[2:]
    return Path(raw).expanduser()


def _read_secret_file(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[0] if lines else ""


def resolve_telegram_credentials(
    telegram_cfg: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> TelegramCredentials | None:
    """Resolve bot token and chat id from env first, then private files.

    Returns ``None`` when either credential is missing or malformed; callers
    skip notifications without failing the job.  Values are never logged.
    """

    cfg = telegram_cfg or {}
    env_map = os.environ if env is None else env
    token = ""
    for key in ("AUTOPILOT_TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_TOKEN"):
        value = env_map.get(key)
        if isinstance(value, str) and value.strip():
            token = value.strip()
            break
    chat_id = ""
    for key in ("AUTOPILOT_TELEGRAM_CHAT_ID", "TELEGRAM_ALLOWED_USER_ID"):
        value = env_map.get(key)
        if isinstance(value, str) and value.strip():
            chat_id = value.strip()
            break
    if not token:
        token = _read_secret_file(
            _resolve_secret_path(cfg.get("token_file") or DEFAULT_TOKEN_FILE, home)
        )
    if not chat_id:
        chat_id = _read_secret_file(
            _resolve_secret_path(cfg.get("chat_id_file") or DEFAULT_CHAT_ID_FILE, home)
        )
    if not token or not chat_id:
        return None
    if any(ch.isspace() for ch in token) or any(ch.isspace() for ch in chat_id):
        return None
    return TelegramCredentials(token=token, chat_id=chat_id)


# -- Telegram transport -----------------------------------------------------


class HttpTelegramTransport:
    """Minimal stdlib Telegram Bot API transport (sendMessage/editMessageText)."""

    def __init__(
        self,
        token: str,
        chat_id: str,
        *,
        api_base: str = "https://api.telegram.org",
        timeout: float = 8.0,
        urlopen: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] | None = None,
        max_retries: int = 1,
        retry_delay_cap: float = 2.0,
        warn: Callable[[str], None] | None = None,
    ) -> None:
        self.token = token
        self.chat_id = chat_id
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout
        self._urlopen = urlopen or urllib.request.urlopen
        self._sleep = sleep or time.sleep
        self.max_retries = max(0, int(max_retries))
        self.retry_delay_cap = max(0.0, float(retry_delay_cap))
        self._warn = warn or (lambda _message: None)

    def __repr__(self) -> str:  # never expose secrets in repr/logs
        return f"HttpTelegramTransport(api_base={self.api_base!r}, credentials=<redacted>)"

    def _warn_safe(self, message: str) -> None:
        safe = sanitize_text(message, max_length=240, secrets=(self.token, self.chat_id))
        self._warn(safe)

    def _call(
        self,
        method: str,
        payload: dict[str, Any],
        *,
        not_modified_ok: bool = False,
    ) -> dict[str, Any] | None:
        url = f"{self.api_base}/bot{self.token}/{method}"
        body = json.dumps(payload).encode("utf-8")
        attempt = 0
        while True:
            request = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                response = self._urlopen(request, timeout=self.timeout)
                try:
                    raw = response.read()
                finally:
                    close = getattr(response, "close", None)
                    if callable(close):
                        close()
                parsed: Any = json.loads(raw.decode("utf-8")) if raw else {}
                if isinstance(parsed, dict) and parsed.get("ok"):
                    result = parsed.get("result")
                    return result if isinstance(result, dict) else {}
                description = ""
                if isinstance(parsed, dict):
                    description = str(parsed.get("description") or "")
                if not_modified_ok and "message is not modified" in description.lower():
                    return {}
                self._warn_safe(f"telegram API error: {description or 'request was not ok'}")
                return None
            except urllib.error.HTTPError as exc:
                raw_error = b""
                try:
                    raw_error = exc.read()
                except Exception:
                    raw_error = b""
                parsed_error: Any = {}
                try:
                    parsed_error = json.loads(raw_error.decode("utf-8")) if raw_error else {}
                except (ValueError, UnicodeDecodeError):
                    parsed_error = {}
                description = (
                    str(parsed_error.get("description") or "")
                    if isinstance(parsed_error, dict)
                    else ""
                )
                retry_after: Any = None
                if isinstance(parsed_error, dict):
                    params = parsed_error.get("parameters")
                    if isinstance(params, dict):
                        retry_after = params.get("retry_after")
                if exc.code == 429 and attempt < self.max_retries:
                    delay = 1.0
                    if isinstance(retry_after, (int, float)) and not isinstance(retry_after, bool):
                        delay = max(0.0, float(retry_after))
                    self._sleep(min(delay, self.retry_delay_cap))
                    attempt += 1
                    continue
                if not_modified_ok and "message is not modified" in description.lower():
                    return {}
                self._warn_safe(f"telegram HTTP {exc.code}: {description or 'request failed'}")
                return None
            except Exception as exc:  # URLError/TimeoutError/JSON errors - never leak URL/token
                self._warn_safe(f"telegram request failed: {type(exc).__name__}")
                return None

    def send_message(self, text: str) -> int | None:
        result = self._call(
            "sendMessage",
            {
                "chat_id": self.chat_id,
                "text": text,
                "disable_web_page_preview": True,
            },
        )
        if isinstance(result, dict):
            message_id = result.get("message_id")
            if isinstance(message_id, int) and not isinstance(message_id, bool):
                return message_id
        return None

    def edit_message(self, message_id: int, text: str) -> bool:
        result = self._call(
            "editMessageText",
            {
                "chat_id": self.chat_id,
                "message_id": int(message_id),
                "text": text,
                "disable_web_page_preview": True,
            },
            not_modified_ok=True,
        )
        return result is not None


# -- OpenCode JSON output parsing ------------------------------------------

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
    """Build a compact, chat-style line for a ``tool_use`` part.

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
    """Parse OpenCode ``run --format json`` lines into safe live events."""

    def __init__(
        self,
        *,
        secrets: tuple[str, ...] | list[str] = (),
        max_text_length: int = TEXT_EVENT_MAX_LENGTH,
    ) -> None:
        self.step = 0
        self.last_error: str | None = None
        self.secrets = tuple(str(secret) for secret in secrets if secret)
        self.max_text_length = max(1, min(int(max_text_length), TELEGRAM_MAX_TEXT))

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
        event_type = str(data.get("type") or "")
        if event_type == "reasoning" or event_type == "step_finish":
            # Never expose chain-of-thought/reasoning or step-finish internals.
            return None
        if event_type == "text":
            part = data.get("part")
            raw_text = part.get("text") if isinstance(part, dict) else None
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
            line_text = format_tool_info(part)
            action = safe_tool_action(part)
            if not line_text and not action:
                return None
            return {
                "kind": "tool",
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


# -- Telegram notifier ------------------------------------------------------


class JobNotifier:
    """Send Telegram chat-style updates per configured mode."""

    def __init__(
        self,
        *,
        mode: Any = DEFAULT_NOTIFY_MODE,
        transport: Any | None = None,
        job_id: str | None = None,
        title: str = "Autopilot task",
        clock: Callable[[], float] | None = None,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        max_length: int = TELEGRAM_MAX_TEXT,
        secrets: tuple[str, ...] | list[str] = (),
        warn: Callable[[str], None] | None = None,
    ) -> None:
        try:
            self.mode = normalize_notify_mode(mode)
        except NotifyConfigError:
            self.mode = DEFAULT_NOTIFY_MODE
        self.transport = transport
        self.clock = clock or time.time
        self.heartbeat_seconds = max(0.001, float(heartbeat_seconds))
        self.max_length = int(max_length)
        self.secrets = tuple(str(secret) for secret in secrets if secret)
        self._warn = warn or (lambda _message: None)
        self._warned: set[str] = set()
        self.state = ProgressState(title=short_title(title), mode=self.mode, job_id=job_id)
        self.message_id: int | None = None
        self._started_at: float | None = None
        self._last_attempt_at: float | None = None
        self._last_sent_text: str | None = None
        self._last_sent_phase: str | None = None
        self._last_sent_action: str | None = None
        self._last_message_text: str | None = None
        self._final_sent = False

    @property
    def enabled(self) -> bool:
        return self.mode != "off" and self.transport is not None

    def set_title(self, title: Any) -> None:
        self.state.title = short_title(title)

    def set_step(self, step: Any) -> None:
        try:
            self.state.step = max(0, int(step))
        except (TypeError, ValueError):
            return

    def _now(self, now: float | None) -> float:
        return float(self.clock() if now is None else now)

    def _sync_elapsed(self, now: float) -> None:
        if self._started_at is None:
            self._started_at = now
        self.state.elapsed_seconds = max(0.0, now - self._started_at)

    def _warn_safe(self, message: str) -> None:
        cleaned = sanitize_text(message, max_length=240, secrets=self.secrets)
        if not cleaned or cleaned in self._warned:
            return
        self._warned.add(cleaned)
        self._warn(cleaned)

    def render(self) -> str:
        """Render the current state into the compact status card."""

        return format_progress_message(
            self.state,
            max_length=self.max_length,
            secrets=self.secrets,
        )

    def _render_final(self) -> str:
        return format_final_message(
            self.state,
            max_length=self.max_length,
            secrets=self.secrets,
        )

    def _send_new_message(self, text: str, now: float) -> bool:
        """Send *text* as a brand-new Telegram message (never edits)."""

        if not self.enabled:
            return False
        text = sanitize_text(text, max_length=self.max_length, secrets=self.secrets)
        if not text:
            return False
        if text == self._last_message_text:
            return False
        self._last_attempt_at = now
        try:
            message_id = self.transport.send_message(text)
        except Exception as exc:
            self._warn_safe(f"telegram send failed: {type(exc).__name__}")
            return False
        if not isinstance(message_id, int) or isinstance(message_id, bool) or message_id <= 0:
            self._warn_safe("telegram send failed")
            return False
        self.message_id = message_id
        self._last_message_text = text
        self._last_sent_text = text
        self._last_sent_phase = self.state.phase
        self._last_sent_action = self.state.last_action
        return True

    def _upsert_card(self, text: str, now: float) -> bool:
        """Create or edit the single status card (``compact`` mode)."""

        if not self.enabled:
            return False
        text = sanitize_text(text, max_length=self.max_length, secrets=self.secrets)
        if not text:
            return False
        if text == self._last_sent_text:
            return False
        if self.message_id is None:
            return self._send_new_message(text, now)
        self._last_attempt_at = now
        try:
            edited = bool(self.transport.edit_message(self.message_id, text))
        except Exception as exc:
            self._warn_safe(f"telegram edit failed: {type(exc).__name__}")
            return False
        if not edited:
            self._warn_safe("telegram edit failed")
            return False
        self._last_sent_text = text
        self._last_message_text = text
        self._last_sent_phase = self.state.phase
        self._last_sent_action = self.state.last_action
        return True

    def _deliver_event(self, text: str, now: float) -> bool:
        """Deliver a chat event per mode: new message or card edit."""

        if self.mode == "messages":
            return self._send_new_message(text, now)
        if self.mode == "compact":
            return self._upsert_card(self.render(), now)
        return False

    def phase(
        self,
        phase: str,
        *,
        action: str | None = None,
        summary: str | None = None,
        url: str | None = None,
        error: str | None = None,
        log_lines: list[str] | tuple[str, ...] | None = None,
        elapsed: float | None = None,
        now: float | None = None,
    ) -> bool:
        """Record a phase transition and update Telegram per mode."""

        now_value = self._now(now)
        if self._started_at is None:
            self._started_at = now_value - max(0.0, float(elapsed or 0.0))
        if elapsed is not None:
            self._started_at = now_value - max(0.0, float(elapsed))
        self._sync_elapsed(now_value)
        self.state.phase = str(phase)
        if action is not None:
            self.state.last_action = sanitize_text(action, max_length=100, secrets=self.secrets)
        if summary is not None:
            self.state.summary = summary
        if url is not None:
            self.state.url = url
        if error is not None:
            self.state.error = error
        if log_lines is not None:
            self.state.log_lines = list(log_lines)
        if not self.enabled or self.state.finished:
            return False
        if self.mode == "messages":
            detail = action if phase in ("worktree_created", "issue_created") else None
            text = format_phase_message(
                self.state,
                detail=detail,
                max_length=self.max_length,
                secrets=self.secrets,
            )
            return self._send_new_message(text, now_value)
        return self._upsert_card(self.render(), now_value)

    def action(self, action: str, *, step: int | None = None, now: float | None = None) -> bool:
        """Record the latest safe tool/step summary.

        In ``compact`` mode the status card is updated in place; in
        ``messages`` mode raw ``tool: ...`` actions are not sent (chat events
        go through :meth:`tool_event` / :meth:`text_event`).
        """

        now_value = self._now(now)
        self._sync_elapsed(now_value)
        self.state.last_action = sanitize_text(action, max_length=100, secrets=self.secrets)
        if step is not None:
            self.set_step(step)
        if not self.enabled or self.state.finished:
            return False
        if self.mode == "compact":
            return self._upsert_card(self.render(), now_value)
        return False

    def tool_event(
        self,
        line: str,
        *,
        action: str | None = None,
        step: int | None = None,
        now: float | None = None,
    ) -> bool:
        """Record and deliver a compact tool-call line immediately."""

        now_value = self._now(now)
        self._sync_elapsed(now_value)
        cleaned_line = sanitize_text(line, max_length=TOOL_LINE_MAX, secrets=self.secrets)
        if not cleaned_line:
            return False
        self.state.activity = cleaned_line
        if action:
            self.state.last_action = sanitize_text(action, max_length=100, secrets=self.secrets)
        elif not self.state.last_action:
            self.state.last_action = cleaned_line
        if step is not None:
            self.set_step(step)
        if not self.enabled or self.state.finished:
            return False
        if self.mode == "messages":
            return self._send_new_message(cleaned_line, now_value)
        return self._upsert_card(self.render(), now_value)

    def text_event(
        self,
        text: str,
        *,
        action: str | None = None,
        now: float | None = None,
    ) -> bool:
        """Record and deliver an assistant text block immediately."""

        now_value = self._now(now)
        self._sync_elapsed(now_value)
        cleaned = sanitize_text(text, max_length=self.max_length, secrets=self.secrets)
        if not cleaned:
            return False
        self.state.activity = f"💬 {short_title(cleaned, max_length=120)}"
        safe_action = action or _text_event_action(cleaned)
        if safe_action:
            self.state.last_action = sanitize_text(safe_action, max_length=100, secrets=self.secrets)
        if not self.enabled or self.state.finished:
            return False
        if self.mode == "messages":
            return self._send_new_message(cleaned, now_value)
        return self._upsert_card(self.render(), now_value)

    def tick(self, now: float | None = None) -> bool:
        """Send an idle heartbeat / card refresh if one is due."""

        now_value = self._now(now)
        if (
            not self.enabled
            or self.state.finished
            or self._started_at is None
            or self.mode not in ("messages", "compact")
        ):
            return False
        self._sync_elapsed(now_value)
        since = (
            float("inf")
            if self._last_attempt_at is None
            else now_value - self._last_attempt_at
        )
        if self.mode == "messages":
            if since < self.heartbeat_seconds:
                return False
            text = f"⏳ still working… {format_elapsed(self.state.elapsed_seconds)}"
            return self._send_new_message(text, now_value)
        if since < self.heartbeat_seconds:
            return False
        return self._upsert_card(self.render(), now_value)

    def finish(
        self,
        phase: str,
        *,
        action: str | None = None,
        summary: str | None = None,
        url: str | None = None,
        error: str | None = None,
        log_lines: list[str] | tuple[str, ...] | None = None,
        elapsed: float | None = None,
        now: float | None = None,
    ) -> bool:
        """Send the separate final result message (PR URL or failure summary)."""

        if self.state.finished or self._final_sent:
            return False
        now_value = self._now(now)
        if elapsed is not None:
            self._started_at = now_value - max(0.0, float(elapsed))
        if self._started_at is None:
            self._started_at = now_value
        self._sync_elapsed(now_value)
        self.state.phase = str(phase)
        self.state.finished = True
        if action is not None:
            self.state.last_action = sanitize_text(action, max_length=100, secrets=self.secrets)
        if summary is not None:
            self.state.summary = summary
        if url is not None:
            self.state.url = url
        if error is not None:
            self.state.error = error
        if log_lines is not None:
            self.state.log_lines = list(log_lines)
        if not self.enabled:
            return False
        self._final_sent = True
        final_text = self._render_final()
        # Both messages and compact modes deliver the final result as a
        # separate new message (never edited into the compact card).
        return self._send_new_message(final_text, now_value)
