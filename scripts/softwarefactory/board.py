"""Where each requirement stands in the factory, for the dashboard (dashboard/): one JSON file per
requirement in BOARD_DIR, rewritten when its pipeline enters a stage, gets a report or ends, and
issues.json, the open issues of a product on GitHub, for those no pipeline was started on.

While a pipeline runs, a heartbeat rewrites its file every HEARTBEAT seconds: the dashboard takes a
running pipeline whose heartbeat stopped for one that was killed (it could not record its end)."""

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .settings import BOARD_DIR

HEARTBEAT = 20
REPLACE_ATTEMPTS = 20
# the fields of the graph state the dashboard shows
STATE_FIELDS = ("command", "branch", "kind", "attempt", "max_attempts", "test_verdict", "issue", "pr_url")

_lock = threading.Lock()
_status: dict = {}
_heartbeat: threading.Thread | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _replace(name: str, value: dict | list) -> None:
    BOARD_DIR.mkdir(parents=True, exist_ok=True)
    partial = BOARD_DIR / f".{name}.{os.getpid()}"
    partial.write_text(json.dumps(value, indent=2) + "\n")
    # on Windows, replacing a file fails while another process, such as the dashboard, has it open
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(partial, BOARD_DIR / name)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.05)


def _write() -> None:
    _status["beat"] = _now()
    _replace(f"{_status['id']}.json", _status)


def record_issues(issues: list[dict]) -> None:
    _replace("issues.json", issues)


def _beat() -> None:
    while True:
        time.sleep(HEARTBEAT)
        with _lock:
            if _status.get("state") == "running":
                _write()


def begin(rid: str) -> None:
    """A pipeline starts, or resumes after a human decision, on the requirement rid."""
    global _heartbeat
    with _lock:
        _status.clear()
        _status["id"] = rid
    if _heartbeat is None:
        _heartbeat = threading.Thread(target=_beat, name="board-heartbeat", daemon=True)
        _heartbeat.start()


def enter(stage: str, state: dict) -> None:
    """The pipeline enters a stage: check, implement, test, validate, fix, merge or regression.
    Nothing is recorded for a pipeline without a requirement (regress alone)."""
    with _lock:
        if "id" in _status:
            _status.update({field: state[field] for field in STATE_FIELDS if field in state})
            _status.update(stage=stage, state="running", since=_now())
            _write()


def report(path: Path) -> None:
    with _lock:
        if "stage" in _status:
            _status["report"] = path.name
            _write()


def end(outcome: str) -> None:
    """outcome: done, failed, or waiting (for a human)."""
    with _lock:
        if "stage" in _status:
            _status.update(state=outcome, since=_now())
            _write()
        _status.clear()
