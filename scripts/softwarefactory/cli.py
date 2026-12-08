import fcntl
import os
import re
import shutil
import sys
import time
from contextlib import contextmanager
from datetime import datetime

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from . import board, dashboard
from .console import FactoryError, error, info, ko, ok, step
from .containers import cleanup_images
from .gitops import (
    assert_main_ready, branch_exists, git, git_ok, pending_branches, req_id,
)
from .graph import build_graph, recursion_limit
from .settings import (
    BRANCH_PATTERN, CHECKPOINTS_FILE, LOCK_FILE, MAIN_BRANCH, PRODUCT, REPORT_DIR, ROOT, WORKTREE_ROOT,
)

USAGE = """\
Usage: scripts/factory.sh <command> [target] [comment] [options]

Commands:
  check   <requirements/REQ-xxx-....md>   consistency check and classification only
  run     <requirements/REQ-xxx-....md>   check -> implement -> test -> human validation -> merge
                                          -> regression
  update  <requirements/REQ-xxx-....md>   same chain for a merged requirement edited in place
                                          (its uncommitted change is the new version)
  test    <REQ-xxx-kebab-title>           test -> human validation -> merge -> regression
                                          for an existing branch
  approve <branch>                        a human approves the tested branch: merge -> regression
  reject  <branch> "<comment>"            a human rejects it: the implementer fixes it from the
                                          comment, then test -> human validation again
  regress                                 retest every merged requirement on master
  watch                                   poll for new/updated REQ-* branches and test them
                                          (a tested branch then waits for approve or reject)
  dashboard [stop]                        start (or stop) the dashboard of the product: a board
                                          of its requirements on http://localhost:8085, where a
                                          tested branch can be approved or rejected too

The product repository is the git repository the command is started from (a fresh git init is
enough). Requirement paths are relative to it. Runtime state: ~/.local/state/softwarefactory/.

Options:
  --max-attempts N       test attempts per branch, 1 = no automatic fix (default 3)
  --interval SECONDS     polling interval for "watch" (default 30)
  --permission-mode M    Claude Code permission mode for the agents (default auto)
  --port N               port of the dashboard on localhost (default 8085)

The pipelines of a product run one at a time: a command waits for the one running to end.
Do not run "run" and "watch" at the same time: both would test the same branch.

Exit codes: 0 done, 1 pipeline stopped, 2 usage or environment error,
            3 waiting for human validation (then run "approve" or "reject")."""

OPTIONS = {"--max-attempts": "max_attempts", "--interval": "interval", "--permission-mode": "permission_mode",
           "--port": "port"}
DONE, FAILED, WAITING = "done", "failed", "waiting"
EXIT_WAITING = 3


class UsageError(Exception):
    pass


def parse_args(args: list[str]) -> dict:
    parsed = {"command": "", "target": "", "comment": "", "max_attempts": "3", "interval": "30",
              "permission_mode": "auto", "port": str(dashboard.DEFAULT_PORT)}
    while args:
        arg = args.pop(0)
        if arg in ("-h", "--help"):
            print(USAGE)
            sys.exit(0)
        if arg in OPTIONS:
            if not args:
                raise UsageError
            parsed[OPTIONS[arg]] = args.pop(0)
        elif arg.startswith("-"):
            raise UsageError
        elif not parsed["command"]:
            parsed["command"] = arg
        elif not parsed["target"]:
            parsed["target"] = arg
        elif not parsed["comment"]:
            parsed["comment"] = arg
        else:
            raise UsageError
    for name, option in (("max_attempts", "--max-attempts"), ("interval", "--interval"), ("port", "--port")):
        if not parsed[name].isdigit() or int(parsed[name]) < 1:
            raise FactoryError(f"{option} must be a positive integer.")
        parsed[name] = int(parsed[name])
    if parsed["port"] > 65535:
        raise FactoryError("--port must be at most 65535.")
    return parsed


