"""The GitHub side of the pipeline, through the gh CLI, when the origin of the product is on github.com:
a requirement comes from an issue, and reaches master through a pull request that the orchestrator opens
and merges. Only the orchestrator talks to GitHub, never an agent."""

import json
import os
import re
import shutil
import subprocess
import time

from .console import FactoryError, info
from .gitops import assert_main_ready, git, git_ok, git_out, sha_of
from .settings import MAIN_BRANCH, PRODUCT

LABEL = "factory"
REMOTE_MAIN = f"refs/remotes/origin/{MAIN_BRANCH}"
GITHUB_URL = re.compile(r"^(?:https://(?:[^/@]+@)?|ssh://git@|git@)github\.com[/:]([^/]+/[^/]+?)(?:\.git)?/?$")
TIMEOUT_SECONDS = 300
MAX_BODY_LENGTH = 60_000  # GitHub refuses a body over 65,536 characters


def repo() -> str | None:
    """owner/name of the product on GitHub, None when its origin is not there: the factory then works
    without GitHub."""
    match = GITHUB_URL.match(git_out("config", "--get", "remote.origin.url"))
    return match.group(1) if match else None


def _run(what: str, *command: str, text: str = "") -> str:
    # a background pipeline has nobody to answer a prompt
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"}
    try:
        result = subprocess.run(command, cwd=PRODUCT, env=env, input=text,
                                capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise FactoryError(f"{what}: no answer from GitHub.") from None
    if result.returncode != 0:
        # on one line: the dashboard shows it on the card
        raise FactoryError(f"{what}: {' '.join((result.stderr or result.stdout).split())}")
    return result.stdout.strip()


def gh(what: str, *args: str, text: str = "") -> str:
    if not shutil.which("gh"):
        raise FactoryError("The origin of the product is on GitHub: install the GitHub CLI (gh), then run gh auth login.")
    return _run(what, shutil.which("gh"), *args, text=text)


# ---------------------------------------------------------------- master

def default_branch() -> str:
    """Empty when the GitHub repository has no commit yet."""
    view = gh("Cannot read the GitHub repository (is gh logged in? gh auth login)",
              "repo", "view", repo(), "--json", "defaultBranchRef")
    return (json.loads(view)["defaultBranchRef"] or {}).get("name", "")


def sync_master() -> None:
    """Brings the local master up to the one of GitHub, the only place where it moves. Under the main lock."""
    default = default_branch()
    if not default:
        info(f"The GitHub repository is empty: pushing {MAIN_BRANCH}.")
        _run(f"Cannot push {MAIN_BRANCH}", "git", "push", "--quiet", "origin", MAIN_BRANCH)
        return
    if default != MAIN_BRANCH:
        raise FactoryError(f"The default branch of {repo()} is '{default}': the factory works on '{MAIN_BRANCH}'.")
    _run(f"Cannot fetch {MAIN_BRANCH}", "git", "fetch", "--quiet", "origin",
         f"+refs/heads/{MAIN_BRANCH}:{REMOTE_MAIN}")
    if sha_of(MAIN_BRANCH) == sha_of(REMOTE_MAIN):
        return
    if not git_ok("merge-base", "--is-ancestor", MAIN_BRANCH, REMOTE_MAIN):
        raise FactoryError(f"The local {MAIN_BRANCH} has commits that are not on GitHub: push them, or drop them.")
    assert_main_ready()
    moved = git("merge", "--ff-only", "--quiet", REMOTE_MAIN)
    if moved.returncode != 0:
        raise FactoryError(f"Cannot bring {MAIN_BRANCH} up to GitHub: {' '.join(moved.stderr.split())}")
    info(f"{MAIN_BRANCH} brought up to GitHub: {sha_of(MAIN_BRANCH)}")


# ---------------------------------------------------------------- issues and pull requests

def issue_requirement(number: int) -> str:
    """The ID of the new requirement an issue asks for."""
    return f"REQ-{number:03d}"


def issue(number: int) -> dict:
    """Its title, body, state and labels."""
    return json.loads(gh(f"Cannot read issue #{number}", "issue", "view", str(number), "--repo", repo(),
                         "--json", "title,body,state,labels,url"))


def check_issue(number: int, issue_view: dict | None = None) -> None:
    issue_view = issue_view or issue(number)
    if "/pull/" in issue_view.get("url", ""):
        raise FactoryError(f"#{number} is a pull request, not an issue.")
    if issue_view["state"] != "OPEN":
        raise FactoryError(f"Issue #{number} is closed.")
    if LABEL not in [label["name"] for label in issue_view["labels"]]:
        raise FactoryError(f"Issue #{number} does not have the label '{LABEL}'.")


def edit_issue(number: int, title: str, body: str) -> None:
    gh(f"Cannot update issue #{number}", "issue", "edit", str(number), "--repo", repo(), "--title", title,
       "--body-file", "-", text=body[:MAX_BODY_LENGTH])


def reopen_issue(number: int) -> None:
    gh(f"Cannot reopen issue #{number}", "issue", "reopen", str(number), "--repo", repo())


def create_issue(title: str, body: str) -> tuple[int, str]:
    """Creates an issue labeled factory, and the label if the repository has none. Returns its number and URL."""
    labels = json.loads(gh("Cannot list the labels", "label", "list", "--repo", repo(), "--search", LABEL,
                           "--json", "name"))
    if not any(label["name"] == LABEL for label in labels):
        gh(f"Cannot create the label {LABEL}", "label", "create", LABEL, "--repo", repo(),
           "--description", "Built by SoftwareFactory")
    url = gh("Cannot create the issue", "issue", "create", "--repo", repo(), "--label", LABEL, "--title", title,
             "--body-file", "-", text=body[:MAX_BODY_LENGTH]).splitlines()[-1].strip()
    return int(url.rstrip("/").rsplit("/", 1)[1]), url


def open_issues() -> list[dict]:
    return json.loads(gh("Cannot list the issues", "issue", "list", "--repo", repo(), "--label", LABEL,
                         "--state", "open", "--limit", "500", "--json", "number,title,body,url,updatedAt"))


def publish(branch: str, title: str, body: str) -> tuple[int, str]:
    """Pushes the branch. Returns the number and the URL of its pull request, opened if it has none, else given
    the title and the body of its requirement as it is now: it may have been revised."""
    _run(f"Cannot push {branch}", "git", "push", "--quiet", "origin", f"refs/heads/{branch}:refs/heads/{branch}")
    listed = json.loads(gh("Cannot list the pull requests", "pr", "list", "--repo", repo(), "--head", branch,
                           "--state", "open", "--json", "number,url"))
    if listed:
        gh("Cannot update the pull request", "pr", "edit", str(listed[0]["number"]), "--repo", repo(),
           "--title", title, "--body-file", "-", text=body[:MAX_BODY_LENGTH])
        return listed[0]["number"], listed[0]["url"]
    url = gh("Cannot open the pull request", "pr", "create", "--repo", repo(), "--base", MAIN_BRANCH,
             "--head", branch, "--title", title, "--body-file", "-", text=body[:MAX_BODY_LENGTH]).splitlines()[-1]
    return int(url.rstrip("/").rsplit("/", 1)[1]), url


def comment(pr: int, body: str) -> None:
    """Never stops the pipeline: what it says is in the local reports as well."""
    try:
        gh("Cannot comment on the pull request", "pr", "comment", str(pr), "--repo", repo(),
           "--body-file", "-", text=body[:MAX_BODY_LENGTH])
    except FactoryError as exc:
        info(f"   {exc}")


def pr_state(pr: int) -> str:
    """OPEN, MERGED or CLOSED."""
    return _pr(pr, "state")


def _pr(pr: int, field: str):
    view = gh(f"Cannot read pull request #{pr}", "pr", "view", str(pr), "--repo", repo(), "--json", field)
    return json.loads(view)[field]


def merge(pr: int, head: str, subject: str) -> None:
    """With a merge commit, and only if the pull request is still at the commit that was tested."""
    gh(f"GitHub did not merge pull request #{pr}", "pr", "merge", str(pr), "--repo", repo(), "--merge",
       "--match-head-commit", head, "--subject", subject)


def fetch_merged(pr: int) -> None:
    """Brings the local master up to GitHub, once the merge of the pull request is in it."""
    oid = _pr(pr, "mergeCommit")["oid"]
    for _ in range(5):
        sync_master()
        if git_ok("merge-base", "--is-ancestor", oid, MAIN_BRANCH):
            return
        time.sleep(2)
    raise FactoryError(f"Pull request #{pr} is merged, but {MAIN_BRANCH} on GitHub does not have its commit {oid}.")
