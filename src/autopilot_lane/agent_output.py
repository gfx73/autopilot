"""Safe agent-output sanitization, formatting, and CLI fallback parsing.

Shared helpers used by the local runner and the OpenCode server client:

* secret/ANSI/control-character sanitization and text truncation,
* concise titles and elapsed-time formatting,
* compact, output-free tool-call formatting,
* parsing ``opencode run --format json`` lines into safe internal events.

Stdlib only. These utilities never emit durable job state or talk to Telegram;
they only keep logs, console output, and error messages bounded and free of
credentials.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Mapping

MAX_TEXT_CHARS = 4096
TEXT_EVENT_MAX_LENGTH = MAX_TEXT_CHARS - 200
TOOL_FIELD_MAX = 128
TOOL_LINE_MAX = 160
MAX_LOG_LINES = 3
DELTA_CHUNK_CHARS = 4096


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
    max_length: int | None = MAX_TEXT_CHARS,
    secrets: tuple[str, ...] | list[str] | Iterable[str] = (),
    preserve_whitespace: bool = False,
) -> str:
    """Remove control characters, redact likely secrets, and truncate.

    With ``preserve_whitespace=True`` streamed block text keeps its original
    spacing/newlines so callers can concatenate it faithfully.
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
    """Build a safe compact ``last_action`` summary.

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
    """Parse OpenCode ``run --format json`` lines into safe internal events.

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
