import os
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from . import board, dashboard, github
from .agents import run_agent
from .console import FactoryError, error, info, ko, ok
from .gitops import (
    assert_main_ready, branch_exists, git, git_ok, git_out, ignore_factory_dir, pending_branches, req_id,
    requirement_file, unmerged_branches,
)
from .graph import build_graph, recursion_limit
from .locks import main_lock, requirement_lock
from .settings import (
    BRANCH_PATTERN, CHECKPOINTS_FILE, MAIN_BRANCH, PRODUCT, REPORT_DIR, ROOT, WORKTREE_ROOT,
)

USAGE = """\
Usage: scripts/factory.sh <command> [target] [comment] [options]

Commands:
  check   <requirements/REQ-xxx-....md>   consistency check and classification only
  run     <requirements/REQ-xxx-....md>   check -> implement -> test -> human validation -> merge
                                          -> regression
  update  <requirements/REQ-xxx-....md>   same chain for a merged requirement edited in place
                                          (its uncommitted change is the new version)
  start   <issue>                         on GitHub: the req-writer writes the requirement of the issue
                                          (a new one, or an update of the merged one), then "run" or
                                          "update"; or "test" to take up the unmerged branch of the issue
  new     "<need>"                        on GitHub: the issue-editor writes an issue from the need, unless
                                          it contradicts an open issue or a merged requirement, and the
                                          issue is created, labeled factory; nothing starts
  edit    <issue> "<comment>"             on GitHub: the issue-editor rewrites from the comment an issue
                                          not started yet, or a closed one whose requirement is merged,
                                          reopened then to update it; nothing starts
  test    <REQ-xxx-kebab-title>           test -> human validation -> merge -> regression
                                          for an existing branch
  approve <branch | issue>                a human approves the tested branch: merge -> regression
  reject  <branch | issue> "<comment>"    a human rejects it: the implementer fixes it from the
                                          comment, then test -> human validation again
  revise  <branch | issue>                a human revised its requirement, written in place in the
                                          main checkout: check -> the implementer brings the branch
                                          in line -> test -> human validation again
  sync                                    on GitHub: end the pipelines whose pull request was merged
                                          (then regression) or closed there, and give the open issues
                                          to the dashboard
  regress                                 retest every merged requirement on master
  watch                                   poll for new/updated REQ-* branches and test them
                                          (a tested branch then waits for approve or reject)
  dashboard [stop]                        start (or stop) the dashboard of the product: a board
                                          of its requirements on http://localhost:8085, where a
                                          tested branch can be approved or rejected too

The product repository is the git repository the command is started from (a fresh git init is
enough). Requirement paths are relative to it. Runtime state: ~/.local/state/softwarefactory/.

When its origin is on github.com, "run" and "update" need the issue of the requirement (--issue: issue 12
is REQ-012), and the tested branch waits for its validation as a pull request, merged by "approve".

Options:
  --issue N              on GitHub, the open issue labeled "factory" of the requirement, which the
                         pull request closes (issue 12 is REQ-012)
  --max-attempts N       test attempts per branch, 1 = no automatic fix (default 3)
  --interval SECONDS     polling interval for "watch" (default 30)
  --permission-mode M    Claude Code permission mode for the agents (default auto)
  --port N               port of the dashboard on localhost (default 8085)

The pipelines of a product run at the same time, each one in the worktree of its requirement, on its
branch: .factory/worktree/<branch> in the product, ignored by git. They take turns for the consistency
checks and the merges only, and a requirement has one pipeline at a time.
Do not run "run" and "watch" at the same time: both would test the same branch.

Exit codes: 0 done, 1 pipeline stopped, or revision refused by the check (the branch still waits as it
            was), 2 usage or environment error, 3 waiting for human validation (then run "approve",
            "reject" or "revise")."""

OPTIONS = {"--max-attempts": "max_attempts", "--interval": "interval", "--permission-mode": "permission_mode",
           "--port": "port", "--issue": "issue"}
# REFUSED: still waiting for a human, after GitHub could not publish or merge the branch
# UNREVISED: still waiting for a human, as it was, after the check refused a revised requirement
DONE, FAILED, WAITING, REFUSED, UNREVISED = "done", "failed", "waiting", "refused", "unrevised"
EXIT_WAITING = 3


