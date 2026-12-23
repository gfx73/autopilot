"""Thin runner for the local (Mac / OpenCode CLI) autopilot lane.

The runner owns process-level concerns so the OpenCode agent can focus on the
task: locking, branch creation, claiming GitHub issues, invoking ``opencode
run`` headlessly, committing changes, and opening a draft pull request.

The runner lives in the vendored framework (``autopilot/src/autopilot_lane``)
or in the framework source repository itself. It targets a project repository
(``--repo``), reads optional defaults from the project's ``autopilot.config.json``
and resolves prompt templates from the framework directory, rendering both the
configured ``{{UPPER_CASE}}`` variables and the runtime ``{{lower_case}}``
values.

Stdlib only. See ``docs/AUTOPILOT.md`` for usage and conventions.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import dataclasses
import datetime as _dt
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator

from . import slugify
from .config import (
    ConfigError,
    framework_dir,
    framework_version,
    load_config_or_default,
    render_template,
    template_variables,
)
from .job_events import (
    AgentOutputParser,
    DEFAULT_NOTIFY_MODE,
    JOURNAL_SCHEMA,
    JobJournal,
    MAX_TEXT_CHARS,
    NOTIFY_MODES,
    NotifyConfigError,
    format_elapsed,
    normalize_notify_mode,
    phase_label,
    safe_log_tail,
    sanitize_text,
    short_title,
)
from .opencode_server import (
    OpenCodeV2Client,
    is_valid_session_id,
    resolve_server_config,
    resolve_transport,
    run_server_agent,
)

DEFAULT_AGENT = "autopilot"
DEFAULT_TASK_AGENT = "autopilot-worker"
DEFAULT_MODEL = "opencode-go/deepseek-v4.1-flash"
DEFAULT_TIMEOUT_MINUTES = 180
DEFAULT_BASE_BRANCH = "main"
DEFAULT_MERGE_TIMEOUT_MINUTES = 25.0
DEFAULT_MERGE_POLL_SECONDS = 15.0
TASK_MODE_ENV = "AUTOPILOT_TASK_MODE"
TASK_JOB_ENV = "AUTOPILOT_JOB_ID"


class RunnerError(RuntimeError):
    """A user-facing runner error (no traceback by default)."""


@dataclasses.dataclass
class RunResult:
    """Metadata written by the agent to ``.autopilot/result.json``."""

    status: str
    title: str | None = None
    summary: str | None = None


@dataclasses.dataclass
class TaskOutcome:
    """Result of an isolated worktree or dispatch invocation."""

    status: str
    url: str | None = None
    job_id: str | None = None
    issue_number: int | None = None
    branch: str | None = None
    worktree: str | None = None
    message: str | None = None
    log: str | None = None
    session_id: str | None = None
    report: str | None = None


@dataclasses.dataclass
class MergeOutcome:
    """Result of an owner-confirmed pull request merge."""

    pr_number: int
    url: str
    branch: str | None = None
    merge_commit: str | None = None
    squash: bool = False
    was_draft: bool = False
    message: str = ""


@dataclasses.dataclass
class ResolvedBase:
    """Resolved starting point for a new task branch."""

    requested: str
    kind: str
    ref: str
    branch: str | None = None
    pr_number: int | None = None
    merged: bool = False
    note: str = ""


_ISSUE_META_RE = re.compile(r"<!--\s*autopilot-meta\s+(\{.*?\})\s*-->", re.DOTALL)
_PR_URL_RE = re.compile(r"^https?://[^/\s]+/([^/\s]+)/([^/\s]+)/pull/(\d+)(?:[/?#].*)?$")
_PR_NUMBER_RE = re.compile(r"^#?(\d+)$")


def encode_issue_metadata(metadata: dict[str, Any]) -> str:
    """Encode machine-readable runner metadata as an HTML comment marker."""

    payload = json.dumps(metadata, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    # Escape hyphens so the JSON cannot terminate the HTML comment early.
    payload = payload.replace("-", "\\u002d")
    return f"<!-- autopilot-meta {payload} -->"


def parse_issue_metadata(body: str) -> tuple[dict[str, Any], str]:
    """Parse and remove the runner metadata marker from an issue body."""

    matches = list(_ISSUE_META_RE.finditer(body))
    if not matches:
        if "<!-- autopilot-meta" in body:
            raise RunnerError("invalid autopilot metadata marker in issue body")
        return {}, body
    if len(matches) > 1:
        raise RunnerError("multiple autopilot metadata markers in issue body")
    match = matches[0]
    try:
        data = json.loads(match.group(1))
    except ValueError as exc:
        raise RunnerError(f"invalid autopilot metadata JSON in issue body: {exc}") from exc
    if not isinstance(data, dict):
        raise RunnerError("autopilot metadata marker must contain a JSON object")
    cleaned = (body[:match.start()] + body[match.end():]).strip("\n")
    if cleaned and body.endswith("\n"):
        cleaned += "\n"
    return data, cleaned


def _validated_issue_base(metadata: dict[str, Any]) -> str | None:
    base = metadata.get("base")
    if base is None:
        return None
    if not isinstance(base, str) or not base.strip():
        raise RunnerError("invalid 'base' value in autopilot issue metadata")
    return base.strip()


def _validated_origin_session_id(metadata: dict[str, Any]) -> str | None:
    origin = metadata.get("origin_session_id")
    return origin if is_valid_session_id(origin) else None


def parse_issue_marker(body: str) -> tuple[str | None, str | None, str]:
    """Extract stacked base, optional origin session id, and cleaned issue body.

    Invalid/missing origin ids are ignored (metadata is untrusted); an invalid
    ``base`` value still raises because stacked bases must fail clearly.
    """

    metadata, cleaned = parse_issue_metadata(body)
    base = _validated_issue_base(metadata)
    origin_session_id = _validated_origin_session_id(metadata)
    return base, origin_session_id, cleaned


def parse_issue_base(body: str) -> tuple[str | None, str]:
    """Extract the stacked-task base reference and cleaned issue body."""

    base, _origin, cleaned = parse_issue_marker(body)
    return base, cleaned


SESSION_TITLE_LIMIT = 100


def _session_title(prefix: str, text: str) -> str:
    collapsed = " ".join(str(text or "").split())
    title = f"{prefix}: {collapsed}" if collapsed else prefix
    if len(title) > SESSION_TITLE_LIMIT:
        title = title[: SESSION_TITLE_LIMIT - 3].rstrip() + "..."
    return title


def _session_metadata(*, tags: list[str], origin_session_id: str | None = None) -> dict[str, Any]:
    session_ui: dict[str, Any] = {"interactive": False, "tags": list(tags)}
    if origin_session_id and is_valid_session_id(origin_session_id):
        session_ui["origin"] = origin_session_id
    return {"sessionUi": session_ui}


def _open_code_origin_session_id() -> str | None:
    raw = os.environ.get("OPENCODE_SESSION_ID", "").strip()
    return raw if is_valid_session_id(raw) else None


def is_valid_branch_name(name: str) -> bool:
    if not name or len(name) > 250:
        return False
    if name.startswith("-") or name.startswith("/") or name.endswith("/") or name.endswith("."):
        return False
    if name == "HEAD" or name.startswith("refs/"):
        return False
    if ".." in name or "//" in name or "@{" in name:
        return False
    if any(ch in name for ch in " ~^:?*[\\"):
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return False
    for part in name.split("/"):
        if not part or part.startswith(".") or part.endswith(".lock"):
            return False
    return True


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return _dt.date.today().isoformat()


def stamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d-%H%M%S")


class RunLog:
    """Append to a run log file and mirror status lines to stdout."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._fp = path.open("a", encoding="utf-8")
        self.recent: collections.deque[str] = collections.deque(maxlen=20)

    def write(self, message: str) -> None:
        line = f"[{utc_now()}] {message}"
        self._fp.write(line + "\n")
        self._fp.flush()
        self.recent.append(message)
        print(line, flush=True)

    def write_raw(self, line: str) -> None:
        """Append a raw (e.g. server event) line to the local run log only."""

        self._fp.write(line.rstrip("\r\n") + "\n")
        self._fp.flush()

    def close(self) -> None:
        self._fp.close()


