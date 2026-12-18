"""The board the dashboard shows (dashboard/src/shared/board.ts): the product's requirements by stage of
the pipeline, read from its git repository and from the status files the orchestrator writes (board.py)."""

import json
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

MAIN_BRANCH = "master"
REQUIREMENT_FILE = re.compile(r"^requirements/(REQ-[0-9]{3,})-[^/]+\.md$")
BRANCH = re.compile(r"^REQ-[0-9]{3,}-[a-z0-9]+(-[a-z0-9]+)*$")
STATUS_FILE = re.compile(r"^REQ-[0-9]{3,}\.json$")
# a running pipeline silent for longer than this was killed before it could record its end
HEARTBEAT_TIMEOUT_MS = 90_000

COLUMNS = [
    {"id": "todo", "title": "Todo"},
    {"id": "progress", "title": "In progress"},
    {"id": "review", "title": "In review", "hint": "by the agents"},
    {"id": "approval", "title": "Waiting for approval", "hint": "by you"},
    {"id": "done", "title": "Done"},
]

STAGE_COLUMN = {
    "check": "progress",
    "implement": "progress",
    "fix": "progress",
    "test": "review",
    "validate": "approval",
    "merge": "review",
    "regression": "review",
}

STAGE_NAME = {
    "check": "the consistency check",
    "implement": "the implementation",
    "fix": "the fix",
    "test": "the candidate test",
    "validate": "the validation",
    "merge": "the merge",
    "regression": "the regression tests",
}

FILE_STATUS = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed", "C": "copied", "T": "type changed"}
# the product's own git configuration must not change the output, nor run a program of its own
DIFF = ["diff", "-M", "--no-color", "--no-ext-diff", "--no-textconv"]


def git(repo: Path, *args: str) -> str:
    """--no-optional-locks: never take the index lock that the orchestrator, working in the same checkout,
    may need."""
    result = subprocess.run(["git", "-C", str(repo), "--no-optional-locks", *args],
                            capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def git_or_empty(repo: Path, *args: str) -> str:
    """For a command that may fail for want of something to read, such as a repository without any commit."""
    try:
        return git(repo, *args)
    except RuntimeError:
        return ""


def epoch_ms(iso: str | None) -> float:
    """NaN when it is not a date: every comparison with it is false. Python 3.10 does not read the Z of GitHub."""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000
    except (AttributeError, ValueError):
        return float("nan")


def natural_key(card: dict) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"([0-9]+)", card["id"])]


def without_none(value: dict) -> dict:
    return {key: item for key, item in value.items() if item is not None}


def parse_requirement(text: str) -> dict:
    frontmatter = re.match(r"---\n([\s\S]*?)\n---\n", text)

    def field(name: str) -> str | None:
        found = re.search(rf"^{name}:[ \t]*(.*?)[ \t]*$", frontmatter.group(1) if frontmatter else "", re.M)
        value = re.sub(r"^([\"'])(.*)\1$", r"\2", found.group(1)) if found else ""
        return value or None

    body = text[frontmatter.end():] if frontmatter else text
    start = re.search(r"^## Description[ \t]*\n", body, re.M)
    description = re.sub(r"^# .*\n", "", body, count=1, flags=re.M)
    if start:
        description = body[start.end():]
        following = re.search(r"^## ", description, re.M)
        if following:
            description = description[:following.start()]
    return {"title": field("title") or "", "kind": field("kind"), "description": description.strip()}


def activity(status: dict) -> str | None:
    stage = status.get("stage")
    if stage == "fix":
        return {"CONFLICT": "Resolving a merge conflict", "REJECTED": "Applying your review",
                "REVISED": "Applying the revised requirement"}.get(status.get("test_verdict"),
                                                                     "Fixing the failed test")
    return {
        "check": "Checking consistency",
        "implement": "Implementing",
        "test": "Testing the candidate merge",
        "validate": "Waiting for your approval",
        "merge": "Merging into master",
        "regression": "Running the regression tests",
    }.get(stage)


