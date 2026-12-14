"""The factory pipelines as one LangGraph graph. The command picks the entry node.

Merges are done by the graph's own nodes only (never by an agent):
  1. build the candidate merge commit (master + merge --no-ff branch) in a temp worktree,
  2. test that exact commit,
  3. pause until a human approves or rejects the branch, or revises its requirement (interrupt; the state is
     kept by the checkpointer until `factory.sh approve|reject|revise <branch>`),
  4. git merge --ff-only <candidate>, so master becomes the tested commit
     (refused if master moved in between: the candidate is then rebuilt and retested, and the
     approval still holds as long as the branch did not change).

When the origin of the product is on GitHub (github.py), the tested branch is published as a pull request
before the pause, and step 4 is done by GitHub: the pull request is merged, refused as well if master moved,
then the local master follows. An error of GitHub brings the pipeline back to the pause: approving again
tries again.

The pipelines of a product run at the same time (locks.py). Once checked, a requirement is committed on its
branch, checked out in its own worktree (.factory/worktree/<branch> in the product), where the implementer
works until the branch is merged. Only the consistency checks and the merges use the main checkout, in turn.
"""

import re
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import board, github
from .agents import run_agent, run_in_worktree, save_report
from .console import FactoryError, error, info, ko, ok, step
from .gitops import (
    assert_main_ready, branch_exists, git, git_ok, git_out, record_tested, remove_requirement_worktree,
    remove_worktree, req_id, requirement_file, requirement_on, requirement_worktree, sha_of, worktree,
)
from .locks import main_lock
from .settings import MAIN_BRANCH, MAX_STALE_RETRIES, PRODUCT, WORKTREE_ROOT


class State(TypedDict, total=False):
    command: str           # check | run | update | test | regress | factory | doc
    target: str            # requirement file or factory change file
    max_attempts: int
    permission_mode: str
    base: str              # master before a factory change
    kind: str              # feature | constraint, decided by the req-checker
    branch: str            # the branch going through the pipeline
    attempt: int
    stale: int
    test_verdict: str      # PASS | FAIL | CONFLICT | NONE | REJECTED | REVISED
    test_report: str
    candidate: str
    tested: str            # the branch commit the candidate was built from
    approved: str          # the branch commit a human approved
    issue: int             # on GitHub: the issue that asks for the requirement
    pr: int                # on GitHub: the pull request of the branch
    pr_url: str
    published: str         # on GitHub: the branch commit the pull request was last updated to
    refused: str           # why GitHub could not publish or merge the branch, until a human decides again
    merged: bool
    unrevised: bool        # the check refused a revised requirement: the branch waits as it was
    verdict: str           # last agent verdict that drives a route
    failed: bool


# ---------------------------------------------------------------- requirement stages

def check(state: State) -> State:
    """The checker also decides the kind of the requirement (the author never does). Once checked, the
    requirement leaves the main checkout for a branch of its own, so that the checks that follow see it."""
    file = state["target"]
    rid = req_id(file)
    update = state["command"] == "update"
    board.enter("check", state)
    if update:
        step(f"1. Consistency check and classification of the update: {file}")
        prompt = (f"Mode: update. New version to check: {file} (uncommitted change in the main checkout). "
                  f"Current version: {file} on {MAIN_BRANCH}.")
    else:
        step(f"1. Consistency check and classification: {file}")
        prompt = f"New requirement to check: {file}"
    with main_lock():
        assert_main_ready()
        result = run_agent("req-checker", prompt, PRODUCT, f"check-{rid}", state["permission_mode"])
        if result.verdict != "OK":
            ko(f"Requirement rejected. See {result.report}")
            return {"failed": True}
        if result.kind not in ("feature", "constraint"):
            ko(f"The checker did not classify the requirement (KIND: '{result.kind}'). See {result.report}")
            return {"failed": True}
        ok(f"No contradiction. Kind: {result.kind}.")
        if state["command"] == "check":
            return {"kind": result.kind}
        branch = update_branch(rid) if update else Path(file).stem
        open_branch(branch, file, result.kind, update)
    return {"kind": result.kind, "branch": branch, "attempt": 1, "stale": 0}


def update_branch(rid: str) -> str:
    """REQ-012-update-1, or the next number that no branch has, here or on GitHub."""
    number = 1
    while branch_exists(f"{rid}-update-{number}") or sha_of(f"refs/remotes/origin/{rid}-update-{number}"):
        number += 1
    return f"{rid}-update-{number}"


