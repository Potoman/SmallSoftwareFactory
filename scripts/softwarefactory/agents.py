"""Runs the Claude Code agents of .claude/agents headless, with `claude -p` (no API key: the
agents use the Claude Code login of the user)."""

import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .console import FactoryError, info
from .gitops import assert_main_ready, sha_of
from .product import product_rules
from .settings import MAIN_BRANCH, PRODUCT, ROOT, report_dir


@dataclass
class AgentResult:
    verdict: str
    branch: str
    kind: str
    report: str


def save_report(name: str, text: str, repo: Path = PRODUCT) -> str:
    path = report_dir(repo) / f"{datetime.now():%Y%m%d-%H%M%S}-{name}.md"
    path.write_text(text + "\n")
    return str(path)


def last_value(label: str, value_pattern: str, text: str) -> str:
    values = re.findall(rf"{label}:[ \t]*({value_pattern})", text)
    return values[-1] if values else ""


def agent_definition(agent: str) -> dict:
    """An agent of .claude/agents in the format of `claude --agents`, followed by the factory rules
    that apply to the product (which holds no CLAUDE.md)."""
    _, frontmatter, prompt = (ROOT / ".claude" / "agents" / f"{agent}.md").read_text().split("---\n", 2)
    fields = dict(line.split(":", 1) for line in frontmatter.splitlines() if ":" in line)
    fields = {key.strip(): value.strip() for key, value in fields.items()}
    definition = {"description": fields["description"], "prompt": f"{prompt.strip()}\n\n{product_rules()}"}
    if "tools" in fields:
        definition["tools"] = [tool.strip() for tool in fields["tools"].split(",")]
    if "model" in fields:
        definition["model"] = fields["model"]
    return definition


def run_agent(agent: str, prompt: str, workdir: Path, report_name: str, permission_mode: str,
              repo: Path = PRODUCT) -> AgentResult:
    """repo: the repository the agent works on, which keeps its report."""
    # git push is denied here, not in .claude/settings.json, so that the user's own sessions may push.
    info(f"-> agent '{agent}' in {workdir}")
    command = ["claude", "-p", "--agent", agent, "--permission-mode", permission_mode,
               "--disallowedTools", "Bash(git push:*)", "--output-format", "text"]
    if repo != ROOT:
        # claude only finds the .claude/ and CLAUDE.md of the repository it runs in, and the product
        # holds no factory file: the agents and their rules are given on the command line.
        command += ["--agents", json.dumps({agent: agent_definition(agent)}),
                    "--settings", str(ROOT / ".claude" / "settings.json")]
    output = subprocess.run(
        command,
        input=prompt, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    ).stdout
    result = AgentResult(
        verdict=last_value("VERDICT", r"[A-Z]+", output) or "NONE",
        branch=last_value("BRANCH", r"\S+", output).replace("`", ""),
        kind=last_value("KIND", r"[a-z]+", output),
        report=save_report(report_name, output, repo),
    )
    info(f"   verdict: {result.verdict}   report: {result.report}")
    return result


def run_on_main(agent: str, prompt: str, report_name: str, permission_mode: str,
                allowed: str | None = None, repo: Path = PRODUCT) -> AgentResult:
    """Runs an agent that works on its own branch from the main checkout of repo, and makes sure it
    did not touch master. allowed: in update mode, the edited requirement the implementer takes to its branch."""
    assert_main_ready(allowed, repo)
    before = sha_of(MAIN_BRANCH, repo)
    result = run_agent(agent, prompt, repo, report_name, permission_mode, repo)
    assert_main_ready(allowed, repo)
    after = sha_of(MAIN_BRANCH, repo)
    if before != after:
        raise FactoryError(
            f"The {agent} moved {MAIN_BRANCH} ({before} -> {after}). "
            f"Only the orchestrator may update {MAIN_BRANCH}. Inspect it before going on."
        )
    return result
