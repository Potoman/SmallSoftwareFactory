"""The dashboard: a board of the product's requirements, served on localhost by a process of its own that
keeps running once started, until it is stopped. Its page (dashboard/dist/) is built from dashboard/src/
and committed: nothing is built when it starts.

A decision taken on the board is applied by the server, as "factory.sh approve|reject" would, one at a
time, and an issue of the Todo column created, started or commented on the board as "factory.sh
new|start|edit" would, at once: the pipelines of a product run side by side. When the product is on GitHub, it also runs "factory.sh sync" again and again, for the open
issues and the pull requests merged or closed there."""

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import github
from .board_view import BoardReader, without_none
from .console import FactoryError, info, ok
from .settings import BRANCH_PATTERN, PRODUCT, REPORT_DIR, ROOT, STATE_DIR

PAGE = ROOT / "dashboard" / "dist"
DEFAULT_PORT = 8085
# one file per port, whatever the product: <port>.json, with the pid of its server and the token that stops it
SERVERS_DIR = STATE_DIR.parent / "dashboards"
LOG = STATE_DIR / "dashboard.log"
LOG_MAX_BYTES = 5_000_000
POLL_SECONDS = 2
SYNC_SECONDS = 60
EXIT_REFUSED = 2
MAX_COMMENT_LENGTH = 20_000
MAX_BODY_BYTES = 64 * 1024
# Only requests made to localhost are served: a web page cannot read the board by pointing a domain of its
# own at this address (DNS rebinding).
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
REPORT_PATH = re.compile(r"^/reports/([\w.-]+\.md)$", re.ASCII)
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
}
TEXT = "text/plain; charset=utf-8"
# the address the server listens on: "localhost" may be tried in IPv6 first, which Windows takes a second to refuse
LOCAL_URL = "http://127.0.0.1"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(text: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}", flush=True)


def stop_hint(port: int) -> str:
    return "factory.sh dashboard stop" + ("" if port == DEFAULT_PORT else f" --port {port}")


def server_file(port: int) -> Path:
    return SERVERS_DIR / f"{port}.json"


