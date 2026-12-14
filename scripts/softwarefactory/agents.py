"""Runs the Claude Code agents of .claude/agents headless, with `claude -p` (no API key: the
agents use the Claude Code login of the user)."""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import board
from .console import FactoryError, info
from .gitops import git_out, requirement_worktree
from .product import product_rules
from .settings import REPORT_DIR, ROOT


@dataclass
class AgentResult:
    verdict: str
    kind: str
    report: str


def save_report(name: str, text: str) -> str:
    path = REPORT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{name}.md"
    path.write_text(text + "\n")
    board.report(path)
    return str(path)


def last_value(label: str, value_pattern: str, text: str) -> str:
    values = re.findall(rf"{label}:[ \t]*({value_pattern})", text)
    return values[-1] if values else ""


def agent_definition(agent: str) -> dict:
    """An agent of .claude/agents in the format of `claude --agents`, followed by the rules it follows
    (the product holds no CLAUDE.md)."""
    _, frontmatter, prompt = (ROOT / ".claude" / "agents" / f"{agent}.md").read_text().split("---\n", 2)
    fields = dict(line.split(":", 1) for line in frontmatter.splitlines() if ":" in line)
    fields = {key.strip(): value.strip() for key, value in fields.items()}
    definition = {"description": fields["description"], "prompt": f"{prompt.strip()}\n\n{product_rules()}"}
    if "tools" in fields:
        definition["tools"] = [tool.strip() for tool in fields["tools"].split(",")]
    if "model" in fields:
        definition["model"] = fields["model"]
    return definition


def command_line_json(value: dict) -> str:
    """JSON whose characters special to cmd.exe are \\u escapes: on Windows, the claude.cmd of an npm install
    passes its arguments through cmd.exe."""
    return re.sub(r"[&|<>^%!]", lambda match: f"\\u{ord(match.group()):04x}", json.dumps(value))


def run_agent(agent: str, prompt: str, workdir: Path, report_name: str, permission_mode: str) -> AgentResult:
    # git push and gh are denied here, not in .claude/settings.json, so that the user's own sessions may use them.
    info(f"-> agent '{agent}' in {workdir}")
    # by its full path: on Windows, a bare name finds an .exe only, not the claude.cmd of an npm install
    command = [shutil.which("claude") or "claude", "-p", "--agent", agent, "--permission-mode", permission_mode,
               "--disallowedTools", "Bash(git push:*)", "Bash(gh:*)", "--output-format", "text"]
    # The product holds no factory file: the agent, its rules and its settings are given on the command line.
    command += ["--agents", command_line_json({agent: agent_definition(agent)}),
                "--settings", str(ROOT / ".claude" / "settings.json")]
    output = subprocess.run(
        command,
        input=prompt, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    ).stdout
    result = AgentResult(
        verdict=last_value("VERDICT", r"[A-Z]+", output) or "NONE",
        kind=last_value("KIND", r"[a-z]+", output),
        report=save_report(report_name, output),
    )
    info(f"   verdict: {result.verdict}   report: {result.report}")
    return result


def run_in_worktree(agent: str, branch: str, prompt: str, report_name: str, permission_mode: str) -> AgentResult:
    """Runs an agent that works on the branch of a requirement, in its worktree, and makes sure it stayed on it
    and, if it is done, committed its work: the branch is what is tested and merged. A blocked agent may leave
    its work there, to be inspected."""
    path = requirement_worktree(branch)
    result = run_agent(agent, prompt, path, report_name, permission_mode)
    if git_out("symbolic-ref", "--quiet", "HEAD", cwd=path) != f"refs/heads/{branch}":
        raise FactoryError(f"The {agent} left {branch} in {path}: it must stay on it. Inspect it before going on.")
    dirty = git_out("status", "--porcelain", "--untracked-files=no", cwd=path)
    if dirty and result.verdict == "DONE":
        raise FactoryError(f"The {agent} left uncommitted changes in {path}. Inspect it before going on:\n{dirty}")
    return result