def open_branch(branch: str, file: str, kind: str, update: bool) -> None:
    """Commits the checked requirement, with its kind, on a new branch from master, checked out in the worktree
    of the requirement, and takes it out of the main checkout."""
    rid = req_id(file)
    path = WORKTREE_ROOT / branch
    remove_worktree(path)
    created = git("worktree", "add", "-b", branch, str(path), MAIN_BRANCH)
    if created.returncode != 0:
        raise FactoryError(f"Cannot create {branch} in {path}: {' '.join(created.stderr.split())}")
    (path / file).parent.mkdir(parents=True, exist_ok=True)
    (path / file).write_text(with_kind((PRODUCT / file).read_text(encoding="utf-8"), kind),
                             encoding="utf-8", newline="\n")
    git("add", "--", file, cwd=path)
    message = f"{rid}: update the requirement" if update else f"{rid}: add the requirement"
    if not git_ok("commit", "-q", "-m", message, cwd=path):
        raise FactoryError(f"Cannot commit {file} on {branch}.")
    drop_draft(file)
    ok(f"{file} committed on {branch}, checked out in {path}.")


def drop_draft(file: str) -> None:
    """Takes a requirement out of the main checkout, as master has it."""
    if git_ok("cat-file", "-e", f"{MAIN_BRANCH}:{file}"):
        git("checkout", MAIN_BRANCH, "--", file)
    else:
        (PRODUCT / file).unlink(missing_ok=True)


def implement(state: State) -> State:
    file, kind, branch = state["target"], state["kind"], state["branch"]
    board.enter("implement", state)
    if state["command"] == "update":
        step(f"2. Implementation of the update ({kind}): {branch}")
        prompt = (f"Mode: update. Branch: {branch}. Its last commit updates the requirement {file}, with its kind: "
                  f"{kind}. {MAIN_BRANCH} has its current version.")
    else:
        step(f"2. Implementation ({kind}): {branch}")
        prompt = f"Mode: new requirement. Branch: {branch}. Its last commit adds the requirement {file}, with its kind: {kind}."
    result = run_in_worktree("implementer", branch, prompt, f"implement-{req_id(file)}", state["permission_mode"])
    if result.verdict != "DONE":
        ko(f"Implementer did not finish ({result.verdict}). See {result.report}")
        return {"failed": True}
    ok(f"{branch} implemented.")
    return {}


# ---------------------------------------------------------------- branch pipeline

def branch_test(state: State) -> State:
    """Builds the candidate merge commit in a temporary worktree and has the branch-tester test
    exactly that commit."""
    branch = state["branch"]
    board.enter("test", state)
    step(f"3. Candidate merge test: {MAIN_BRANCH} + {branch}")
    branch_sha = sha_of(branch)
    if not branch_sha:
        raise FactoryError(f"Branch '{branch}' does not exist.")
    master_sha = sha_of(MAIN_BRANCH)
    candidate = ""
    with worktree(master_sha, f"test-{branch}") as wt:
        if not git_ok("merge", "--no-ff", branch, "-m", f"Merge {branch}", cwd=wt):
            conflicts = git_out("diff", "--name-only", "--diff-filter=U", cwd=wt)
            git("merge", "--abort", cwd=wt)
            verdict = "CONFLICT"
            report = save_report(
                f"conflict-{branch}",
                f"Merging {branch} into {MAIN_BRANCH} ({master_sha}) conflicts.\n\n"
                f"Conflicting files:\n{conflicts}\n\nVERDICT: CONFLICT",
            )
            info(f"   verdict: CONFLICT   report: {report}")
        else:
            candidate = git_out("rev-parse", "HEAD", cwd=wt)
            # keep the candidate reachable while it is being tested
            git("update-ref", f"refs/factory/candidates/{branch}", candidate)
            result = run_agent(
                "branch-tester",
                f"Branch to test: {branch}. The current worktree is checked out on the candidate merge "
                f"commit {candidate} ({MAIN_BRANCH} {master_sha} + merge --no-ff of {branch}). "
                f"If the test passes, this exact commit becomes {MAIN_BRANCH}.",
                wt, f"test-{branch}", state["permission_mode"],
            )
            verdict, report = result.verdict, result.report
    record_tested(branch, branch_sha, verdict)

    update: State = {"test_verdict": verdict, "test_report": report, "candidate": candidate, "tested": branch_sha}
    if verdict != "PASS":
        attempt, max_attempts = state["attempt"], state["max_attempts"]
        ko(f"Candidate {verdict} (attempt {attempt}/{max_attempts}). See {report}")
        update["failed"] = attempt >= max_attempts
    return update


