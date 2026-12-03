import re
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

from .console import FactoryError, ko
from .settings import BRANCH_PATTERN, MAIN_BRANCH, PRODUCT, TESTED_FILE, WORKTREE_ROOT


def git(*args: str, cwd: Path = PRODUCT) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def git_ok(*args: str, cwd: Path = PRODUCT) -> bool:
    return git(*args, cwd=cwd).returncode == 0


def git_out(*args: str, cwd: Path = PRODUCT) -> str:
    return git(*args, cwd=cwd).stdout.rstrip("\n")


def sha_of(ref: str, repo: Path = PRODUCT) -> str | None:
    result = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", cwd=repo)
    return result.stdout.strip() if result.returncode == 0 else None


def branch_exists(branch: str, repo: Path = PRODUCT) -> bool:
    return git_ok("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", cwd=repo)


def assert_main_ready(allowed: str | None = None, repo: Path = PRODUCT) -> None:
    """allowed: a requirement edited in place for an update, the only change tolerated."""
    if git_out("rev-parse", "--abbrev-ref", "HEAD", cwd=repo) != MAIN_BRANCH:
        if not git_ok("switch", "-q", MAIN_BRANCH, cwd=repo):
            raise FactoryError(f"Cannot switch the main checkout of {repo} to {MAIN_BRANCH}.")
    dirty = [
        line
        for line in git_out("status", "--porcelain", "--untracked-files=no", cwd=repo).splitlines()
        if line and line != f" M {allowed}"
    ]
    if dirty:
        raise FactoryError(
            f"Tracked files are modified in the main checkout of {repo}. Commit or stash them first:\n"
            + "\n".join(dirty)
        )


def req_id(path: str) -> str:
    match = re.match(r"^(REQ-[0-9]{3})", Path(path).name)
    if not match:
        raise FactoryError(f"Cannot read a REQ-xxx id from '{path}'.")
    return match.group(1)


@contextmanager
def worktree(ref: str, name: str):
    """A temporary worktree, always detached (a branch cannot be checked out twice)."""
    path = WORKTREE_ROOT / name
    git("worktree", "remove", "--force", str(path))
    shutil.rmtree(path, ignore_errors=True)
    git("worktree", "prune")
    if not git_ok("worktree", "add", "--detach", str(path), ref):
        raise FactoryError(f"Cannot create worktree {path} at {ref}.")
    try:
        yield path
    finally:
        git("worktree", "remove", "--force", str(path))


def check_branch(branch: str, pattern: re.Pattern, what: str, repo: Path = PRODUCT) -> bool:
    if not branch or not pattern.match(branch):
        ko(f"Invalid {what} branch name '{branch}'.")
        return False
    if not branch_exists(branch, repo):
        ko(f"Branch '{branch}' was announced but does not exist.")
        return False
    return True


def unmerged_branches(repo: Path = PRODUCT) -> list[str]:
    return git_out("branch", "--no-merged", MAIN_BRANCH, "--format=%(refname:short)", cwd=repo).splitlines()


def assert_nothing_in_progress(repo: Path = PRODUCT) -> None:
    """A factory change rewrites the rules every other pipeline follows: nothing may be in progress."""
    open_branches = [b for b in unmerged_branches(repo) if re.match(r"^(REQ-|factory-|conform-)", b)]
    if open_branches:
        raise FactoryError(
            f"Branches are still in progress in {repo}. Finish or delete them first:\n" + "\n".join(open_branches)
        )


def record_tested(branch: str, branch_sha: str, verdict: str) -> None:
    with TESTED_FILE.open("a") as tested:
        tested.write(f"{branch} {branch_sha} {verdict}\n")


def pending_branches() -> list[str]:
    """REQ-* branches not merged into master whose current commit has not been tested yet."""
    tested = TESTED_FILE.read_text() if TESTED_FILE.exists() else ""
    return [
        branch
        for branch in unmerged_branches()
        if BRANCH_PATTERN.match(branch) and f"{branch} {sha_of(branch)} " not in tested
    ]