def place(status: dict | None, pending: bool, merged: bool, now: float) -> dict | None:
    """The column of a requirement. pending: it has a change not merged yet (an uncommitted file, or an
    unmerged branch). A requirement with neither a pending change nor a merged version has no card."""
    state = status.get("state") if status else None
    if state == "running" and now - epoch_ms(status.get("beat")) < HEARTBEAT_TIMEOUT_MS:
        return {"column": STAGE_COLUMN[status["stage"]], "state": "running", "activity": activity(status),
                "since": status.get("since")}
    if state == "waiting" and pending:
        return {"column": "approval", "state": "waiting", "activity": activity(status), "since": status.get("since")}
    broken = state in ("failed", "running")
    ended = "Stopped during" if state == "failed" else "Interrupted during"
    if pending:
        if status and broken:
            since = status.get("since") if state == "failed" else status.get("beat")
            return {"column": STAGE_COLUMN[status["stage"]], "state": "stopped",
                    "activity": f"{ended} {STAGE_NAME[status['stage']]}", "since": since}
        return {"column": "todo", "state": "idle", "activity": "Not started"}
    if not merged:
        return None
    if status and broken and status.get("stage") == "regression":
        outcome = "failed" if state == "failed" else "were interrupted"
        return {"column": "done", "state": "stopped", "activity": f"Merged, but the regression tests {outcome}",
                "since": status.get("since")}
    return {"column": "done", "state": "idle", "activity": "Merged"}


# a card of the Todo column whose issue the issue-editor rewrites from your comment, before it comes back to Todo
WRITING = {"column": "review", "state": "running", "activity": "Rewriting the issue from your comment"}

FIX_REASON = {"CONFLICT": "fix: merge conflict", "REJECTED": "fix: your remarks",
              "REVISED": "fix: revised requirement"}
STAGE_REASON = {"check": "check", "implement": "implementation", "test": "implementation", "merge": "merging",
                "regression": "after merge"}


def is_writing(decisions: dict, issue: int) -> bool:
    return (decisions["taken"].get(f"#{issue}") or {}).get("decision") == "edit"


def reason(placement: dict, status: dict | None, update: bool) -> str:
    """Why a card is in its column, in a word or two, whatever its state: its first tag."""
    column, stage = placement["column"], (status or {}).get("stage")
    if placement is WRITING:
        return "writing"
    if column == "todo":
        return "update" if update else "new"
    if column == "approval":
        return "your approval"
    if column == "done":
        return "after merge" if placement["state"] == "stopped" else "merged"
    if stage == "fix":
        return FIX_REASON.get((status or {}).get("test_verdict"), "fix: failed test")
    return STAGE_REASON.get(stage, stage or "")


def changes(repo: Path, base: str, branch: str) -> dict:
    """What a branch changes since it left master: `git diff master...<branch>`, the diff shown before a
    merge is approved."""
    span = f"{base}...{branch}"
    names = git(repo, *DIFF, "--name-status", "-z", span).split("\0")
    counts = git(repo, *DIFF, "--numstat", "-z", span).split("\0")
    files = []
    # "<status>\0<path>\0", or "R<score>\0<from>\0<path>\0" for a rename or a copy
    i = 0
    while i < len(names) and names[i]:
        letter = names[i][0]
        i += 1
        source = None
        if letter in ("R", "C"):
            source = names[i]
            i += 1
        files.append(without_none({"path": names[i], "from": source, "status": FILE_STATUS.get(letter, "modified")}))
        i += 1
    # the same files in the same order: "<added>\t<removed>\t<path>\0", or "<added>\t<removed>\t\0<from>\0<path>\0";
    # "-" instead of the counts for a binary file
    i = 0
    for file in files:
        if i >= len(counts) or not counts[i]:
            break
        added, removed, path = counts[i].split("\t", 2)
        i += 1
        if path == "":
            i += 2
        if added != "-":
            file.update(added=int(added), removed=int(removed))
    return {"files": files, "added": sum(file.get("added", 0) for file in files),
            "removed": sum(file.get("removed", 0) for file in files)}


