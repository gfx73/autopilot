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
import contextlib
import dataclasses
import datetime as _dt
import json
import os
import shutil
import signal
import subprocess
import sys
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

DEFAULT_AGENT = "autopilot"
DEFAULT_MODEL = "opencode-go/deepseek-v4.1-flash"
DEFAULT_TIMEOUT_MINUTES = 180


class RunnerError(RuntimeError):
    """A user-facing runner error (no traceback by default)."""


@dataclasses.dataclass
class RunResult:
    """Metadata written by the agent to ``.autopilot/result.json``."""

    status: str
    title: str | None = None
    summary: str | None = None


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

    def write(self, message: str) -> None:
        line = f"[{utc_now()}] {message}"
        self._fp.write(line + "\n")
        self._fp.flush()
        print(line, flush=True)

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
        self.agent = agent or os.environ.get("AUTOPILOT_AGENT") or str(agent_cfg.get("default_agent") or DEFAULT_AGENT)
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
        self.dry_run = dry_run
        self.autopilot_dir = self.repo / ".autopilot"
        self.log_dir = self.autopilot_dir / "logs"
        self.lock_path = self.autopilot_dir / "lock"
        self.log: RunLog | None = None
        self.branch: str | None = None
        self._start_branch: str | None = None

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

    def _base_env(self) -> dict[str, str]:
        """Environment for child processes.

        OpenCode v2 resolves its project location from ``$PWD`` rather than the
        process cwd, so always pin it to the repository. Also prevent git/gh
        prompts and avoid accidentally using a Console API key instead of the
        local subscription login.
        """

        env = os.environ.copy()
        env["PWD"] = str(self.repo)
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        env.setdefault("GH_PROMPT_DISABLED", "1")
        for key in ("OPENCODE_API_KEY", "OPENCODE_GO_API_KEY", "OPENCODE_ZEN_API_KEY"):
            env.pop(key, None)
        return env

    def _cmd(self, argv: list[str], *, cwd: Path | None = None, check: bool = True,
             env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        try:
            proc = subprocess.run(
                argv,
                cwd=str(cwd or self.repo),
                text=True,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                env=env if env is not None else self._base_env(),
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

    def _gh(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self._cmd([self.gh_bin, *args], check=check)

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

    def create_branch(self, name: str) -> str:
        existing = self._git("rev-parse", "--verify", "--quiet", f"refs/heads/{name}", check=False)
        if existing.returncode == 0:
            name = f"{name}-{stamp()}"
        self._start_branch = self.current_branch()
        self._git("checkout", "-b", name, "origin/main")
        self.branch = name
        return name

    def has_changes(self) -> bool:
        status = self._git("status", "--porcelain").stdout.strip()
        if status:
            return True
        ahead = self._git("rev-list", "--count", "origin/main..HEAD").stdout.strip()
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
        if not self.branch:
            return
        try:
            self._git("checkout", self._start_branch or "main", check=False)
            self._git("branch", "-D", self.branch, check=False)
        finally:
            self.branch = None

    # -- agent result ----------------------------------------------------

    def reset_result(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            (self.autopilot_dir / "result.json").unlink()

    def read_result(self) -> RunResult:
        path = self.autopilot_dir / "result.json"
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
            "--model",
            self.model,
            "--agent",
            self.agent,
            prompt,
        ]

    def run_agent(self, prompt: str, log: RunLog) -> int:
        argv = self.opencode_command(prompt)
        log.write(f"running agent: {argv[0]} run --model {self.model} --agent {self.agent} (prompt {len(prompt)} chars)")
        if self.dry_run:
            log.write("dry-run: not executing OpenCode")
            return 0
        env = self._base_env()
        log_fp = log.path.open("a", encoding="utf-8")
        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(self.repo),
                stdout=log_fp,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                text=True,
                start_new_session=True,
            )
            try:
                code = proc.wait(timeout=self.timeout_minutes * 60)
            except subprocess.TimeoutExpired:
                log.write(f"agent timed out after {self.timeout_minutes} minutes; terminating")
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
                try:
                    code = proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    code = proc.wait()
        finally:
            log_fp.close()
        log.write(f"agent exit code: {code}")
        return code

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
        log.write(f"result status={result.status} title={result.title!r}")

        if not self.has_changes():
            log.write("no repository changes; cleaning up branch and finishing with no PR")
            self.cleanup_branch()
            return None

        commit_message = result.title or default_title
        self.commit_if_needed(commit_message)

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
        self._git("checkout", self._start_branch or "main", check=False)
        self.branch = None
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

    def task(self, issue_number: int, *, force: bool = False) -> str | None:
        with run_lock(self.lock_path, f"task-{issue_number}"):
            log = self._open_log(f"task-{issue_number}")
            claimed = False
            opened_pr = False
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
                body = issue.get("body") or ""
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

                branch = self.create_branch(branch_prefix)
                self._info(f"created branch {branch}")
                template = "local_research.md" if self.research_label in labels else "local_issue.md"
                values = {
                    "issue_number": str(issue_number),
                    "issue_title": title,
                    "issue_body": body,
                    "issue_labels": labels_text,
                    "repo": str(self.repo),
                    "branch": branch,
                    "date": today(),
                }
                if self.research_label in labels:
                    values["question"] = f"{title}\n\n{body}".strip()
                prompt = self.render_prompt(template, **values)
                self.reset_result()
                code = self.run_agent(prompt, log)
                if code != 0:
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
                if claimed and not self.dry_run:
                    with contextlib.suppress(RunnerError):
                        self._gh(
                            "issue", "comment", str(issue_number),
                            "--body", f"🤖 Local autopilot could not complete: {exc}",
                        )
                raise
            finally:
                # Keep local-wip while the draft PR awaits review so the queue
                # does not pick the same issue again. Release it on failure,
                # no-op, or blocked runs.
                if claimed and not self.dry_run and not opened_pr:
                    with contextlib.suppress(RunnerError):
                        self._gh("issue", "edit", str(issue_number), "--remove-label", self.wip_label)
                log.close()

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
        for template in ("local_cycle.md", "local_issue.md", "local_research.md", "local_task.md"):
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
    parser.add_argument("--agent", default=None, help="OpenCode agent (default: AUTOPILOT_AGENT or config agent.default_agent)")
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
    research = sub.add_parser("research", help="run a research question and open a report PR")
    research.add_argument("question")
    prompt = sub.add_parser("prompt", help="run an arbitrary long task prompt")
    prompt.add_argument("instructions")
    sub.add_parser("queue", help="process one approved+local issue, if any")
    sub.add_parser("doctor", help="check local prerequisites")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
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
        if args.command == "cycle":
            url = runner.cycle()
            print(f"result: {url or 'no PR'}")
        elif args.command == "task":
            url = runner.task(args.issue, force=args.force)
            print(f"result: {url or 'no PR'}")
        elif args.command == "research":
            url = runner.research(args.question)
            print(f"result: {url or 'no PR'}")
        elif args.command == "prompt":
            url = runner.prompt(args.instructions)
            print(f"result: {url or 'no PR'}")
        elif args.command == "queue":
            urls = runner.queue()
            print(f"result: {', '.join(urls) if urls else 'none'}")
        elif args.command == "doctor":
            return runner.doctor()
        return 0
    except RunnerError as exc:
        print(f"autopilot-local: error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("autopilot-local: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