class UsageError(Exception):
    pass


def parse_args(args: list[str]) -> dict:
    parsed = {"command": "", "target": "", "comment": "", "max_attempts": "3", "interval": "30",
              "permission_mode": "auto", "port": str(dashboard.DEFAULT_PORT), "issue": ""}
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
    if parsed["issue"]:
        parsed["issue"] = issue_number(parsed["issue"])
        if not parsed["issue"]:
            raise FactoryError("--issue must be the number of an issue.")
    return parsed


def issue_number(text: str) -> int | None:
    """12 for "12" or "#12"."""
    match = re.fullmatch(r"#?([1-9][0-9]*)", text)
    return int(match.group(1)) if match else None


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
    ignore_factory_dir()
    WORKTREE_ROOT.mkdir(parents=True, exist_ok=True)


def initial_state(opts: dict) -> dict:
    """Validates the command and its target, and returns the state the graph starts from."""
    command, target = opts["command"], opts["target"]
    if opts["comment"] and command not in ("reject", "edit"):
        raise UsageError
    state = {"command": command, "target": target, "max_attempts": opts["max_attempts"],
             "permission_mode": opts["permission_mode"]}

    if command == "check":
        if not target:
            raise UsageError
    elif command == "run":
        if not target:
            raise UsageError
        target = target.removeprefix("./")
        if not (PRODUCT / target).is_file():
            raise FactoryError(f"File not found in {PRODUCT}: {target}")
        # the name of the file is the name of the branch of the requirement
        branch = Path(target).stem
        if not (target.startswith("requirements/") and target.endswith(".md") and BRANCH_PATTERN.match(branch)):
            raise FactoryError(f"{target}: a requirement is requirements/<REQ-xxx>-<short-kebab-title>.md.")
        if branch_exists(branch):
            raise FactoryError(f"Branch {branch} already exists: factory.sh test {branch} takes it up.")
        state["target"] = target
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
        assert_main_ready()
        state["target"] = target
    elif command == "test":
        if not BRANCH_PATTERN.match(target):
            raise FactoryError("Usage: factory.sh test <REQ-xxx-kebab-title>")
        state.update(branch=target, attempt=1, stale=0)
    elif command in ("approve", "reject", "revise"):
        if not target or (command == "reject" and not opts["comment"].strip()):
            raise UsageError
        state["branch"] = target
    elif command == "start":
        # the state of its pipeline is known once the requirement is written: see prepare_start
        if not issue_number(target):
            raise UsageError
    elif command == "edit":
        if not issue_number(target) or not opts["comment"].strip():
            raise UsageError
    elif command == "new":
        if not target.strip():
            raise UsageError
    elif command not in ("regress", "watch", "sync") or (command == "sync" and target):
        raise UsageError

    if command in ("run", "update", "test"):
        check_issue(state, opts["issue"])
    elif opts["issue"]:
        raise UsageError
    return state


def check_issue(state: dict, issue: int | str) -> None:
    """On GitHub, every requirement comes from an issue. "test" takes up a branch that may have none."""
    if not github.repo():
        if issue:
            raise FactoryError("--issue: the origin of the product is not on GitHub.")
        return
    if not issue:
        if state["command"] != "test":
            raise FactoryError("The origin of the product is on GitHub: give the issue that asks for it, --issue N.")
        return
    expected = github.issue_requirement(issue)
    if state["command"] in ("run", "update") and req_id(state["target"]) != expected:
        raise FactoryError(f"The requirement of issue #{issue} is {expected}, not {req_id(state['target'])}.")
    github.check_issue(issue)
    state["issue"] = issue