class BoardReader:
    def __init__(self, product: Path, state_dir: Path, product_name: str):
        self.product = product
        self.state_dir = state_dir
        self.product_name = product_name
        self.parsed: dict[str, dict] = {}

    def read(self, decisions: dict) -> dict:
        """decisions: what Decisions.snapshot gives, the decisions taken on the board."""
        now = time.time() * 1000
        merged = self.requirement_blobs(MAIN_BRANCH)
        changed = self.changed_requirements()
        branches = self.unmerged_branches()
        statuses = self.statuses()
        issues = self.issues()
        cards = {column["id"]: [] for column in COLUMNS}
        ids = list(dict.fromkeys([*merged, *changed, *branches]))
        # a card of the Todo column can be started or commented on the board, as "factory.sh start|edit <issue>",
        # while its issue is open
        open_issues = {issue["number"] for issue in issues}
        # the issues a pipeline was started on: issue 12 is REQ-012. Reopened once its requirement is merged, it
        # asks for an update, not started until a change of REQ-012 is pending again.
        started: set[int] = set()
        # the issues whose pipeline ended, and when: issues.json may still list them until the next sync
        ended: dict[int, float] = {}
        for rid in ids:
            status = statuses.get(rid)
            candidates = branches.get(rid, [])
            branch = next((name for name in candidates if status and name == status.get("branch")),
                          candidates[0] if candidates else None)
            requirement = changed.get(rid) or (self.on_branch(branch, rid) if branch else None) \
                or self.blob(merged.get(rid))
            pending = rid in changed or branch is not None
            placement = place(status, pending, rid in merged, now)
            if not placement:
                continue
            running = placement["state"] in ("running", "waiting")
            if pending or running:
                started.add(int(rid.removeprefix("REQ-")))
                if status and status.get("issue"):
                    started.add(status["issue"])
            elif status and status.get("issue") and status.get("state") == "done":
                ended[status["issue"]] = epoch_ms(status.get("since"))
            attempt = None
            if status and status.get("stage") in ("test", "fix") and status.get("max_attempts"):
                attempt = f"{status.get('attempt')}/{status['max_attempts']}"
            waiting = placement["state"] == "waiting" and branch is not None
            refusal = decisions["refused"].get(branch) if branch else None
            refused = None
            if waiting and refusal and epoch_ms(refusal["at"]) >= epoch_ms(placement.get("since") or ""):
                refused = refusal["message"]
            number = int(rid.removeprefix("REQ-"))
            start_issue = number if placement["column"] == "todo" and number in open_issues else None
            # a merged requirement whose issue is closed: the board can rewrite the issue from a comment and
            # reopen it, to update the requirement
            edit_issue = number if placement["column"] == "done" and number not in open_issues else None
            issue_key = f"#{number}" if start_issue or edit_issue else None
            if issue_key in decisions["refused"]:
                refused = decisions["refused"][issue_key]["message"]
            update = rid in merged and (pending or (running and (status or {}).get("command") == "update"))
            if issue_key and is_writing(decisions, number):
                placement = WRITING
            cards[placement["column"]].append(without_none({
                "id": rid,
                "reason": reason(placement, status, update),
                "title": (requirement or {}).get("title") or branch or rid,
                "description": (requirement or {}).get("description", ""),
                "kind": (status or {}).get("kind") or (requirement or {}).get("kind"),
                "update": update,
                "branch": branch or ((status or {}).get("branch") if running else None),
                "activity": placement["activity"],
                "state": placement["state"],
                "since": placement.get("since"),
                "attempt": attempt,
                "report": (status or {}).get("report"),
                "pullRequest": (status or {}).get("pr_url"),
                "changes": changes(self.product, MAIN_BRANCH, branch) if waiting else None,
                "decision": decisions["taken"].get(issue_key or branch) if issue_key or branch else None,
                # a refusal older than the wait is about a former wait of the branch
                "refused": refused,
                "startIssue": start_issue,
                "editIssue": edit_issue,
            }))
        for issue in issues:
            number = issue["number"]
            if number in started or epoch_ms(issue.get("updatedAt")) <= ended.get(number, float("nan")):
                continue
            refusal = decisions["refused"].get(f"#{number}")
            update = f"REQ-{number:03d}" in merged
            placement = WRITING if is_writing(decisions, number) else {"column": "todo", "state": "idle",
                                                                        "activity": "Not started"}
            cards[placement["column"]].append(without_none({
                "id": f"#{number}",
                "reason": reason(placement, None, update),
                "title": issue["title"],
                "description": issue["body"].strip(),
                "update": update,
                "activity": placement["activity"],
                "state": placement["state"],
                "issue": issue["url"],
                # a start or a comment taken on the board, until it is applied, and why the factory refused the
                # last one
                "decision": decisions["taken"].get(f"#{number}"),
                "refused": refusal["message"] if refusal else None,
                "startIssue": number,
            }))
        # an issue being created from a need written on the board: in review, until it comes in Todo as #N
        for key, taken in decisions["taken"].items():
            if taken["decision"] != "new":
                continue
            text = taken.get("text", "").strip()
            first = text.splitlines()[0] if text else ""
            cards["review"].append({
                "id": key,
                "draft": True,
                "reason": "writing",
                "title": first if len(first) <= 80 else first[:79] + "…",
                "description": text,
                "update": False,
                "activity": "Writing the issue from your need",
                "state": "running",
                "decision": {"decision": "new", "state": taken["state"]},
            })
        return {
            "product": self.product_name,
            "decide": True,
            "columns": [{**column, "cards": sorted(cards[column["id"]], key=natural_key,
                                                   reverse=column["id"] == "done")}
                        for column in COLUMNS],
        }

    def diff(self, branch: str) -> list[dict] | None:
        """The diff of a REQ-* branch of the product, file by file."""
        if not BRANCH.match(branch) or not git_or_empty(
                self.product, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
            return None
        span = f"{MAIN_BRANCH}...{branch}"
        return [{**file, "patch": git(self.product, *DIFF, span, "--",
                                      *([file["from"], file["path"]] if "from" in file else [file["path"]]))}
                for file in changes(self.product, MAIN_BRANCH, branch)["files"]]

    def requirement_blobs(self, ref: str) -> dict[str, str]:
        """The requirement files of a commit, by ID: their blob."""
        blobs = {}
        for entry in git_or_empty(self.product, "ls-tree", "-z", ref, "requirements/").split("\0"):
            meta, _, path = entry.partition("\t")
            match = REQUIREMENT_FILE.match(path)
            if match:
                blobs[match.group(1)] = meta.split(" ")[2]
        return blobs

    def blob(self, sha: str | None) -> dict | None:
        if not sha:
            return None
        if sha not in self.parsed:
            self.parsed[sha] = parse_requirement(git(self.product, "cat-file", "blob", sha))
        return self.parsed[sha]

    def on_branch(self, branch: str, rid: str) -> dict | None:
        return self.blob(self.requirement_blobs(branch).get(rid))

    def changed_requirements(self) -> dict[str, dict]:
        """Requirements written or edited in the main checkout and not committed yet."""
        changed = {}
        entries = git_or_empty(self.product, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                               "--", "requirements/").split("\0")
        i = 0
        while i < len(entries):
            code, match = entries[i][:2], REQUIREMENT_FILE.match(entries[i][3:])
            if code.startswith(("R", "C")):
                i += 1  # the original path follows
            i += 1
            if not match or "D" in code:
                continue
            try:
                changed[match.group(1)] = parse_requirement((self.product / match.group(0)).read_text(encoding="utf-8"))
            except OSError:
                pass  # removed in the meantime
        return changed

    def unmerged_branches(self) -> dict[str, list[str]]:
        """The REQ-* branches not merged into master, by requirement ID."""
        branches: dict[str, list[str]] = {}
        names = git_or_empty(self.product, "branch", "--no-merged", MAIN_BRANCH, "--format=%(refname:short)",
                             "--list", "REQ-*")
        for name in names.split("\n"):
            match = re.match(r"^REQ-[0-9]{3,}(?=-)", name)
            if match:
                branches.setdefault(match.group(0), []).append(name)
        return branches

    def issues(self) -> list[dict]:
        try:
            return json.loads((self.state_dir / "board" / "issues.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []  # the product is not on GitHub, or its issues were not read yet

    def statuses(self) -> dict[str, dict]:
        statuses = {}
        folder = self.state_dir / "board"
        for file in sorted(folder.glob("REQ-*.json")) if folder.is_dir() else []:
            if not STATUS_FILE.match(file.name):
                continue
            try:
                status = json.loads(file.read_text(encoding="utf-8"))
                statuses[status["id"]] = status
            except (OSError, ValueError, KeyError):
                pass  # being replaced
        return statuses
