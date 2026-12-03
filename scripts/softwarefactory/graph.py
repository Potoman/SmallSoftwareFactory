"""The factory pipelines as one LangGraph graph. The command picks the entry node.

Merges are done by the graph's own nodes only (never by an agent):
  1. build the candidate merge commit (master + merge --no-ff branch) in a temp worktree,
  2. test that exact commit,
  3. pause until a human approves or rejects the branch (interrupt; the state is kept by the
     checkpointer until `factory.sh approve|reject <branch>`),
  4. git merge --ff-only <candidate>, so master becomes the tested commit
     (refused if master moved in between: the candidate is then rebuilt and retested, and the
     approval still holds as long as the branch did not change).
"""

from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .agents import run_agent, run_on_main, save_report
from .console import FactoryError, info, ko, ok, step
from .gitops import (
    assert_main_ready, branch_exists, check_branch, git, git_ok, git_out, record_tested, req_id,
    sha_of, worktree,
)
from .settings import (
    BRANCH_PATTERN, CONFORM_BRANCH_PATTERN, FACTORY_BRANCH_PATTERN, MAIN_BRANCH, MAX_STALE_RETRIES,
    PRODUCT, ROOT, SEPARATE_PRODUCT,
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
    test_verdict: str      # PASS | FAIL | CONFLICT | NONE | REJECTED
    test_report: str
    candidate: str
    tested: str            # the branch commit the candidate was built from
    approved: str          # the branch commit a human approved
    merged: bool
    verdict: str           # last agent verdict that drives a route
    failed: bool


# ---------------------------------------------------------------- requirement stages

def check(state: State) -> State:
    """The checker also decides the kind of the requirement (the author never does)."""
    file = state["target"]
    rid = req_id(file)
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


def validate(state: State) -> State:
    """Pauses the graph until a human approves or rejects the tested branch. An approval holds
    while the branch does not change (a stale candidate rebuilt after master moved)."""
    branch, candidate, report = state["branch"], state["candidate"], state["test_report"]
    if state.get("approved") == state["tested"]:
        ok(f"{branch} was already approved and did not change since: no new validation.")
        return {"verdict": "APPROVED"}
    step(f"4. Human validation: {branch}")
    info(f"   branch: {branch}\n   candidate commit: {candidate}\n   test report: {report}\n"
         f"   approve: scripts/factory.sh approve {branch}\n"
         f"   reject:  scripts/factory.sh reject {branch} \"<comment>\"")
    answer = interrupt({"branch": branch, "candidate": candidate, "test_report": report})
    if answer["decision"] == "approve":
        ok(f"{branch} approved by a human.")
        return {"verdict": "APPROVED", "approved": state["tested"]}
    review = save_report(
        f"review-{branch}",
        f"A human reviewer rejected {branch} (tested as candidate {candidate}).\n\n"
        f"Comment:\n{answer['comment']}\n\nVERDICT: REJECTED",
    )
    ko(f"{branch} rejected by a human. See {review}")
    return {"verdict": "REJECTED", "test_verdict": "REJECTED", "test_report": review}


def fix(state: State) -> State:
    branch = state["branch"]
    if state["test_verdict"] == "CONFLICT":
        step(f"2bis. Conflict resolution: {branch}")
        prompt = (f"Mode: conflict. Branch: {branch}. Merging it into {MAIN_BRANCH} conflicts. "
                  f"Report: {state['test_report']}")
    elif state["test_verdict"] == "REJECTED":
        step(f"2bis. Changes asked by the human reviewer: {branch}")
        prompt = f"Mode: fix. Branch: {branch}. A human reviewer rejected it. Review: {state['test_report']}"
    else:
        step(f"2bis. Fix: {branch}")
        prompt = f"Mode: fix. Branch: {branch}. Tester report: {state['test_report']}"
    result = run_on_main("implementer", prompt, f"fix-{branch}", state["permission_mode"])
    if result.verdict != "DONE":
        ko(f"Fix not done ({result.verdict}). See {result.report}")
        return {"failed": True}
    # a rejection by a human does not use the automatic fix budget
    return {"attempt": state["attempt"] + (state["test_verdict"] != "REJECTED")}


def merge(state: State) -> State:
    """Moves master to the tested candidate with --ff-only. Not merged when master moved since the
    candidate was built: the candidate is stale, rebuilt and retested (not a failed attempt)."""
    branch, candidate = state["branch"], state["candidate"]
    step(f"5. Fast-forward {MAIN_BRANCH} to tested candidate {candidate}")
    assert_main_ready()
    merged = git_ok("merge", "--ff-only", candidate)
    git("update-ref", "-d", f"refs/factory/candidates/{branch}")
    if merged:
        ok(f"{MAIN_BRANCH} is now the tested commit {candidate}.")
        return {"merged": True}
    ko(f"{MAIN_BRANCH} moved since the candidate was built: it is stale and will be retested.")
    stale = state["stale"] + 1
    if stale > MAX_STALE_RETRIES:
        ko(f"{MAIN_BRANCH} keeps moving; giving up on {branch} for now.")
        return {"merged": False, "stale": stale, "failed": True}
    return {"merged": False, "stale": stale}


def regression(state: State) -> State:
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


# ---------------------------------------------------------------- factory change

def factory_change(state: State) -> State:
    step(f"F1. Factory change: {state['target']}")
    result = run_on_main("factory-maintainer", f"Change to make to the SoftwareFactory: {state['target']}",
                         "factory-change", state["permission_mode"], repo=ROOT)
    if result.verdict != "DONE":
        ko(f"Factory maintainer did not finish ({result.verdict}). See {result.report}")
        return {"failed": True}
    if not check_branch(result.branch, FACTORY_BRANCH_PATTERN, "factory", ROOT):
        return {"failed": True}
    ok(f"Branch {result.branch} proposed.")
    return {"branch": result.branch}


def factory_doc(state: State) -> State:
    step(f"F2. Documentation on {state['branch']}")
    result = run_on_main("factory-doc", f"Branch to document: {state['branch']}", "factory-doc",
                         state["permission_mode"], repo=ROOT)
    if result.verdict == "DONE":
        ok("Documentation updated.")
    elif result.verdict == "UNCHANGED":
        ok("Documentation already up to date.")
    else:
        ko(f"Documentation not updated ({result.verdict}). See {result.report}")
        return {"failed": True}
    return {"verdict": result.verdict}


def drop_doc_branch(state: State) -> State:
    git("branch", "-D", state["branch"], cwd=ROOT)
    return {}


def ff_merge(state: State) -> State:
    branch = state["branch"]
    step(f"F3. Fast-forward {MAIN_BRANCH} to {branch}")
    assert_main_ready(repo=ROOT)
    if git_ok("merge", "--ff-only", branch, cwd=ROOT):
        ok(f"{MAIN_BRANCH} is now {git_out('rev-parse', '--short', MAIN_BRANCH, cwd=ROOT)}.")
        return {}
    ko(f"{MAIN_BRANCH} cannot be fast-forwarded to {branch}: it moved.")
    return {"failed": True}


def conform_prompt(base: str) -> str:
    if not SEPARATE_PRODUCT:
        return (f"Mode: conform. The factory rules changed in {base}..{MAIN_BRANCH}. "
                "Bring the software in line with them.")
    # The factory's history is not in the product, and the agent is given the new rules with its
    # instructions: the prompt carries the change itself.
    change = git_out("diff", f"{base}..{MAIN_BRANCH}", "--", "CLAUDE.md", ".claude/", cwd=ROOT)
    return ("Mode: conform. The factory rules changed; the new ones are the factory rules given with your "
            "instructions. Bring the software in line with them. The change of the factory:\n\n"
            f"```diff\n{change}\n```")


def conform(state: State) -> State:
    step("F4. Conformity of the software with the new rules")
    result = run_on_main("implementer", conform_prompt(state["base"]), "conform", state["permission_mode"])
    if result.verdict == "COMPLIANT":
        ok("The software already follows the new rules.")
        return {"verdict": result.verdict}
    if result.verdict != "DONE":
        ko(f"Conformity not done ({result.verdict}). See {result.report}")
        return {"failed": True}
    if not check_branch(result.branch, CONFORM_BRANCH_PATTERN, "conformity"):
        return {"failed": True}
    ok(f"Branch {result.branch} proposed.")
    return {"verdict": result.verdict, "branch": result.branch, "attempt": 1, "stale": 0}


# ---------------------------------------------------------------- routes

ENTRY = {
    "check": "check", "run": "check", "update": "check", "test": "branch_test",
    "regress": "regression", "factory": "factory_change", "doc": "factory_doc",
}


def unless_failed(next_node: str):
    return lambda state: END if state.get("failed") else next_node


def after_check(state: State) -> str:
    return END if state.get("failed") or state["command"] == "check" else "implement"


def after_branch_test(state: State) -> str:
    if state["test_verdict"] == "PASS":
        return "validate"
    return END if state.get("failed") else "fix"


def after_validate(state: State) -> str:
    return "merge" if state["verdict"] == "APPROVED" else "fix"


def after_merge(state: State) -> str:
    if state["merged"]:
        return "regression"
    return END if state.get("failed") else "branch_test"


def after_factory_doc(state: State) -> str:
    if state.get("failed"):
        return END
    if state["command"] == "doc" and state["verdict"] == "UNCHANGED":
        return "drop_doc_branch"
    return "ff_merge"


def after_ff_merge(state: State) -> str:
    return END if state.get("failed") or state["command"] == "doc" else "conform"


def after_conform(state: State) -> str:
    if state.get("failed"):
        return END
    return "regression" if state["verdict"] == "COMPLIANT" else "branch_test"


def build_graph(checkpointer):
    graph = StateGraph(State)
    for node in (check, implement, branch_test, validate, fix, merge, regression,
                 factory_change, factory_doc, drop_doc_branch, ff_merge, conform):
        graph.add_node(node.__name__, node)

    graph.add_conditional_edges(START, lambda state: ENTRY[state["command"]], sorted(set(ENTRY.values())))
    graph.add_conditional_edges("check", after_check, ["implement", END])
    graph.add_conditional_edges("implement", unless_failed("branch_test"), ["branch_test", END])
    graph.add_conditional_edges("branch_test", after_branch_test, ["validate", "fix", END])
    graph.add_conditional_edges("validate", after_validate, ["merge", "fix"])
    graph.add_conditional_edges("fix", unless_failed("branch_test"), ["branch_test", END])
    graph.add_conditional_edges("merge", after_merge, ["regression", "branch_test", END])
    graph.add_edge("regression", END)
    graph.add_conditional_edges("factory_change", unless_failed("factory_doc"), ["factory_doc", END])
    graph.add_conditional_edges("factory_doc", after_factory_doc, ["ff_merge", "drop_doc_branch", END])
    graph.add_edge("drop_doc_branch", END)
    graph.add_conditional_edges("ff_merge", after_ff_merge, ["conform", END])
    graph.add_conditional_edges("conform", after_conform, ["regression", "branch_test", END])
    return graph.compile(checkpointer=checkpointer)


def recursion_limit(max_attempts: int) -> int:
    """Upper bound of the steps one invocation (a start, or a resume after a human decision) can
    take: the factory stages, the fix loop and the stale-candidate loop."""
    return 10 + 2 * max_attempts + 3 * (MAX_STALE_RETRIES + 1)
