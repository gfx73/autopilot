"""Telegram live-streaming notifications and safe event formatting (stdlib only).

The local runner feeds live OpenCode v2 server events into :class:`JobNotifier`.
Notification behaviour is a preset of feature flags selected by mode:

* ``full`` (default) — live reasoning blocks (expandable HTML quote), live
  assistant text blocks, grouped compact tool-call blocks, and the final
  result.
* ``compact`` — live assistant text blocks only (no reasoning, no tool
  blocks); an optional silent ``still working`` heartbeat after a long silence
  plus the final result.
* ``slim`` — only the single final result message (with the agent's final
  answer/summary, PR/status link or error).
* ``off`` — no Telegram messages at all (silent/kill switch).

One active reasoning or text block is streamed at a time: the block message is
sent when it starts (silent), edited in place on a progressive throttle (1s
base, 2s after 1 minute, 5s after 5 minutes, 10s after 15 minutes), and its
final content is flushed when the block ends. Consecutive tool calls are
grouped into one editable message with one compact line per call. Every
intermediate send and every edit is silent (``disable_notification: true``);
only the single final result message per job notifies normally.

Messages are sanitized (control characters removed, tokens/secrets redacted)
and capped safely below Telegram's 4096-character limit; reasoning is rendered
as ``<blockquote expandable>…</blockquote>`` with HTML escaping and bounded
windowing. Tokens and chat IDs are never printed or stored in job state.
"""

from __future__ import annotations

import html as _html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

NOTIFY_MODES = ("full", "compact", "slim", "off")
DEFAULT_NOTIFY_MODE = "full"
DEFAULT_HEARTBEAT_SECONDS = 45.0
DEFAULT_TOKEN_FILE = "~/.config/opencode/telegram-bot-token"
DEFAULT_CHAT_ID_FILE = "~/.config/opencode/telegram-user-id"
TELEGRAM_MAX_TEXT = 4096
TEXT_EVENT_MAX_LENGTH = TELEGRAM_MAX_TEXT - 200
TOOL_FIELD_MAX = 128
TOOL_LINE_MAX = 160
MAX_LOG_LINES = 3

# Progressive edit throttle: (elapsed_seconds_threshold, min_interval_seconds).
THROTTLE_SCHEDULE: tuple[tuple[float, float], ...] = (
    (60.0, 1.0),
    (300.0, 2.0),
    (900.0, 5.0),
    (float("inf"), 10.0),
)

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


def edit_throttle_seconds(elapsed_seconds: Any) -> float:
    """Progressive edit throttle like the interactive Telegram bot.

    1s base interval, 2s after 1 minute, 5s after 5 minutes, 10s after 15
    minutes of job elapsed time.
    """

    try:
        elapsed = max(0.0, float(elapsed_seconds or 0.0))
    except (TypeError, ValueError):
        elapsed = 0.0
    for threshold, interval in THROTTLE_SCHEDULE:
        if elapsed < threshold:
            return interval
    return THROTTLE_SCHEDULE[-1][1]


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


def format_reasoning_html(
    text: Any,
    *,
    max_length: int = TELEGRAM_MAX_TEXT,
    secrets: tuple[str, ...] | list[str] = (),
) -> str:
    """Render a reasoning block as a bounded expandable HTML quote.

    The content is sanitized/redacted first, then HTML-escaped, then bounded
    to fit Telegram's message limit. When the reasoning is longer than the
    available budget, a tail window (with a leading ellipsis) is kept so live
    streaming shows the latest thinking without ever exceeding the limit.
    """

    cleaned = sanitize_text(text, max_length=None, secrets=secrets)
    if not cleaned:
        return ""
    prefix = "<blockquote expandable>"
    suffix = "</blockquote>"
    limit = max(int(max_length), len(prefix) + len(suffix) + 2)
    budget = limit - len(prefix) - len(suffix)
    escaped_full = _html.escape(cleaned, quote=False)
    if len(escaped_full) <= budget:
        return f"{prefix}{escaped_full}{suffix}"
    ellipsis = "…"

    def render_suffix(length: int) -> str:
        if length >= len(cleaned):
            return _html.escape(cleaned, quote=False)
        if length <= 0:
            return ellipsis
        return ellipsis + _html.escape(cleaned[-length:], quote=False)

    low, high = 0, min(len(cleaned), budget)
    while low < high:
        mid = (low + high + 1) // 2
        if len(render_suffix(mid)) <= budget:
            low = mid
        else:
            high = mid - 1
    escaped = render_suffix(low)
    if len(escaped) > budget:
        escaped = ellipsis if len(ellipsis) <= budget else ""
    return f"{prefix}{escaped}{suffix}"


