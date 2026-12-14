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
"""

import re
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import board, github
from .agents import run_agent, run_on_main, save_report
from .console import FactoryError, error, info, ko, ok, step
from .gitops import (
    assert_main_ready, branch_exists, git, git_ok, git_out, record_tested, req_id,
    requirement_file, requirement_on, sha_of, worktree,
)
from .settings import (
    BRANCH_PATTERN, MAIN_BRANCH, MAX_STALE_RETRIES,
    PRODUCT,
)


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
    """The checker also decides the kind of the requirement (the author never does)."""
    file = state["target"]
    rid = req_id(file)
    board.enter("check", state)
    if state["command"] == "update":
        step(f"1. Consistency check and classification of the update: {file}")
        prompt = (f"Mode: update. New version to check: {file} (uncommitted change in the main checkout). "
                  f"Current version: {file} on {MAIN_BRANCH}.")
    else:
        step(f"1. Consistency check and classification: {file}")
        prompt = f"New requirement to check: {file}"
    result = run_agent("req-checker", prompt, PRODUCT, f"check-{rid}", state["permission_mode"])
    if result.verdict != "OK":
        ko(f"Requirement rejected. See {result.report}")
        return {"failed": True}
    if result.kind not in ("feature", "constraint"):
        ko(f"The checker did not classify the requirement (KIND: '{result.kind}'). See {result.report}")
        return {"failed": True}
    ok(f"No contradiction. Kind: {result.kind}.")
    return {"kind": result.kind}


def implement(state: State) -> State:
    file, kind = state["target"], state["kind"]
    rid = req_id(file)
    allowed = None
    board.enter("implement", state)
    if state["command"] == "update":
        step(f"2. Implementation of the update ({kind}): {rid}")
        prompt = (f"Mode: update. Requirement updated in place: {file} (its uncommitted change is the new "
                  f"version; {MAIN_BRANCH} has the current one). Kind: {kind}.")
        allowed = file
    else:
        step(f"2. Implementation ({kind}): {rid}")
        prompt = f"Mode: new requirement. Requirement to implement: {file}. Kind: {kind}."
    result = run_on_main("implementer", prompt, f"implement-{rid}", state["permission_mode"], allowed)
    if result.verdict != "DONE":
        ko(f"Implementer did not finish ({result.verdict}). See {result.report}")
        return {"failed": True}
    if allowed and not git_ok("diff", "--quiet", "--", allowed):
        ko(f"The edited {allowed} is still uncommitted on {MAIN_BRANCH}: "
           "the implementer did not take it to its branch.")
        return {"failed": True}
    branch = result.branch
    if not BRANCH_PATTERN.match(branch) or not branch.startswith(f"{rid}-"):
        ko(f"Invalid branch name '{branch}' (expected {rid}-<kebab-title>).")
        return {"failed": True}
    if not branch_exists(branch):
        ko(f"Branch '{branch}' was announced but does not exist.")
        return {"failed": True}
    ok(f"Branch {branch} proposed.")
    return {"branch": branch, "attempt": 1, "stale": 0}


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
    assert_main_ready(file)
    result = run_agent("req-checker", f"Mode: revision. New version to check: {file} (in the main checkout, not "
                       f"committed). Version under review: {file} on branch {branch}.",
                       PRODUCT, f"check-{rid}", state["permission_mode"])
    if result.verdict != "OK" or result.kind not in ("feature", "constraint"):
        ko(f"Revision rejected. See {result.report}")
        return {"unrevised": True}
    ok(f"No contradiction. Kind: {result.kind}.")
    text = with_kind((PRODUCT / file).read_text(encoding="utf-8"), result.kind)
    head = sha_of(branch)
    with worktree(head, f"revise-{branch}") as wt:
        (wt / file).write_text(text, encoding="utf-8", newline="\n")
        git("add", "--", file, cwd=wt)
        if not git_ok("commit", "-q", "-m", f"{rid}: revise the requirement", cwd=wt):
            raise FactoryError(f"Cannot commit the revised {file} on {branch}.")
        revised = git_out("rev-parse", "HEAD", cwd=wt)
    if not git_ok("update-ref", f"refs/heads/{branch}", revised, head):
        raise FactoryError(f"{branch} moved while its requirement was revised.")
    if git_ok("cat-file", "-e", f"{MAIN_BRANCH}:{file}"):
        git("checkout", "--", file)
    else:
        (PRODUCT / file).unlink()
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
    result = run_on_main("implementer", prompt, f"fix-{branch}", state["permission_mode"])
    if result.verdict != "DONE":
        ko(f"Fix not done ({result.verdict}). See {result.report}")
        return {"failed": True}
    # a decision of a human does not use the automatic fix budget
    return {"attempt": state["attempt"] + (state["test_verdict"] not in ("REJECTED", "REVISED"))}


def merge(state: State) -> State:
    """Moves master to the tested candidate with --ff-only. Not merged when master moved since the
    candidate was built: the candidate is stale, rebuilt and retested (not a failed attempt)."""
    branch, candidate = state["branch"], state["candidate"]
    board.enter("merge", state)
    if github.repo():
        step(f"5. Merge of the pull request: {state['pr_url']}")
        try:
            merged = merge_pull_request(state)
        except FactoryError as exc:
            error(str(exc))
            return {"merged": False, "refused": str(exc)}
    else:
        step(f"5. Fast-forward {MAIN_BRANCH} to tested candidate {candidate}")
        assert_main_ready()
        merged = git_ok("merge", "--ff-only", candidate)
        if merged:
            ok(f"{MAIN_BRANCH} is now the tested commit {candidate}.")
    git("update-ref", "-d", f"refs/factory/candidates/{branch}")
    if merged:
        return {"merged": True}
    ko(f"{MAIN_BRANCH} moved since the candidate was built: it is stale and will be retested.")
    stale = state["stale"] + 1
    if stale > MAX_STALE_RETRIES:
        ko(f"{MAIN_BRANCH} keeps moving; giving up on {branch} for now.")
        return {"merged": False, "stale": stale, "failed": True}
    return {"merged": False, "stale": stale}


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
    with worktree(MAIN_BRANCH, "regression") as wt:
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
