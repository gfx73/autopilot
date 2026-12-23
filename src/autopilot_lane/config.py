"""Project configuration, framework location and template rendering.

Two kinds of placeholders exist in the framework templates:

* ``{{UPPER_CASE}}`` — resolved at *sync* time from ``autopilot.config.json``
  plus the framework version (never at agent runtime).
* ``{{lower_case}}`` — resolved by the local runner at *runtime* from the task
  being executed (``repo``, ``branch``, ``date``, ``issue_number``, ...).

``render_template`` replaces configured variables and fails on unknown
UPPER_CASE placeholders, while leaving runtime placeholders untouched.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from .job_events import (
    DEFAULT_HEARTBEAT_SECONDS,
    DEFAULT_NOTIFY_MODE,
    NOTIFY_MODES,
)

CONFIG_FILENAME = "autopilot.config.json"
LOCK_FILENAME = "autopilot.lock.json"
VERSION_FILENAME = "VERSION"
VENDOR_DIRNAME = "autopilot"

DEFAULT_LAYOUT: dict[str, str] = {
    "workflows": ".github/workflows",
    "agents": ".opencode/agents",
    "prompts": "prompts",
    "scripts": "scripts",
    "launchd": "ops/launchd",
    "issue_templates": ".github/ISSUE_TEMPLATE",
}

DEFAULT_TELEGRAM_BOT_REPO = "gfx73/opencode-telegram-bot"
DEFAULT_TELEGRAM_BOT_REF = "v0.31.0-autopilot.3"

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "project": {"name": "", "slug": ""},
    "upstream": {"repo": "", "ref": "main"},
    "launchd": {
        "label_prefix": "",
        "path": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
    },
    "runner": {
        "default_timeout_minutes": 180,
        "queue_interval_seconds": 600,
        "queue_timeout_minutes": 180,
        "cycle_timeout_minutes": 90,
        "cycle_hour": 10,
        "cycle_minute": 0,
    },
    "agent": {
        "default_agent": "autopilot",
        "task_agent": "autopilot-worker",
        "model": "opencode-go/deepseek-v4.1-flash",
        "steps": {
            "autopilot": 120,
            "autopilot-worker": 120,
            "autopilot-researcher": 70,
            "autopilot-engineer": 90,
            "autopilot-reviewer": 45,
        },
    },
    "branches": {"local_prefix": "local/", "cloud_prefix": "repo-assist/"},
    "labels": {
        "approved": "approved",
        "local": "local",
        "wip": "local-wip",
        "research": "research",
        "upstream": "autopilot-upstream",
    },
    "dispatch": {
        "default_route": "local",
        "command": "scripts/autopilot-local",
        "intent_prefix": "/ship",
        "worktree_root": ".autopilot/worktrees",
        "job_root": ".autopilot/jobs",
        "worktree_ttl_hours": 72,
        "auto_issue": True,
        "notify_origin_resume": False,
    },
    "telegram": {
        "projects_root": "~/opencode",
        "locale": "ru",
        "task_limit": 10,
        "scheduled_timeout_minutes": 180,
        "notifications": DEFAULT_NOTIFY_MODE,
        "heartbeat_seconds": DEFAULT_HEARTBEAT_SECONDS,
        "bot_repo": DEFAULT_TELEGRAM_BOT_REPO,
        "bot_ref": DEFAULT_TELEGRAM_BOT_REF,
        "job_catchup_minutes": 60,
        "merge_confirmation": True,
        "merge_timeout_minutes": 25,
        "merge_poll_seconds": 15,
    },
    "opencode": {
        "transport": "auto",
        "url": "",
        "username": "opencode",
        "password_file": "",
        "service_file": "",
    },
    "docs": {
        "read": [
            "AGENTS.md",
            "docs/VISION.md",
            "docs/ROADMAP.md",
            "docs/ARCHITECTURE.md",
            "docs/AUTOPILOT.md",
            "docs/HYPOTHESES.md",
            "docs/JOURNAL.md",
        ]
    },
    "protected_docs": ["docs/VISION.md", "docs/ROADMAP.md"],
    "protected_paths": [],
    "commands": {"test": [], "extra": []},
    "layout": dict(DEFAULT_LAYOUT),
}


class ConfigError(RuntimeError):
    """Configuration or framework layout problem (user-facing)."""


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def config_path(repo: Path) -> Path:
    return repo / CONFIG_FILENAME


def validate_config(cfg: dict[str, Any]) -> None:
    problems: list[str] = []
    project = cfg.get("project") if isinstance(cfg.get("project"), dict) else {}
    name = project.get("name")
    slug = project.get("slug")
    if not isinstance(name, str) or not name.strip():
        problems.append("project.name must be a non-empty string")
    if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug or ""):
        problems.append("project.slug must be a lowercase slug (a-z, 0-9, hyphens)")
    launchd = cfg.get("launchd") if isinstance(cfg.get("launchd"), dict) else {}
    prefix = launchd.get("label_prefix")
    if not isinstance(prefix, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", prefix or ""):
        problems.append("launchd.label_prefix must be a non-empty reverse-DNS style prefix")
    upstream = cfg.get("upstream") if isinstance(cfg.get("upstream"), dict) else {}
    repo = upstream.get("repo")
    if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo or ""):
        problems.append("upstream.repo must look like OWNER/REPO")
    model = (cfg.get("agent") or {}).get("model")
    if not isinstance(model, str) or "/" not in model:
        problems.append("agent.model must use provider/model format")
    agent_cfg = cfg.get("agent") if isinstance(cfg.get("agent"), dict) else {}
    for key, default in (("default_agent", "autopilot"), ("task_agent", "autopilot-worker")):
        value = agent_cfg.get(key, default)
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value or ""):
            problems.append(f"agent.{key} must be a non-empty agent name (letters, digits, . _ -)")
    if (
        isinstance(agent_cfg.get("default_agent", "autopilot"), str)
        and isinstance(agent_cfg.get("task_agent", "autopilot-worker"), str)
        and agent_cfg.get("default_agent", "autopilot") == agent_cfg.get("task_agent", "autopilot-worker")
    ):
        problems.append(
            "agent.task_agent must differ from agent.default_agent "
            "(the interactive chat agent cannot be used for headless task runs)"
        )
    layout = cfg.get("layout") if isinstance(cfg.get("layout"), dict) else {}
    for key in DEFAULT_LAYOUT:
        value = layout.get(key)
        if not isinstance(value, str) or not value.strip() or value.startswith("/") or ".." in value.split("/"):
            problems.append(f"layout.{key} must be a relative path inside the project")
    commands = cfg.get("commands") if isinstance(cfg.get("commands"), dict) else {}
    for key in ("test", "extra"):
        value = commands.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            problems.append(f"commands.{key} must be a list of strings")
    for key in ("protected_docs", "protected_paths"):
        value = cfg.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            problems.append(f"{key} must be a list of strings")
    docs = cfg.get("docs") if isinstance(cfg.get("docs"), dict) else {}
    read = docs.get("read", [])
    if not isinstance(read, list) or not all(isinstance(item, str) for item in read):
        problems.append("docs.read must be a list of paths")
    dispatch = cfg.get("dispatch")
    if dispatch is not None and not isinstance(dispatch, dict):
        problems.append("dispatch must be an object")
    else:
        dispatch = dispatch or {}
        if dispatch.get("default_route", "local") not in ("local", "queue", "cloud"):
            problems.append("dispatch.default_route must be local, queue, or cloud")
        for key in ("command", "intent_prefix"):
            value = dispatch.get(key, "")
            if not isinstance(value, str) or not value.strip():
                problems.append(f"dispatch.{key} must be a non-empty string")
        for key in ("worktree_root", "job_root"):
            value = dispatch.get(key, "")
            if (
                not isinstance(value, str)
                or not value.strip()
                or value.startswith("/")
                or ".." in value.split("/")
            ):
                problems.append(f"dispatch.{key} must be a relative path inside the project")
        ttl = dispatch.get("worktree_ttl_hours", 72)
        if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or ttl < 0:
            problems.append("dispatch.worktree_ttl_hours must be a non-negative number")
        if not isinstance(dispatch.get("auto_issue", True), bool):
            problems.append("dispatch.auto_issue must be true or false")
        if not isinstance(dispatch.get("notify_origin_resume", False), bool):
            problems.append("dispatch.notify_origin_resume must be true or false")
    telegram = cfg.get("telegram")
    if telegram is not None and not isinstance(telegram, dict):
        problems.append("telegram must be an object")
    elif isinstance(telegram, dict):
        notifications = telegram.get("notifications", DEFAULT_NOTIFY_MODE)
        if notifications not in NOTIFY_MODES:
            problems.append(
                "telegram.notifications must be one of " + ", ".join(NOTIFY_MODES)
            )
        value = telegram.get("heartbeat_seconds", DEFAULT_HEARTBEAT_SECONDS)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            problems.append("telegram.heartbeat_seconds must be a positive number")
        bot_repo = telegram.get("bot_repo", DEFAULT_TELEGRAM_BOT_REPO)
        if not isinstance(bot_repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", bot_repo or ""):
            problems.append("telegram.bot_repo must look like OWNER/REPO")
        bot_ref = telegram.get("bot_ref", DEFAULT_TELEGRAM_BOT_REF)
        if not isinstance(bot_ref, str) or not re.fullmatch(r"[A-Za-z0-9._/@+-]+", bot_ref or ""):
            problems.append(
                "telegram.bot_ref must be a non-empty ref without whitespace/control characters "
                "(allowed: letters, digits, . _ / @ + -)"
            )
        projects_root = telegram.get("projects_root", "~/opencode")
        if (
            not isinstance(projects_root, str)
            or not projects_root.strip()
            or any(ord(ch) < 32 or ch == "'" for ch in projects_root)
        ):
            problems.append(
                "telegram.projects_root must be a non-empty path without control characters or single quotes"
            )
        for key, default_value, minimum in (
            ("job_catchup_minutes", 60, 0),
            ("merge_timeout_minutes", 25, 0),
            ("merge_poll_seconds", 15, 0),
        ):
            value = telegram.get(key, default_value)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or value < minimum
            ):
                problems.append(f"telegram.{key} must be a non-negative number")
        if not isinstance(telegram.get("merge_confirmation", True), bool):
            problems.append("telegram.merge_confirmation must be true or false")
    opencode = cfg.get("opencode")
    if opencode is not None and not isinstance(opencode, dict):
        problems.append("opencode must be an object")
    elif isinstance(opencode, dict):
        transport = str(opencode.get("transport", "auto") or "auto").strip().lower()
        if transport not in ("auto", "server", "cli"):
            problems.append("opencode.transport must be auto, server, or cli")
        for key in ("url", "password_file", "service_file"):
            value = opencode.get(key, "")
            if value is not None and not isinstance(value, str):
                problems.append(f"opencode.{key} must be a string")
        username = opencode.get("username", "opencode")
        if not isinstance(username, str) or not username.strip():
            problems.append("opencode.username must be a non-empty string")
    if problems:
        raise ConfigError("invalid " + CONFIG_FILENAME + ": " + "; ".join(problems))


def load_config(repo: Path) -> dict[str, Any]:
    path = config_path(repo)
    if not path.is_file():
        raise ConfigError(f"missing {CONFIG_FILENAME} in {repo}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ConfigError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a JSON object")
    cfg = deep_merge(DEFAULT_CONFIG, raw)
    telegram = cfg.get("telegram")
    if isinstance(telegram, dict):
        # Legacy credential-path keys are accepted from consumer configs but
        # ignored: the Python runner no longer reads Telegram credentials.
        telegram.pop("token_file", None)
        telegram.pop("chat_id_file", None)
    validate_config(cfg)
    return cfg


def load_config_or_default(repo: Path) -> dict[str, Any]:
    """Load the project config if present, otherwise the framework defaults."""

    if config_path(repo).is_file():
        return load_config(repo)
    return copy.deepcopy(DEFAULT_CONFIG)


def is_framework_source(repo: Path) -> bool:
    """True when *repo* is a checkout of the framework repository itself."""

    repo = repo.resolve()
    return (
        (repo / VERSION_FILENAME).is_file()
        and (repo / "src" / "autopilot_lane" / "sync.py").is_file()
        and not (repo / VENDOR_DIRNAME / "src" / "autopilot_lane" / "sync.py").is_file()
    )


def framework_dir(repo: Path) -> Path:
    """Return the framework directory for *repo* (vendored copy or source)."""

    repo = repo.resolve()
    vendored = repo / VENDOR_DIRNAME
    if (vendored / "VERSION").is_file() and (vendored / "src" / "autopilot_lane" / "sync.py").is_file():
        return vendored
    if is_framework_source(repo):
        return repo
    raise ConfigError(
        f"no autopilot framework found in {repo}: expected {VENDOR_DIRNAME}/VERSION "
        "(run `scripts/autopilot update` to vendor it)"
    )


def framework_version(fw: Path) -> str:
    path = fw / VERSION_FILENAME
    if not path.is_file():
        raise ConfigError(f"missing framework version file: {path}")
    return path.read_text(encoding="utf-8").strip() or "0.0.0"


def _steps_var_name(agent_name: str) -> str:
    short = agent_name
    if short.startswith("autopilot-"):
        short = short[len("autopilot-"):]
    elif short == "autopilot":
        short = "orchestrator"
    return "AGENT_STEPS_" + re.sub(r"[^A-Za-z0-9]+", "_", short).upper()


def _command_bullets(cfg: dict[str, Any]) -> str:
    lines: list[str] = []
    commands = cfg.get("commands") or {}
    for cmd in commands.get("test", []) or []:
        lines.append(f"- `{cmd}`")
    for extra in commands.get("extra", []) or []:
        lines.append(f"- {extra}")
    if not lines:
        lines.append("- See `AGENTS.md` for the project's test and validation commands.")
    return "\n".join(lines)


def _protected_paths_rules(cfg: dict[str, Any], effect: str) -> str:
    paths: list[str] = []
    for path in list(cfg.get("protected_docs") or []) + list(cfg.get("protected_paths") or []):
        if path not in paths:
            paths.append(path)
    vendor_glob = f"{VENDOR_DIRNAME}/**"
    if vendor_glob not in paths:
        paths.append(vendor_glob)
    lines: list[str] = []
    for path in paths:
        lines.append("  - action: edit")
        lines.append(f'    resource: "{path}"')
        lines.append(f"    effect: {effect}")
    return "\n".join(lines)


def _protected_paths_deny(cfg: dict[str, Any]) -> str:
    return _protected_paths_rules(cfg, "deny")


def _protected_paths_ask(cfg: dict[str, Any]) -> str:
    return _protected_paths_rules(cfg, "ask")


def template_variables(cfg: dict[str, Any], fw: Path) -> dict[str, str]:
    """Build the UPPER_CASE variables available to framework templates."""

    version = framework_version(fw)
    model = str((cfg.get("agent") or {}).get("model", ""))
    provider, _, model_id = model.partition("/")
    launchd = cfg.get("launchd") or {}
    runner = cfg.get("runner") or {}
    telegram = cfg.get("telegram") or {}
    labels = cfg.get("labels") or {}
    branches = cfg.get("branches") or {}
    dispatch = cfg.get("dispatch") or {}
    docs = (cfg.get("docs") or {}).get("read") or []
    agent_cfg = cfg.get("agent") or {}
    steps = agent_cfg.get("steps") or {}

    variables: dict[str, str] = {
        "DEFAULT_AGENT": str(agent_cfg.get("default_agent", "autopilot")),
        "TASK_AGENT": str(agent_cfg.get("task_agent", "autopilot-worker")),
        "PROJECT_NAME": str((cfg.get("project") or {}).get("name", "")),
        "PROJECT_SLUG": str((cfg.get("project") or {}).get("slug", "")),
        "UPSTREAM_REPO": str((cfg.get("upstream") or {}).get("repo", "")),
        "FRAMEWORK_VERSION": version,
        "LABEL_PREFIX": str(launchd.get("label_prefix", "")),
        "LAUNCHD_PATH": str(launchd.get("path", "")),
        "DEFAULT_TIMEOUT_MINUTES": str(runner.get("default_timeout_minutes", 180)),
        "QUEUE_INTERVAL_SECONDS": str(runner.get("queue_interval_seconds", 600)),
        "QUEUE_TIMEOUT_MINUTES": str(runner.get("queue_timeout_minutes", 180)),
        "CYCLE_TIMEOUT_MINUTES": str(runner.get("cycle_timeout_minutes", 90)),
        "CYCLE_HOUR": str(runner.get("cycle_hour", 10)),
        "CYCLE_MINUTE": str(runner.get("cycle_minute", 0)),
        "MODEL": model,
        "MODEL_PROVIDER": provider,
        "MODEL_ID": model_id,
        "DOCS_READ_LIST": ", ".join(f"`{item}`" for item in docs),
        "TEST_COMMANDS": _command_bullets(cfg),
        "PROTECTED_PATHS_DENY": _protected_paths_deny(cfg),
        "PROTECTED_PATHS_ASK": _protected_paths_ask(cfg),
        "TELEGRAM_PROJECTS_ROOT": str(telegram.get("projects_root", "~/opencode")),
        "TELEGRAM_LOCALE": str(telegram.get("locale", "ru")),
        "TELEGRAM_TASK_LIMIT": str(telegram.get("task_limit", 10)),
        "TELEGRAM_SCHEDULED_TIMEOUT_MINUTES": str(telegram.get("scheduled_timeout_minutes", 180)),
        "TELEGRAM_NOTIFICATIONS": str(telegram.get("notifications", DEFAULT_NOTIFY_MODE)),
        "TELEGRAM_BOT_REPO": str(telegram.get("bot_repo", DEFAULT_TELEGRAM_BOT_REPO)),
        "TELEGRAM_BOT_REF": str(telegram.get("bot_ref", DEFAULT_TELEGRAM_BOT_REF)),
        "TELEGRAM_HEARTBEAT_SECONDS": str(telegram.get("heartbeat_seconds", DEFAULT_HEARTBEAT_SECONDS)),
        "TELEGRAM_JOB_CATCHUP_MINUTES": str(telegram.get("job_catchup_minutes", 60)),
        "TELEGRAM_MERGE_CONFIRMATION": "true" if telegram.get("merge_confirmation", True) else "false",
        "TELEGRAM_MERGE_TIMEOUT_MINUTES": str(telegram.get("merge_timeout_minutes", 25)),
        "TELEGRAM_MERGE_POLL_SECONDS": str(telegram.get("merge_poll_seconds", 15)),
        "UPSTREAM_LABEL": str(labels.get("upstream", "autopilot-upstream")),
        "BRANCH_LOCAL_PREFIX": str(branches.get("local_prefix", "local/")),
        "BRANCH_CLOUD_PREFIX": str(branches.get("cloud_prefix", "repo-assist/")),
        "DISPATCH_COMMAND": str(dispatch.get("command", "scripts/autopilot-local")),
        "DISPATCH_INTENT_PREFIX": str(dispatch.get("intent_prefix", "/ship")),
        "DISPATCH_DEFAULT_ROUTE": str(dispatch.get("default_route", "local")),
        "DISPATCH_WORKTREE_ROOT": str(dispatch.get("worktree_root", ".autopilot/worktrees")),
        "DISPATCH_AUTO_ISSUE": "true" if dispatch.get("auto_issue", True) else "false",
    }
    for agent_name, count in steps.items():
        variables[_steps_var_name(str(agent_name))] = str(count)
    return variables


_PLACEHOLDER_RE = re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}")


def render_template(text: str, variables: dict[str, str]) -> str:
    """Substitute ``{{name}}`` for keys in *variables*.

    Unknown UPPER_CASE placeholders are configuration errors; lower_case
    placeholders are runtime values for the local runner and are left intact
    when not present in *variables*.
    """

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in variables:
            return str(variables[key])
        if key.isupper():
            raise ConfigError(f"unknown template placeholder: {{{{{key}}}}}")
        return match.group(0)

    return _PLACEHOLDER_RE.sub(replace, text)


# Backwards/forwards friendly alias used by the runner.
render_prompt_text = render_template
