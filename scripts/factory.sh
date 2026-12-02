#!/usr/bin/env bash
# SoftwareFactory entry point. The orchestrator itself is a LangGraph graph in
# scripts/softwarefactory/ that drives the Claude Code agents of .claude/agents with `claude -p`.
# Run "scripts/factory.sh --help" for the commands.
#
# Its Python environment is managed by uv and kept in .factory/venv: .factory/ is ignored by git
# and by the Docker build context.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

command -v uv >/dev/null || { echo "ERROR: uv is not on the PATH (https://docs.astral.sh/uv/)." >&2; exit 2; }

export UV_PROJECT_ENVIRONMENT="$ROOT/.factory/venv"
export PYTHONPYCACHEPREFIX="$ROOT/.factory/pycache"
export PYTHONPATH="$ROOT/scripts"
exec uv run --quiet --project "$ROOT/scripts" --locked python -m softwarefactory "$@"