def publish(state: State) -> State:
    """On GitHub: pushes the tested branch, opens its pull request if it has none, and adds the test
    report to it."""
    branch, tested = state["branch"], state["tested"]
    if state.get("published") == tested:
        return {}
    step(f"3bis. Pull request: {branch}")
    rid = req_id(branch)
    title, description = requirement_on(branch, rid)
    closes = f"Closes #{state['issue']}\n\n" if state.get("issue") else ""
    update = " (update)" if branch.startswith(f"{rid}-update-") else ""
    try:
        pr, url = github.publish(branch, f"{rid}: {title}{update}", f"{closes}{description}\n")
    except FactoryError as exc:
        error(str(exc))
        return {"refused": str(exc)}
    report = Path(state["test_report"]).read_text().strip()
    github.comment(pr, f"Candidate merge of {tested} into {MAIN_BRANCH} tested by the factory.\n\n{report}\n")
    ok(f"Pull request: {url}")
    return {"pr": pr, "pr_url": url, "published": tested, "refused": ""}


def validate(state: State) -> State:
    """Pauses the graph until a human approves or rejects the tested branch. An approval holds
    while the branch does not change (a stale candidate rebuilt after master moved), unless GitHub
    could not follow it."""
    branch, candidate, report = state["branch"], state["candidate"], state["test_report"]
    if state.get("approved") == state["tested"] and not state.get("refused"):
        ok(f"{branch} was already approved and did not change since: no new validation.")
        return {"verdict": "APPROVED"}
    board.enter("validate", state)
    step(f"4. Human validation: {branch}")
    if state.get("pr_url"):
        info(f"   pull request: {state['pr_url']}")
    info(f"   branch: {branch}\n   candidate commit: {candidate}\n   test report: {report}\n"
         f"   approve: scripts/factory.sh approve {branch}\n"
         f"   reject:  scripts/factory.sh reject {branch} \"<comment>\"")
    answer = interrupt({"branch": branch, "candidate": candidate, "test_report": report})
    decided: State = {"refused": "", "unrevised": False}
    if answer["decision"] == "approve":
        ok(f"{branch} approved by a human.")
        return {**decided, "verdict": "APPROVED", "approved": state["tested"]}
    if answer["decision"] == "merged":
        ok(f"{branch} was merged on GitHub.")
        return {**decided, "verdict": "MERGED"}
    if answer["decision"] == "closed":
        ko(f"The pull request of {branch} was closed on GitHub without being merged.")
        return {"verdict": "CLOSED", "failed": True}
    if answer["decision"] == "revise":
        info(f"The requirement of {branch} was revised.")
        return {**decided, "verdict": "REVISED"}
    review = save_report(
        f"review-{branch}",
        f"A human reviewer rejected {branch} (tested as candidate {candidate}).\n\n"
        f"Comment:\n{answer['comment']}\n\nVERDICT: REJECTED",
    )
    ko(f"{branch} rejected by a human. See {review}")
    if state.get("pr"):
        github.comment(state["pr"], f"Sent back to the implementer:\n\n{answer['comment']}\n")
    return {**decided, "verdict": "REJECTED", "test_verdict": "REJECTED", "test_report": review}


def revise(state: State) -> State:
    """The requirement of the branch waiting for human validation was revised: its new version, written in the
    main checkout, is checked, then committed on the branch, and the implementer brings the branch in line with
    it. Refused by the check, the new version stays in the main checkout and the branch waits as it was."""
    branch = state["branch"]
    rid = req_id(branch)
    file = requirement_file(branch, rid)
    board.enter("check", state)
    step(f"1. Consistency check and classification of the revision: {file}")
    with main_lock():
        assert_main_ready()
        result = run_agent("req-checker", f"Mode: revision. New version to check: {file} (in the main checkout, "
                           f"not committed). Version under review: {file} on branch {branch}.",
                           PRODUCT, f"check-{rid}", state["permission_mode"])
        if result.verdict != "OK" or result.kind not in ("feature", "constraint"):
            ko(f"Revision rejected. See {result.report}")
            return {"unrevised": True}
        ok(f"No contradiction. Kind: {result.kind}.")
        path = requirement_worktree(branch)
        (path / file).write_text(with_kind((PRODUCT / file).read_text(encoding="utf-8"), result.kind),
                                 encoding="utf-8", newline="\n")
        git("add", "--", file, cwd=path)
        if not git_ok("commit", "-q", "-m", f"{rid}: revise the requirement", cwd=path):
            raise FactoryError(f"Cannot commit the revised {file} on {branch}.")
        drop_draft(file)
    ok(f"Revised requirement committed on {branch}.")
    if state.get("pr"):
        github.comment(state["pr"], "The requirement was revised: the branch is sent back to the implementer.\n")
    return {"kind": result.kind, "test_verdict": "REVISED", "test_report": result.report}


