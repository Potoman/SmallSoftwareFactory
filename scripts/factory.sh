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
exec uv run --quiet --project "$ROOT/scripts" --locked python -m softwarefactory "$@"
