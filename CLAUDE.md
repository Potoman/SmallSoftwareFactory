# SoftwareFactory

This repository is the SoftwareFactory, a Claude Code plugin named `sf`. Installed in a project, it builds that project's software with a chain of agents, from the project's GitHub issues (`/sf:requirement`), which become the requirements of its `requirements/`. This repository holds only the factory: no software is ever built in it.

## Layout

- `.claude-plugin/`: the plugin manifest (`plugin.json`) and the marketplace that lists it (`marketplace.json`).
- `skills/`: the user's entry points, `requirement` and `dashboard`.
- `.claude/agents/`: the agents the orchestrator runs headless with `claude -p` (`req-writer`, `issue-editor`, `req-checker`, `implementer`, `branch-tester`, `regression-tester`). They are not plugin components: the orchestrator passes them on the command line, with `.claude/settings.json`.
- `rules.md`: the rules every agent follows, given with its instructions together with `requirements/_TEMPLATE.md`.
- `scripts/`: the orchestrator, a LangGraph graph in Python (`scripts/softwarefactory/`) started by `scripts/factory.sh` and run by uv. It works on the git repository it is started from.
- `dashboard/`: the dashboard's page, in TypeScript and React, built by Vite into `dashboard/dist/`, which is committed: rebuild it after a change to `dashboard/src/` (`README.md` says how). Its server is part of the orchestrator (`scripts/softwarefactory/dashboard.py`, `board_view.py`): it reads the product and the stage of each requirement that the orchestrator records (`scripts/softwarefactory/board.py`).
- `docs/factory-pipeline.*`: the pipeline diagram. `README.md`: the user documentation.

The pipeline itself (check, implement, test the candidate merge, human validation, merge, regression) is described in `README.md` and drawn in `docs/factory-pipeline.png`.

## Changing the factory

The factory is changed directly in a Claude Code session in this repository:

1. Work on a branch `factory-<summary>`. Follow the "Environment" section of `rules.md`, and write everything in English.
2. Test the change in `test/` (ignored by git), a product repository of its own, whose `origin` is a private GitHub sandbox: `cd test && claude --plugin-dir ..`, then `/sf:requirement new …` and `/sf:requirement start …`. `README.md` says how to create it.
3. When the change alters the pipeline, update `docs/factory-pipeline.mmd` and render `docs/factory-pipeline.svg` and `.png` (white background, scale 2) in a one-shot `minlag/mermaid-cli` container, at the version its first line records. Keep `README.md` in line.
4. Show the user the full diff. Merge into `master` and push only once the user approves.