def with_kind(requirement: str, kind: str) -> str:
    """The requirement with its kind in its frontmatter, after its title."""
    requirement = re.sub(r"^kind:.*\n", "", requirement, count=1, flags=re.MULTILINE)
    return re.sub(r"^(title:.*\n)", rf"\g<1>kind: {kind}\n", requirement, count=1, flags=re.MULTILINE)


def fix(state: State) -> State:
    branch = state["branch"]
    board.enter("fix", state)
    if state["test_verdict"] == "CONFLICT":
        step(f"2bis. Conflict resolution: {branch}")
        prompt = (f"Mode: conflict. Branch: {branch}. Merging it into {MAIN_BRANCH} conflicts. "
                  f"Report: {state['test_report']}")
    elif state["test_verdict"] == "REJECTED":
        step(f"2bis. Changes asked by the human reviewer: {branch}")
        prompt = f"Mode: fix. Branch: {branch}. A human reviewer rejected it. Review: {state['test_report']}"
    elif state["test_verdict"] == "REVISED":
        step(f"2bis. Implementation of the revised requirement ({state['kind']}): {branch}")
        prompt = (f"Mode: revision. Branch: {branch}. Its last commit revises its requirement. "
                  f"Kind: {state['kind']}.")
    else:
        step(f"2bis. Fix: {branch}")
        prompt = f"Mode: fix. Branch: {branch}. Tester report: {state['test_report']}"
    result = run_in_worktree("implementer", branch, prompt, f"fix-{branch}", state["permission_mode"])
    if result.verdict != "DONE":
        ko(f"Fix not done ({result.verdict}). See {result.report}")
        return {"failed": True}
    # a decision of a human does not use the automatic fix budget
    return {"attempt": state["attempt"] + (state["test_verdict"] not in ("REJECTED", "REVISED"))}


def merge(state: State) -> State:
    """Moves master to the tested candidate with --ff-only. Not merged when master moved since the
    candidate was built: the candidate is stale, rebuilt and retested (not a failed attempt). Back to the
    validation when GitHub, or the main checkout, prevents it."""
    branch, candidate = state["branch"], state["candidate"]
    board.enter("merge", state)
    with main_lock():
        try:
            if github.repo():
                step(f"5. Merge of the pull request: {state['pr_url']}")
                merged = merge_pull_request(state)
            else:
                step(f"5. Fast-forward {MAIN_BRANCH} to tested candidate {candidate}")
                merged = fast_forward(candidate)
        except FactoryError as exc:
            error(str(exc))
            return {"merged": False, "refused": str(exc)}
    git("update-ref", "-d", f"refs/factory/candidates/{branch}")
    if merged:
        remove_requirement_worktree(branch)
        return {"merged": True}
    ko(f"{MAIN_BRANCH} moved since the candidate was built: it is stale and will be retested.")
    stale = state["stale"] + 1
    if stale > MAX_STALE_RETRIES:
        ko(f"{MAIN_BRANCH} keeps moving; giving up on {branch} for now.")
        return {"merged": False, "stale": stale, "failed": True}
    return {"merged": False, "stale": stale}


def fast_forward(candidate: str) -> bool:
    """False when master moved since the candidate was built."""
    assert_main_ready()
    if sha_of(f"{candidate}^1") != sha_of(MAIN_BRANCH):
        return False
    moved = git("merge", "--ff-only", "--quiet", candidate)
    if moved.returncode != 0:
        raise FactoryError(f"Cannot fast-forward {MAIN_BRANCH} in the main checkout: {' '.join(moved.stderr.split())}")
    ok(f"{MAIN_BRANCH} is now the tested commit {candidate}.")
    return True


