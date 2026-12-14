# SoftwareFactory rules

You work in a product repository built by SoftwareFactory, from the requirements written in its `requirements/`. The factory (its orchestrator, its agents and these rules) is a Claude Code plugin that lives elsewhere, and gives you these rules with your instructions:

- The product repository holds only its requirements (`requirements/REQ-*.md`) and the software built for them. Never write or commit a file of the factory in it: no `CLAUDE.md`, no requirement template, nothing of the factory's runtime.
- The factory keeps its worktrees in the folder `.factory/` of the product, which git ignores: one for each requirement in progress, on its branch, and those of the tests. Never commit it, and never read or change a worktree other than the one you work in.
- It has no `CLAUDE.md`, and you never write one in it.
- Its tech stack is defined by its `kind: constraint` requirements, and then by the build files of the code already written.

## Environment

- The factory runs on Linux, macOS and Windows. Commands run in bash: on Windows, the Git Bash of Git for Windows. Write paths with forward slashes, relative to the repository whenever you can.
- The same files serve every system: no PowerShell, `.bat` or `.cmd` files. Shell scripts are bash, with a `#!/usr/bin/env bash` shebang.
- Text files use LF line endings (enforced by `.gitattributes`).

## Tools

No container is needed: use the tools installed on the machine, as they are.

- **The product's tools** (compiler, package manager, test runner…) are those installed on the machine. Never install, upgrade or remove one: no `sudo`, no system package manager (`apt`, `dnf`, `brew`…), no installer script (`curl … | sh`, `rustup`, `nvm`…), no global install (`cargo install`, `npm install -g`, `pip install` outside a virtual environment of the repository).
- **The project's dependencies** are installed by its own package manager, inside the repository (lock files, `node_modules/`, a virtual environment…), and in the caches that package manager keeps by itself. Generated files the repository must contain (lock files…) are committed like any other file.
- **A missing tool** blocks the work: name it in your report, so the user can install it.
- **Containers** (`docker`, `podman`) are used only when a requirement of the product asks for them, and as it says.

## Requirement kinds

The factory, not the author, decides the kind of each requirement (the `req-checker` classifies it, the implementer writes `kind:` in its frontmatter):

- `feature`: an observable behaviour of the software. Implemented with code and automated tests.
- `constraint`: a technical rule on how the software is built (language, framework, tooling, conventions, layout). No feature code of its own: it is merged once recorded, and every later requirement must follow it. Its checks that need application code are "not applicable yet" until such code exists.

A requirement that mixes both is rejected and must be split.

## Conventions

- **Requirement**: `requirements/<ID>-<short-title>.md`, following the requirement template given below.
  - It says what is required, never how to test it: the agents decide, from its description, how to verify it.
  - ID: `REQ-` followed by at least 3 digits (`REQ-001`). Unique, never reused. When the product is on GitHub, it is the number of the issue of the requirement (issue 12 → `REQ-012`), so the IDs do not follow one another.
  - A requirement is "merged" when its file is present on `master`. Until then it lives in its branch.
  - A requirement is changed through its issue, reopened if it was merged (`/sf:requirement edit <issue> <change>`). It keeps its ID and file name. It is never committed to `master` directly.
- **Branch**: `<ID>-<short-title-in-kebab-case>`, e.g. `REQ-001-email-login`. Only `[a-z0-9-]` after the ID.
- **Tests**: every requirement is covered by automated tests whenever possible. Their name contains the lowercase ID (e.g. `tests/req_001_*.py`, `req-001.test.ts`).
- **Main branch**: `master`.
- **Reports**: your final answer is your report. The orchestrator keeps it outside the product.
- **Language**: everything in the repository (code, comments, requirements, commit messages, reports) is written in English.

## Rules for all agents

- Never modify an existing requirement, except the one being implemented or updated.
- Never modify `master`: only the orchestrator moves it, after a human approved the tested branch. No push, no `gh` (only the orchestrator talks to GitHub), no rebase, no `reset --hard`. Single exception: the implementer, in conflict mode, may run `git merge master` **inside its own branch**.
- End the final answer with a `VERDICT: <VALUE>` line (values defined by each agent). The orchestrator reads this line.
- Keep it simple. Do exactly what the requirement asks, in the simplest way that works. Do not add behaviour, edge cases, options or abstractions it does not ask for.
- Do not over-interpret. When a requirement is silent on a point, leave it unspecified rather than inventing a rule. If a point is truly ambiguous and blocks the work, ask (or report it) instead of guessing.
- Comment as little as possible. Write code that explains itself through its names and structure. Add a comment only when the code cannot make something clear on its own, typically a reason that comes from outside the code (an external constraint, a tool or platform quirk, a requirement that looks surprising).