def format_tool_group(
    lines: list[str] | tuple[str, ...],
    *,
    max_length: int = TELEGRAM_MAX_TEXT,
    secrets: tuple[str, ...] | list[str] = (),
) -> str:
    """Join compact tool-call lines into one bounded editable message."""

    cleaned: list[str] = []
    for raw in lines:
        line = sanitize_text(raw, max_length=TOOL_LINE_MAX, secrets=secrets)
        if line:
            cleaned.append(line)
    if not cleaned:
        return ""
    text = "\n".join(cleaned)
    if len(text) <= max_length:
        return text
    budget = max(0, max_length - 2)  # room for the leading "…\n"
    kept: list[str] = []
    total = 0
    for line in reversed(cleaned):
        add = len(line) + (1 if kept else 0)
        if total + add > budget:
            break
        kept.append(line)
        total += add
    kept.reverse()
    if not kept:
        return sanitize_text(cleaned[-1], max_length=max_length, secrets=secrets)
    return "…\n" + "\n".join(kept)


@dataclass
class ProgressState:
    """Structured state rendered into status/final messages."""

    title: str
    phase: str = "queued"
    mode: str = DEFAULT_NOTIFY_MODE
    job_id: str | None = None
    elapsed_seconds: float = 0.0
    last_action: str | None = None
    activity: str | None = None
    step: int | None = None
    summary: str | None = None
    answer: str | None = None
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
    """Format a compact status card (kept as a formatter helper)."""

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
    """Format a concise status message (kept as a formatter helper)."""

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
    include_answer: bool = False,
) -> str:
    """Format the single final result message (outcome/job/PR/error/summary)."""

    lines = [
        f"{phase_emoji(state.phase)} {phase_label(state.phase)}",
        f"⏱ {format_elapsed(state.elapsed_seconds)}",
    ]
    if state.job_id:
        job = sanitize_text(state.job_id, max_length=100, secrets=secrets)
        if job:
            lines.append(f"🆔 {job}")
    summary = sanitize_text(state.summary, max_length=600, secrets=secrets) if state.summary else ""
    error = sanitize_text(state.error, max_length=400, secrets=secrets) if state.error else ""
    answer = (
        sanitize_text(state.answer, max_length=900, secrets=secrets)
        if include_answer and state.answer
        else ""
    )
    if answer and answer != summary:
        lines.append(f"💬 {answer}")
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

    def send_message(
        self,
        text: str,
        *,
        disable_notification: bool = False,
        parse_mode: str | None = None,
    ) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if disable_notification:
            payload["disable_notification"] = True
        if parse_mode:
            payload["parse_mode"] = parse_mode
        result = self._call("sendMessage", payload)
        if isinstance(result, dict):
            message_id = result.get("message_id")
            if isinstance(message_id, int) and not isinstance(message_id, bool):
                return message_id
        return None

    def edit_message(
        self,
        message_id: int,
        text: str,
        *,
        parse_mode: str | None = None,
    ) -> bool:
        payload: dict[str, Any] = {
            "chat_id": self.chat_id,
            "message_id": int(message_id),
            "text": text,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        result = self._call("editMessageText", payload, not_modified_ok=True)
        return result is not None


# -- OpenCode JSON output parsing (CLI fallback) ----------------------------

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
    """Parse OpenCode ``run --format json`` lines into safe live events.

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
            line_text = format_tool_info(part)
            action = safe_tool_action(part)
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


# -- serialized Telegram operation queue ------------------------------------


class SerializedOperationQueue:
    """Per-job FIFO operation queue: sends/edits run one at a time, in order."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._next_ticket = 0
        self._serving = 0

    def run(self, operation: Callable[[], Any]) -> Any:
        with self._condition:
            ticket = self._next_ticket
            self._next_ticket += 1
            while ticket != self._serving:
                self._condition.wait()
        try:
            return operation()
        finally:
            with self._condition:
                self._serving += 1
                self._condition.notify_all()


class JobNotifier:
    """Stream safe live events to Telegram per configured mode."""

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
        throttle: Callable[[float], float] | None = None,
    ) -> None:
        try:
            self.mode = normalize_notify_mode(mode)
        except NotifyConfigError:
            self.mode = DEFAULT_NOTIFY_MODE
        self.transport = transport
        self.clock = clock or time.time
        self.heartbeat_seconds = max(0.001, float(heartbeat_seconds))
        self.max_length = max(64, int(max_length))
        self.secrets = tuple(str(secret) for secret in secrets if secret)
        self._warn = warn or (lambda _message: None)
        self._warned: set[str] = set()
        self._throttle = throttle or edit_throttle_seconds
        self._ops = SerializedOperationQueue()
        self.state = ProgressState(title=short_title(title), mode=self.mode, job_id=job_id)
        self.message_id: int | None = None
        self._started_at: float | None = None
        self._last_attempt_at: float | None = None
        self._last_activity_at: float | None = None
        self._last_sent_text: str | None = None
        self._final_sent = False
        self._active_block: dict[str, Any] | None = None
        self._paused_blocks: dict[str, dict[str, Any]] = {}
        self._ended_blocks: set[str] = set()
        self._tool_group: dict[str, Any] | None = None
        self._block_seq = 0
        self._final_text: str = ""

    def add_secrets(self, secrets: tuple[str, ...] | list[str]) -> None:
        """Register additional values to redact (e.g. server password)."""

        current = list(self.secrets)
        for secret in secrets or ():
            text = str(secret or "")
            if text and text not in current:
                current.append(text)
        self.secrets = tuple(current)

    @property
    def enabled(self) -> bool:
        return self.mode != "off" and self.transport is not None

    @property
    def final_text(self) -> str:
        return self._final_text

    def set_title(self, title: Any) -> None:
        self.state.title = short_title(title)

    def set_step(self, step: Any) -> None:
        try:
            self.state.step = max(0, int(step))
        except (TypeError, ValueError):
            return

    def set_final_answer(self, text: Any) -> None:
        cleaned = sanitize_text(text, max_length=self.max_length, secrets=self.secrets)
        if cleaned:
            self._final_text = cleaned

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

    # -- transport primitives (always through the serialized queue) ------

    def _transport_send(
        self,
        text: str,
        now: float,
        *,
        parse_mode: str | None = None,
        notify: bool = False,
    ) -> bool:
        if not self.enabled:
            return False
        if not text:
            return False
        if parse_mode is None:
            text = sanitize_text(text, max_length=self.max_length, secrets=self.secrets)
        else:
            text = text[: self.max_length]
        if not text:
            return False
        self._last_attempt_at = now
        self._last_activity_at = now

        def operation() -> bool:
            try:
                message_id = self.transport.send_message(
                    text,
                    disable_notification=not notify,
                    parse_mode=parse_mode,
                )
            except TypeError:
                # Be tolerant of simple fake transports without keyword support.
                try:
                    message_id = self.transport.send_message(text)
                except Exception as exc:
                    self._warn_safe(f"telegram send failed: {type(exc).__name__}")
                    return False
            except Exception as exc:
                self._warn_safe(f"telegram send failed: {type(exc).__name__}")
                return False
            if not isinstance(message_id, int) or isinstance(message_id, bool) or message_id <= 0:
                self._warn_safe("telegram send failed")
                return False
            self.message_id = message_id
            self._last_sent_text = text
            return True

        return bool(self._ops.run(operation))

    def _transport_edit(
        self,
        message_id: int,
        text: str,
        now: float,
        *,
        parse_mode: str | None = None,
    ) -> bool:
        if not self.enabled or not text:
            return False
        if parse_mode is None:
            text = sanitize_text(text, max_length=self.max_length, secrets=self.secrets)
        else:
            text = text[: self.max_length]
        if not text:
            return False
        self._last_attempt_at = now
        self._last_activity_at = now

        def operation() -> bool:
            try:
                edited = bool(
                    self.transport.edit_message(message_id, text, parse_mode=parse_mode)
                )
            except TypeError:
                try:
                    edited = bool(self.transport.edit_message(message_id, text))
                except Exception as exc:
                    self._warn_safe(f"telegram edit failed: {type(exc).__name__}")
                    return False
            except Exception as exc:
                self._warn_safe(f"telegram edit failed: {type(exc).__name__}")
                return False
            if not edited:
                self._warn_safe("telegram edit failed")
                return False
            self._last_sent_text = text
            return True

        return bool(self._ops.run(operation))

    # -- rendering -------------------------------------------------------

    def render(self) -> str:
        """Render the current state into a compact status card."""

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
            include_answer=self.mode == "slim",
        )

    def _can_stream_kind(self, kind: str) -> bool:
        if self.mode == "full":
            return kind in ("text", "reasoning")
        if self.mode == "compact":
            return kind == "text"
        return False

    def _render_block(self, block: Mapping[str, Any]) -> tuple[str, str | None]:
        text = str(block.get("text") or "")
        if block.get("kind") == "reasoning":
            rendered = format_reasoning_html(
                text,
                max_length=self.max_length,
                secrets=self.secrets,
            )
            return rendered, "HTML"
        rendered = sanitize_text(text, max_length=self.max_length, secrets=self.secrets)
        return rendered, None

    def _flush_block(self, block: dict[str, Any], now: float, *, force: bool) -> bool:
        if not self._can_stream_kind(str(block.get("kind") or "")):
            return False
        if not self.enabled:
            return False
        rendered, parse_mode = self._render_block(block)
        if not rendered:
            return False
        if rendered == block.get("sent_text"):
            block["dirty"] = False
            return False
        message_id = block.get("message_id")
        if message_id is None:
            if block.get("last_edit_at") is not None and not force and not self._edit_allowed(block, now):
                block["dirty"] = True
                return False
            sent = self._transport_send(rendered, now, parse_mode=parse_mode)
            block["last_edit_at"] = now
            if sent:
                block["message_id"] = self.message_id
                block["sent_text"] = rendered
                block["dirty"] = False
            else:
                block["dirty"] = True
            return sent
        if not force and not self._edit_allowed(block, now):
            block["dirty"] = True
            return False
        edited = self._transport_edit(int(message_id), rendered, now, parse_mode=parse_mode)
        block["last_edit_at"] = now
        if edited:
            block["sent_text"] = rendered
            block["dirty"] = False
        else:
            block["dirty"] = True
        return edited

    def _edit_allowed(self, block: Mapping[str, Any], now: float) -> bool:
        last = block.get("last_edit_at")
        if last is None:
            return True
        self._sync_elapsed(now)
        interval = max(0.0, float(self._throttle(self.state.elapsed_seconds)))
        return (now - float(last)) >= interval

    def _remember_final_text(self, block: Mapping[str, Any]) -> None:
        if block.get("kind") != "text":
            return
        text = str(block.get("text") or "")
        if text.strip():
            self._final_text = sanitize_text(
                text, max_length=self.max_length, secrets=self.secrets
            )

    def _close_active_block(
        self,
        now: float,
        *,
        force: bool = True,
        mark_ended: bool = True,
    ) -> bool:
        block = self._active_block
        if block is None:
            return False
        self._active_block = None
        block_id = str(block.get("id") or "")
        changed = self._flush_block(block, now, force=force)
        if mark_ended:
            if block_id:
                self._ended_blocks.add(block_id)
            self._remember_final_text(block)
        elif block_id:
            # Paused by an interleaved block/tool call: keep it editable so a
            # late delta/end for the same block is not dropped.
            self._paused_blocks[block_id] = block
        return changed

    # -- tool group ------------------------------------------------------

    def _flush_tool_group(self, group: dict[str, Any], now: float, *, force: bool) -> bool:
        if self.mode != "full" or not self.enabled:
            return False
        rendered = format_tool_group(
            list(group["entries"].values()),
            max_length=self.max_length,
            secrets=self.secrets,
        )
        if not rendered:
            return False
        if rendered == group.get("sent_text"):
            group["dirty"] = False
            return False
        message_id = group.get("message_id")
        if message_id is None:
            last = group.get("last_edit_at")
            if last is not None and not force:
                self._sync_elapsed(now)
                interval = max(0.0, float(self._throttle(self.state.elapsed_seconds)))
                if (now - float(last)) < interval:
                    group["dirty"] = True
                    return False
            sent = self._transport_send(rendered, now)
            group["last_edit_at"] = now
            if sent:
                group["message_id"] = self.message_id
                group["sent_text"] = rendered
                group["dirty"] = False
            else:
                group["dirty"] = True
            return sent
        if not force:
            last = group.get("last_edit_at")
            if last is not None:
                self._sync_elapsed(now)
                interval = max(0.0, float(self._throttle(self.state.elapsed_seconds)))
                if (now - float(last)) < interval:
                    group["dirty"] = True
                    return False
        edited = self._transport_edit(int(message_id), rendered, now)
        group["last_edit_at"] = now
        if edited:
            group["sent_text"] = rendered
            group["dirty"] = False
        else:
            group["dirty"] = True
        return edited

    def _close_tool_group(self, now: float, *, force: bool = True) -> bool:
        group = self._tool_group
        self._tool_group = None
        if group is None:
            return False
        return self._flush_tool_group(group, now, force=force)

    # -- public event API ------------------------------------------------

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
        """Record a phase transition. Phases never send intermediate messages."""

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
        return False

    def action(self, action: str, *, step: int | None = None, now: float | None = None) -> bool:
        """Record the latest safe tool/step summary without sending anything."""

        now_value = self._now(now)
        self._sync_elapsed(now_value)
        self.state.last_action = sanitize_text(action, max_length=100, secrets=self.secrets)
        if step is not None:
            self.set_step(step)
        return False

    def start_block(self, kind: str, block_id: str | None = None, *, now: float | None = None) -> bool:
        """Start one reasoning/text block (closing the previous active block)."""

        now_value = self._now(now)
        self._sync_elapsed(now_value)
        if kind not in ("text", "reasoning"):
            return False
        if self.state.finished:
            return False
        if block_id is None:
            self._block_seq += 1
            block_id = f"{kind}-{self._block_seq}"
        if block_id in self._ended_blocks:
            return False
        active = self._active_block
        if active is not None and active.get("id") == block_id and active.get("kind") == kind:
            return False
        changed = False
        if active is not None:
            changed = self._close_active_block(now_value, force=True, mark_ended=False) or changed
        if self._tool_group is not None:
            changed = self._close_tool_group(now_value, force=True) or changed
        if self.state.finished:
            return changed
        paused = self._paused_blocks.pop(block_id, None)
        if paused is not None and paused.get("kind") == kind:
            self._active_block = paused
            return changed
        self._active_block = {
            "kind": kind,
            "id": block_id,
            "text": "",
            "message_id": None,
            "sent_text": None,
            "last_edit_at": None,
            "dirty": False,
        }
        return changed

    def update_block(
        self,
        kind: str,
        block_id: str | None,
        *,
        text: str | None = None,
        delta: str | None = None,
        snapshot: bool = False,
        now: float | None = None,
    ) -> bool:
        """Append a delta or replace content for the active block (throttled)."""

        if kind not in ("text", "reasoning"):
            return False
        if self.state.finished:
            return False
        if block_id is None:
            active = self._active_block
            if active is None or active.get("kind") != kind:
                self.start_block(kind, None, now=now)
            active = self._active_block
            if active is None:
                return False
            block_id = str(active.get("id"))
        if block_id in self._ended_blocks:
            return False
        now_value = self._now(now)
        self._sync_elapsed(now_value)
        active = self._active_block
        if (
            active is None
            or active.get("id") != block_id
            or active.get("kind") != kind
        ):
            paused = self._paused_blocks.get(block_id)
            if paused is not None and paused.get("kind") == kind:
                if delta is not None and str(delta):
                    paused["text"] = str(paused.get("text") or "") + str(delta)
                if text is not None:
                    paused["text"] = str(text)
                if not paused.get("text"):
                    return False
                return self._flush_block(paused, now_value, force=False)
            if active is not None and active.get("id") != block_id:
                self._close_active_block(now_value, force=True, mark_ended=False)
            if self._active_block is None or self._active_block.get("id") != block_id:
                self.start_block(kind, block_id, now=now)
            active = self._active_block
            if active is None or active.get("id") != block_id or active.get("kind") != kind:
                return False
        if self.state.finished:
            return False
        if delta is not None and str(delta):
            active["text"] = str(active.get("text") or "") + str(delta)
        if text is not None:
            active["text"] = str(text)
        if not active.get("text"):
            return False
        return self._flush_block(active, now_value, force=False)

    def end_block(
        self,
        kind: str,
        block_id: str | None = None,
        *,
        text: str | None = None,
        now: float | None = None,
    ) -> bool:
        """Finish the block, flushing its final content immediately."""

        if kind not in ("text", "reasoning"):
            return False
        if self.state.finished:
            return False
        now_value = self._now(now)
        self._sync_elapsed(now_value)
        if block_id is not None and block_id in self._ended_blocks:
            return False
        if block_id is not None and block_id in self._paused_blocks:
            paused = self._paused_blocks.get(block_id)
            if paused is not None and paused.get("kind") == kind:
                self._paused_blocks.pop(block_id, None)
                if text is not None:
                    paused["text"] = str(text)
                if not paused.get("text"):
                    self._ended_blocks.add(block_id)
                    return False
                changed = self._flush_block(paused, now_value, force=True)
                self._remember_final_text(paused)
                self._ended_blocks.add(block_id)
                return changed
        active = self._active_block
        matching = (
            active is not None
            and (block_id is None or active.get("id") == block_id)
            and active.get("kind") == kind
        )
        if not matching:
            if block_id is None:
                self._block_seq += 1
                block_id = f"{kind}-{self._block_seq}"
            if active is not None:
                self._close_active_block(now_value, force=True, mark_ended=False)
            if self._tool_group is not None:
                self._close_tool_group(now_value, force=True)
            block = {
                "kind": kind,
                "id": block_id,
                "text": str(text or ""),
                "message_id": None,
                "sent_text": None,
                "last_edit_at": None,
                "dirty": False,
            }
            if not block["text"]:
                if block_id:
                    self._ended_blocks.add(block_id)
                return False
            changed = self._flush_block(block, now_value, force=True)
            self._remember_final_text(block)
            if block_id:
                self._ended_blocks.add(block_id)
            return changed
        assert active is not None
        if text is not None:
            active["text"] = str(text)
        changed = self._flush_block(active, now_value, force=True)
        self._active_block = None
        if block_id:
            self._ended_blocks.add(block_id)
        self._remember_final_text(active)
        return changed

    def tool_event(
        self,
        line: str,
        *,
        action: str | None = None,
        call_id: str | None = None,
        step: int | None = None,
        now: float | None = None,
    ) -> bool:
        """Record a compact tool-call line; full mode groups consecutive calls."""

        if self.state.finished:
            return False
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
        if self.mode != "full" or not self.enabled:
            return False
        changed = False
        if self._active_block is not None:
            changed = self._close_active_block(now_value, force=True, mark_ended=False) or changed
        group = self._tool_group
        if group is None:
            group = {
                "entries": OrderedDict(),
                "message_id": None,
                "sent_text": None,
                "last_edit_at": None,
                "dirty": False,
            }
            self._tool_group = group
        key = call_id if call_id else f"_{len(group['entries'])}"
        group["entries"][key] = cleaned_line
        changed = self._flush_tool_group(group, now_value, force=False) or changed
        return changed

    def text_event(self, text: str, *, action: str | None = None, now: float | None = None) -> bool:
        """Deliver a completed assistant text block (CLI fallback / one-shot)."""

        if self.state.finished:
            return False
        now_value = self._now(now)
        self._sync_elapsed(now_value)
        raw = str(text or "")
        cleaned = sanitize_text(raw, max_length=self.max_length, secrets=self.secrets)
        if not cleaned:
            return False
        self.state.activity = f"💬 {short_title(cleaned, max_length=120)}"
        safe_action = action or _text_event_action(cleaned)
        if safe_action:
            self.state.last_action = sanitize_text(safe_action, max_length=100, secrets=self.secrets)
        self._block_seq += 1
        return self.end_block("text", f"text-{self._block_seq}", text=cleaned, now=now_value)

    def tick(self, now: float | None = None) -> bool:
        """Update elapsed time; send a silent idle heartbeat in compact mode."""

        now_value = self._now(now)
        if self.state.finished:
            return False
        self._sync_elapsed(now_value)
        if not self.enabled or self.mode != "compact":
            return False
        if self._active_block is not None:
            return False
        reference = self._last_activity_at if self._last_activity_at is not None else self._started_at
        if reference is None:
            return False
        if now_value - reference < self.heartbeat_seconds:
            return False
        text = f"⏳ still working… {format_elapsed(self.state.elapsed_seconds)}"
        return self._transport_send(text, now_value)

    def finish(
        self,
        phase: str,
        *,
        action: str | None = None,
        summary: str | None = None,
        answer: str | None = None,
        url: str | None = None,
        error: str | None = None,
        log_lines: list[str] | tuple[str, ...] | None = None,
        elapsed: float | None = None,
        now: float | None = None,
    ) -> bool:
        """Send the single final result message (normal notification)."""

        if self.state.finished or self._final_sent:
            return False
        now_value = self._now(now)
        if elapsed is not None:
            self._started_at = now_value - max(0.0, float(elapsed))
        if self._started_at is None:
            self._started_at = now_value
        self._sync_elapsed(now_value)
        # Flush any still-open blocks/tool group before the final message.
        for paused in list(self._paused_blocks.values()):
            self._flush_block(paused, now_value, force=True)
        self._paused_blocks.clear()
        if self._active_block is not None:
            self._close_active_block(now_value, force=True)
        if self._tool_group is not None:
            self._close_tool_group(now_value, force=True)
        self.state.phase = str(phase)
        if action is not None:
            self.state.last_action = sanitize_text(action, max_length=100, secrets=self.secrets)
        if summary is not None:
            self.state.summary = summary
        if answer is not None:
            self.set_final_answer(answer)
        if self.mode == "slim" and self._final_text:
            self.state.answer = self._final_text
        if url is not None:
            self.state.url = url
        if error is not None:
            self.state.error = error
        if log_lines is not None:
            self.state.log_lines = list(log_lines)
        self.state.finished = True
        if not self.enabled:
            self._final_sent = True
            return False
        self._final_sent = True
        final_text = self._render_final()
        return self._transport_send(final_text, now_value, notify=True)