def check_environment() -> None:
    if not shutil.which("git"):
        raise FactoryError("git is not installed.")
    if not shutil.which("claude"):
        raise FactoryError("claude (Claude Code CLI) is not on the PATH.")
    if not git_ok("rev-parse", "--git-dir"):
        raise FactoryError(f"{PRODUCT} is not a git repository. Run git init first.")
    if PRODUCT == ROOT:
        raise FactoryError("This is the factory's own repository: run the factory from a product repository.")
    if not git_ok("rev-parse", "--verify", "--quiet", "HEAD"):
        # A repository fresh from git init: the pipeline needs a master to branch from and merge into.
        git("symbolic-ref", "HEAD", f"refs/heads/{MAIN_BRANCH}")
        if not git_ok("commit", "-q", "--allow-empty", "-m", "Initial commit"):
            raise FactoryError(f"Cannot create the initial commit of {PRODUCT}.")
        info(f"Initial empty commit created on {MAIN_BRANCH}.")
    if not branch_exists(MAIN_BRANCH):
        raise FactoryError(f"Branch '{MAIN_BRANCH}' does not exist in {PRODUCT}.")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    WORKTREE_ROOT.mkdir(parents=True, exist_ok=True)


def initial_state(opts: dict) -> dict:
    """Validates the command and its target, and returns the state the graph starts from."""
    command, target = opts["command"], opts["target"]
    if opts["comment"] and command != "reject":
        raise UsageError
    state = {"command": command, "target": target, "max_attempts": opts["max_attempts"],
             "permission_mode": opts["permission_mode"]}

    if command == "check":
        if not target:
            raise UsageError
    elif command == "run":
        if not target:
            raise UsageError
        if not (PRODUCT / target).is_file():
            raise FactoryError(f"File not found in {PRODUCT}: {target}")
    elif command == "update":
        if not target:
            raise UsageError
        target = target.removeprefix("./")
        if not (target.startswith("requirements/REQ-") and target.endswith(".md")
                and (PRODUCT / target).is_file()):
            raise FactoryError("Usage: factory.sh update <requirements/REQ-xxx-....md>")
        if not git_ok("cat-file", "-e", f"{MAIN_BRANCH}:{target}"):
            raise FactoryError(f"{target} is not on {MAIN_BRANCH}: only a merged requirement can be updated.")
        if git_ok("diff", "--quiet", MAIN_BRANCH, "--", target):
            raise FactoryError(f"{target} has no change compared with {MAIN_BRANCH}: edit it first.")
        assert_main_ready(target)
        state["target"] = target
    elif command == "test":
        if not BRANCH_PATTERN.match(target):
            raise FactoryError("Usage: factory.sh test <REQ-xxx-kebab-title>")
        state.update(branch=target, attempt=1, stale=0)
    elif command in ("approve", "reject"):
        if not target or (command == "reject" and not opts["comment"].strip()):
            raise UsageError
        state["branch"] = target
    elif command not in ("regress", "watch"):
        raise UsageError
    return state


def thread_config(thread_id: str, max_attempts: int = 1) -> dict:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": recursion_limit(max_attempts)}


def is_waiting(app, config: dict) -> bool:
    return any(task.interrupts for task in app.get_state(config).tasks)


def threads_by_branch(app, saver) -> dict[str, str]:
    """The pipelines kept by the checkpointer (running, or waiting for a human), by branch. A thread
    is deleted as soon as its pipeline ends."""
    thread_ids = {checkpoint.config["configurable"]["thread_id"] for checkpoint in saver.list(None)}
    threads = {}
    for thread_id in sorted(thread_ids):
        branch = app.get_state(thread_config(thread_id)).values.get("branch")
        if branch:
            threads[branch] = thread_id
    return threads


def invoke(app, saver, graph_input, config: dict, rid: str | None) -> str:
    """Runs or resumes the pipeline of the requirement rid (None for regress). Its thread is deleted
    as soon as it ends, so its outcome is read from the values the run returns."""
    if rid:
        board.begin(rid)
    result = FAILED
    try:
        values = app.invoke(graph_input, config)
        if is_waiting(app, config):
            result = WAITING
        elif not values.get("failed"):
            result = DONE
    finally:
        if result != WAITING:
            saver.delete_thread(config["configurable"]["thread_id"])
        board.end(result)
    return result


