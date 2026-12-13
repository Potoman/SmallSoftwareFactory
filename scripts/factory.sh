#!/usr/bin/env bash
# SoftwareFactory entry point, run from the product's git repository. The orchestrator itself is a
# LangGraph graph in scripts/softwarefactory/ that drives the agents of .claude/agents with `claude -p`.
# Run "factory.sh --help" for the commands.
#
# Its Python environment is managed by uv in ~/.cache/softwarefactory: nothing is written in the
# plugin's folder, which Claude Code may replace on update.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

command -v uv >/dev/null || { echo "ERROR: uv is not on the PATH (https://docs.astral.sh/uv/)." >&2; exit 2; }
SF_PRODUCT="$(git rev-parse --show-toplevel 2>/dev/null)" || {
    echo "ERROR: $PWD is not in a git repository. Run git init first." >&2; exit 2; }
export SF_PRODUCT

CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/softwarefactory"
export UV_PROJECT_ENVIRONMENT="$CACHE/venv"
export PYTHONPYCACHEPREFIX="$CACHE/pycache"
export PYTHONPATH="$ROOT/scripts"
# For every git the factory and its agents run: on Windows, a file of the product deeper than 260 characters
# (in a worktree of the temporary folder) could not be checked out otherwise.
n="${GIT_CONFIG_COUNT:-0}"
export "GIT_CONFIG_KEY_$n=core.longpaths" "GIT_CONFIG_VALUE_$n=true" "GIT_CONFIG_COUNT=$((n + 1))"
# Text is UTF-8 everywhere (files, git, claude, gh), whatever the code page of Windows.
export PYTHONUTF8=1
exec uv run --quiet --project "$ROOT/scripts" --locked python -m softwarefactory "$@"
