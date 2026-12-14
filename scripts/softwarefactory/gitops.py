import re
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

from .console import FactoryError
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
    match = re.match(r"^(REQ-[0-9]{3,})", Path(path).name)
    if not match:
        raise FactoryError(f"Cannot read a REQ-xxx id from '{path}'.")
    return match.group(1)


def requirement_file(ref: str, rid: str) -> str | None:
    """The path of the file of a requirement on a branch or a commit."""
    files = git_out("ls-tree", "--name-only", ref, "requirements/").splitlines()
    return next((name for name in files if Path(name).name.startswith(f"{rid}-")), None)


def requirement_on(ref: str, rid: str) -> tuple[str, str]:
    """The title and the description of a requirement, as they are on a branch or a commit."""
    file = requirement_file(ref, rid)
    text = git_out("show", f"{ref}:{file}") if file else ""
    title = re.search(r"^title:[ \t]*(.+?)[ \t]*$", text, re.MULTILINE)
    description = re.search(r"^## Description[ \t]*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    return title.group(1) if title else ref, description.group(1).strip() if description else ""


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


def unmerged_branches(repo: Path = PRODUCT) -> list[str]:
    return git_out("branch", "--no-merged", MAIN_BRANCH, "--format=%(refname:short)", cwd=repo).splitlines()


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