def detached() -> dict:
    """Popen options for a process that outlives this command and the Claude Code session that ran it."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


# ---------------------------------------------------------------- start and stop

def start(port: int) -> None:
    """Replaces the dashboard already served on this port, whatever its product."""
    if not (PAGE / "index.html").is_file():
        raise FactoryError(f"The dashboard page is missing: {PAGE} (see the Dashboard section of README.md).")
    stop(port, quiet=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > LOG_MAX_BYTES:
        try:
            os.replace(LOG, LOG.with_suffix(".log.old"))
        except OSError:
            pass  # on Windows, while the dashboard of the product on another port still writes in it
    with LOG.open("a", encoding="utf-8") as stream:
        server = subprocess.Popen(
            [sys.executable, "-m", "softwarefactory", "serve-dashboard", "--port", str(port)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, **detached(),
        )
    for _ in range(50):
        if server.poll() is not None:
            raise FactoryError(f"The dashboard did not start{in_use_hint(port)}. See {LOG}.")
        # the pid the server recorded, not server.pid: on Windows, the python.exe of a virtual environment is
        # a launcher that runs the interpreter in a child process
        pid = (recorded(port) or {}).get("pid")
        if pid and served_by(port) == pid:
            ok(f"Dashboard of {PRODUCT}: http://localhost:{port}")
            info(f"It runs until you stop it: {stop_hint(port)}")
            return
        time.sleep(0.2)
    raise FactoryError(f"The dashboard does not answer on port {port}. See {LOG}.")


def in_use_hint(port: int) -> str:
    """Why the port may be taken: the factory ran its dashboard in a container before, and that container
    outlives an update of the factory."""
    former = f"sf-dashboard-{port}"
    for engine in filter(None, (shutil.which("docker"), shutil.which("podman"))):
        if subprocess.run([engine, "container", "inspect", former], capture_output=True).returncode == 0:
            return (f": port {port} is taken by the dashboard of a former version of the factory, "
                    f"stop it with {Path(engine).stem} rm -f {former}")
    return f" (is port {port} in use?)"


def recorded(port: int) -> dict | None:
    try:
        return json.loads(server_file(port).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def served_by(port: int) -> int | None:
    """The pid of the factory's dashboard that answers on this port, if one does."""
    no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with no_proxy.open(f"{LOCAL_URL}:{port}/api/server", timeout=1) as response:
            return int(json.loads(response.read())["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def stop(port: int, quiet: bool = False) -> None:
    """A decision being applied goes on to its end: it runs in a process of its own."""
    server = recorded(port)
    if not server or served_by(port) != server.get("pid"):
        server_file(port).unlink(missing_ok=True)
        if not quiet:
            info(f"No dashboard was running on port {port}.")
        return
    request = urllib.request.Request(f"{LOCAL_URL}:{port}/api/stop", method="POST",
                                     headers={"X-SF-Token": server["token"]})
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5).close()
    except (OSError, urllib.error.HTTPError) as exc:
        raise FactoryError(f"Cannot stop the dashboard on port {port}: {exc}") from None
    for _ in range(50):
        if served_by(port) is None:
            break
        time.sleep(0.1)
    if not quiet:
        ok(f"Dashboard on port {port} stopped.")


# ---------------------------------------------------------------- decisions

REVIEWS = ("approve", "reject")


NEW_KEY = "new"


class Decisions:
    """The decisions taken on the board until they are applied, and the last one the orchestrator refused, by
    branch, by issue ("#12") for a start or a comment of a card of the Todo column, or "new-1", "new-2"… for an
    issue created from the board (its refusal: "new", the last one). The approvals and the rejections are
    applied one at a time, in the order they were taken; the others at once."""

    def __init__(self):
        self.lock = threading.Lock()
        self.taken: dict[str, dict] = {}
        self.refused: dict[str, dict] = {}
        self.running: dict[str, tuple[subprocess.Popen, Path]] = {}
        self.created = 0

    def snapshot(self) -> dict:
        with self.lock:
            return {"taken": {key: {"decision": taken["decision"], "state": taken["state"],
                                    **({"text": taken["comment"]} if taken["decision"] == NEW_KEY else {})}
                              for key, taken in self.taken.items()},
                    "refused": dict(self.refused)}

    def create(self, need: str) -> str:
        """Records the creation of an issue from a need: there may be several at once."""
        with self.lock:
            self.created += 1
            key = f"{NEW_KEY}-{self.created}"
            self.refused.pop(NEW_KEY, None)
            self.taken[key] = {"decision": NEW_KEY, "comment": need, "state": "pending"}
            return key

    def record(self, key: str, decision: str, comment: str) -> bool:
        """False if a decision is recorded for the branch, or the issue, already."""
        with self.lock:
            if key in self.taken:
                return False
            self.refused.pop(key, None)
            self.taken[key] = {"decision": decision, "comment": comment, "state": "pending"}
            return True

    def step(self) -> None:
        """Ends the decisions applied whose process is over, then starts the pending starts and comments, and
        the next approval or rejection if none is applied."""
        with self.lock:
            for key, (process, output) in list(self.running.items()):
                if process.poll() is not None:
                    del self.running[key]
                    self.finish(key, process, output)
            reviewing = any(self.taken[key]["decision"] in REVIEWS for key in self.running)
            for key, taken in self.taken.items():
                if taken["state"] != "pending" or (reviewing and taken["decision"] in REVIEWS):
                    continue
                self.running[key] = self.apply(key, taken)
                reviewing = reviewing or taken["decision"] in REVIEWS

    def apply(self, key: str, taken: dict) -> tuple[subprocess.Popen, Path]:
        kind, issue = taken["decision"], key.removeprefix("#")
        arguments = {"start": [issue], "edit": [issue, taken["comment"]], NEW_KEY: [taken["comment"]],
                     "reject": [key, taken["comment"]]}.get(kind, [key])
        output = STATE_DIR / f".{key.replace('#', 'issue-')}.output"
        with output.open("w", encoding="utf-8") as stream:
            process = subprocess.Popen(
                [sys.executable, "-m", "softwarefactory", kind, *arguments],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
            )
        taken["state"] = "applying"
        log(f"{key}: {kind} started (pid {process.pid})")
        return process, output

    def finish(self, key: str, process: subprocess.Popen, output: Path) -> None:
        """A decision the orchestrator refused (exit code 2) is reported on its card; the outcome of the
        others is on the board already."""
        kind, code = self.taken[key]["decision"], process.returncode
        text = output.read_text(encoding="utf-8", errors="replace") if output.exists() else ""
        log(f"{key}: exit code {code}\n{text}")
        if code == EXIT_REFUSED:
            lines = [line for line in text.splitlines() if line.strip()]
            errors = [line.removeprefix("ERROR: ") for line in lines if line.startswith("ERROR: ")]
            message = "\n".join(errors or lines[-15:]) or f"factory.sh {kind} stopped with exit code {code}."
            if kind == NEW_KEY:
                # given back to the empty card of the Todo column, with the need, to fix it and create it again
                self.refused[NEW_KEY] = {"at": now(), "message": message, "text": self.taken[key]["comment"]}
            else:
                self.refused[key] = {"at": now(), "message": message}
        output.unlink(missing_ok=True)
        del self.taken[key]


class Syncing:
    """factory.sh sync every SYNC_SECONDS, when the product is on GitHub."""

    def __init__(self):
        self.output = STATE_DIR / f".sync-{os.getpid()}.output"
        self.process: subprocess.Popen | None = None
        self.ended = 0.0
        self.previous = ""

    def step(self) -> None:
        if self.process and self.process.poll() is not None:
            self.finish(self.process.returncode)
            self.process, self.ended = None, time.monotonic()
        if not self.process and time.monotonic() - self.ended >= SYNC_SECONDS and github.repo():
            with self.output.open("w", encoding="utf-8") as stream:
                self.process = subprocess.Popen([sys.executable, "-m", "softwarefactory", "sync"],
                                                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream,
                                                stderr=subprocess.STDOUT)

    def finish(self, code: int) -> None:
        """Logs what sync did, once: its first line only names the product, and an error (GitHub out of reach)
        comes back at each call."""
        text = self.output.read_text(encoding="utf-8", errors="replace")
        self.output.unlink(missing_ok=True)
        if len(text.splitlines()) > 1 and text != self.previous:
            log(f"sync: exit code {code}\n{text}")
        self.previous = text


# ---------------------------------------------------------------- server

class Dashboard:
    def __init__(self):
        self.board = BoardReader(PRODUCT, STATE_DIR, PRODUCT.name)
        self.decisions = Decisions()
        self.reading = threading.Lock()  # the board reader caches what it parses

    def read(self) -> dict:
        decisions = self.decisions.snapshot()
        with self.reading:
            board = self.board.read(decisions)
        # the empty card on top of the Todo column: an issue is created from the board only on GitHub, where the
        # issues are. The last need the factory refused comes back to it, with why.
        refusal = decisions["refused"].get(NEW_KEY)
        board["create"] = without_none({"available": github.repo() is not None,
                                        "refused": refusal and refusal["message"],
                                        "text": refusal and refusal["text"]})
        return board

    def create(self, need: str) -> str | None:
        """Creates an issue from a need, as "factory.sh new" would. Returns why it is not done, if it is not."""
        need = need.strip()
        if not need:
            return "Write the need first."
        if len(need) > MAX_COMMENT_LENGTH:
            return f"Your need is longer than {MAX_COMMENT_LENGTH} characters."
        if not github.repo():
            return "The origin of the product is not on GitHub, where its issues are."
        self.decisions.create(need)
        return None

    def diff(self, branch: str) -> list[dict] | None:
        with self.reading:
            return self.board.diff(branch)

    def decide(self, branch: str, decision: str, comment: str) -> str | None:
        """Records a decision on a branch waiting for your approval. Returns why it is not recorded, if it is not."""
        comment = comment.strip()
        if decision == "reject" and not comment:
            return "Write what the implementer has to change."
        if len(comment) > MAX_COMMENT_LENGTH:
            return f"Your remarks are longer than {MAX_COMMENT_LENGTH} characters."
        cards = [card for column in self.read()["columns"] for card in column["cards"]]
        card = next((card for card in cards if card.get("branch") == branch), None)
        if not card or card["state"] != "waiting" or not BRANCH_PATTERN.match(branch):
            return f"{branch} is not waiting for your approval."
        if card.get("decision") or not self.decisions.record(branch, decision, comment if decision == "reject" else ""):
            return f"Your decision on {branch} is being applied already."
        return None

    def todo(self, issue: int, decision: str, comment: str = "") -> str | None:
        """Starts the chain on an issue of the Todo column, or rewrites it from a comment, as the issue of a
        requirement of the Done column, then reopened. Returns why it is not done, if it is not."""
        comment = comment.strip()
        if decision == "edit" and not comment:
            return "Write what to change in the issue."
        if len(comment) > MAX_COMMENT_LENGTH:
            return f"Your comment is longer than {MAX_COMMENT_LENGTH} characters."
        cards = [card for column in self.read()["columns"] for card in column["cards"]]
        card = next((card for card in cards if card.get("startIssue") == issue
                     or (decision == "edit" and card.get("editIssue") == issue)), None)
        if not card:
            return f"Issue #{issue} is neither in the Todo column, nor a merged requirement to edit."
        if card.get("decision") or not self.decisions.record(f"#{issue}", decision, comment):
            return f"Your last request on issue #{issue} is being applied already."
        return None


def handler(dashboard: Dashboard, token: str, server_holder: list):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def send(self, status: int, content_type: str, body: str | bytes) -> None:
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, status: int, value) -> None:
            self.send(status, "application/json", json.dumps(value, ensure_ascii=False, separators=(",", ":")))

        def send_file(self, path: Path, content_type: str) -> None:
            try:
                body = path.read_bytes()
            except OSError:
                self.send(404, TEXT, "Not found")
                return
            self.send(200, content_type, body)

        def local(self) -> bool:
            host = urlsplit(f"http://{self.headers.get('Host', '')}").hostname or ""
            return (f"[{host}]" if ":" in host else host) in LOCAL_HOSTS

        def from_board(self) -> bool:
            """A decision is taken by the board's own page only: another site open in the browser can post to
            localhost, but its requests carry its own origin."""
            site = self.headers.get("Sec-Fetch-Site")
            return self.headers.get("Origin") == f"http://{self.headers.get('Host')}" and site in (None, "same-origin")

        def handle_one(self, method: str) -> None:
            if not self.local():
                self.send(403, TEXT, "The dashboard only answers on localhost.")
                return
            url = urlsplit(self.path)
            if method == "POST" and url.path == "/api/decision":
                self.decide()
                return
            if method == "POST" and url.path == "/api/new":
                self.create()
                return
            if method == "POST" and url.path in ("/api/start", "/api/comment"):
                self.todo("start" if url.path == "/api/start" else "edit")
                return
            if method == "POST" and url.path == "/api/stop":
                if not secrets.compare_digest(self.headers.get("X-SF-Token", ""), token):
                    self.send(403, TEXT, "Forbidden")
                    return
                self.send(202, TEXT, "Stopping")
                threading.Thread(target=server_holder[0].shutdown, daemon=True).start()
                return
            if method != "GET":
                self.send(405, TEXT, "Method not allowed")
                return
            if url.path == "/api/server":
                self.send_json(200, {"pid": os.getpid()})
                return
            if url.path == "/api/board":
                self.send_json(200, dashboard.read())
                return
            if url.path == "/api/diff":
                files = dashboard.diff(parse_qs(url.query).get("branch", [""])[0])
                if files is None:
                    self.send(404, TEXT, "No such branch")
                else:
                    self.send_json(200, files)
                return
            report = REPORT_PATH.match(url.path)
            if report:
                self.send_file(REPORT_DIR / report.group(1), TEXT)
                return
            page = PAGE.resolve()
            file = (page / ("index.html" if url.path == "/" else url.path.lstrip("/"))).resolve()
            if page not in file.parents:
                self.send(404, TEXT, "Not found")
                return
            self.send_file(file, TYPES.get(file.suffix, "application/octet-stream"))

        def posted(self) -> dict | None:
            """The JSON object the board's own page posted. None, once the refusal is sent, if it is not one."""
            if not self.from_board():
                self.send(403, TEXT, "Decisions are taken on the board's own page.")
                return None
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                self.send(415, TEXT, "A decision is sent as JSON.")
                return None
            length = int(self.headers.get("Content-Length") or 0)
            request = None
            if 0 < length <= MAX_BODY_BYTES:
                try:
                    request = json.loads(self.rfile.read(length).decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    request = None
            if not isinstance(request, dict):
                self.send(400, TEXT, "Not a decision.")
                return None
            return request

        def decide(self) -> None:
            request = self.posted()
            if request is None:
                return
            branch, decision, comment = (request.get(key) for key in ("branch", "decision", "comment"))
            if not (isinstance(branch, str) and decision in ("approve", "reject") and isinstance(comment, str)):
                self.send(400, TEXT, "Not a decision.")
                return
            refused = dashboard.decide(branch, decision, comment)
            if refused:
                self.send(409, TEXT, refused)
            else:
                self.send_json(202, {"branch": branch, "decision": decision, "comment": comment})

        def create(self) -> None:
            """/api/new: {"need": "..."}."""
            request = self.posted()
            if request is None:
                return
            need = request.get("need")
            if not isinstance(need, str):
                self.send(400, TEXT, "Not a need.")
                return
            refused = dashboard.create(need)
            if refused:
                self.send(409, TEXT, refused)
            else:
                self.send_json(202, {"decision": NEW_KEY})

        def todo(self, decision: str) -> None:
            """/api/start: {"issue": 12}. /api/comment: {"issue": 12, "comment": "..."}."""
            request = self.posted()
            if request is None:
                return
            issue, comment = request.get("issue"), request.get("comment", "")
            # bool is an int in Python
            if not (isinstance(issue, int) and not isinstance(issue, bool) and issue > 0 and isinstance(comment, str)):
                self.send(400, TEXT, "Not an issue.")
                return
            refused = dashboard.todo(issue, decision, comment if decision == "edit" else "")
            if refused:
                self.send(409, TEXT, refused)
            else:
                self.send_json(202, {"issue": issue, "decision": decision})

        def run(self, method: str) -> None:
            try:
                self.handle_one(method)
            except Exception as exc:  # noqa: BLE001 - the page shows the error, the log keeps it
                log(f"error on {method} {self.path}: {exc!r}")
                self.send(500, TEXT, "The dashboard could not read the product.")

        def do_GET(self) -> None:
            self.run("GET")

        def do_POST(self) -> None:
            self.run("POST")

        def do_PUT(self) -> None:
            self.run("PUT")

        def do_DELETE(self) -> None:
            self.run("DELETE")

    return Handler


def serve(port: int) -> None:
    """The dashboard's server, started by start() in a process of its own."""
    dashboard, token, holder = Dashboard(), secrets.token_hex(16), []
    server = ThreadingHTTPServer((urlsplit(LOCAL_URL).hostname, port), handler(dashboard, token, holder))
    server.daemon_threads = True
    holder.append(server)
    SERVERS_DIR.mkdir(parents=True, exist_ok=True)
    server_file(port).write_text(json.dumps({"pid": os.getpid(), "token": token, "product": str(PRODUCT)}),
                                 encoding="utf-8")
    log(f"dashboard {os.getpid()} of {PRODUCT} on port {port}")
    stopping = threading.Event()

    def work() -> None:
        syncing = Syncing()
        while not stopping.is_set():
            try:
                dashboard.decisions.step()
                syncing.step()
            except Exception as exc:  # noqa: BLE001 - one failed round must not stop the decisions for good
                log(f"error in the decisions loop: {exc!r}")
            stopping.wait(POLL_SECONDS)

    threading.Thread(target=work, name="decisions", daemon=True).start()
    try:
        server.serve_forever()
    finally:
        stopping.set()
        server.server_close()
        if (recorded(port) or {}).get("pid") == os.getpid():
            server_file(port).unlink(missing_ok=True)
        log(f"dashboard {os.getpid()} stopped")