@contextlib.contextmanager
def run_lock(lock_path: Path, mode: str) -> Iterator[None]:
    """Create an exclusive lock; reclaim it if the owning process is gone."""

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    acquired = False
    for attempt in range(2):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            owner: dict[str, Any] = {}
            try:
                owner = json.loads(lock_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            pid = owner.get("pid")
            alive = False
            if isinstance(pid, int) and pid > 0:
                try:
                    os.kill(pid, 0)
                    alive = True
                except OSError:
                    alive = False
            if alive or attempt == 1:
                started = owner.get("started_at", "unknown")
                raise RunnerError(
                    f"another local autopilot run is active (pid={pid}, started={started}); "
                    f"lock file: {lock_path}"
                )
            # Stale lock from a dead process: remove and retry once.
            try:
                lock_path.unlink()
            except FileNotFoundError:
                pass
            continue
        payload = {"pid": os.getpid(), "started_at": utc_now(), "mode": mode}
        os.write(fd, json.dumps(payload).encode("utf-8"))
        os.close(fd)
        acquired = True
        break
    if not acquired:  # pragma: no cover
        raise RunnerError(f"could not acquire lock: {lock_path}")
    try:
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            lock_path.unlink()


def resolve_framework_dir(repo: Path) -> Path:
    """Find the framework directory for *repo*, falling back to this module's tree.

    A consumer project has the framework vendored at ``<repo>/autopilot``; the
    framework repository itself has ``prompts/`` and ``src/`` at its root. When
    the runner is used against an arbitrary git repository (for example in
    tests or for a not-yet-vendored project) it falls back to the framework
    checkout that contains this module, so the runner still works.
    """

    try:
        return framework_dir(repo)
    except ConfigError:
        module_fw = Path(__file__).resolve().parents[2]
        if (module_fw / "prompts").is_dir():
            return module_fw
        raise RunnerError(f"no autopilot framework found for repository: {repo}")


class LocalRunner:
    def __init__(
        self,
        repo: Path,
        *,
        opencode_bin: str = "opencode",
        gh_bin: str = "gh",
        git_bin: str = "git",
        agent: str | None = None,
        model: str | None = None,
        timeout_minutes: int | None = None,
        dry_run: bool = False,
        notify: str | None = None,
        opencode_client: Any | None = None,
    ) -> None:
        self.repo = repo.resolve()
        try:
            self.config = load_config_or_default(self.repo)
        except ConfigError as exc:
            raise RunnerError(str(exc)) from exc
        self.framework_dir = resolve_framework_dir(self.repo)
        self.prompts_dir = self.framework_dir / "prompts"
        agent_cfg = self.config.get("agent") or {}
        runner_cfg = self.config.get("runner") or {}
        self.opencode_bin = opencode_bin
        self.gh_bin = gh_bin
        self.git_bin = git_bin
        # Headless task/worktree/queue/cycle/research runs use the strict worker
        # agent by default; the interactive chat agent is agent.default_agent
        # (opencode.jsonc). Explicit --agent / AUTOPILOT_AGENT still win for
        # non-interactive agents; selecting the interactive profile headless
        # would auto-approve its `ask` rules under --auto, so refuse it.
        self.agent = (
            agent
            or os.environ.get("AUTOPILOT_AGENT")
            or str(agent_cfg.get("task_agent") or DEFAULT_TASK_AGENT)
        )
        interactive_agents = {DEFAULT_AGENT}
        configured_default = agent_cfg.get("default_agent")
        if isinstance(configured_default, str) and configured_default:
            interactive_agents.add(configured_default)
        if self.agent in interactive_agents:
            raise RunnerError(
                f"refusing to run the interactive agent {self.agent!r} for headless task runs: "
                f"its permission-ask rules would be auto-approved here; use a strict worker "
                f"(agent.task_agent, default {DEFAULT_TASK_AGENT!r})"
            )
        self.model = model or os.environ.get("AUTOPILOT_MODEL") or str(agent_cfg.get("model") or DEFAULT_MODEL)
        if timeout_minutes is None:
            env_timeout = os.environ.get("AUTOPILOT_TIMEOUT_MINUTES")
            timeout_minutes = int(env_timeout) if env_timeout else int(runner_cfg.get("default_timeout_minutes", DEFAULT_TIMEOUT_MINUTES))
        self.timeout_minutes = timeout_minutes
        labels = self.config.get("labels") or {}
        self.approved_label = str(labels.get("approved", "approved"))
        self.local_label = str(labels.get("local", "local"))
        self.wip_label = str(labels.get("wip", "local-wip"))
        self.research_label = str(labels.get("research", "research"))
        branches = self.config.get("branches") or {}
        prefix = str(branches.get("local_prefix", "local/"))
        self.branch_prefix = prefix if prefix.endswith("/") else prefix + "/"
        dispatch_cfg = self.config.get("dispatch") or {}
        self.dispatch_route = str(dispatch_cfg.get("default_route", "local"))
        self.dispatch_command = str(dispatch_cfg.get("command", "scripts/autopilot-local"))
        self.intent_prefix = str(dispatch_cfg.get("intent_prefix", "/ship"))
        self.worktree_root = self._project_path(dispatch_cfg.get("worktree_root", ".autopilot/worktrees"))
        self.job_dir = self._project_path(dispatch_cfg.get("job_root", ".autopilot/jobs"))
        self.worktree_ttl_hours = float(dispatch_cfg.get("worktree_ttl_hours", 72) or 0)
        self.auto_issue = bool(dispatch_cfg.get("auto_issue", True))
        self.notify_origin_resume = bool(dispatch_cfg.get("notify_origin_resume", False))
        telegram_cfg = self.config.get("telegram") or {}
        if not isinstance(telegram_cfg, dict):
            telegram_cfg = {}
        raw_notify = (
            notify
            or os.environ.get("AUTOPILOT_NOTIFY")
            or os.environ.get("AUTOPILOT_NOTIFY_MODE")
            or telegram_cfg.get("notifications", DEFAULT_NOTIFY_MODE)
        )
        try:
            self.notify_mode = normalize_notify_mode(raw_notify)
        except NotifyConfigError as exc:
            raise RunnerError(str(exc)) from exc
        opencode_cfg = self.config.get("opencode") or {}
        if not isinstance(opencode_cfg, dict):
            opencode_cfg = {}
        self.opencode_config = opencode_cfg
        self._sensitive_values: tuple[str, ...] = ()
        self.opencode_client = opencode_client
        self._last_agent_error: str | None = None
        self._recent_agent_lines: collections.deque[str] = collections.deque(maxlen=5)
        self._final_answer: str | None = None
        self._subagents: dict[str, dict[str, Any]] = {}
        self._journals: dict[str, JobJournal] = {}
        self._cli_block_seq = 0
        self.session_id: str | None = None
        self._run_tool_entries: list[tuple[str | None, str]] = []
        self._last_changed_files: list[str] = []
        self.dry_run = dry_run
        self.autopilot_dir = self.repo / ".autopilot"
        self.log_dir = self.autopilot_dir / "logs"
        self.lock_path = self.autopilot_dir / "lock"
        self.log: RunLog | None = None
        self.branch: str | None = None
        self._start_branch: str | None = None
        self._base_ref = "origin/main"
        self._active_root: Path | None = None
        self.isolated_worktree: Path | None = None
        self.timed_out = False
        self.last_result: RunResult | None = None

    def _project_path(self, value: Any) -> Path:
        path = Path(str(value))
        return path if path.is_absolute() else self.repo / path

    def active_root(self) -> Path:
        """Working directory for git/agent operations (main repo or worktree)."""

        return self._active_root or self.repo

    def _template_variables(self) -> dict[str, str]:
        try:
            return template_variables(self.config, self.framework_dir)
        except ConfigError as exc:
            raise RunnerError(str(exc)) from exc

    def render_prompt(self, template_name: str, **values: str) -> str:
        path = self.prompts_dir / template_name
        if not path.is_file():
            raise RunnerError(f"prompt template not found: {path}")
        text = path.read_text(encoding="utf-8")
        variables = self._template_variables()
        variables.update({key: str(value) for key, value in values.items()})
        try:
            return render_template(text, variables)
        except ConfigError as exc:
            raise RunnerError(f"{template_name}: {exc}") from exc

    # -- process helpers -------------------------------------------------

    def _base_env(self, root: Path | None = None) -> dict[str, str]:
        """Environment for child processes.

        OpenCode v2 resolves its project location from ``$PWD`` rather than the
        process cwd, so always pin it to the active repository (the isolated
        worktree in worktree mode, otherwise the project root). Also prevent
        git/gh prompts and avoid accidentally using a Console API key instead
        of the local subscription login.
        """

        env = os.environ.copy()
        env["PWD"] = str(root or self.active_root())
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        env.setdefault("GH_PROMPT_DISABLED", "1")
        for key in ("OPENCODE_API_KEY", "OPENCODE_GO_API_KEY", "OPENCODE_ZEN_API_KEY"):
            env.pop(key, None)
        return env

    def _cmd(self, argv: list[str], *, cwd: Path | None = None, check: bool = True,
             env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        root = cwd or self.active_root()
        try:
            proc = subprocess.run(
                argv,
                cwd=str(root),
                text=True,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                env=env if env is not None else self._base_env(root),
                check=False,
            )
        except FileNotFoundError as exc:
            raise RunnerError(f"command not found: {argv[0]}") from exc
        if check and proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[-1500:]
            raise RunnerError(f"command failed ({proc.returncode}): {' '.join(argv)}\n{detail}")
        return proc

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self._cmd([self.git_bin, *args], check=check)

    def _git_main(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self._cmd([self.git_bin, *args], cwd=self.repo, check=check)

    def _gh(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self._cmd([self.gh_bin, *args], check=check)

    # -- owner-confirmed merge ------------------------------------------

    @staticmethod
    def _task_mode_marker() -> str | None:
        raw = os.environ.get(TASK_MODE_ENV, "").strip()
        if raw and raw.lower() not in ("0", "false", "no", "off"):
            return f"{TASK_MODE_ENV}={raw}"
        job_id = os.environ.get(TASK_JOB_ENV, "").strip()
        if job_id:
            return f"{TASK_JOB_ENV}={job_id}"
        return None

    def _agent_env(self, *, job_id: str | None = None) -> dict[str, str]:
        """Environment for agent child processes, marking task mode.

        The marker is inherited by shell commands the agent runs, so
        ``scripts/autopilot-local merge`` refuses to act inside dispatched /
        automated task runs. Interactive owner sessions never set it.
        """

        env = self._base_env()
        env[TASK_MODE_ENV] = "1"
        if job_id:
            env[TASK_JOB_ENV] = job_id
        return env

    def _resolve_branch_pr(self, branch: str) -> int:
        if not is_valid_branch_name(branch):
            raise RunnerError(f"invalid merge target branch name: {branch!r}")
        proc = self._gh(
            "pr", "list", "--head", branch, "--state", "all",
            "--json", "number,state,url,isDraft,headRefName,baseRefName,isCrossRepository",
            "--limit", "100",
        )
        try:
            entries = json.loads(proc.stdout)
        except ValueError as exc:
            raise RunnerError(f"could not parse PR list JSON for branch {branch!r}") from exc
        if not isinstance(entries, list):
            raise RunnerError(f"PR list JSON for branch {branch!r} is not a list")
        entries = [entry for entry in entries if isinstance(entry, dict) and entry.get("number") is not None]
        if not entries:
            raise RunnerError(f"no pull request found for branch {branch!r}")
        open_entries = [
            entry for entry in entries
            if str(entry.get("state") or "").upper() == "OPEN"
        ]
        if len(open_entries) > 1:
            numbers = ", ".join(f"#{entry.get('number')}" for entry in sorted(
                open_entries, key=lambda item: int(item.get("number", 0))
            ))
            raise RunnerError(
                f"multiple open pull requests match branch {branch!r}: {numbers}; "
                "specify a PR number or URL"
            )
        if len(open_entries) == 1:
            return int(open_entries[0]["number"])
        if len(entries) == 1:
            return int(entries[0]["number"])
        numbers = ", ".join(f"#{number}" for number in sorted(
            int(entry["number"]) for entry in entries
        ))
        raise RunnerError(
            f"multiple pull requests match branch {branch!r} and none are open: {numbers}; "
            "specify a PR number or URL"
        )

    def _resolve_merge_target(self, target: str) -> int:
        ref = target.strip()
        if not ref:
            raise RunnerError("merge target must not be empty")
        url_match = _PR_URL_RE.match(ref)
        if url_match:
            self._check_pr_url_repo(url_match.group(1), url_match.group(2))
            return int(url_match.group(3))
        number_match = _PR_NUMBER_RE.match(ref)
        if number_match:
            return int(number_match.group(1))
        if self._JOB_ID_RE.match(ref) and ".." not in ref and self._job_path(ref).is_file():
            data = self.read_job(ref)
            url_value = data.get("url")
            if isinstance(url_value, str) and url_value.strip():
                url_match = _PR_URL_RE.match(url_value.strip())
                if url_match:
                    self._check_pr_url_repo(url_match.group(1), url_match.group(2))
                    return int(url_match.group(3))
            branch = data.get("branch")
            if isinstance(branch, str) and branch.strip():
                return self._resolve_branch_pr(branch.strip())
            raise RunnerError(f"job {ref} has no pull request URL or branch")
        if not is_valid_branch_name(ref):
            raise RunnerError(f"invalid merge target: {ref!r}")
        return self._resolve_branch_pr(ref)

    def _view_merge_pr(self, number: int) -> dict[str, Any]:
        proc = self._gh(
            "pr", "view", str(number), "--json",
            "number,url,state,isDraft,isCrossRepository,headRefName,baseRefName,"
            "headRepository,headRepositoryOwner,mergedAt,statusCheckRollup,mergeCommit",
        )
        try:
            data = json.loads(proc.stdout)
        except ValueError as exc:
            raise RunnerError(f"could not parse PR #{number} JSON") from exc
        if not isinstance(data, dict):
            raise RunnerError(f"PR #{number} JSON is not an object")
        data.setdefault("number", number)
        return data

    def _check_merge_pr_eligible(self, pr: dict[str, Any], number: int, base_branch: str) -> None:
        url = str(pr.get("url") or f"#{number}")
        state = str(pr.get("state") or "").upper()
        if state == "MERGED" or pr.get("mergedAt"):
            raise RunnerError(f"PR #{number} is already merged ({url}); nothing to do")
        if state == "CLOSED":
            raise RunnerError(f"PR #{number} is closed without being merged ({url}); refusing to merge")
        if state != "OPEN":
            raise RunnerError(f"PR #{number} has unsupported state {state or 'unknown'}; refusing to merge")
        if pr.get("isCrossRepository") is True:
            raise RunnerError(f"PR #{number} comes from a fork; refusing to merge fork PRs")
        origin = self._origin_repo_slug()
        if origin:
            head_repo = pr.get("headRepository")
            head_owner = pr.get("headRepositoryOwner")
            head_name = None
            owner_login = None
            if isinstance(head_repo, dict):
                head_name = head_repo.get("name")
            elif isinstance(head_repo, str):
                head_name = head_repo
            if isinstance(head_owner, dict):
                owner_login = head_owner.get("login")
            elif isinstance(head_owner, str):
                owner_login = head_owner
            expected_owner, expected_name = origin.split("/", 1)
            if head_name and owner_login and (
                str(owner_login).lower() != expected_owner.lower()
                or str(head_name).lower() != expected_name.lower()
            ):
                raise RunnerError(
                    f"PR #{number} head is {owner_login}/{head_name}, not this repository "
                    f"({origin}); refusing to merge fork PRs"
                )
        actual_base = str(pr.get("baseRefName") or "").strip()
        if actual_base != base_branch:
            raise RunnerError(
                f"PR #{number} targets base {actual_base or 'unknown'!r}, not {base_branch!r}; "
                f"only the default branch is merged unless --base {actual_base or '<branch>'} is given"
            )

    @staticmethod
    def _rollup_entries(rollup: Any) -> list[dict[str, Any]]:
        if not isinstance(rollup, list):
            return []
        return [entry for entry in rollup if isinstance(entry, dict)]

    @classmethod
    def _has_skipped_version_check(cls, rollup: Any) -> bool:
        for entry in cls._rollup_entries(rollup):
            name = str(entry.get("name") or entry.get("context") or "")
            if name != "version-check":
                continue
            if "status" in entry or "conclusion" in entry:
                if str(entry.get("conclusion") or "").upper() == "SKIPPED":
                    return True
            elif str(entry.get("state") or "").upper() == "SKIPPED":
                return True
        return False

    @classmethod
    def _version_check_resolved(cls, rollup: Any) -> bool:
        """A non-skipped completed success from the post-draft workflow run."""
        for entry in cls._rollup_entries(rollup):
            name = str(entry.get("name") or entry.get("context") or "")
            if name != "version-check":
                continue
            if "status" in entry or "conclusion" in entry:
                status = str(entry.get("status") or "").upper()
                conclusion = str(entry.get("conclusion") or "").upper()
                if conclusion in {"SUCCESS", "NEUTRAL"} and (
                    not status or status == "COMPLETED"
                ):
                    return True
            elif str(entry.get("state") or "").upper() == "SUCCESS":
                return True
        return False

    @staticmethod
    def _classify_checks(rollup: Any) -> tuple[list[str], list[str], list[str]]:
        pending: list[str] = []
        failing: list[str] = []
        passing: list[str] = []
        if not isinstance(rollup, list):
            return pending, failing, passing
        for entry in rollup:
            if not isinstance(entry, dict):
                continue
            name = str(
                entry.get("name")
                or entry.get("context")
                or entry.get("__typename")
                or "check"
            )
            if "status" in entry or "conclusion" in entry:
                status = str(entry.get("status") or "").upper()
                conclusion = str(entry.get("conclusion") or "").upper()
                if conclusion in {
                    "FAILURE", "CANCELLED", "TIMED_OUT",
                    "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE",
                }:
                    failing.append(name)
                elif status and status != "COMPLETED":
                    pending.append(name)
                elif conclusion in {"SUCCESS", "NEUTRAL", "SKIPPED"}:
                    passing.append(name)
                elif conclusion in {"", "NONE", "PENDING", "QUEUED", "IN_PROGRESS"}:
                    pending.append(name)
                else:
                    failing.append(name)
            else:
                state = str(entry.get("state") or "").upper()
                if state in {"FAILURE", "ERROR"}:
                    failing.append(name)
                elif state == "SUCCESS":
                    passing.append(name)
                else:
                    pending.append(name)
        return pending, failing, passing

    def _wait_for_merge_checks(
        self,
        number: int,
        *,
        wait: bool,
        timeout_minutes: float,
        poll_seconds: float,
        sleep: Any,
        require_version_check: bool = False,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.0, float(timeout_minutes)) * 60.0
        # A draft PR's version-check job is skipped (SKIPPED counts as passing
        # for branch protection). After marking ready, do not treat that stale
        # skipped entry as the merge gate: wait for a fresh non-skipped
        # version-check result (or a real failure) before merging.
        awaiting_version_check = require_version_check
        while True:
            pr = self._view_merge_pr(number)
            rollup = pr.get("statusCheckRollup")
            pending, failing, passing = self._classify_checks(rollup)
            if awaiting_version_check and not failing:
                if self._version_check_resolved(rollup):
                    awaiting_version_check = False
                elif "version-check" not in pending:
                    pending.append("version-check")
            if failing:
                raise RunnerError(
                    f"required checks failed for PR #{number}: {', '.join(failing)}"
                )
            if not pending:
                if passing:
                    self._info(f"checks passed for PR #{number}: {', '.join(passing)}")
                else:
                    self._info(f"no checks reported for PR #{number}; proceeding")
                return pr
            if not wait:
                raise RunnerError(
                    f"checks are still pending for PR #{number}: {', '.join(pending)} "
                    "(re-run without --no-wait to wait for them)"
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RunnerError(
                    f"timed out after {timeout_minutes:g}m waiting for checks on PR #{number}; "
                    f"pending: {', '.join(pending)}"
                )
            self._info(
                f"waiting for checks on PR #{number} (pending: {', '.join(pending)})"
            )
            sleep(min(max(0.0, float(poll_seconds)), remaining) if poll_seconds > 0 else 0)

    def merge(
        self,
        target: str,
        *,
        base: str | None = None,
        squash: bool = False,
        wait: bool = True,
        timeout_minutes: float = DEFAULT_MERGE_TIMEOUT_MINUTES,
        poll_seconds: float = DEFAULT_MERGE_POLL_SECONDS,
        sleep: Any = None,
    ) -> MergeOutcome:
        """Merge an explicitly owner-requested PR after verifying safety gates.

        Refuses in task mode, for fork/closed/already-merged PRs, and for PRs
        not targeting the default branch unless ``base`` explicitly names the
        base. Never uses ``--admin`` or bypasses checks/rules.
        """

        marker = self._task_mode_marker()
        if marker:
            raise RunnerError(
                "refusing to merge in task mode "
                f"({marker} is set); only an interactive owner session may run merge"
            )
        if self.dry_run:
            raise RunnerError("refusing to merge in dry-run mode; no GitHub changes were made")
        if not isinstance(target, str) or not target.strip():
            raise RunnerError("merge target must not be empty")
        if base is not None:
            base_branch = base.strip()
            if not base_branch:
                raise RunnerError("merge base branch must not be empty")
        else:
            base_branch = DEFAULT_BASE_BRANCH
        if not is_valid_branch_name(base_branch):
            raise RunnerError(f"invalid merge base branch: {base_branch!r}")
        try:
            timeout_minutes = float(timeout_minutes)
            poll_seconds = float(poll_seconds)
        except (TypeError, ValueError) as exc:
            raise RunnerError("merge timeout/poll values must be numbers") from exc
        if timeout_minutes < 0:
            raise RunnerError("merge timeout minutes must be >= 0")
        if poll_seconds < 0:
            raise RunnerError("merge poll seconds must be >= 0")
        self.ensure_git_repo()
        # Also refuse while a local task run holds the runner lock: server-
        # transport task sessions cannot carry the child-process environment
        # marker, so the lock closes that guard gap.
        if self.lock_is_active():
            raise RunnerError(
                "refusing to merge while a local autopilot task run is active; "
                "only an interactive owner session may run merge"
            )
        number = self._resolve_merge_target(target)
        pr = self._view_merge_pr(number)
        self._check_merge_pr_eligible(pr, number, base_branch)
        url = str(pr.get("url") or "")
        branch = pr.get("headRefName")
        branch_name = str(branch).strip() if isinstance(branch, str) and branch.strip() else None
        was_draft = bool(pr.get("isDraft"))
        # Self-hosted repos gate merges with the version-check job. When that
        # workflow exists (or a skipped version-check is already in the
        # rollup), require a fresh non-skipped result after marking ready.
        version_check_workflow = self.repo / ".github" / "workflows" / "version-bump.yml"
        require_version_check = (
            version_check_workflow.is_file()
            or self._has_skipped_version_check(pr.get("statusCheckRollup"))
        )
        if was_draft:
            self._info(f"PR #{number} is a draft; marking it ready for review")
            self._gh("pr", "ready", str(number))
        self._info(
            f"merging PR #{number} ({'squash' if squash else 'merge commit'}, "
            f"delete branch): {url}"
        )
        self._wait_for_merge_checks(
            number,
            wait=wait,
            timeout_minutes=timeout_minutes,
            poll_seconds=poll_seconds,
            sleep=sleep or time.sleep,
            require_version_check=require_version_check,
        )
        merge_mode_flag = "--squash" if squash else "--merge"
        proc = self._gh(
            "pr", "merge", str(number), merge_mode_flag, "--delete-branch"
        )
        merge_output = (proc.stdout or "").strip()
        final_url = url
        merge_commit: str | None = None
        final_pr = self._gh(
            "pr", "view", str(number), "--json", "url,state,mergeCommit", check=False
        )
        if final_pr.returncode == 0:
            try:
                final_data = json.loads(final_pr.stdout)
            except ValueError:
                final_data = {}
            if isinstance(final_data, dict):
                if isinstance(final_data.get("url"), str) and final_data["url"].strip():
                    final_url = final_data["url"].strip()
                commit_value = final_data.get("mergeCommit")
                if isinstance(commit_value, dict):
                    oid = commit_value.get("oid")
                    if isinstance(oid, str) and oid.strip():
                        merge_commit = oid.strip()
                elif isinstance(commit_value, str) and commit_value.strip():
                    merge_commit = commit_value.strip()
        if not merge_commit and merge_output:
            match = re.search(r"(?<![0-9a-fA-F])([0-9a-fA-F]{7,40})(?![0-9a-fA-F])", merge_output)
            if match:
                merge_commit = match.group(1)
        message = merge_output or f"merged PR #{number}"
        self._info(f"merged PR #{number}: {final_url or url}")
        if merge_commit:
            self._info(f"merge commit: {merge_commit}")
        return MergeOutcome(
            pr_number=number,
            url=final_url or url or f"#{number}",
            branch=branch_name,
            merge_commit=merge_commit,
            squash=squash,
            was_draft=was_draft,
            message=message,
        )

    # -- log -------------------------------------------------------------

    def _open_log(self, mode: str) -> RunLog:
        self.log = RunLog(self.log_dir / f"{stamp()}-{mode}.log")
        self.log.write(f"mode={mode} repo={self.repo} agent={self.agent} model={self.model} timeout={self.timeout_minutes}m")
        return self.log

    def _info(self, message: str) -> None:
        if self.log:
            self.log.write(message)
        else:
            print(message, flush=True)

    # -- job journal / progress ------------------------------------------

    def _resolve_notify_mode(self, notify: str | None) -> str:
        raw = self.notify_mode if notify is None else notify
        try:
            return normalize_notify_mode(raw)
        except NotifyConfigError as exc:
            raise RunnerError(str(exc)) from exc

    def _add_sensitive_secrets(self, values: Any) -> None:
        current = list(self._sensitive_values)
        for value in values or ():
            text = str(value or "")
            if text and text not in current:
                current.append(text)
        self._sensitive_values = tuple(current)
        for journal in self._journals.values():
            journal.add_secrets(self._sensitive_values)

    def _events_path(self, job_id: str) -> Path:
        return self.job_dir / f"{job_id}.events.jsonl"

    def _journal_for(self, job_id: str) -> JobJournal:
        journal = self._journals.get(job_id)
        if journal is not None:
            return journal
        # Validate the id through the same regex used for job JSON paths.
        self._job_path(job_id)
        journal = JobJournal(
            job_id,
            self._events_path(job_id),
            secrets=self._sensitive_values,
        )
        self._journals[job_id] = journal
        return journal

    def _append_job_event(self, job_id: str | None, event: dict[str, Any]) -> list[dict[str, Any]]:
        if not job_id:
            return []
        try:
            return self._journal_for(job_id).append_legacy(event)
        except (OSError, ValueError):
            return []

    def _journal_event(
        self,
        job_id: str | None,
        kind: str,
        data: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        subagent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if not job_id:
            return []
        try:
            return self._journal_for(job_id).append(
                kind, data, session_id=session_id, subagent_id=subagent_id
            )
        except (OSError, ValueError):
            return []

    def _job_elapsed(self, data: dict[str, Any], now_ts: float | None = None) -> float:
        now = time.time() if now_ts is None else now_ts
        started = data.get("started_ts")
        if not isinstance(started, (int, float)) or isinstance(started, bool):
            started = data.get("created_ts")
        if not isinstance(started, (int, float)) or isinstance(started, bool):
            return 0.0
        return max(0.0, now - float(started))

    def _record_job_phase(
        self,
        job_id: str | None,
        phase: str,
        *,
        status: str | None = None,
        action: str | None = None,
        detail: str | None = None,
        url: str | None = None,
        elapsed: float | None = None,
    ) -> float | None:
        if not job_id:
            return None
        now = time.time()
        try:
            data = self.read_job(job_id)
        except RunnerError:
            data = {"job_id": job_id}
        elapsed_value = self._job_elapsed(data, now) if elapsed is None else max(0.0, float(elapsed))
        updates: dict[str, Any] = {
            "phase": phase,
            "phase_started_at": utc_now(),
            "updated_at": utc_now(),
            "elapsed_seconds": round(elapsed_value, 1),
        }
        if status is not None:
            updates["status"] = status
        if action is not None:
            updates["last_action"] = sanitize_text(
                action, max_length=200, secrets=self._sensitive_values
            )
        if url is not None:
            updates["url"] = url
        if detail is not None:
            updates["detail"] = sanitize_text(
                detail, max_length=200, secrets=self._sensitive_values
            )
        self._update_job(job_id, **updates)
        self._journal_for(job_id).phase(
            phase,
            status=status,
            elapsed_seconds=round(elapsed_value, 1),
            detail=detail,
            action=action,
            url=url,
        )
        return elapsed_value

    def _record_job_progress(
        self,
        job_id: str | None,
        *,
        last_action: str | None = None,
        step: int | None = None,
        elapsed_seconds: float | None = None,
    ) -> None:
        if not job_id:
            return
        updates: dict[str, Any] = {"updated_at": utc_now()}
        if last_action is not None:
            updates["last_action"] = sanitize_text(
                last_action, max_length=200, secrets=self._sensitive_values
            )
        if step is not None:
            updates["step"] = step
        if elapsed_seconds is not None:
            updates["elapsed_seconds"] = round(max(0.0, float(elapsed_seconds)), 1)
        try:
            self._update_job(job_id, **updates)
        except RunnerError:
            pass

    def _notify_phase(
        self,
        job_id: str | None,
        phase: str,
        *,
        status: str | None = None,
        action: str | None = None,
        detail: str | None = None,
        elapsed: float | None = None,
        **_ignored: Any,
    ) -> None:
        # Backwards-compatible name: record the phase in job JSON/journal only.
        if job_id:
            self._record_job_phase(
                job_id,
                phase,
                status=status,
                action=action,
                detail=detail,
                elapsed=elapsed,
            )

    def _phase_for_outcome(self, outcome: TaskOutcome) -> str:
        status = outcome.status
        if status == "timeout":
            return "timeout"
        if status == "failed":
            return "failed"
        if status == "blocked":
            return "blocked"
        if status == "noop":
            return "noop"
        if status in ("dry-run", "dry_run"):
            return "dry_run"
        if outcome.url:
            return "pr_opened"
        return "pr_opened" if status == "changed" else (status or "failed")

    def _mark_job_failed(self, job_id: str, message: str) -> None:
        message = sanitize_text(
            message, max_length=1000, secrets=self._sensitive_values
        ) or message
        now = time.time()
        try:
            data = self.read_job(job_id)
        except RunnerError:
            data = {"job_id": job_id}
        elapsed_value = self._job_elapsed(data, now)
        already_finalized = bool(data.get("journal_final_written"))
        self._update_job(
            job_id,
            schema=JOURNAL_SCHEMA,
            status="failed",
            message=message,
            finished_at=utc_now(),
            phase="failed",
            phase_started_at=utc_now(),
            updated_at=utc_now(),
            elapsed_seconds=round(elapsed_value, 1),
        )
        if not already_finalized:
            report_path = self.job_dir / f"{job_id}.md"
            journal = self._journal_for(job_id)
            existing_final = journal.final_event()
            events: list[dict[str, Any]] = []
            if existing_final is None:
                journal.phase(
                    "failed",
                    status="failed",
                    elapsed_seconds=round(elapsed_value, 1),
                    detail=message,
                )
                events = journal.final(
                    status="failed",
                    phase="failed",
                    elapsed_seconds=round(elapsed_value, 1),
                    error=message,
                    branch=data.get("branch") if isinstance(data.get("branch"), str) else None,
                    worktree=data.get("worktree") if isinstance(data.get("worktree"), str) else None,
                    report=str(report_path),
                    issue_number=(
                        int(data["issue_number"])
                        if isinstance(data.get("issue_number"), int)
                        and not isinstance(data.get("issue_number"), bool)
                        else None
                    ),
                    session_id=data.get("session_id") if isinstance(data.get("session_id"), str) else None,
                )
            final_seq = (
                events[-1].get("seq")
                if events
                else (existing_final.get("seq") if existing_final else None)
            )
            final_updates: dict[str, Any] = {"updated_at": utc_now()}
            if events or existing_final:
                final_updates["journal_final_written"] = True
            if final_seq is not None:
                final_updates["final_seq"] = final_seq
            self._update_job(job_id, **final_updates)
        try:
            self._write_job_report(
                job_id,
                outcome=TaskOutcome(
                    status="failed",
                    message=message,
                    log=data.get("log"),
                ),
                session_id=data.get("session_id"),
            )
        except Exception:
            pass

    def _write_job_report(
        self,
        job_id: str,
        *,
        outcome: TaskOutcome,
        title: str | None = None,
        instructions: str | None = None,
        session_id: str | None = None,
        secrets: tuple[str, ...] | list[str] = (),
    ) -> Path:
        """Write a concise local human-readable per-job report (gitignored)."""

        report_path = self.job_dir / f"{job_id}.md"
        self.job_dir.mkdir(parents=True, exist_ok=True)
        try:
            data = self.read_job(job_id)
        except RunnerError:
            data = {"job_id": job_id}
        secrets_tuple = tuple(str(secret) for secret in secrets if secret)

        def clean(value: Any, max_length: int = 400) -> str:
            if value is None:
                return ""
            return sanitize_text(value, max_length=max_length, secrets=secrets_tuple)

        job_title = clean(
            title
            or data.get("instructions")
            or instructions
            or data.get("title")
            or "Autopilot task",
            200,
        )
        status = clean(data.get("status") or outcome.status, 60)
        phase = clean(data.get("phase") or self._phase_for_outcome(outcome), 60)
        elapsed = data.get("elapsed_seconds")
        elapsed_text = format_elapsed(elapsed) if elapsed is not None else "unknown"
        branch = clean(data.get("branch") or outcome.branch, 200)
        worktree = clean(data.get("worktree") or outcome.worktree, 300)
        url = clean(data.get("url") or outcome.url, 500)
        session = clean(session_id or data.get("session_id"), 120)
        message = clean(data.get("message") or outcome.message, 800)
        error = clean(self._last_agent_error, 400)
        run_log = clean(data.get("run_log") or outcome.log or data.get("log"), 300)
        job_log = clean(data.get("log"), 300)
        events_file = clean(data.get("events_file"), 300)

        lines: list[str] = [
            f"# Autopilot job {job_id}",
            "",
            f"- **Title:** {job_title}",
            f"- **Status:** {status}",
            f"- **Phase:** {phase}",
            f"- **Elapsed:** {elapsed_text}",
            f"- **Branch:** {branch or '—'}",
            f"- **Worktree:** {worktree or '—'}",
            f"- **Pull request:** {url or '—'}",
            f"- **Session:** {session or '—'}",
            f"- **Run log:** {run_log or '—'}",
            f"- **Job log:** {job_log or '—'}",
            f"- **Events:** {events_file or '—'}",
            "",
            "## Phase timeline",
            "",
        ]
        timeline: list[str] = []
        events_path = self._events_path(job_id)
        if events_path.is_file():
            try:
                for raw_line in events_path.read_text(encoding="utf-8").splitlines():
                    if not raw_line.strip():
                        continue
                    try:
                        event = json.loads(raw_line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    event_data = event.get("data") if isinstance(event.get("data"), dict) else {}
                    if event.get("kind") == "final":
                        timeline_event = event_data
                    elif "phase" in event:
                        timeline_event = event
                    else:
                        continue
                    when = str(event.get("time") or "")
                    clock_part = when.split("T")[-1].rstrip("Z") if "T" in when else when
                    elapsed_part = timeline_event.get("elapsed_seconds")
                    elapsed_suffix = (
                        f" (+{format_elapsed(elapsed_part)})" if elapsed_part is not None else ""
                    )
                    detail_parts = []
                    if timeline_event.get("status"):
                        detail_parts.append(str(timeline_event["status"]))
                    for key in ("detail", "action", "url", "error"):
                        if timeline_event.get(key):
                            detail_parts.append(str(timeline_event[key]))
                    detail = clean(" — ".join(detail_parts), 240)
                    entry = f"- {clean(clock_part, 20)}{elapsed_suffix} `{clean(timeline_event.get('phase'), 60)}`"
                    if detail:
                        entry += f" — {detail}"
                    timeline.append(entry)
            except OSError:
                timeline = []
        lines.extend(timeline or ["- (no recorded phase events)"])
        lines.extend(["", "## Tools", ""])
        tool_lines: list[str] = []
        seen_tools: set[str] = set()
        for _call_id, entry in self._run_tool_entries:
            cleaned_entry = clean(entry, 200)
            if cleaned_entry and cleaned_entry not in seen_tools:
                seen_tools.add(cleaned_entry)
                tool_lines.append(f"- {cleaned_entry}")
        lines.extend(tool_lines or ["- (no tool calls observed)"])
        lines.extend(["", "## Subagents", ""])
        subagent_lines: list[str] = []
        for sub_id, info in self._subagents.items():
            if not isinstance(info, dict):
                continue
            description = clean(info.get("description"), 200) or "subagent"
            status_text = clean(info.get("status") or "running", 40) or "running"
            label = f"- 🧩 {description} — {clean(sub_id, 80)} — {status_text}"
            extras: list[str] = []
            if info.get("agent"):
                extras.append(f"agent {clean(info['agent'], 80)}")
            if info.get("model"):
                extras.append(f"model {clean(info['model'], 120)}")
            if info.get("elapsed_seconds") is not None:
                extras.append(f"elapsed {format_elapsed(info.get('elapsed_seconds'))}")
            if info.get("error"):
                extras.append(f"error: {clean(info['error'], 240)}")
            if extras:
                label += " (" + "; ".join(extras) + ")"
            subagent_lines.append(label)
            child_tools = info.get("tools") if isinstance(info.get("tools"), list) else []
            seen_child: set[str] = set()
            for raw_line in child_tools:
                child_line = clean(raw_line, 200)
                if child_line and child_line not in seen_child:
                    seen_child.add(child_line)
                    subagent_lines.append(f"  - {child_line}")
        lines.extend(subagent_lines or ["- (no subagents observed)"])
        check_pattern = re.compile(r"(?i)(test|check|pytest|unittest|lint|ruff|mypy|verify)")
        test_commands: list[str] = []
        for _call_id, entry in self._run_tool_entries:
            match = re.match(r"^🖥\s*shell:\s*(.+)$", entry)
            if match and check_pattern.search(match.group(1)):
                cleaned_cmd = clean(match.group(1), 200)
                if cleaned_cmd and cleaned_cmd not in test_commands:
                    test_commands.append(cleaned_cmd)
        lines.extend(["", "## Tests / checks", ""])
        if test_commands:
            for cmd in test_commands:
                lines.append(f"- `{cmd}` — command observed (pass/fail not captured in the safe live stream)")
        else:
            lines.append("- (no test/check commands observed in tool calls)")
        lines.extend(["", "## Changed files", ""])
        changed = [clean(item, 300) for item in self._last_changed_files if clean(item, 300)]
        if changed:
            lines.extend(f"- {item}" for item in changed[:100])
            if len(changed) > 100:
                lines.append(f"- … and {len(changed) - 100} more")
        else:
            lines.append("- (none recorded)")
        lines.extend(["", "## Result", ""])
        if message:
            lines.append(message)
        if error and error not in message:
            lines.append(f"Error: {error}")
        if not message and not error:
            lines.append("(no result summary)")
        lines.append("")
        report_path.write_text("\n".join(lines), encoding="utf-8")
        self._update_job(job_id, report=str(report_path))
        return report_path

    # -- git state -------------------------------------------------------

    def ensure_git_repo(self) -> None:
        if not (self.repo / ".git").exists():
            raise RunnerError(f"not a git repository: {self.repo}")

    def ensure_clean(self) -> None:
        proc = self._git("status", "--porcelain")
        dirty = [line for line in proc.stdout.splitlines() if line.strip()]
        if dirty:
            raise RunnerError(
                "working tree is not clean; commit/stash changes before running autopilot:\n"
                + "\n".join(dirty[:20])
            )

    def current_branch(self) -> str:
        return self._git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    def fetch_main(self) -> None:
        self._git("fetch", "origin", "main")

    def _resolve_branch_base(self, branch: str, requested: str) -> ResolvedBase:
        if not is_valid_branch_name(branch):
            raise RunnerError(f"invalid base branch name: {branch!r}")
        probe = self._git("ls-remote", "--heads", "origin", branch, check=False)
        if probe.returncode != 0:
            detail = (probe.stderr or probe.stdout or "").strip()[-500:]
            raise RunnerError(
                f"could not check base branch {branch!r} on origin: {detail or 'git ls-remote failed'}"
            )
        refs = {line.split()[1] for line in probe.stdout.splitlines() if len(line.split()) >= 2}
        if f"refs/heads/{branch}" not in refs:
            raise RunnerError(
                f"base branch {branch!r} not found on origin "
                "(the parent task may have failed or not opened/pushed its branch yet)"
            )
        try:
            self._git(
                "fetch", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
            )
        except RunnerError as exc:
            raise RunnerError(f"could not fetch base branch {branch!r}: {exc}") from exc
        verify = self._git(
            "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}", check=False
        )
        if verify.returncode != 0:
            raise RunnerError(
                f"base branch {branch!r} was fetched but ref origin/{branch} is unavailable"
            )
        return ResolvedBase(
            requested=requested,
            kind="branch",
            branch=branch,
            ref=f"origin/{branch}",
            note=f"base branch {branch}",
        )

    def _origin_repo_slug(self) -> str | None:
        proc = self._git("remote", "get-url", "origin", check=False)
        if proc.returncode != 0:
            return None
        url = proc.stdout.strip()
        patterns = (
            re.compile(r"^git@[^:]+:(.+?)(?:\.git)?$"),
            re.compile(r"^ssh://[^/]+/(.+?)(?:\.git)?$"),
            re.compile(r"^https?://[^/]+/(.+?)(?:\.git)?$"),
        )
        for pattern in patterns:
            match = pattern.match(url)
            if match:
                slug = match.group(1).strip("/")
                parts = slug.split("/")
                if len(parts) == 2:
                    return f"{parts[0]}/{parts[1]}"
        return None

    def _check_pr_url_repo(self, owner: str, repo: str) -> None:
        origin = self._origin_repo_slug()
        if origin and origin.lower() != f"{owner}/{repo}".lower():
            raise RunnerError(
                f"base PR URL points to {owner}/{repo}, which is not this repository's origin ({origin})"
            )

    def _resolve_pr_base(self, raw: str, number: int) -> ResolvedBase:
        try:
            proc = self._gh(
                "pr", "view", str(number), "--json",
                "headRefName,headRepository,headRepositoryOwner,isCrossRepository,state,mergedAt,baseRefName,url",
            )
        except RunnerError as exc:
            raise RunnerError(f"could not resolve base PR #{number}: {exc}") from exc
        try:
            data = json.loads(proc.stdout)
        except ValueError as exc:
            raise RunnerError(f"could not parse base PR #{number} JSON") from exc
        if not isinstance(data, dict):
            raise RunnerError(f"base PR #{number} JSON is not an object")
        if data.get("isCrossRepository") is True:
            raise RunnerError(
                f"base PR #{number} comes from a fork; only same-repository PR branches can be used as a base"
            )
        state = str(data.get("state") or "").upper()
        merged = state == "MERGED" or bool(data.get("mergedAt"))
        if merged:
            base_branch = data.get("baseRefName")
            if isinstance(base_branch, str) and base_branch and base_branch != "main":
                raise RunnerError(
                    f"base PR #{number} was merged into {base_branch!r}, not main; "
                    "its commits are not in origin/main"
                )
            self.fetch_main()
            return ResolvedBase(
                requested=raw,
                kind="pr",
                ref="origin/main",
                pr_number=number,
                merged=True,
                note=f"base PR #{number} is already merged; using fresh origin/main",
            )
        if state == "OPEN":
            head = str(data.get("headRefName") or "").strip()
            if not head:
                raise RunnerError(f"base PR #{number} has no head branch")
            resolved = self._resolve_branch_base(head, raw)
            resolved.pr_number = number
            resolved.note = f"base PR #{number} branch {head}"
            return resolved
        if state == "CLOSED":
            raise RunnerError(
                f"base PR #{number} is closed without being merged; cannot use it as a base"
            )
        raise RunnerError(f"base PR #{number} has unsupported state {state or 'unknown'}")

    def resolve_base(self, raw: str) -> ResolvedBase:
        """Resolve an explicit ``--base`` reference to a fetched git ref.

        Never falls back to origin/main when the reference cannot be resolved.
        """

        ref = raw.strip()
        if not ref:
            raise RunnerError("base reference must not be empty")
        url_match = _PR_URL_RE.match(ref)
        if url_match:
            self._check_pr_url_repo(url_match.group(1), url_match.group(2))
            return self._resolve_pr_base(ref, int(url_match.group(3)))
        number_match = _PR_NUMBER_RE.match(ref)
        if number_match:
            return self._resolve_pr_base(ref, int(number_match.group(1)))
        if self._JOB_ID_RE.match(ref) and ".." not in ref:
            job_path = self.job_dir / f"{ref}.json"
            if job_path.is_file():
                data = self.read_job(ref)
                branch = data.get("branch")
                if isinstance(branch, str) and branch.strip():
                    return self._resolve_branch_base(branch.strip(), ref)
                url = data.get("url")
                if isinstance(url, str):
                    url_match = _PR_URL_RE.match(url.strip())
                    if url_match:
                        self._check_pr_url_repo(url_match.group(1), url_match.group(2))
                        return self._resolve_pr_base(ref, int(url_match.group(3)))
                raise RunnerError(f"base job {ref} has no branch or PR information")
        return self._resolve_branch_base(ref, ref)

    def create_branch(self, name: str, base_ref: str = "origin/main") -> str:
        existing = self._git("rev-parse", "--verify", "--quiet", f"refs/heads/{name}", check=False)
        if existing.returncode == 0:
            name = f"{name}-{stamp()}"
        self._start_branch = self.current_branch()
        self._git("checkout", "-b", name, base_ref)
        self.branch = name
        self._base_ref = base_ref
        return name

    def has_changes(self) -> bool:
        status = self._git("status", "--porcelain").stdout.strip()
        if status:
            return True
        ahead = self._git("rev-list", "--count", f"{self._base_ref}..HEAD").stdout.strip()
        try:
            return int(ahead) > 0
        except ValueError:
            return False

    def commit_if_needed(self, message: str) -> None:
        if not self._git("status", "--porcelain").stdout.strip():
            return
        self._git("add", "-A")
        self._git("-c", "user.name=Autopilot Local", "-c", "user.email=autopilot-local@users.noreply.github.com", "commit", "-m", message)

    def cleanup_branch(self) -> None:
        if self.isolated_worktree is not None:
            path = self.isolated_worktree
            branch = self.branch
            try:
                self._git_main("worktree", "remove", "--force", str(path), check=False)
                if path.exists():
                    shutil.rmtree(path, ignore_errors=True)
                if branch:
                    self._git_main("branch", "-D", branch, check=False)
                self._git_main("worktree", "prune", check=False)
            finally:
                self.isolated_worktree = None
                self.branch = None
                self._base_ref = "origin/main"
            return
        if not self.branch:
            return
        try:
            self._git("checkout", self._start_branch or "main", check=False)
            self._git("branch", "-D", self.branch, check=False)
        finally:
            self.branch = None
            self._base_ref = "origin/main"

    def _working_tree_dirty(self) -> bool:
        proc = self._git_main("status", "--porcelain", check=False)
        return any(line.strip() for line in proc.stdout.splitlines())

    def _branch_exists(self, name: str) -> bool:
        proc = self._git_main("rev-parse", "--verify", "--quiet", f"refs/heads/{name}", check=False)
        if proc.returncode == 0:
            return True
        # A pushed branch may remain on origin after the local branch is
        # cleaned up; avoid reusing a name that would make `git push` fail.
        proc = self._git_main(
            "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{name}", check=False
        )
        return proc.returncode == 0

    def _prune_stale_worktrees(self) -> list[str]:
        if self.worktree_ttl_hours <= 0 or not self.worktree_root.exists():
            return []
        cutoff = time.time() - self.worktree_ttl_hours * 3600
        proc = self._git_main("worktree", "list", "--porcelain", check=False)
        removed: list[str] = []
        current: dict[str, str] = {}

        def consider(entry: dict[str, str]) -> None:
            path_value = entry.get("worktree")
            if not path_value:
                return
            path = Path(path_value)
            try:
                inside = self.worktree_root in path.parents
            except (OSError, ValueError):
                inside = False
            if not inside or path == self.repo or not path.exists():
                return
            try:
                old = path.stat().st_mtime < cutoff
            except OSError:
                return
            if not old:
                return
            self._git_main("worktree", "remove", "--force", str(path), check=False)
            branch_ref = entry.get("branch", "")
            if branch_ref.startswith("refs/heads/"):
                self._git_main("branch", "-D", branch_ref[len("refs/heads/"):], check=False)
            removed.append(str(path))

        for line in proc.stdout.splitlines() + [""]:
            if not line.strip():
                consider(current)
                current = {}
                continue
            key, _, value = line.partition(" ")
            current[key] = value
        if removed:
            self._git_main("worktree", "prune", check=False)
        return removed

    def create_worktree(self, branch_prefix: str, base_ref: str = "origin/main") -> tuple[str, Path]:
        """Create a fresh linked worktree on a new branch from *base_ref*.

        The main checkout is never checked out or modified; its dirty state is
        irrelevant to the isolated run. *base_ref* defaults to ``origin/main``
        and may be a fetched stacked parent ref such as ``origin/<branch>``.
        """

        self.ensure_git_repo()
        self._prune_stale_worktrees()
        branch = branch_prefix
        if self._branch_exists(branch):
            base_branch = branch
            suffix = stamp()
            branch = f"{base_branch}-{suffix}"
            counter = 2
            while self._branch_exists(branch):
                branch = f"{base_branch}-{suffix}-{counter}"
                counter += 1
        self.worktree_root.mkdir(parents=True, exist_ok=True)
        slug = branch.replace("/", "-")
        path = self.worktree_root / f"{slug}-{stamp()}"
        counter = 1
        while path.exists():
            path = self.worktree_root / f"{slug}-{stamp()}-{counter}"
            counter += 1
        self._git_main("worktree", "add", "-b", branch, str(path), base_ref)
        self.branch = branch
        self._base_ref = base_ref
        self.isolated_worktree = path
        self._active_root = path
        return branch, path

    # -- agent result ----------------------------------------------------

    def reset_result(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            (self.active_root() / ".autopilot" / "result.json").unlink()

    def read_result(self) -> RunResult:
        path = self.active_root() / ".autopilot" / "result.json"
        if not path.exists():
            return RunResult(status="changed" if self.has_changes() else "noop")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._info(f"warning: could not parse {path}: {exc}")
            return RunResult(status="changed" if self.has_changes() else "noop")
        status = str(data.get("status") or "changed")
        title = data.get("title")
        summary = data.get("summary")
        return RunResult(
            status=status,
            title=str(title) if isinstance(title, str) and title.strip() else None,
            summary=str(summary) if isinstance(summary, str) and summary.strip() else None,
        )

    # -- OpenCode invocation --------------------------------------------

    def opencode_command(self, prompt: str) -> list[str]:
        # Verified CLI syntax lives here; see docs/AUTOPILOT.md.
        return [
            self.opencode_bin,
            "run",
            "--standalone",
            "--auto",
            "--format",
            "json",
            "--model",
            self.model,
            "--agent",
            self.agent,
            prompt,
        ]

    def _record_tool_entry(
        self, call_id: str | None, line: str, *, subagent_id: str | None = None
    ) -> None:
        if not line:
            return
        if subagent_id:
            info = self._subagents.get(subagent_id)
            if info is None:
                info = {
                    "description": "",
                    "status": "running",
                    "tools": [],
                }
                self._subagents[subagent_id] = info
            tools = info.get("tools")
            if not isinstance(tools, list):
                tools = []
                info["tools"] = tools
            if line not in tools:
                tools.append(line)
            return
        if call_id:
            for index, (existing_id, _existing_line) in enumerate(self._run_tool_entries):
                if existing_id == call_id:
                    self._run_tool_entries[index] = (call_id, line)
                    return
        self._run_tool_entries.append((call_id, line))

    def _text_action(self, text_value: str, secrets: Any = None) -> str:
        concise = short_title(text_value, max_length=80)
        if not concise or concise == "Autopilot task":
            return ""
        return sanitize_text(
            f"text: {concise}",
            max_length=100,
            secrets=secrets if secrets is not None else self._sensitive_values,
        )

    @staticmethod
    def _tool_state(value: Any) -> str:
        state = str(value or "").lower()
        if state in ("failed", "error", "rejected"):
            return "error"
        if state in ("completed", "success", "succeeded", "done"):
            return "completed"
        return "running"

    def _handle_agent_progress_event(
        self,
        event: dict[str, Any],
        job_id: str | None,
    ) -> None:
        kind = event.get("kind")
        if kind == "tool":
            action = str(event.get("action") or "")
            line = str(event.get("line") or action)
            step = event.get("step")
            call_id = event.get("call_id")
            call_text = str(call_id) if call_id else None
            self._record_tool_entry(call_text, line)
            self._journal_event(
                job_id,
                "tool",
                {
                    "call_id": call_text,
                    "line": line,
                    "action": action or line,
                    "state": self._tool_state(event.get("state") or "completed"),
                    **({"step": step} if isinstance(step, int) else {}),
                },
                session_id=self.session_id,
            )
            if job_id:
                self._record_job_progress(
                    job_id,
                    last_action=action or line,
                    step=step if isinstance(step, int) else None,
                )
        elif kind == "text":
            text_value = str(event.get("text") or "")
            action = str(event.get("action") or "") or short_title(text_value, max_length=80)
            cleaned = sanitize_text(
                text_value, max_length=MAX_TEXT_CHARS, secrets=self._sensitive_values
            )
            if cleaned:
                self._final_answer = cleaned
                self._cli_block_seq += 1
                block_id = f"cli-text-{self._cli_block_seq}"
                self._journal_event(
                    job_id,
                    "block_start",
                    {"block_kind": "text", "block_id": block_id},
                    session_id=self.session_id,
                )
                self._journal_event(
                    job_id,
                    "block_end",
                    {"block_kind": "text", "block_id": block_id, "text": cleaned},
                    session_id=self.session_id,
                )
            if job_id and action:
                self._record_job_progress(job_id, last_action=action)
        elif kind == "step":
            step = event.get("step")
            if isinstance(step, int):
                self._journal_event(
                    job_id, "step", {"step": step}, session_id=self.session_id
                )
                if job_id:
                    self._record_job_progress(job_id, step=step)
        elif kind == "error":
            message = str(event.get("message") or "")
            self._last_agent_error = message or None
            if message:
                self._recent_agent_lines.append(
                    sanitize_text(
                        message, max_length=160, secrets=self._sensitive_values
                    )
                )
                self._journal_event(
                    job_id,
                    "error",
                    {"message": message},
                    session_id=self.session_id,
                )
        elif kind == "log":
            line = sanitize_text(
                event.get("line") or "", max_length=160, secrets=self._sensitive_values
            )
            if line:
                self._recent_agent_lines.append(line)

    def _handle_server_event(self, event: dict[str, Any], job_id: str | None) -> None:
        kind = str(event.get("kind") or "")
        session_id = event.get("session_id") if isinstance(event.get("session_id"), str) else None
        subagent_id = event.get("subagent_id") if isinstance(event.get("subagent_id"), str) else None
        if kind in ("text_start", "reasoning_start"):
            block_kind = "text" if kind == "text_start" else "reasoning"
            block_id = str(event.get("id") or "")
            self._journal_event(
                job_id,
                "block_start",
                {"block_kind": block_kind, "block_id": block_id},
                session_id=session_id,
                subagent_id=subagent_id,
            )
        elif kind in ("text_delta", "reasoning_delta"):
            block_kind = "text" if kind == "text_delta" else "reasoning"
            block_id = str(event.get("id") or "")
            self._journal_event(
                job_id,
                "block_delta",
                {
                    "block_kind": block_kind,
                    "block_id": block_id,
                    "delta": str(event.get("delta") or ""),
                },
                session_id=session_id,
                subagent_id=subagent_id,
            )
        elif kind in ("text_snapshot", "reasoning_snapshot"):
            block_kind = "text" if kind == "text_snapshot" else "reasoning"
            block_id = str(event.get("id") or "")
            self._journal_event(
                job_id,
                "block_snapshot",
                {
                    "block_kind": block_kind,
                    "block_id": block_id,
                    "text": str(event.get("text") or ""),
                },
                session_id=session_id,
                subagent_id=subagent_id,
            )
        elif kind in ("text_end", "reasoning_end"):
            block_kind = "text" if kind == "text_end" else "reasoning"
            block_id = str(event.get("id") or "")
            text_value = str(event.get("text") or "")
            self._journal_event(
                job_id,
                "block_end",
                {"block_kind": block_kind, "block_id": block_id, "text": text_value},
                session_id=session_id,
                subagent_id=subagent_id,
            )
            if block_kind == "text":
                action = self._text_action(text_value)
                if not subagent_id:
                    cleaned = sanitize_text(
                        text_value,
                        max_length=MAX_TEXT_CHARS,
                        secrets=self._sensitive_values,
                    )
                    if cleaned:
                        self._final_answer = cleaned
                if job_id and action:
                    self._record_job_progress(job_id, last_action=action)
        elif kind == "tool":
            line = str(event.get("line") or "")
            action = str(event.get("action") or line)
            call_id = event.get("call_id")
            call_text = str(call_id) if call_id else None
            step = event.get("step")
            state = self._tool_state(event.get("state") or event.get("status") or "completed")
            self._record_tool_entry(call_text, line, subagent_id=subagent_id)
            self._journal_event(
                job_id,
                "tool",
                {
                    "call_id": call_text,
                    "line": line,
                    "action": action,
                    "state": state,
                    **({"step": step} if isinstance(step, int) else {}),
                },
                session_id=session_id,
                subagent_id=subagent_id,
            )
            if job_id:
                self._record_job_progress(
                    job_id,
                    last_action=action or line,
                    step=step if isinstance(step, int) else None,
                )
        elif kind == "step":
            step = event.get("step")
            if isinstance(step, int):
                self._journal_event(
                    job_id,
                    "step",
                    {"step": step},
                    session_id=session_id,
                    subagent_id=subagent_id,
                )
                if job_id:
                    self._record_job_progress(job_id, step=step)
        elif kind == "error":
            message = str(event.get("message") or "")
            if message:
                if not subagent_id:
                    self._last_agent_error = message
                self._recent_agent_lines.append(
                    sanitize_text(
                        message, max_length=160, secrets=self._sensitive_values
                    )
                )
                self._journal_event(
                    job_id,
                    "error",
                    {"message": message},
                    session_id=session_id,
                    subagent_id=subagent_id,
                )
        elif kind == "subagent_start":
            sub_id = str(event.get("subagent_id") or "")
            if sub_id:
                info = self._subagents.setdefault(sub_id, {"tools": []})
                info["description"] = str(event.get("description") or "")
                info["status"] = "running"
                if event.get("agent"):
                    info["agent"] = str(event.get("agent"))
                if event.get("model"):
                    info["model"] = str(event.get("model"))
                if event.get("depth") is not None:
                    info["depth"] = event.get("depth")
                data = {
                    key: event.get(key)
                    for key in (
                        "parent_session_id",
                        "root_session_id",
                        "description",
                        "agent",
                        "model",
                        "depth",
                    )
                    if event.get(key) is not None
                }
                data["subagent_id"] = sub_id
                self._journal_event(
                    job_id,
                    "subagent_start",
                    data,
                    session_id=event.get("root_session_id") or session_id,
                    subagent_id=sub_id,
                )
        elif kind == "subagent_end":
            sub_id = str(event.get("subagent_id") or "")
            if sub_id:
                status_text = str(event.get("status") or "completed")
                info = self._subagents.setdefault(sub_id, {"tools": []})
                info["status"] = status_text
                if event.get("error"):
                    info["error"] = str(event.get("error"))
                if event.get("elapsed_seconds") is not None:
                    info["elapsed_seconds"] = event.get("elapsed_seconds")
                data = {
                    key: event.get(key)
                    for key in ("status", "error", "elapsed_seconds")
                    if event.get(key) is not None
                }
                data["subagent_id"] = sub_id
                self._journal_event(
                    job_id,
                    "subagent_end",
                    data,
                    session_id=session_id,
                    subagent_id=sub_id,
                )

    def _resolve_server_client(self, log: RunLog) -> Any | None:
        client = self.opencode_client
        if client is None:
            server_cfg = resolve_server_config(self.opencode_config)
            if server_cfg is None:
                return None
            client = OpenCodeV2Client(server_cfg)
        health = getattr(client, "health", None)
        if callable(health):
            try:
                info = health()
            except Exception as exc:
                log.write(
                    "OpenCode v2 server health check failed: "
                    f"{sanitize_text(str(exc), max_length=160) or type(exc).__name__}"
                )
                return None
            version = info.get("version", "?") if isinstance(info, dict) else "?"
            log.write(f"OpenCode v2 server ready (version={version})")
        return client

    def _job_elapsed_for(self, job_id: str | None) -> float | None:
        if not job_id:
            return None
        try:
            return self._job_elapsed(self.read_job(job_id))
        except RunnerError:
            return None

    def _resolve_origin_notify_client(self, log: RunLog) -> Any | None:
        if self.opencode_client is not None:
            return self.opencode_client
        server_cfg = resolve_server_config(self.opencode_config)
        if server_cfg is None:
            log.write("origin session notification skipped: local OpenCode v2 server unavailable")
            return None
        self._add_sensitive_secrets(server_cfg.secrets)
        return OpenCodeV2Client(server_cfg)

    def _notify_origin_session(
        self,
        log: RunLog,
        *,
        issue: int,
        origin_session_id: str,
        status: str,
        url: str | None = None,
        detail: str | None = None,
    ) -> None:
        """Best-effort local synthetic notification to the originating chat session."""

        try:
            if not is_valid_session_id(origin_session_id):
                return
            if url:
                tail = url
            elif status == "noop":
                tail = "no changes"
            elif status in ("blocked", "failed", "timeout"):
                cleaned = sanitize_text(
                    detail or "", max_length=120, secrets=self._sensitive_values
                )
                tail = cleaned or "error"
            else:
                tail = "no changes"
            message = f"Issue #{issue} {status}: {tail}"
            client = self._resolve_origin_notify_client(log)
            if client is None:
                return
            self._add_sensitive_secrets(tuple(getattr(client, "secrets", ()) or ()))
            client.send_synthetic(
                origin_session_id,
                message,
                resume=self.notify_origin_resume,
            )
            log.write(f"notified origin session {origin_session_id} (issue #{issue} {status})")
        except Exception as exc:
            cleaned = sanitize_text(
                str(exc), max_length=160, secrets=self._sensitive_values
            ) or type(exc).__name__
            try:
                log.write(f"origin session notification failed: {cleaned}")
            except Exception:
                pass

    def _run_agent_server(
        self,
        client: Any,
        prompt: str,
        log: RunLog,
        *,
        job_id: str | None = None,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        client_secrets = tuple(getattr(client, "secrets", ()) or ())
        self._add_sensitive_secrets(client_secrets)
        log.write(
            f"running agent via OpenCode v2 server: model {self.model} agent {self.agent} "
            f"(prompt {len(prompt)} chars)"
        )

        def on_session_id(session_id: str) -> None:
            self.session_id = session_id
            log.write(f"session: {session_id}")
            if job_id:
                try:
                    self._update_job(job_id, session_id=session_id)
                except RunnerError:
                    pass

        def on_raw_event(raw: dict[str, Any]) -> None:
            try:
                raw_line = json.dumps(raw, ensure_ascii=False)
                cleaned = sanitize_text(
                    raw_line, max_length=None, secrets=self._sensitive_values
                )
                log.write_raw(cleaned)
            except Exception:
                pass

        def on_event(event: dict[str, Any]) -> None:
            self._handle_server_event(event, job_id)

        last_job_progress = time.monotonic()

        def on_tick() -> None:
            nonlocal last_job_progress
            now_mono = time.monotonic()
            if job_id and now_mono - last_job_progress >= 2.0:
                self._record_job_progress(
                    job_id,
                    elapsed_seconds=self._job_elapsed_for(job_id),
                )
                last_job_progress = now_mono

        result = run_server_agent(
            client,
            directory=self.active_root(),
            prompt=prompt,
            agent=self.agent,
            model=self.model,
            title=title,
            metadata=metadata,
            timeout_seconds=float(self.timeout_minutes) * 60.0,
            on_session_id=on_session_id,
            on_raw_event=on_raw_event,
            on_event=on_event,
            on_tick=on_tick,
            on_log=log.write,
        )
        self.timed_out = result.timed_out
        if result.error:
            self._last_agent_error = sanitize_text(
                result.error, max_length=400, secrets=self._sensitive_values
            )
        if result.final_text:
            cleaned = sanitize_text(
                result.final_text,
                max_length=MAX_TEXT_CHARS,
                secrets=self._sensitive_values,
            )
            if cleaned:
                self._final_answer = cleaned
        if self.timed_out:
            log.write(
                f"agent timed out after {self.timeout_minutes} minutes; "
                f"interrupted session {result.session_id or 'unknown'}"
            )
        log.write(f"agent outcome: {result.outcome} exit code: {result.exit_code}")
        return result.exit_code

    def _run_agent_cli(
        self,
        prompt: str,
        log: RunLog,
        *,
        job_id: str | None = None,
    ) -> int:
        argv = self.opencode_command(prompt)
        try:
            server_cfg = resolve_server_config(self.opencode_config)
            if server_cfg is not None:
                self._add_sensitive_secrets(server_cfg.secrets)
        except Exception:
            pass
        parser = AgentOutputParser(secrets=self._sensitive_values)
        log.write(
            f"running agent: {argv[0]} run --model {self.model} --agent {self.agent} "
            f"(prompt {len(prompt)} chars; CLI fallback)"
        )
        env = self._agent_env(job_id=job_id)
        log_fp = log.path.open("a", encoding="utf-8")
        out_queue: queue.Queue[str | None] = queue.Queue()
        proc: subprocess.Popen[str] | None = None
        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(self.active_root()),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                text=True,
                bufsize=1,
                start_new_session=True,
            )

            def reader() -> None:
                try:
                    stream = proc.stdout
                    if stream is not None:
                        for line in stream:
                            out_queue.put(line)
                finally:
                    out_queue.put(None)

            thread = threading.Thread(target=reader, name="autopilot-agent-output", daemon=True)
            thread.start()
            reader_done = False

            def drain() -> None:
                nonlocal reader_done
                while True:
                    try:
                        item = out_queue.get_nowait()
                    except queue.Empty:
                        return
                    if item is None:
                        reader_done = True
                        continue
                    log_fp.write(item)
                    log_fp.flush()
                    event = parser.feed(item)
                    if parser.session_id and self.session_id is None:
                        self.session_id = parser.session_id
                        log.write(f"session: {self.session_id}")
                        if job_id:
                            try:
                                self._update_job(job_id, session_id=self.session_id)
                            except RunnerError:
                                pass
                    if event is not None:
                        self._handle_agent_progress_event(event, job_id)

            deadline = time.monotonic() + self.timeout_minutes * 60.0
            last_job_progress = time.monotonic()
            code: int | None = None
            while code is None:
                drain()
                now_mono = time.monotonic()
                if job_id and now_mono - last_job_progress >= 2.0:
                    self._record_job_progress(
                        job_id,
                        step=parser.step or None,
                        elapsed_seconds=self._job_elapsed_for(job_id),
                    )
                    last_job_progress = now_mono
                if not self.timed_out and now_mono >= deadline:
                    self.timed_out = True
                    log.write(f"agent timed out after {self.timeout_minutes} minutes; terminating")
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                    code = proc.returncode
                    break
                try:
                    code = proc.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    continue
            drain_deadline = time.monotonic() + 2.0
            while not reader_done and time.monotonic() < drain_deadline:
                drain()
                if not reader_done:
                    time.sleep(0.02)
            drain()
        finally:
            if proc is not None and proc.stdout is not None:
                with contextlib.suppress(Exception):
                    proc.stdout.close()
            log_fp.close()
        log.write(f"agent exit code: {code}")
        return code

    def run_agent(
        self,
        prompt: str,
        log: RunLog,
        *,
        job_id: str | None = None,
        title: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        self.timed_out = False
        self._last_agent_error = None
        self._final_answer = None
        self._subagents = {}
        self._cli_block_seq = 0
        self._recent_agent_lines = collections.deque(maxlen=5)
        self.session_id = None
        self._run_tool_entries = []
        if self.dry_run:
            log.write("dry-run: not executing OpenCode")
            return 0
        transport = resolve_transport(self.opencode_config)
        if transport != "cli":
            client = self._resolve_server_client(log)
            if client is not None:
                return self._run_agent_server(
                    client, prompt, log, job_id=job_id, title=title, metadata=metadata
                )
            if transport == "server":
                message = "OpenCode v2 server is not configured or unavailable"
                self._last_agent_error = message
                log.write(message)
                return 1
            log.write("OpenCode v2 server unavailable; falling back to CLI transport")
        return self._run_agent_cli(prompt, log, job_id=job_id)

    # -- finalize --------------------------------------------------------

    def _pr_body(self, result: RunResult, mode_note: str, extra: str = "") -> str:
        parts = [result.summary or f"Automated local autopilot run ({mode_note})."]
        if extra:
            parts.append(extra)
        parts.append(f"Local autopilot run: {utc_now()}; agent `{self.agent}`; model `{self.model}`.")
        parts.append("This is a draft PR created by the local lane; review and merge manually.")
        return "\n\n".join(parts)

    def finalize(self, mode_note: str, *, default_title: str, extra_body: str = "") -> str | None:
        """Commit any changes, push the branch, and open a draft PR."""

        log = self.log
        assert log is not None
        result = self.read_result()
        self.last_result = result
        log.write(f"result status={result.status} title={result.title!r}")

        if not self.has_changes():
            log.write("no repository changes; cleaning up branch and finishing with no PR")
            self.cleanup_branch()
            return None

        commit_message = result.title or default_title
        self.commit_if_needed(commit_message)
        diff_proc = self._git("diff", "--name-only", f"{self._base_ref}...HEAD", check=False)
        self._last_changed_files = [
            line.strip() for line in diff_proc.stdout.splitlines() if line.strip()
        ][:200]

        if self.dry_run:
            log.write("dry-run: would push and open draft PR")
            self.cleanup_branch()
            return None

        assert self.branch is not None
        title = result.title or default_title
        if not title.startswith("[local] "):
            title = "[local] " + title
        body = self._pr_body(result, mode_note, extra=extra_body)
        self._git("push", "-u", "origin", self.branch)
        proc = self._gh(
            "pr", "create", "--draft", "--base", "main", "--head", self.branch,
            "--title", title, "--body", body, "--label", self.local_label,
        )
        url = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
        log.write(f"opened draft PR: {url}")
        if self.isolated_worktree is not None:
            self.cleanup_branch()
        else:
            self._git("checkout", self._start_branch or "main", check=False)
            self.branch = None
            self._base_ref = "origin/main"
        return url

    # -- modes -----------------------------------------------------------

    def _run_prompted(self, template: str, values: dict[str, str], *, mode: str,
                      branch_prefix: str, default_title: str, extra_body: str = "") -> str | None:
        log = self._open_log(mode)
        try:
            self._info("checking repository state")
            self.ensure_git_repo()
            self.ensure_clean()
            self.fetch_main()
            branch = self.create_branch(branch_prefix)
            self._info(f"created branch {branch}")
            values = dict(values)
            values.setdefault("branch", branch)
            values.setdefault("date", today())
            prompt = self.render_prompt(template, **values)
            self.reset_result()
            code = self.run_agent(prompt, log)
            if code != 0:
                self._info(f"agent failed with exit code {code}; leaving branch {branch} for inspection")
                self.branch = None  # keep branch on failure
                return None
            url = self.finalize(mode, default_title=default_title, extra_body=extra_body)
            if url is None:
                self._info("run finished without a pull request")
            return url
        finally:
            log.close()

    def cycle(self) -> str | None:
        with run_lock(self.lock_path, "cycle"):
            return self._run_prompted(
                "local_cycle.md",
                {"repo": str(self.repo)},
                mode="cycle",
                branch_prefix=f"{self.branch_prefix}cycle-{today().replace('-', '')}",
                default_title=f"Autopilot local cycle {today()}",
            )

    def research(self, question: str) -> str | None:
        if not question.strip():
            raise RunnerError("research question must not be empty")
        slug = (slugify(question)[:48].strip("-") or "question")
        with run_lock(self.lock_path, "research"):
            return self._run_prompted(
                "local_research.md",
                {"question": question, "repo": str(self.repo)},
                mode="research",
                branch_prefix=f"{self.branch_prefix}research-{slug}-{today().replace('-', '')}",
                default_title=f"Research: {question[:80]}",
            )

    def prompt(self, instructions: str) -> str | None:
        if not instructions.strip():
            raise RunnerError("prompt must not be empty")
        slug = (slugify(instructions)[:40].strip("-") or "task")
        with run_lock(self.lock_path, "prompt"):
            return self._run_prompted(
                "local_task.md",
                {"instructions": instructions, "repo": str(self.repo)},
                mode="prompt",
                branch_prefix=f"{self.branch_prefix}task-{slug}-{today().replace('-', '')}",
                default_title=f"Local task {today()}",
            )

    def task(self, issue_number: int, *, force: bool = False, base: str | None = None) -> str | None:
        if base is not None:
            base = base.strip()
            if not base:
                raise RunnerError("base reference must not be empty")
        with run_lock(self.lock_path, f"task-{issue_number}"):
            log = self._open_log(f"task-{issue_number}")
            claimed = False
            opened_pr = False
            origin_session_id: str | None = None
            notify_status = "failed"
            notify_detail: str | None = None
            notify_url: str | None = None
            try:
                self._info("checking repository state")
                self.ensure_git_repo()
                self.ensure_clean()
                self.fetch_main()
                issue = self._issue_view(issue_number)
                labels = {label["name"] for label in issue.get("labels", [])}
                if self.wip_label in labels:
                    raise RunnerError(f"issue #{issue_number} is already claimed (label {self.wip_label})")
                if self.approved_label not in labels and not force:
                    raise RunnerError(
                        f"issue #{issue_number} is not labelled '{self.approved_label}' (use --force to override)"
                    )
                title = issue.get("title", f"issue-{issue_number}")
                raw_body = issue.get("body") or ""
                labels_text = ", ".join(sorted(labels)) or "(none)"
                slug = (slugify(title)[:40].strip("-") or f"issue-{issue_number}")
                branch_prefix = f"{self.branch_prefix}issue-{issue_number}-{slug}-{today().replace('-', '')}"

                if not self.dry_run:
                    self._gh("issue", "edit", str(issue_number), "--add-label", self.wip_label)
                    claimed = True
                    self._gh(
                        "issue", "comment", str(issue_number),
                        "--body", f"🤖 Local autopilot claimed this issue (branch `{branch_prefix}`) at {utc_now()}.",
                    )

                issue_metadata, body = parse_issue_metadata(raw_body)
                origin_session_id = _validated_origin_session_id(issue_metadata)
                issue_base = _validated_issue_base(issue_metadata)
                effective_base = base or issue_base
                resolved_base = self.resolve_base(effective_base) if effective_base else None
                base_ref = resolved_base.ref if resolved_base else "origin/main"
                if resolved_base is not None:
                    self._info(f"using stacked base {resolved_base.note} ({base_ref})")
                branch = self.create_branch(branch_prefix, base_ref=base_ref)
                self._info(f"created branch {branch}")
                is_research = self.research_label in labels
                template = "local_research.md" if is_research else "local_issue.md"
                values = {
                    "issue_number": str(issue_number),
                    "issue_title": title,
                    "issue_body": body,
                    "issue_labels": labels_text,
                    "repo": str(self.repo),
                    "branch": branch,
                    "date": today(),
                }
                if is_research:
                    values["question"] = f"{title}\n\n{body}".strip()
                prompt = self.render_prompt(template, **values)
                tags = ["queue", f"issue:{issue_number}"]
                if is_research:
                    tags.append("research")
                session_title = _session_title(f"Issue #{issue_number}", title)
                session_metadata = _session_metadata(
                    tags=tags, origin_session_id=origin_session_id
                )
                self.reset_result()
                code = self.run_agent(
                    prompt, log, title=session_title, metadata=session_metadata
                )
                if code != 0:
                    notify_status = "timeout" if self.timed_out else "failed"
                    notify_detail = self._last_agent_error or f"agent failed with exit code {code}"
                    self._info(f"agent failed with exit code {code}; leaving branch {branch} for inspection")
                    self.branch = None
                    if claimed and not self.dry_run:
                        self._gh(
                            "issue", "comment", str(issue_number),
                            "--body", f"🤖 Local autopilot failed with exit code {code} at {utc_now()}. See local log `{log.path}`.",
                        )
                    return None

                url = self.finalize(
                    f"issue #{issue_number}",
                    default_title=title,
                    extra_body=f"Closes #{issue_number}.",
                )
                notify_url = url
                result_status = self.last_result.status if self.last_result else None
                if url:
                    notify_status = result_status or "changed"
                else:
                    notify_status = (
                        "blocked" if result_status == "blocked" else "noop"
                    )
                    notify_detail = self.last_result.summary if self.last_result else None
                if claimed and not self.dry_run:
                    if url:
                        opened_pr = True
                        message = (
                            f"🤖 Local autopilot opened a draft PR: {url}\n\n"
                            f"`{self.wip_label}` remains until the PR is merged or closed. "
                            "Remove the label manually to release the issue for a retry."
                        )
                    else:
                        message = f"🤖 Local autopilot finished with no repository changes at {utc_now()}."
                    self._gh("issue", "comment", str(issue_number), "--body", message)
                return url
            except RunnerError as exc:
                if notify_status == "failed" and not notify_detail:
                    notify_detail = str(exc)
                if claimed and not self.dry_run:
                    with contextlib.suppress(RunnerError):
                        self._gh(
                            "issue", "comment", str(issue_number),
                            "--body", f"🤖 Local autopilot could not complete: {exc}",
                        )
                raise
            finally:
                if origin_session_id and not self.dry_run:
                    self._notify_origin_session(
                        log,
                        issue=issue_number,
                        origin_session_id=origin_session_id,
                        status=notify_status,
                        url=notify_url,
                        detail=notify_detail,
                    )
                # Keep local-wip while the draft PR awaits review so the queue
                # does not pick the same issue again. Release it on failure,
                # no-op, or blocked runs.
                if claimed and not self.dry_run and not opened_pr:
                    with contextlib.suppress(RunnerError):
                        self._gh("issue", "edit", str(issue_number), "--remove-label", self.wip_label)
                log.close()

    # -- isolated worktree / dispatch / background jobs ------------------

    def worktree(self, instructions: str, *, issue: int | None = None, force: bool = False,
                 detach: bool = False, job_id: str | None = None,
                 research: bool = False, notify: str | None = None,
                 base: str | None = None) -> TaskOutcome:
        """Run a task prompt in an isolated git worktree from origin/main or --base."""

        if not instructions.strip():
            raise RunnerError("task prompt must not be empty")
        if base is not None:
            base = base.strip()
            if not base:
                raise RunnerError("base reference must not be empty")
        notify_mode = self._resolve_notify_mode(notify)
        if detach and job_id is None:
            return self._detach_worktree(
                instructions, issue=issue, force=force, research=research,
                notify=notify_mode, base=base,
            )
        if job_id:
            try:
                job_data = self.read_job(job_id)
                if notify is None and isinstance(job_data.get("notify"), str):
                    notify_mode = self._resolve_notify_mode(job_data["notify"])
                if base is None and isinstance(job_data.get("base_ref"), str) and job_data["base_ref"].strip():
                    base = job_data["base_ref"].strip()
            except RunnerError:
                pass
        lock_mode = (
            f"worktree-issue-{issue}" if issue is not None
            else ("worktree-research" if research else "worktree")
        )
        with run_lock(self.lock_path, lock_mode):
            return self._run_worktree(
                instructions,
                issue=issue,
                force=force,
                research=research,
                job_id=job_id,
                notify=notify_mode,
                base=base,
            )

    def _run_worktree(self, instructions: str, *, issue: int | None = None, force: bool = False,
                      research: bool = False, job_id: str | None = None,
                      notify: str | None = None, base: str | None = None) -> TaskOutcome:
        mode = (
            f"worktree-issue-{issue}" if issue is not None
            else ("worktree-research" if research else "worktree")
        )
        notify_mode = self._resolve_notify_mode(notify)
        log = self._open_log(mode)
        if job_id:
            existing_job: dict[str, Any] = {}
            try:
                existing_job = self.read_job(job_id)
            except RunnerError:
                pass
            start_updates: dict[str, Any] = {
                "schema": JOURNAL_SCHEMA,
                "status": "running",
                "pid": os.getpid(),
                "run_log": str(log.path),
                "notify": notify_mode,
                "repo": str(self.repo.resolve()),
                "kind": "worktree",
                "events_file": str(self._events_path(job_id)),
            }
            if not existing_job.get("started_at"):
                start_updates["started_at"] = utc_now()
            if not isinstance(existing_job.get("started_ts"), (int, float)):
                start_updates["started_ts"] = time.time()
            self._update_job(job_id, **start_updates)
        outcome = TaskOutcome(status="failed", log=str(log.path))
        self._last_agent_error = None
        self._final_answer = None
        self._subagents = {}
        self._cli_block_seq = 0
        self._recent_agent_lines = collections.deque(maxlen=5)
        self.session_id = None
        self._run_tool_entries = []
        self._last_changed_files = []
        report_title = instructions
        previous_active = self._active_root
        previous_worktree = self.isolated_worktree
        previous_branch = self.branch
        previous_base_ref = self._base_ref
        effective_base: str | None = base
        claimed = False
        opened_pr = False
        keep_worktree = False
        origin_session_id: str | None = None
        try:
            if job_id:
                current_job: dict[str, Any] = {}
                try:
                    current_job = self.read_job(job_id)
                except RunnerError:
                    pass
                if current_job.get("phase") != "queued":
                    self._record_job_phase(job_id, "queued", status="running", elapsed=0.0)
            self._info("checking repository state")
            self.ensure_git_repo()
            if self._working_tree_dirty():
                self._info(
                    "main working tree is dirty; isolated worktree task continues "
                    "without touching it"
                )
            self.fetch_main()

            title: str | None = None
            body = ""
            labels: set[str] = set()
            labels_text = "(none)"
            if issue is not None:
                issue_data = self._issue_view(issue)
                labels = {label["name"] for label in issue_data.get("labels", [])}
                if self.wip_label in labels:
                    raise RunnerError(f"issue #{issue} is already claimed (label {self.wip_label})")
                if self.approved_label not in labels and not force:
                    raise RunnerError(
                        f"issue #{issue} is not labelled '{self.approved_label}' (use --force to override)"
                    )
                title = issue_data.get("title", f"issue-{issue}")
                body = issue_data.get("body") or ""
                labels_text = ", ".join(sorted(labels)) or "(none)"
                research = research or self.research_label in labels

            if title:
                report_title = title

            date_part = today().replace("-", "")
            if issue is not None:
                slug = (slugify(title or "")[:40].strip("-") or f"issue-{issue}")
                branch_prefix = f"{self.branch_prefix}issue-{issue}-{slug}-{date_part}"
            elif research:
                slug = (slugify(instructions)[:48].strip("-") or "question")
                branch_prefix = f"{self.branch_prefix}research-{slug}-{date_part}"
            else:
                slug = (slugify(instructions)[:40].strip("-") or "task")
                branch_prefix = f"{self.branch_prefix}task-{slug}-{date_part}"

            if issue is not None and not self.dry_run:
                self._gh("issue", "edit", str(issue), "--add-label", self.wip_label)
                claimed = True
                self._gh(
                    "issue", "comment", str(issue),
                    "--body", f"🤖 Local autopilot claimed this issue (worktree branch `{branch_prefix}`) at {utc_now()}.",
                )

            issue_base: str | None = None
            if issue is not None:
                issue_metadata, body = parse_issue_metadata(body)
                origin_session_id = _validated_origin_session_id(issue_metadata)
                issue_base = _validated_issue_base(issue_metadata)
            effective_base = base or issue_base
            resolved_base = self.resolve_base(effective_base) if effective_base else None
            base_ref = resolved_base.ref if resolved_base else "origin/main"
            if resolved_base is not None:
                self._info(f"using stacked base {resolved_base.note} ({base_ref})")
            branch_name, worktree_path = self.create_worktree(branch_prefix, base_ref=base_ref)
            self._info(f"created isolated worktree {worktree_path} on branch {branch_name}")
            self._notify_phase(
                job_id,
                "worktree_created",
                action=f"branch {branch_name}",
                detail=f"branch {branch_name}",
            )

            values: dict[str, str] = {
                "repo": str(worktree_path),
                "branch": branch_name,
                "date": today(),
            }
            if issue is not None:
                values.update({
                    "issue_number": str(issue),
                    "issue_title": title or f"issue-{issue}",
                    "issue_body": body,
                    "issue_labels": labels_text,
                })
            if research:
                template = "local_research.md"
                question = f"{title}\n\n{body}".strip() if issue is not None else instructions
                values["question"] = question
                default_title = f"Research: {(title or instructions)[:80]}"
            else:
                template = "local_issue.md" if issue is not None else "local_task.md"
                if issue is None:
                    values["instructions"] = instructions
                default_title = title or f"Local task {today()}"

            prompt = self.render_prompt(template, **values)
            if issue is not None:
                tags = ["queue", f"issue:{issue}"]
                if research:
                    tags.append("research")
                session_title = _session_title(f"Issue #{issue}", title or f"issue-{issue}")
                session_metadata = _session_metadata(
                    tags=tags, origin_session_id=origin_session_id
                )
            else:
                first_line = instructions.strip().splitlines()[0].strip() if instructions.strip() else ""
                if research:
                    session_title = _session_title("Research", first_line)
                    session_metadata = _session_metadata(tags=["cli", "research"])
                else:
                    session_title = _session_title("Task", first_line)
                    session_metadata = _session_metadata(tags=["cli"])
            self.reset_result()
            self._notify_phase(
                job_id,
                "agent_running",
                status="running" if job_id else None,
                action="agent started",
            )
            code = self.run_agent(
                prompt,
                log,
                job_id=job_id,
                title=session_title,
                metadata=session_metadata,
            )
            if code != 0:
                reason = "timed out" if self.timed_out else f"failed with exit code {code}"
                message = f"agent {reason}; keeping worktree {worktree_path} and branch {branch_name} for inspection"
                self._info(message)
                keep_worktree = True
                outcome = TaskOutcome(
                    status="timeout" if self.timed_out else "failed",
                    branch=branch_name,
                    worktree=str(worktree_path),
                    message=message,
                    log=str(log.path),
                )
                if claimed and not self.dry_run:
                    self._gh(
                        "issue", "comment", str(issue),
                        "--body", (
                            f"🤖 Local autopilot agent {reason} at {utc_now()}. "
                            f"Kept worktree and branch for inspection; see local log `{log.path}`."
                        ),
                    )
            else:
                self._notify_phase(
                    job_id,
                    "agent_finished",
                    status="running" if job_id else None,
                )
                mode_note = f"issue #{issue}" if issue is not None else "isolated worktree"
                extra_body = f"Closes #{issue}." if issue is not None else ""
                url = self.finalize(mode_note, default_title=default_title, extra_body=extra_body)
                self._active_root = self.repo
                result = self.last_result or RunResult(status="noop")
                summary = (
                    sanitize_text(
                        result.summary, max_length=None, secrets=self._sensitive_values
                    )
                    if result.summary
                    else None
                )
                if url:
                    status = result.status or "changed"
                    message = summary or "draft PR opened from isolated worktree"
                    opened_pr = True
                elif self.dry_run:
                    status = "dry-run"
                    message = "dry-run: no push or PR created"
                elif result.status == "blocked":
                    status = "blocked"
                    message = summary or "agent reported blocked"
                else:
                    status = "noop"
                    message = summary or "no repository changes; worktree cleaned up"
                outcome = TaskOutcome(
                    status=status,
                    url=url,
                    branch=branch_name,
                    worktree=str(worktree_path),
                    message=message,
                    log=str(log.path),
                )
                if issue is not None and claimed and not self.dry_run:
                    if url:
                        opened_pr = True
                        self._gh(
                            "issue", "comment", str(issue),
                            "--body", (
                                f"🤖 Local autopilot opened a draft PR: {url}\n\n"
                                f"`{self.wip_label}` remains until the PR is merged or closed. "
                                "Remove the label manually to release the issue for a retry."
                            ),
                        )
                    else:
                        self._gh(
                            "issue", "comment", str(issue),
                            "--body", f"🤖 Local autopilot finished with no repository changes ({status}) at {utc_now()}.",
                        )
        except RunnerError as exc:
            outcome = TaskOutcome(
                status="failed",
                message=str(exc),
                branch=self.branch,
                worktree=str(self.isolated_worktree) if self.isolated_worktree else None,
                log=str(log.path),
            )
            if self.isolated_worktree is not None:
                # Keep work/commits for inspection on any failure after the
                # worktree was created (e.g. push or gh pr create failed).
                keep_worktree = True
            if claimed and not self.dry_run:
                with contextlib.suppress(RunnerError):
                    self._gh(
                        "issue", "comment", str(issue),
                        "--body", f"🤖 Local autopilot could not complete: {exc}",
                    )
            raise
        finally:
            if not keep_worktree and self.isolated_worktree is not None:
                self.cleanup_branch()
            if keep_worktree:
                self.isolated_worktree = None
                self.branch = None
            self._active_root = previous_active
            self.isolated_worktree = previous_worktree
            self.branch = previous_branch
            self._base_ref = previous_base_ref
            if claimed and not self.dry_run and not opened_pr:
                with contextlib.suppress(RunnerError):
                    self._gh("issue", "edit", str(issue), "--remove-label", self.wip_label)
            if issue is not None and origin_session_id and not self.dry_run:
                notify_detail = outcome.message
                if outcome.status in ("failed", "timeout") and self._last_agent_error:
                    notify_detail = self._last_agent_error
                self._notify_origin_session(
                    log,
                    issue=issue,
                    origin_session_id=origin_session_id,
                    status=outcome.status,
                    url=outcome.url,
                    detail=notify_detail,
                )
            final_phase = self._phase_for_outcome(outcome)
            log.close()
            self.log = None
            if job_id:
                now_ts = time.time()
                final_job: dict[str, Any] = {}
                try:
                    final_job = self.read_job(job_id)
                except RunnerError:
                    pass
                elapsed_value = self._job_elapsed(final_job, now_ts)
                safe_message = (
                    sanitize_text(
                        outcome.message, max_length=1000, secrets=self._sensitive_values
                    )
                    if outcome.message
                    else outcome.message
                )
                safe_answer = (
                    sanitize_text(
                        self._final_answer,
                        max_length=MAX_TEXT_CHARS,
                        secrets=self._sensitive_values,
                    )
                    if self._final_answer
                    else None
                )
                error_text: str | None = None
                safe_tail: list[str] = []
                if outcome.status in ("failed", "timeout"):
                    error_text = safe_message or ""
                    if self._last_agent_error:
                        error_text = (
                            f"{error_text}: {self._last_agent_error}"
                            if error_text
                            else self._last_agent_error
                        )
                    error_text = sanitize_text(
                        error_text, max_length=1000, secrets=self._sensitive_values
                    )
                    tail_lines = list(log.recent)[-2:] + list(self._recent_agent_lines)
                    safe_tail = safe_log_tail(
                        tail_lines,
                        limit=3,
                        max_length=160,
                        secrets=self._sensitive_values,
                    )
                report_path = self.job_dir / f"{job_id}.md"
                already_finalized = bool(final_job.get("journal_final_written"))
                final_seq: int | None = None
                final_written = already_finalized
                if not already_finalized:
                    journal = self._journal_for(job_id)
                    existing_final = journal.final_event()
                    if existing_final is not None:
                        final_seq = existing_final.get("seq")
                        final_written = True
                    else:
                        journal.phase(
                            final_phase,
                            status=outcome.status,
                            elapsed_seconds=round(elapsed_value, 1),
                            detail=safe_message,
                            url=outcome.url,
                        )
                        events = journal.final(
                            status=outcome.status,
                            phase=final_phase,
                            elapsed_seconds=round(elapsed_value, 1),
                            summary=safe_message if outcome.status not in ("failed", "timeout") else None,
                            answer=safe_answer,
                            url=outcome.url,
                            error=error_text,
                            log_lines=safe_tail if safe_tail else None,
                            branch=outcome.branch,
                            worktree=outcome.worktree,
                            report=str(report_path),
                            issue_number=issue,
                            session_id=self.session_id,
                        )
                        if events:
                            final_seq = events[-1].get("seq")
                            final_written = True
                final_updates: dict[str, Any] = {
                    "schema": JOURNAL_SCHEMA,
                    "status": outcome.status,
                    "url": outcome.url,
                    "message": safe_message,
                    "branch": outcome.branch,
                    "worktree": outcome.worktree,
                    "run_log": outcome.log,
                    "finished_at": utc_now(),
                    "phase": final_phase,
                    "phase_started_at": utc_now(),
                    "updated_at": utc_now(),
                    "elapsed_seconds": round(elapsed_value, 1),
                }
                if final_written:
                    final_updates["journal_final_written"] = True
                if safe_answer:
                    final_updates["final_answer"] = safe_answer
                if final_seq is not None:
                    final_updates["final_seq"] = final_seq
                if self.session_id:
                    final_updates["session_id"] = self.session_id
                if effective_base:
                    final_updates["base_ref"] = effective_base
                self._update_job(job_id, **final_updates)
                try:
                    written_report = self._write_job_report(
                        job_id,
                        outcome=outcome,
                        title=report_title if report_title != instructions else None,
                        instructions=instructions,
                        session_id=self.session_id,
                        secrets=self._sensitive_values,
                    )
                    outcome.report = str(written_report)
                except Exception as exc:
                    outcome.report = str(report_path) if report_path.is_file() else outcome.report
                    self._info(f"could not write job report: {type(exc).__name__}")
            outcome.session_id = self.session_id or outcome.session_id
        return outcome

    def _detach_worktree(self, instructions: str, *, issue: int | None = None,
                         force: bool = False, research: bool = False,
                         notify: str = DEFAULT_NOTIFY_MODE,
                         base: str | None = None) -> TaskOutcome:
        slug = (slugify(instructions)[:24].strip("-") or "task")
        job_id = f"{stamp()}-{slug}"
        base_job_id = job_id
        counter = 1
        while self._job_path(job_id).exists():
            job_id = f"{base_job_id}-{counter}"
            counter += 1
        job_log = self.job_dir / f"{job_id}.log"
        events_path = self._events_path(job_id)
        now_iso = utc_now()
        self.job_dir.mkdir(parents=True, exist_ok=True)
        job_record: dict[str, Any] = {
            "schema": JOURNAL_SCHEMA,
            "job_id": job_id,
            "kind": "worktree",
            "status": "queued",
            "phase": "queued",
            "phase_started_at": now_iso,
            "updated_at": now_iso,
            "elapsed_seconds": 0.0,
            "notify": notify,
            "events_file": str(events_path),
            "created_at": now_iso,
            "created_ts": time.time(),
            "repo": str(self.repo.resolve()),
            "instructions": sanitize_text(
                instructions, max_length=200, secrets=self._sensitive_values
            ),
            "log": str(job_log),
        }
        if base:
            job_record["base_ref"] = base
        self._write_job(job_id, job_record)
        self._append_job_event(
            job_id,
            {
                "phase": "queued",
                "status": "queued",
                "elapsed_seconds": 0.0,
                "detail": "background job queued",
            },
        )
        argv = [
            sys.executable, "-m", "autopilot_lane.local_runner",
            "--repo", str(self.repo),
            "--opencode-bin", self.opencode_bin,
            "--gh-bin", self.gh_bin,
            "--agent", self.agent,
            "--model", self.model,
            "--timeout-minutes", str(self.timeout_minutes),
        ]
        if self.dry_run:
            argv.append("--dry-run")
        argv += ["worktree", "--job-id", job_id]
        if issue is not None:
            argv += ["--issue", str(issue)]
        if force:
            argv.append("--force")
        if research:
            argv.append("--research")
        if base:
            argv += ["--base", base]
        argv += ["--notify", notify]
        argv.append(instructions)
        env = os.environ.copy()
        env[TASK_MODE_ENV] = "1"
        env[TASK_JOB_ENV] = job_id
        src_dir = str(Path(__file__).resolve().parents[1])
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing}" if existing else src_dir
        try:
            with job_log.open("a", encoding="utf-8") as fh:
                subprocess.Popen(
                    argv,
                    cwd=str(self.repo),
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    env=env,
                    start_new_session=True,
                )
        except OSError as exc:
            message = f"could not start background job: {exc}"
            self._mark_job_failed(job_id, message)
            return TaskOutcome(status="failed", job_id=job_id, message=message, log=str(job_log))
        return TaskOutcome(
            status="detached",
            job_id=job_id,
            message=f"background job started: {job_id}",
            log=str(job_log),
        )

    def dispatch(self, instructions: str, *, route: str | None = None, title: str | None = None,
                 research: bool = False, detach: bool = False, issue: int | None = None,
                 force: bool = False, notify: str | None = None,
                 base: str | None = None) -> TaskOutcome:
        """Route a formal task: local isolated worktree or auto-created GitHub issue."""

        if not instructions.strip():
            raise RunnerError("task prompt must not be empty")
        if base is not None:
            base = base.strip()
            if not base:
                raise RunnerError("base reference must not be empty")
        selected = (route or self.dispatch_route or "local").strip().lower()
        notify_mode = self._resolve_notify_mode(notify)
        if selected in ("local", "worktree", "isolated"):
            return self.worktree(
                instructions,
                issue=issue,
                force=force,
                detach=detach,
                research=research,
                notify=notify_mode,
                base=base,
            )
        if selected in ("queue", "github", "github-local", "local-queue"):
            if issue is not None:
                raise RunnerError("--issue cannot be combined with the GitHub issue-creation routes")
            return self._dispatch_issue(
                instructions, route="queue", title=title, research=research,
                notify=notify_mode, base=base,
            )
        if selected in ("cloud", "repo-assist"):
            if issue is not None:
                raise RunnerError("--issue cannot be combined with the GitHub issue-creation routes")
            if research:
                raise RunnerError("research tasks belong to the local queue route (use --route queue)")
            if base:
                raise RunnerError("--base is only supported for the local and queue routes")
            return self._dispatch_issue(
                instructions, route="cloud", title=title, research=False, notify=notify_mode
            )
        raise RunnerError(f"unknown dispatch route: {selected} (use local, queue, or cloud)")

    def _dispatch_title(self, instructions: str, explicit: str | None) -> str:
        if explicit and explicit.strip():
            return explicit.strip()
        first = instructions.strip().splitlines()[0].strip()
        if len(first) > 80:
            first = first[:77].rstrip() + "..."
        return first or f"Autopilot task {today()}"

    def _dispatch_issue(self, instructions: str, *, route: str, title: str | None,
                        research: bool, notify: str | None = None,
                        base: str | None = None) -> TaskOutcome:
        if not self.auto_issue:
            raise RunnerError("automatic GitHub issue creation is disabled (dispatch.auto_issue=false)")
        self.ensure_git_repo()
        notify_mode = self._resolve_notify_mode(notify)
        marker: dict[str, Any] = {}
        if base:
            marker["base"] = base
        if route == "queue":
            origin_session_id = _open_code_origin_session_id()
            if origin_session_id:
                marker["origin_session_id"] = origin_session_id
        metadata = encode_issue_metadata(marker) if marker else ""
        body = self.render_prompt(
            "dispatch_issue.md",
            route=route,
            repo=str(self.repo),
            instructions=instructions,
            date=today(),
            base_metadata=metadata,
        )
        issue_title = self._dispatch_title(instructions, title)
        proc = self._gh("issue", "create", "--title", issue_title, "--body", body)
        output = proc.stdout.strip()
        url = output.splitlines()[-1].strip() if output else ""
        match = re.search(r"/issues/(\d+)\b", url)
        if not match:
            raise RunnerError(f"could not parse issue number from gh output: {output!r}")
        number = int(match.group(1))
        labels = [self.approved_label]
        if route == "queue":
            labels.append(self.local_label)
            if research:
                labels.append(self.research_label)
        label_args: list[str] = []
        for label in labels:
            label_args.extend(["--add-label", label])
        if label_args:
            try:
                self._gh("issue", "edit", str(number), *label_args)
            except RunnerError as exc:
                raise RunnerError(f"created issue {url} but could not apply labels: {exc}") from exc
        message = f"created issue #{number} with labels {', '.join(labels)}"
        if base:
            message += f" (stacked base: {base})"
        self._info(message)
        return TaskOutcome(status="issue-created", url=url, issue_number=number, message=message)

    # -- background job status -------------------------------------------

    _JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

    def _job_path(self, job_id: str) -> Path:
        if not isinstance(job_id, str) or not self._JOB_ID_RE.match(job_id) or ".." in job_id:
            raise RunnerError(f"invalid job id: {job_id!r}")
        return self.job_dir / f"{job_id}.json"

    def _write_job(self, job_id: str, data: dict[str, Any]) -> None:
        self.job_dir.mkdir(parents=True, exist_ok=True)
        path = self._job_path(job_id)
        data.setdefault("schema", JOURNAL_SCHEMA)
        data["job_id"] = job_id
        tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def _record_detected_job_failure(self, job_id: str, data: dict[str, Any]) -> None:
        if data.get("journal_final_written"):
            return
        message = sanitize_text(
            data.get("message") or "job failed", max_length=1000, secrets=self._sensitive_values
        )
        journal = self._journal_for(job_id)
        report_path = self.job_dir / f"{job_id}.md"
        existing_final = journal.final_event()
        events: list[dict[str, Any]] = []
        if existing_final is None:
            elapsed = round(self._job_elapsed(data), 1)
            journal.phase(
                "failed",
                status="failed",
                elapsed_seconds=elapsed,
                detail=message,
            )
            events = journal.final(
                status="failed",
                phase="failed",
                elapsed_seconds=elapsed,
                error=message,
                branch=data.get("branch") if isinstance(data.get("branch"), str) else None,
                worktree=data.get("worktree") if isinstance(data.get("worktree"), str) else None,
                report=str(report_path),
                issue_number=(
                    int(data["issue_number"])
                    if isinstance(data.get("issue_number"), int)
                    and not isinstance(data.get("issue_number"), bool)
                    else None
                ),
                session_id=data.get("session_id") if isinstance(data.get("session_id"), str) else None,
            )
        final_seq = (
            events[-1].get("seq")
            if events
            else (existing_final.get("seq") if existing_final else None)
        )
        if events or existing_final:
            data["journal_final_written"] = True
        if final_seq is not None:
            data["final_seq"] = final_seq
        data["report"] = str(report_path)
        self._write_job(job_id, data)
        try:
            self._write_job_report(
                job_id,
                outcome=TaskOutcome(
                    status="failed",
                    message=message,
                    log=data.get("log"),
                    branch=data.get("branch") if isinstance(data.get("branch"), str) else None,
                    worktree=data.get("worktree") if isinstance(data.get("worktree"), str) else None,
                ),
                session_id=data.get("session_id") if isinstance(data.get("session_id"), str) else None,
            )
        except Exception:
            pass

    def _update_job(self, job_id: str, **fields: Any) -> dict[str, Any]:
        data: dict[str, Any] = {"job_id": job_id}
        path = self._job_path(job_id)
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                pass
        data.update(fields)
        data["job_id"] = job_id
        self._write_job(job_id, data)
        return data

    def read_job(self, job_id: str) -> dict[str, Any]:
        path = self._job_path(job_id)
        if not path.is_file():
            raise RunnerError(f"job not found: {job_id}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RunnerError(f"could not read job {job_id}: {exc}") from exc
        if not isinstance(data, dict):
            raise RunnerError(f"job file is not a JSON object: {path}")
        data.setdefault("job_id", job_id)
        return data

    def job_status(self, job_id: str) -> dict[str, Any]:
        data = self.read_job(job_id)
        status = data.get("status")
        pid = data.get("pid")
        if status in ("queued", "running") and isinstance(pid, int) and pid > 0:
            alive = True
            try:
                os.kill(pid, 0)
            except OSError:
                alive = False
            if not alive:
                current = self.read_job(job_id)
                if current.get("status") in ("queued", "running"):
                    current["status"] = "failed"
                    current["phase"] = "failed"
                    current["phase_started_at"] = utc_now()
                    current["updated_at"] = utc_now()
                    current.setdefault("message", "job process is not running")
                    current["finished_at"] = current.get("finished_at") or utc_now()
                    current["elapsed_seconds"] = round(self._job_elapsed(current), 1)
                    self._write_job(job_id, current)
                    self._record_detected_job_failure(job_id, current)
                return current
        elif status == "queued" and not isinstance(pid, int):
            created_ts = data.get("created_ts")
            if isinstance(created_ts, (int, float)) and time.time() - created_ts > 30:
                data["status"] = "failed"
                data["phase"] = "failed"
                data["phase_started_at"] = utc_now()
                data["updated_at"] = utc_now()
                data.setdefault("message", "job did not start (queued timeout)")
                data["finished_at"] = data.get("finished_at") or utc_now()
                data["elapsed_seconds"] = round(self._job_elapsed(data), 1)
                self._write_job(job_id, data)
                self._record_detected_job_failure(job_id, data)
        if data.get("status") in ("queued", "running"):
            data["elapsed_seconds"] = round(self._job_elapsed(data), 1)
        return data

    def _issue_view(self, issue_number: int) -> dict[str, Any]:
        proc = self._gh(
            "issue", "view", str(issue_number),
            "--json", "number,title,body,labels,comments,state",
        )
        try:
            return json.loads(proc.stdout)
        except ValueError as exc:
            raise RunnerError(f"could not parse issue #{issue_number} JSON") from exc

    def lock_is_active(self) -> bool:
        try:
            owner = json.loads(self.lock_path.read_text(encoding="utf-8"))
            pid = owner.get("pid")
            if not isinstance(pid, int) or pid <= 0:
                return False
            os.kill(pid, 0)
            return True
        except (OSError, ValueError):
            return False

    def queue(self) -> list[str]:
        """Process at most one approved+local issue that is not claimed."""

        self.ensure_git_repo()
        if self.lock_is_active():
            print("another local autopilot run is active; skipping queue", flush=True)
            return []
        proc = self._gh(
            "issue", "list", "--state", "open",
            "--label", self.approved_label, "--label", self.local_label,
            "--json", "number,title,labels", "--limit", "50",
        )
        try:
            issues = json.loads(proc.stdout)
        except ValueError as exc:
            raise RunnerError("could not parse issue list JSON") from exc
        candidates = []
        for issue in issues:
            labels = {label["name"] for label in issue.get("labels", [])}
            if self.wip_label not in labels:
                candidates.append(issue)
        candidates.sort(key=lambda item: item.get("number", 0))
        if not candidates:
            print("no approved local tasks waiting", flush=True)
            return []
        chosen = candidates[0]
        number = int(chosen["number"])
        print(f"picking issue #{number}: {chosen.get('title', '')}", flush=True)
        url = self.task(number)
        return [url] if url else []

    def doctor(self) -> int:
        problems: list[str] = []
        print(f"repo: {self.repo}")
        try:
            fw_version = framework_version(self.framework_dir)
        except ConfigError:
            fw_version = "unknown"
        kind = "vendored" if self.framework_dir != self.repo else "source"
        print(f"framework: v{fw_version} ({kind}: {self.framework_dir})")
        config_file = self.repo / "autopilot.config.json"
        print(f"config: {'autopilot.config.json' if config_file.is_file() else 'defaults (no autopilot.config.json)'}")
        if self.framework_dir != self.repo and (self.repo / "autopilot" / "VERSION").is_file():
            print(f"agent: {self.agent} model: {self.model} timeout: {self.timeout_minutes}m")
        if not (self.repo / ".git").exists():
            problems.append("not a git repository")
        else:
            branch = self._git("rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
            print(f"branch: {branch or 'unknown'}")
            status = self._git("status", "--porcelain", check=False).stdout.strip()
            print(f"clean: {'yes' if not status else 'NO'}")
            if status:
                problems.append("working tree is dirty")
            if self.lock_path.exists():
                problems.append(f"lock file exists: {self.lock_path}")
        if shutil.which(self.opencode_bin) is None and not Path(self.opencode_bin).exists():
            problems.append(f"opencode binary not found: {self.opencode_bin}")
        else:
            ver = self._cmd([self.opencode_bin, "--version"], check=False).stdout.strip()
            print(f"opencode: {ver or self.opencode_bin}")
        auth = self._cmd([self.gh_bin, "auth", "status"], check=False)
        print(f"gh auth: {'ok' if auth.returncode == 0 else 'not authenticated'}")
        if auth.returncode != 0:
            problems.append("gh is not authenticated")
        for template in ("local_cycle.md", "local_issue.md", "local_research.md", "local_task.md", "dispatch_issue.md"):
            if not (self.prompts_dir / template).is_file():
                problems.append(f"missing prompt template: {template} (looked in {self.prompts_dir})")
        if problems:
            print("problems:")
            for problem in problems:
                print(f"- {problem}")
            return 1
        print("ok")
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autopilot-local", description="Local OpenCode autopilot runner")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="project repository root (default: current directory)")
    parser.add_argument("--agent", default=None, help="OpenCode agent (default: AUTOPILOT_AGENT or config agent.task_agent, default autopilot-worker; interactive agent refused)")
    parser.add_argument("--model", default=None, help="model (default: AUTOPILOT_MODEL or config agent.model)")
    parser.add_argument("--timeout-minutes", type=int, default=None, help="run timeout in minutes (default: AUTOPILOT_TIMEOUT_MINUTES or config)")
    parser.add_argument("--opencode-bin", default=os.environ.get("AUTOPILOT_OPENCODE_BIN", "opencode"))
    parser.add_argument("--gh-bin", default=os.environ.get("AUTOPILOT_GH_BIN", "gh"))
    parser.add_argument("--dry-run", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("cycle", help="run one autonomous research/improvement cycle")
    task = sub.add_parser("task", help="implement a specific GitHub issue")
    task.add_argument("issue", type=int)
    task.add_argument("--force", action="store_true", help="allow issues without the approved label")
    task.add_argument(
        "--base", default=None,
        help="stack on a base ref (PR number/#N/URL, branch, or detached job id) instead of origin/main",
    )
    research = sub.add_parser("research", help="run a research question and open a report PR")
    research.add_argument("question")
    prompt = sub.add_parser("prompt", help="run an arbitrary long task prompt")
    prompt.add_argument("instructions")
    worktree = sub.add_parser("worktree", help="run a task in an isolated git worktree from origin/main or --base")
    worktree.add_argument("instructions")
    worktree.add_argument("--issue", type=int, default=None, help="attach a GitHub issue (claim local-wip, Closes #N)")
    worktree.add_argument("--force", action="store_true", help="allow issues without the approved label")
    worktree.add_argument("--research", action="store_true", help="run the research prompt template")
    worktree.add_argument("--detach", action="store_true", help="run in the background and return a job id")
    worktree.add_argument(
        "--base", default=None,
        help="stack on a base ref (PR number/#N/URL, branch, or detached job id) instead of origin/main",
    )
    worktree.add_argument(
        "--notify",
        choices=list(NOTIFY_MODES),
        default=None,
        help="Bot notification preset: full (default), compact, slim, or off",
    )
    worktree.add_argument("--job-id", default=None, help=argparse.SUPPRESS)
    dispatch = sub.add_parser("dispatch", help="route a formal task (local isolated worktree or GitHub issue)")
    dispatch.add_argument("instructions")
    dispatch.add_argument(
        "--route", choices=["local", "queue", "cloud"], default=None,
        help="local: isolated worktree (default); queue: GitHub issue approved+local; cloud: GitHub issue approved",
    )
    dispatch.add_argument("--title", default=None, help="title for an auto-created GitHub issue")
    dispatch.add_argument("--research", action="store_true", help="label a queue issue as research")
    dispatch.add_argument("--detach", action="store_true", help="run a local worktree task in the background")
    dispatch.add_argument("--issue", type=int, default=None, help="attach a GitHub issue for the local route")
    dispatch.add_argument("--force", action="store_true", help="allow issues without the approved label")
    dispatch.add_argument(
        "--base", default=None,
        help="stack on a base ref (PR number/#N/URL, branch, or detached job id) instead of origin/main; "
             "queue route persists it in the issue",
    )
    dispatch.add_argument(
        "--notify",
        choices=list(NOTIFY_MODES),
        default=None,
        help="Bot notification preset: full (default), compact, slim, or off",
    )
    merge = sub.add_parser(
        "merge",
        help="merge an explicitly owner-requested PR (interactive sessions only)",
    )
    merge.add_argument(
        "target",
        help="PR number (16 or #16), PR URL, branch name, or detached job id",
    )
    merge.add_argument(
        "--base", default=None,
        help="explicit expected base branch (default: main only)",
    )
    merge.add_argument(
        "--squash", action="store_true",
        help="use a squash merge instead of the repository-convention merge commit",
    )
    merge.add_argument(
        "--no-wait", action="store_true",
        help="check PR status/checks once instead of polling until they finish",
    )
    merge.add_argument(
        "--merge-timeout-minutes", "--timeout-minutes", dest="merge_timeout_minutes",
        type=float, default=DEFAULT_MERGE_TIMEOUT_MINUTES,
        help="maximum minutes to wait for required checks (default: 25)",
    )
    merge.add_argument(
        "--poll-seconds", type=float, default=DEFAULT_MERGE_POLL_SECONDS,
        help="seconds between check polls (default: 15)",
    )
    job = sub.add_parser("job", help="show status of a detached background job")
    job.add_argument("job_id")
    job.add_argument("--json", action="store_true", dest="as_json", help="print the raw job JSON")
    sub.add_parser("queue", help="process one approved+local issue, if any")
    sub.add_parser("doctor", help="check local prerequisites")
    return parser


def _print_outcome(outcome: TaskOutcome) -> None:
    print(f"result: {outcome.url or 'no PR'}")
    print(f"status: {outcome.status}")
    if outcome.job_id:
        print(f"job: {outcome.job_id}")
    if outcome.issue_number:
        print(f"issue: #{outcome.issue_number}")
    if outcome.branch:
        print(f"branch: {outcome.branch}")
    if outcome.worktree:
        print(f"worktree: {outcome.worktree}")
    if outcome.session_id:
        print(f"session: {outcome.session_id}")
    if outcome.report:
        print(f"report: {outcome.report}")
    if outcome.message:
        print(f"message: {outcome.message}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    runner: LocalRunner | None = None
    try:
        runner = LocalRunner(
            args.repo,
            opencode_bin=args.opencode_bin,
            gh_bin=args.gh_bin,
            agent=args.agent,
            model=args.model,
            timeout_minutes=args.timeout_minutes,
            dry_run=args.dry_run,
        )
        if args.command == "worktree" and args.job_id:
            job_data: dict[str, Any] = {}
            try:
                job_data = runner.read_job(args.job_id)
            except RunnerError:
                pass
            updates: dict[str, Any] = {
                "status": "running",
                "pid": os.getpid(),
                "started_at": job_data.get("started_at") or utc_now(),
            }
            if not isinstance(job_data.get("started_ts"), (int, float)):
                updates["started_ts"] = time.time()
            runner._update_job(args.job_id, **updates)
        if args.command == "cycle":
            url = runner.cycle()
            print(f"result: {url or 'no PR'}")
        elif args.command == "task":
            url = runner.task(args.issue, force=args.force, base=args.base)
            print(f"result: {url or 'no PR'}")
        elif args.command == "research":
            url = runner.research(args.question)
            print(f"result: {url or 'no PR'}")
        elif args.command == "prompt":
            url = runner.prompt(args.instructions)
            print(f"result: {url or 'no PR'}")
        elif args.command == "worktree":
            outcome = runner.worktree(
                args.instructions,
                issue=args.issue,
                force=args.force,
                detach=args.detach,
                job_id=args.job_id,
                research=args.research,
                notify=args.notify,
                base=args.base,
            )
            _print_outcome(outcome)
        elif args.command == "dispatch":
            outcome = runner.dispatch(
                args.instructions,
                route=args.route,
                title=args.title,
                research=args.research,
                detach=args.detach,
                issue=args.issue,
                force=args.force,
                notify=args.notify,
                base=args.base,
            )
            _print_outcome(outcome)
        elif args.command == "merge":
            outcome = runner.merge(
                args.target,
                base=args.base,
                squash=args.squash,
                wait=not args.no_wait,
                timeout_minutes=args.merge_timeout_minutes,
                poll_seconds=args.poll_seconds,
            )
            print(f"result: merged PR #{outcome.pr_number} {outcome.url}")
            if outcome.merge_commit:
                print(f"commit: {outcome.merge_commit}")
            if outcome.branch:
                print(f"branch: {outcome.branch}")
        elif args.command == "job":
            data = runner.job_status(args.job_id)
            if args.as_json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print(f"job: {data.get('job_id', args.job_id)}")
                print(f"status: {data.get('status', 'unknown')}")
                if data.get("phase"):
                    print(f"phase: {data['phase']} ({phase_label(data['phase'])})")
                if data.get("elapsed_seconds") is not None:
                    print(f"elapsed: {format_elapsed(data.get('elapsed_seconds'))}")
                if data.get("last_action"):
                    print(f"last action: {data['last_action']}")
                if data.get("notify"):
                    print(f"notify: {data['notify']}")
                if data.get("url"):
                    print(f"result: {data['url']}")
                if data.get("message"):
                    print(f"message: {data['message']}")
                if data.get("log"):
                    print(f"log: {data['log']}")
                if data.get("run_log"):
                    print(f"run log: {data['run_log']}")
                if data.get("events_file"):
                    print(f"events: {data['events_file']}")
                if data.get("session_id"):
                    print(f"session: {data['session_id']}")
                if data.get("report"):
                    print(f"report: {data['report']}")
        elif args.command == "queue":
            urls = runner.queue()
            print(f"result: {', '.join(urls) if urls else 'none'}")
        elif args.command == "doctor":
            return runner.doctor()
        return 0
    except RunnerError as exc:
        if (
            runner is not None
            and args.command == "worktree"
            and getattr(args, "job_id", None)
        ):
            with contextlib.suppress(Exception):
                runner._mark_job_failed(args.job_id, str(exc))
        print(f"autopilot-local: error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("autopilot-local: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