@contextmanager
def pipeline_lock():
    """One pipeline at a time in a product: they all work in its main checkout, and a decision taken on
    the dashboard may resume one while another runs."""
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            info("Another pipeline of this product is running: waiting for it to end...")
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def start(app, saver, state: dict) -> str:
    branch = state.get("branch")
    with pipeline_lock():
        if branch and branch in threads_by_branch(app, saver):
            raise FactoryError(f"A pipeline is already in progress or waiting for human validation on {branch}.")
        config = thread_config(f"{state['command']}-{datetime.now():%Y%m%d-%H%M%S-%f}", state["max_attempts"])
        subject = branch or state["target"]
        return invoke(app, saver, state, config, req_id(subject) if subject else None)


def decide(app, saver, opts: dict) -> str:
    """Resumes the pipeline that waits for a human validation of the branch."""
    branch = opts["target"]
    with pipeline_lock():
        thread_id = threads_by_branch(app, saver).get(branch)
        if not thread_id or not is_waiting(app, thread_config(thread_id)):
            raise FactoryError(f"No pipeline is waiting for human validation of {branch}.")
        max_attempts = app.get_state(thread_config(thread_id)).values["max_attempts"]
        answer = {"decision": opts["command"], "comment": opts["comment"]}
        return invoke(app, saver, Command(resume=answer), thread_config(thread_id, max_attempts), req_id(branch))


def watch(app, saver, opts: dict) -> None:
    print(f"Watching REQ-* branches every {opts['interval']}s (Ctrl+C to stop)...", flush=True)
    while True:
        busy = threads_by_branch(app, saver)
        for branch in pending_branches():
            if branch in busy:
                continue
            start(app, saver, {"command": "test", "target": branch, "branch": branch, "attempt": 1, "stale": 0,
                               "max_attempts": opts["max_attempts"], "permission_mode": opts["permission_mode"]})
            cleanup_images()
        time.sleep(opts["interval"])


def run_dashboard(opts: dict) -> None:
    if opts["target"] not in ("", "stop") or opts["comment"]:
        raise UsageError
    if opts["target"] == "stop":
        dashboard.stop(opts["port"])
    elif PRODUCT == ROOT:
        raise FactoryError("This is the factory's own repository: start the dashboard from a product repository.")
    else:
        dashboard.start(opts["port"])


def main(argv: list[str]) -> int:
    os.chdir(ROOT)
    try:
        opts = parse_args(list(argv))
        info(f"Product repository: {PRODUCT}")
        if opts["command"] == "dashboard":
            run_dashboard(opts)
            return 0
        if opts["command"] == "decisions":
            # not for a human: started with each dashboard container, see dashboard.serve_decisions
            if not re.fullmatch(r"[0-9a-f]{12,64}", opts["target"]) or opts["comment"]:
                raise UsageError
            dashboard.serve_decisions(opts["target"])
            return 0
        check_environment()
        state = initial_state(opts)
        with SqliteSaver.from_conn_string(str(CHECKPOINTS_FILE)) as saver:
            app = build_graph(saver)
            if opts["command"] == "watch":
                watch(app, saver, opts)
            elif opts["command"] in ("approve", "reject"):
                result = decide(app, saver, opts)
            else:
                result = start(app, saver, state)
    except UsageError:
        print(USAGE, file=sys.stderr)
        return 2
    except FactoryError as exc:
        error(str(exc))
        return 2
    except KeyboardInterrupt:
        return 130

    step("Cleanup of the factory's container images")
    cleanup_images()
    if result == DONE:
        ok("Done.")
        return 0
    if result == WAITING:
        ok("Waiting for human validation: scripts/factory.sh approve <branch>, or reject <branch> \"<comment>\".")
        return EXIT_WAITING
    ko("Pipeline stopped.")
    return 1