def prepare_start(opts: dict) -> dict:
    """factory.sh start <issue>, as /sf:requirement start does: the state of the pipeline that takes up the
    unmerged branch of the requirement of the issue, or that runs the chain on its requirement once written."""
    number = issue_number(opts["target"])
    if not github.repo():
        raise FactoryError("The origin of the product is not on GitHub, where its issues are.")
    view = github.issue(number)
    github.check_issue(number, view)
    rid = github.issue_requirement(number)
    state = {"max_attempts": opts["max_attempts"], "permission_mode": opts["permission_mode"]}
    branch = next((name for name in unmerged_branches()
                   if BRANCH_PATTERN.match(name) and name.startswith(f"{rid}-")), None)
    if branch:
        info(f"{branch} is the unmerged branch of issue #{number}: taking up its pipeline.")
        state.update(command="test", target=branch, branch=branch, attempt=1, stale=0)
    else:
        with requirement_lock(rid, wait=False) as locked:
            if not locked:
                raise FactoryError(f"A pipeline runs on {rid} already.")
            # the main checkout is used in turn: no other pipeline writes or drops a requirement in it meanwhile
            with main_lock():
                assert_main_ready()
                github.sync_master()
                command, file = write_requirement(number, view, rid, opts["permission_mode"])
        state.update(command=command, target=file)
    check_issue(state, number)
    return state


def edit_issue(opts: dict) -> None:
    """factory.sh edit <issue> "<comment>": the issue-editor rewrites an issue no pipeline was started on from
    the comment, and the issue is updated on GitHub. A closed issue whose requirement is merged is reopened: it
    asks for an update of it. Nothing starts: "start" takes the new text."""
    number, comment = issue_number(opts["target"]), opts["comment"].strip()
    if not github.repo():
        raise FactoryError("The origin of the product is not on GitHub, where its issues are.")
    view = github.issue(number)
    rid = github.issue_requirement(number)
    closed = view["state"] != "OPEN"
    # check_issue refuses a closed issue: it is checked as open, then whether its requirement is merged
    github.check_issue(number, {**view, "state": "OPEN"})
    if closed and not any(Path(path).name.startswith(f"{rid}-") for path, _ in merged_requirements()):
        raise FactoryError(f"Issue #{number} is closed and its requirement is not merged: it was dropped. "
                           f"Write the need again in a new issue.")
    branch = next((name for name in unmerged_branches()
                   if BRANCH_PATTERN.match(name) and name.startswith(f"{rid}-")), None)
    if branch:
        raise FactoryError(f"Issue #{number} is started already, on {branch}: send your remarks on its pull "
                           f"request, or change its requirement with /sf:requirement edit {number}.")
    with requirement_lock(rid, wait=False) as locked:
        if not locked:
            raise FactoryError(f"A pipeline runs on {rid}: change the issue once it is over.")
        prompt = (f"Mode: comment.\n\nIssue #{number}\nTitle: {view['title']}\n\nBody:\n{view['body']}\n\n"
                  f"Comment of the user, the change to apply:\n{comment}")
        result = run_agent("issue-editor", prompt, PRODUCT, f"edit-{rid}", opts["permission_mode"])
        if result.verdict == "NOCHANGE":
            raise FactoryError(f"Your comment changes nothing that issue #{number} does not say already.")
        title, body = edited_issue(Path(result.report).read_text(encoding="utf-8"))
        if result.verdict != "DONE" or not title or body is None:
            raise FactoryError(f"The issue-editor did not rewrite issue #{number} ({result.verdict}). "
                               f"See {result.report}")
        github.edit_issue(number, title, body)
        if closed:
            github.reopen_issue(number)
        # the dashboard shows the new text at once, without waiting for its next sync
        board.record_issues(github.open_issues())
    ok(f"Issue #{number} rewritten{' and reopened: start it to update ' + rid if closed else ''}: {title}")
    print(body, flush=True)


