"""Runs the Claude Code agents of .claude/agents headless, with `claude -p` (no API key: the
agents use the Claude Code login of the user)."""

import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .console import FactoryError, info
from .gitops import assert_main_ready, sha_of
from .settings import MAIN_BRANCH, REPORT_DIR, ROOT


@dataclass
class AgentResult:
    verdict: str
    branch: str
    kind: str
    report: str


def save_report(name: str, text: str) -> str:
    path = REPORT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{name}.md"
    path.write_text(text + "\n")
    return str(path)


def last_value(label: str, value_pattern: str, text: str) -> str:
    values = re.findall(rf"{label}:[ \t]*({value_pattern})", text)
    return values[-1] if values else ""


def run_agent(agent: str, prompt: str, workdir: Path, report_name: str, permission_mode: str) -> AgentResult:
    # git push is denied here, not in .claude/settings.json, so that the user's own sessions may push.
    info(f"-> agent '{agent}' in {workdir}")
    output = subprocess.run(
        ["claude", "-p", "--agent", agent, "--permission-mode", permission_mode,
         "--disallowedTools", "Bash(git push:*)", "--output-format", "text"],
        input=prompt, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    ).stdout
    result = AgentResult(
        verdict=last_value("VERDICT", r"[A-Z]+", output) or "NONE",
        branch=last_value("BRANCH", r"\S+", output).replace("`", ""),
        kind=last_value("KIND", r"[a-z]+", output),
        report=save_report(report_name, output),
    )
    info(f"   verdict: {result.verdict}   report: {result.report}")
    return result


def run_on_main(agent: str, prompt: str, report_name: str, permission_mode: str,
                allowed: str | None = None) -> AgentResult:
    """Runs an agent that works on its own branch from the main checkout, and makes sure it did
    not touch master. allowed: in update mode, the edited requirement the implementer takes to its branch."""
    assert_main_ready(allowed)
    before = sha_of(MAIN_BRANCH)
    result = run_agent(agent, prompt, ROOT, report_name, permission_mode)
    assert_main_ready(allowed)
    after = sha_of(MAIN_BRANCH)
    if before != after:
        raise FactoryError(
            f"The {agent} moved {MAIN_BRANCH} ({before} -> {after}). "
            f"Only the orchestrator may update {MAIN_BRANCH}. Inspect it before going on."
        )
    return result