def merge_pull_request(state: State) -> bool:
    """False when master moved since the candidate was built. The pull request may be merged already, with
    the button of GitHub, or by a former attempt that lost GitHub right after."""
    branch, candidate, pr = state["branch"], state["candidate"], state["pr"]
    if github.pr_state(pr) != "MERGED":
        github.sync_master()
        if sha_of(f"{candidate}^1") != sha_of(MAIN_BRANCH):
            return False
        github.merge(pr, state["tested"], f"Merge {branch} (#{pr})")
    github.fetch_merged(pr)
    if git_ok("diff", "--quiet", candidate, MAIN_BRANCH):
        ok(f"{MAIN_BRANCH} now has the content of the tested commit {candidate}.")
    else:
        info(f"{MAIN_BRANCH} differs from the tested commit {candidate}: the regression tests it as it is.")
    if state["published"] == sha_of(branch) and not git_ok("merge-base", "--is-ancestor", branch, MAIN_BRANCH):
        # squashed or rebased on GitHub: git would take the branch for one still in progress
        info(f"{branch} ({sha_of(branch)}) is not in the history of {MAIN_BRANCH}: local branch deleted.")
        remove_requirement_worktree(branch)
        git("branch", "-D", branch)
    return True


def regression(state: State) -> State:
    board.enter("regression", state)
    step(f"6. Regression on {MAIN_BRANCH}")
    merged = [f for f in git_out("ls-tree", "--name-only", MAIN_BRANCH, "requirements/").splitlines()
              if Path(f).name.startswith("REQ-")]
    if not merged:
        ok(f"No requirement on {MAIN_BRANCH}: nothing to regress.")
        return {}
    # a worktree of its own: the regressions of two merges may run at the same time
    with worktree(MAIN_BRANCH, f"regression-{state['branch']}" if state.get("branch") else "regression") as wt:
        result = run_agent("regression-tester", f"Merge done. Retest every requirement present on {MAIN_BRANCH}.",
                           wt, "regression", state["permission_mode"])
    if result.verdict == "PASS":
        ok("All merged requirements pass.")
        return {}
    ko(f"REGRESSION on {MAIN_BRANCH}. See {result.report}")
    return {"failed": True}


# ---------------------------------------------------------------- routes

ENTRY = {
    "check": "check", "run": "check", "update": "check", "test": "branch_test",
    "regress": "regression",
}


def unless_failed(next_node: str):
    return lambda state: END if state.get("failed") else next_node


def after_check(state: State) -> str:
    return END if state.get("failed") or state["command"] == "check" else "implement"


def after_branch_test(state: State) -> str:
    if state["test_verdict"] == "PASS":
        return "publish" if github.repo() else "validate"
    return END if state.get("failed") else "fix"


def after_validate(state: State) -> str:
    if state["verdict"] == "CLOSED":
        return END
    if state["verdict"] == "REJECTED":
        return "fix"
    if state["verdict"] == "REVISED":
        return "revise"
    if state["verdict"] == "APPROVED" and github.repo() and state.get("published") != state["tested"]:
        return "publish"  # GitHub refused it before the pause
    return "merge"


def after_revise(state: State) -> str:
    return "validate" if state.get("unrevised") else "fix"


def after_merge(state: State) -> str:
    if state["merged"]:
        return "regression"
    if state.get("refused"):
        return "validate"
    return END if state.get("failed") else "branch_test"


def build_graph(checkpointer):
    graph = StateGraph(State)
    for node in (check, implement, branch_test, publish, validate, revise, fix, merge, regression):
        graph.add_node(node.__name__, node)

    graph.add_conditional_edges(START, lambda state: ENTRY[state["command"]], sorted(set(ENTRY.values())))
    graph.add_conditional_edges("check", after_check, ["implement", END])
    graph.add_conditional_edges("implement", unless_failed("branch_test"), ["branch_test", END])
    graph.add_conditional_edges("branch_test", after_branch_test, ["publish", "validate", "fix", END])
    graph.add_edge("publish", "validate")
    graph.add_conditional_edges("validate", after_validate, ["publish", "merge", "fix", "revise", END])
    graph.add_conditional_edges("revise", after_revise, ["fix", "validate"])
    graph.add_conditional_edges("fix", unless_failed("branch_test"), ["branch_test", END])
    graph.add_conditional_edges("merge", after_merge, ["regression", "branch_test", "validate", END])
    graph.add_edge("regression", END)
    return graph.compile(checkpointer=checkpointer)


def recursion_limit(max_attempts: int) -> int:
    """Upper bound of the steps one invocation (a start, or a resume after a human decision) can
    take: the factory stages, the fix loop and the stale-candidate loop."""
    return 10 + 2 * max_attempts + 4 * (MAX_STALE_RETRIES + 1)