def create_issue(opts: dict) -> None:
    """factory.sh new "<need>": the issue-editor writes an issue from the need, unless it contradicts an open
    issue or a merged requirement, and the issue is created on GitHub, labeled factory. Nothing starts."""
    need = opts["target"].strip()
    if not github.repo():
        raise FactoryError("The origin of the product is not on GitHub, where its issues are.")
    issues = github.open_issues()
    listed = "\n\n".join(f"#{issue['number']} {issue['title']}\n{issue['body'].strip()}" for issue in issues)
    merged = "\n\n".join(f"{path}\n{text.strip()}" for path, text in merged_requirements())
    prompt = (f"Mode: new issue.\n\nNeed of the user:\n{need}\n\n"
              f"Open issues:\n{listed or '(none)'}\n\nMerged requirements:\n{merged or '(none)'}")
    result = run_agent("issue-editor", prompt, PRODUCT, "new-issue", opts["permission_mode"])
    answer = Path(result.report).read_text(encoding="utf-8")
    if result.verdict == "CONFLICT":
        reason = answer.rsplit("VERDICT:", 1)[0].strip().splitlines()
        raise FactoryError(f"The need contradicts what is asked already: {' '.join(reason[-3:]) or '(no detail)'}")
    title, body = edited_issue(answer)
    if result.verdict != "DONE" or not title or body is None:
        raise FactoryError(f"The issue-editor did not write the issue ({result.verdict}). See {result.report}")
    number, url = github.create_issue(title, body)
    # the dashboard shows it at once, without waiting for its next sync
    board.record_issues(github.open_issues())
    ok(f"Issue #{number} created: {title}\n{url}")
    print(body, flush=True)


def merged_requirements() -> list[tuple[str, str]]:
    """The requirements merged on GitHub: origin/master, none if the repository is empty."""
    git_ok("fetch", "--quiet", "origin")
    listing = git_out("ls-tree", "--name-only", f"origin/{MAIN_BRANCH}", "requirements/")
    paths = [path for path in listing.splitlines() if path.endswith(".md") and "/REQ-" in path]
    return [(path, git_out("show", f"origin/{MAIN_BRANCH}:{path}")) for path in paths]


def edited_issue(answer: str) -> tuple[str, str | None]:
    """The title and the body the issue-editor answered with."""
    titles = re.findall(r"^TITLE:[ \t]*(.+?)[ \t]*$", answer, re.MULTILINE)
    bodies = re.findall(r"^BODY:[ \t]*\n(.*?)\n?^END-BODY[ \t]*$", answer, re.MULTILINE | re.DOTALL)
    return (titles[-1] if titles else ""), (bodies[-1].strip() if bodies else None)


def changed_files() -> set[str]:
    """The files changed in the main checkout, untracked ones included, as git status lists them."""
    return {line[3:] for line in git_out("status", "--porcelain", "--untracked-files=all").splitlines() if line}


def write_requirement(number: int, view: dict, rid: str, permission_mode: str) -> tuple[str, str]:
    """Has the req-writer write the requirement of the issue in the main checkout, from the issue as it is now:
    a new one, or an update of the merged one. Returns the command that runs the chain on it, and its file."""
    merged = requirement_file(MAIN_BRANCH, rid)
    own = re.compile(rf"^requirements/{rid}-[^/]+\.md$")
    # a draft left by a former start, which a consistency check refused: written again from the issue
    for path in sorted(path for path in changed_files() if own.match(path)):
        if path == merged:
            git("checkout", MAIN_BRANCH, "--", path)
        else:
            (PRODUCT / path).unlink(missing_ok=True)
        info(f"{path}: a former draft, written again from the issue.")
    before = changed_files()
    issue_text = f"Issue #{number}\nTitle: {view['title']}\n\nBody:\n{view['body']}"
    if merged:
        prompt = f"Mode: update. Merged requirement: {merged}. Bring it in line with the issue below.\n\n{issue_text}"
    else:
        prompt = f"Mode: new requirement. ID: {rid}.\n\n{issue_text}"
    result = run_agent("req-writer", prompt, PRODUCT, f"write-{rid}", permission_mode)
    written = sorted(changed_files() - before)
    if merged and (result.verdict == "NOCHANGE" or not written):
        raise FactoryError(f"Issue #{number} asks for nothing that its requirement {merged} does not say already.")
    if result.verdict != "DONE":
        raise FactoryError(f"The req-writer did not write the requirement of issue #{number} "
                           f"({result.verdict}). See {result.report}")
    files = [path for path in written if own.match(path)]
    if len(files) != 1 or len(written) != 1 or (merged and files != [merged]):
        raise FactoryError(f"The req-writer was to write the requirement of issue #{number} alone, and it changed: "
                           f"{', '.join(written) or 'nothing'}. Inspect them before going on. See {result.report}")
    if not merged and not BRANCH_PATTERN.match(Path(files[0]).stem):
        raise FactoryError(f"{files[0]}: a requirement is requirements/{rid}-<short-kebab-title>.md.")
    ok(f"{files[0]} written from issue #{number}.")
    return ("update" if merged else "run"), files[0]


