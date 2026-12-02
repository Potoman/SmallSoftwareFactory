import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from .console import FactoryError, error, ko, ok, step
from .containers import cleanup_images
from .gitops import (
    assert_main_ready, assert_nothing_in_progress, branch_exists, git, git_ok, pending_branches, sha_of,
)
from .graph import build_graph, recursion_limit
from .settings import BRANCH_PATTERN, MAIN_BRANCH, REPORT_DIR, ROOT, WORKTREE_ROOT

USAGE = """\
Usage: scripts/factory.sh <command> [target] [options]

Commands:
  check   <requirements/REQ-xxx-....md>   consistency check and classification only
  run     <requirements/REQ-xxx-....md>   check -> implement -> test -> merge -> regression
  update  <requirements/REQ-xxx-....md>   same chain for a merged requirement edited in place
                                          (its uncommitted change is the new version)
  test    <REQ-xxx-kebab-title>           test -> merge -> regression for an existing branch
  regress                                 retest every merged requirement on master
  watch                                   poll for new/updated REQ-* branches and test them
  factory <change-file>                   change the factory itself, update its documentation,
                                          then bring the software in line with the new rules
  doc                                     update the factory documentation only

Options:
  --max-attempts N       test attempts per branch, 1 = no automatic fix (default 3)
  --interval SECONDS     polling interval for "watch" (default 30)
  --permission-mode M    Claude Code permission mode for the agents (default auto)

Do not run "run" and "watch" at the same time: both would test the same branch.

Exit codes: 0 done, 1 pipeline stopped, 2 usage or environment error."""

OPTIONS = {"--max-attempts": "max_attempts", "--interval": "interval", "--permission-mode": "permission_mode"}


class UsageError(Exception):
    pass


def parse_args(args: list[str]) -> dict:
    parsed = {"command": "", "target": "", "max_attempts": "3", "interval": "30", "permission_mode": "auto"}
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
        else:
            raise UsageError
    for name, option in (("max_attempts", "--max-attempts"), ("interval", "--interval")):
        if not parsed[name].isdigit() or int(parsed[name]) < 1:
            raise FactoryError(f"{option} must be a positive integer.")
        parsed[name] = int(parsed[name])
    return parsed


def check_environment() -> None:
    if not shutil.which("git"):
        raise FactoryError("git is not installed.")
    if not shutil.which("claude"):
        raise FactoryError("claude (Claude Code CLI) is not on the PATH.")
    if not branch_exists(MAIN_BRANCH):
        raise FactoryError(f"Branch '{MAIN_BRANCH}' does not exist. Make an initial commit first.")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    WORKTREE_ROOT.mkdir(parents=True, exist_ok=True)


def initial_state(opts: dict) -> dict:
    """Validates the command and its target, and returns the state the graph starts from."""
    command, target = opts["command"], opts["target"]
    state = {"command": command, "target": target, "max_attempts": opts["max_attempts"],
             "permission_mode": opts["permission_mode"]}

    if command == "check":
        if not target:
            raise UsageError
    elif command == "run":
        if not target:
            raise UsageError
        if not Path(target).is_file():
            raise FactoryError(f"File not found: {target}")
    elif command == "update":
        if not target:
            raise UsageError
        target = target.removeprefix("./")
        if not (target.startswith("requirements/REQ-") and target.endswith(".md") and Path(target).is_file()):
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
    elif command == "factory":
        if not target or not Path(target).is_file():
            raise FactoryError("Usage: factory.sh factory <change-file>")
        assert_main_ready()
        assert_nothing_in_progress()
        state["base"] = sha_of(MAIN_BRANCH)
    elif command == "doc":
        assert_main_ready()
        assert_nothing_in_progress()
        doc_branch = f"factory-docs-{datetime.now():%Y%m%d-%H%M%S}"
        git("branch", doc_branch, MAIN_BRANCH)
        state["branch"] = doc_branch
    elif command not in ("regress", "watch"):
        raise UsageError
    return state


def run_graph(app, state: dict) -> bool:
    final = app.invoke(state, {"recursion_limit": recursion_limit(state["max_attempts"])})
    return not final.get("failed")


def watch(app, opts: dict) -> None:
    print(f"Watching REQ-* branches every {opts['interval']}s (Ctrl+C to stop)...", flush=True)
    while True:
        for branch in pending_branches():
            run_graph(app, {"command": "test", "target": branch, "branch": branch, "attempt": 1, "stale": 0,
                            "max_attempts": opts["max_attempts"], "permission_mode": opts["permission_mode"]})
            cleanup_images()
        time.sleep(opts["interval"])


def main(argv: list[str]) -> int:
    os.chdir(ROOT)
    try:
        opts = parse_args(list(argv))
        check_environment()
        state = initial_state(opts)
        app = build_graph()
        if opts["command"] == "watch":
            watch(app, opts)
        success = run_graph(app, state)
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
    if success:
        ok("Done.")
        return 0
    ko("Pipeline stopped.")
    return 1
