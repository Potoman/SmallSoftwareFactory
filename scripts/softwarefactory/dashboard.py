"""Starts and stops the dashboard (dashboard/), a board of the product's requirements served on
localhost by a container. The container reads the product and its runtime state (STATE_DIR), both
mounted read-only, and keeps running once started: it is removed when it is stopped.

The only thing the container writes is a decision taken on the board, in DECISIONS_DIR: it cannot apply
it, since approve and reject need the agents and the git of the host. The decision runner, a process
of the host started with the container, applies them, as "factory.sh approve|reject" would: in
DECISIONS_DIR, <branch>.json waits for it, <branch>.applying is being applied, <branch>.error says why
the orchestrator refused it, and .runner-<pid> is its heartbeat. When the product is on GitHub, it also
runs "factory.sh sync" again and again, for the open issues and the pull requests merged or closed there."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import github
from .console import FactoryError, info, ok
from .settings import BRANCH_PATTERN, DECISIONS_DIR, PRODUCT, ROOT, STATE_DIR

SOURCE = ROOT / "dashboard"
LABEL = "sf.dashboard=1"
DEFAULT_PORT = 8085
RUNNER_LOG = STATE_DIR / "decisions.log"
RUNNER_LOG_MAX_BYTES = 5_000_000
SYNC_OUTPUT = DECISIONS_DIR / f".sync-{os.getpid()}.output"
POLL_SECONDS = 2
SYNC_SECONDS = 60
# a runner silent for longer is dead (dashboard/src/server/decisions.ts)
RUNNER_TIMEOUT_SECONDS = 10
EXIT_REFUSED = 2


def engine() -> str:
    found = shutil.which("docker") or shutil.which("podman")
    if not found:
        raise FactoryError("The dashboard runs in a container: Docker or Podman is required.")
    return found


def image_tag() -> str:
    """Tagged with a hash of its sources, so that the image is built once per version of the factory."""
    digest = hashlib.sha256()
    for path in sorted(SOURCE.rglob("*")):
        relative = path.relative_to(SOURCE)
        if path.is_file() and relative.parts[0] not in ("node_modules", "dist"):
            digest.update(str(relative).encode() + b"\0" + path.read_bytes())
    return f"sf-dashboard:{digest.hexdigest()[:12]}"


def container_name(port: int) -> str:
    return f"sf-dashboard-{port}"


def stop_hint(port: int) -> str:
    return "factory.sh dashboard stop" + ("" if port == DEFAULT_PORT else f" --port {port}")


def start(port: int) -> None:
    """Replaces the dashboard already served on this port, whatever its product."""
    docker = engine()
    subprocess.run([docker, "rm", "-f", container_name(port)], capture_output=True)
    tag = image_tag()
    if subprocess.run([docker, "image", "inspect", tag], capture_output=True).returncode != 0:
        info(f"Building the dashboard image {tag} (once per version of the factory)...")
        if subprocess.run([docker, "build", "--label", LABEL, "-t", tag, str(SOURCE)]).returncode != 0:
            raise FactoryError("Cannot build the dashboard image.")
        previous = subprocess.run(
            [docker, "images", "--filter", f"label={LABEL}", "--format", "{{.Repository}}:{{.Tag}}"],
            capture_output=True, text=True,
        ).stdout.split()
        for ref in previous:
            if ref != tag and "<none>" not in ref:
                # fails, and keeps the image, while a dashboard on another port still uses it
                subprocess.run([docker, "rmi", ref], capture_output=True)
    DECISIONS_DIR.mkdir(parents=True, exist_ok=True)
    # the container runs as the user, to write in DECISIONS_DIR
    user = ["--user", f"{os.getuid()}:{os.getgid()}"]
    if Path(docker).name == "podman":
        user.insert(0, "--userns=keep-id")
    run = subprocess.run(
        [docker, "run", "-d", "--rm", "--init", "--name", container_name(port), *user,
         "--label", LABEL,
         "-p", f"127.0.0.1:{port}:{DEFAULT_PORT}",
         "-v", f"{PRODUCT}:/product:ro", "-v", f"{STATE_DIR}:/state:ro", "-v", f"{DECISIONS_DIR}:/state/decisions",
         "-e", f"SF_PRODUCT_NAME={PRODUCT.name}", tag],
        capture_output=True, text=True,
    )
    if run.returncode != 0:
        raise FactoryError(f"Cannot start the dashboard:\n{run.stderr.strip()}")
    wait_until_served(port)
    start_runner(run.stdout.strip())
    ok(f"Dashboard of {PRODUCT}: http://localhost:{port}")
    info(f"It runs until you stop it: {stop_hint(port)}")


def wait_until_served(port: int) -> None:
    no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(50):
        try:
            no_proxy.open(f"http://localhost:{port}/api/board", timeout=1).close()
            return
        except OSError:
            time.sleep(0.2)
    raise FactoryError(f"The dashboard does not answer on port {port}.")


def stop(port: int) -> None:
    """Its decision runner ends by itself, once the decision it applies, if any, is applied."""
    docker = engine()
    # checked first: rm -f succeeds as well when there is no such container
    if subprocess.run([docker, "container", "inspect", container_name(port)], capture_output=True).returncode != 0:
        info(f"No dashboard was running on port {port}.")
        return
    subprocess.run([docker, "rm", "-f", container_name(port)], capture_output=True)
    ok(f"Dashboard on port {port} stopped.")


# ---------------------------------------------------------------- decision runner

@dataclass
class Applying:
    process: subprocess.Popen
    branch: str
    kind: str
    file: Path
    output: Path


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path: Path, value: dict) -> None:
    partial = path.with_name(f".{path.name}.partial")
    partial.write_text(json.dumps(value))
    os.replace(partial, path)


def start_runner(container: str) -> None:
    """One runner per dashboard container: it ends with it. Its session is its own, so that it outlives
    this command and the Claude Code session that ran it."""
    if RUNNER_LOG.exists() and RUNNER_LOG.stat().st_size > RUNNER_LOG_MAX_BYTES:
        os.replace(RUNNER_LOG, RUNNER_LOG.with_suffix(".log.old"))
    with RUNNER_LOG.open("a") as log:
        subprocess.Popen(
            [sys.executable, "-m", "softwarefactory", "decisions", container],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )


def running(docker: str, container: str) -> bool:
    inspect = subprocess.run([docker, "container", "inspect", "--format", "{{.State.Running}}", container],
                             capture_output=True, text=True)
    return inspect.returncode == 0 and inspect.stdout.strip() == "true"


def log(text: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}", flush=True)


def take(pending: Path) -> Applying | None:
    """Starts "factory.sh approve|reject" for a decision. Its file is renamed first: of two runners
    (two dashboards of the product), only one takes it."""
    branch = pending.stem
    file = pending.with_suffix(".applying")
    try:
        os.rename(pending, file)
    except FileNotFoundError:
        return None
    try:
        decision = json.loads(file.read_text())
        kind, comment = decision["decision"], decision.get("comment", "").strip()
    except (OSError, ValueError, KeyError, AttributeError):
        decision, kind, comment = {}, "", ""
    if not BRANCH_PATTERN.match(branch) or kind not in ("approve", "reject") or (kind == "reject" and not comment):
        log(f"{branch}: invalid decision ignored")
        file.unlink(missing_ok=True)
        return None
    output = DECISIONS_DIR / f".{branch}.output"
    with output.open("w") as stream:
        process = subprocess.Popen(
            [sys.executable, "-m", "softwarefactory", kind, branch, *([comment] if kind == "reject" else [])],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
        )
    write_json(file, {**decision, "pid": process.pid})
    log(f"{branch}: {kind} started (pid {process.pid})")
    return Applying(process, branch, kind, file, output)


def finish(applying: Applying) -> None:
    """A decision the orchestrator refused (exit code 2) is reported on its card; the outcome of the
    others is on the board already."""
    code = applying.process.wait()
    text = applying.output.read_text(errors="replace") if applying.output.exists() else ""
    log(f"{applying.branch}: exit code {code}\n{text}")
    if code == EXIT_REFUSED:
        lines = [line for line in text.splitlines() if line.strip()]
        errors = [line.removeprefix("ERROR: ") for line in lines if line.startswith("ERROR: ")]
        message = "\n".join(errors or lines[-15:]) or f"factory.sh {applying.kind} stopped with exit code {code}."
        write_json(DECISIONS_DIR / f"{applying.branch}.error", {"at": now(), "message": message})
    applying.output.unlink(missing_ok=True)
    applying.file.unlink(missing_ok=True)


def start_sync() -> subprocess.Popen:
    with SYNC_OUTPUT.open("w") as stream:
        return subprocess.Popen([sys.executable, "-m", "softwarefactory", "sync"],
                                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)


def finish_sync(code: int, previous: str) -> str:
    """Logs what sync did, once: its first line only names the product, and an error (GitHub out of reach)
    comes back at each call."""
    text = SYNC_OUTPUT.read_text(errors="replace")
    SYNC_OUTPUT.unlink(missing_ok=True)
    if len(text.splitlines()) > 1 and text != previous:
        log(f"sync: exit code {code}\n{text}")
    return text


def forget_dead(current: Applying | None) -> None:
    """What a runner that was killed left: its heartbeat, and its decisions once their process is over."""
    for file in DECISIONS_DIR.glob("*.applying"):
        if current and file == current.file:
            continue
        try:
            pid = json.loads(file.read_text())["pid"]
        except (OSError, ValueError, KeyError):
            pid = 0
        if not pid or not pid_alive(pid):
            file.unlink(missing_ok=True)
    for file in DECISIONS_DIR.glob(".runner-*"):
        pid = file.name.removeprefix(".runner-")
        if pid.isdigit() and not pid_alive(int(pid)):
            file.unlink(missing_ok=True)


def serve_decisions(container: str) -> None:
    """The decision runner of a dashboard container: while it runs, applies the decisions taken on the
    dashboards of the product, one at a time, and follows its pull requests. Once the container is gone,
    it ends as soon as what it runs, if anything, is over."""
    docker = engine()
    DECISIONS_DIR.mkdir(parents=True, exist_ok=True)
    heartbeat = DECISIONS_DIR / f".runner-{os.getpid()}"
    log(f"decision runner {os.getpid()} started for {PRODUCT}, container {container[:12]}")
    current: Applying | None = None
    syncing: subprocess.Popen | None = None
    synced, sync_text = 0.0, ""
    try:
        while True:
            served = running(docker, container)
            if served:
                write_json(heartbeat, {"pid": os.getpid(), "beat": now()})
            else:
                heartbeat.unlink(missing_ok=True)
            if current and current.process.poll() is not None:
                finish(current)
                current = None
            if syncing and syncing.poll() is not None:
                sync_text = finish_sync(syncing.returncode, sync_text)
                syncing, synced = None, time.monotonic()
            forget_dead(current)
            if not served and not current and not syncing:
                break
            if served and not syncing and time.monotonic() - synced >= SYNC_SECONDS and github.repo():
                syncing = start_sync()
            if served and not current:
                for pending in sorted(DECISIONS_DIR.glob("REQ-*.json")):
                    current = take(pending)
                    if current:
                        break
            time.sleep(POLL_SECONDS)
    finally:
        heartbeat.unlink(missing_ok=True)
    log(f"decision runner {os.getpid()} ended: its dashboard was stopped")