def thread_config(thread_id: str, max_attempts: int = 1) -> dict:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": recursion_limit(max_attempts)}


def is_waiting(app, config: dict) -> bool:
    return any(task.interrupts for task in app.get_state(config).tasks)


def threads(app, saver) -> dict[str, dict]:
    """The values of the pipelines kept by the checkpointer (running, or waiting for a human), by thread. A
    thread is deleted as soon as its pipeline ends."""
    thread_ids = {checkpoint.config["configurable"]["thread_id"] for checkpoint in saver.list(None)}
    return {thread_id: values_of(app, thread_id) for thread_id in sorted(thread_ids)}


def threads_by_branch(app, saver) -> dict[str, str]:
    return {values["branch"]: thread_id for thread_id, values in threads(app, saver).items() if values.get("branch")}


def requirement_of(values: dict) -> str | None:
    """The requirement a pipeline runs on, None for a regression alone."""
    subject = values.get("branch") or values.get("target")
    match = re.match(r"REQ-[0-9]{3,}", Path(subject).name) if subject else None
    return match.group(0) if match else None


def invoke(app, saver, graph_input, config: dict, rid: str | None) -> str:
    """Runs or resumes the pipeline of the requirement rid (None for regress). Its thread is deleted
    as soon as it ends, so its outcome is read from the values the run returns."""
    if rid:
        board.begin(rid)
    result = FAILED
    try:
        values = app.invoke(graph_input, config)
        if is_waiting(app, config):
            result = REFUSED if values.get("refused") else UNREVISED if values.get("unrevised") else WAITING
        elif not values.get("failed"):
            result = DONE
    finally:
        if result not in (WAITING, REFUSED, UNREVISED):
            saver.delete_thread(config["configurable"]["thread_id"])
        board.end(WAITING if result in (REFUSED, UNREVISED) else result)
    return result


def waiting_threads(app, saver) -> dict[str, str]:
    """The pipelines waiting for a human, by branch."""
    return {branch: thread_id for branch, thread_id in threads_by_branch(app, saver).items()
            if is_waiting(app, thread_config(thread_id))}


def values_of(app, thread_id: str) -> dict:
    return app.get_state(thread_config(thread_id)).values


def start(app, saver, state: dict) -> str:
    branch, issue = state.get("branch"), state.get("issue")
    rid = requirement_of(state)
    with requirement_lock(rid or "regress"):
        waiting = waiting_threads(app, saver)
        if branch in waiting:
            raise FactoryError(f"A pipeline is already waiting for human validation on {branch}.")
        for other, thread_id in waiting.items():
            if issue and values_of(app, thread_id).get("issue") == issue:
                raise FactoryError(f"Issue #{issue} already waits for human validation, on {other}.")
        for thread_id, values in threads(app, saver).items():
            # nothing else runs on the requirement while its lock is held: that pipeline was killed
            if requirement_of(values) == rid and thread_id not in waiting.values():
                saver.delete_thread(thread_id)
        if github.repo() and state["command"] != "check":
            with main_lock():
                github.sync_master()
        config = thread_config(f"{state['command']}-{datetime.now():%Y%m%d-%H%M%S-%f}", state["max_attempts"])
        return invoke(app, saver, state, config, rid)


def waiting_for(app, saver, target: str, issue: int | None) -> tuple[str, str] | None:
    """The branch and the thread of the pipeline waiting for a human validation of the branch target, or of
    the branch of the issue."""
    for branch, thread_id in waiting_threads(app, saver).items():
        if branch == target or (issue and values_of(app, thread_id).get("issue") == issue):
            return branch, thread_id
    return None


def decide(app, saver, opts: dict) -> str:
    """Resumes the pipeline that waits for a human validation of the branch, or of the branch of the issue."""
    target, issue = opts["target"], issue_number(opts["target"])
    found = waiting_for(app, saver, target, issue)
    if found:
        with requirement_lock(req_id(found[0])):
            # another decision may have resumed it while this one waited for the lock
            found = waiting_for(app, saver, target, issue)
            if found:
                branch, thread_id = found
                if opts["command"] == "revise":
                    check_revision(branch)
                return resume(app, saver, branch, thread_id, opts["command"], opts["comment"])
    raise FactoryError(f"No pipeline is waiting for human validation of {f'issue #{issue}' if issue else target}.")


def check_revision(branch: str) -> None:
    """The new version of the requirement of the branch is in the main checkout, which is ready for it."""
    file = requirement_file(branch, req_id(branch))
    if not file:
        raise FactoryError(f"{branch} has no requirement file.")
    # for an update, the checkout has the version of master as long as nothing was written
    written = git_out("status", "--porcelain", "--untracked-files=all", "--", file) != ""
    unchanged = git_out("hash-object", "--", file) == git_out("rev-parse", f"{branch}:{file}")
    if not (PRODUCT / file).is_file() or not written or unchanged:
        raise FactoryError(f"Write the new version of its requirement in {file} first.")
    assert_main_ready()


def resume(app, saver, branch: str, thread_id: str, decision: str, comment: str = "") -> str:
    config = thread_config(thread_id, values_of(app, thread_id)["max_attempts"])
    return invoke(app, saver, Command(resume={"decision": decision, "comment": comment}), config, req_id(branch))


def sync(app, saver) -> str | None:
    """Records the open issues for the dashboard, then resumes the pipelines whose pull request was merged or
    closed on GitHub; None if there is none. Skips a pipeline that runs: the dashboard calls it again and
    again."""
    if not github.repo():
        raise FactoryError("sync: the origin of the product is not on GitHub.")
    board.record_issues(github.open_issues())
    results = []
    for branch, thread_id in waiting_threads(app, saver).items():
        pr = values_of(app, thread_id).get("pr")
        decision = {"MERGED": "merged", "CLOSED": "closed"}.get(github.pr_state(pr)) if pr else None
        if not decision:
            continue
        with requirement_lock(req_id(branch), wait=False) as locked:
            if locked and is_waiting(app, thread_config(thread_id)):
                results.append(resume(app, saver, branch, thread_id, decision))
    if not results:
        return None
    return next((result for result in (FAILED, REFUSED) if result in results), DONE)


def watch(app, saver, opts: dict) -> None:
    print(f"Watching REQ-* branches every {opts['interval']}s (Ctrl+C to stop)...", flush=True)
    while True:
        busy = threads_by_branch(app, saver)
        for branch in pending_branches():
            if branch in busy:
                continue
            start(app, saver, {"command": "test", "target": branch, "branch": branch, "attempt": 1, "stale": 0,
                               "max_attempts": opts["max_attempts"], "permission_mode": opts["permission_mode"]})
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
        if opts["command"] == "serve-dashboard":
            # not for a human: the dashboard's server, started by "dashboard", see dashboard.start
            if opts["target"] or opts["comment"]:
                raise UsageError
            dashboard.serve(opts["port"])
            return 0
        check_environment()
        state = initial_state(opts)
        with SqliteSaver.from_conn_string(str(CHECKPOINTS_FILE)) as saver:
            app = build_graph(saver)
            if opts["command"] == "watch":
                watch(app, saver, opts)
            elif opts["command"] in ("approve", "reject", "revise"):
                result = decide(app, saver, opts)
            elif opts["command"] == "sync":
                result = sync(app, saver)
                if not result:
                    return 0
            elif opts["command"] == "start":
                result = start(app, saver, prepare_start(opts))
            elif opts["command"] == "edit":
                edit_issue(opts)
                result = DONE
            elif opts["command"] == "new":
                create_issue(opts)
                result = DONE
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

    if result == DONE:
        ok("Done.")
        return 0
    if result == WAITING:
        ok("Waiting for human validation: scripts/factory.sh approve <branch>, or reject <branch> \"<comment>\".")
        return EXIT_WAITING
    if result == REFUSED:
        info("The branch still waits for human validation: once the problem above is solved, approve it again.")
        return 2
    if result == UNREVISED:
        ko("The revised requirement was not taken: it stays in the main checkout, uncommitted, and the branch "
           "still waits for human validation as it was.")
        return 1
    ko("Pipeline stopped.")
    return 1
