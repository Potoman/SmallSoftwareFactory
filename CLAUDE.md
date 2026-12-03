# SoftwareFactory

This repository is built by a chain of agents, from the requirements written in `requirements/`.

## Process

```
requirements/REQ-xxx-*.md (new, not committed)
        │
        ▼
 1. req-checker        → contradicts an existing requirement?  CONFLICT = stop
        │ OK      + classifies it: feature or constraint
        ▼
 2. implementer        → branch <ID>-<short-title> (requirement + code + tests committed)
        │
        ▼
 3. candidate commit   = master + merge --no-ff of the branch (temporary worktree)
    │ conflict → back to the implementer (it merges master into its branch)
    ▼
    branch-tester      → tests THAT commit against "How to test" + the whole suite
        │ PASS                          │ FAIL → back to the implementer (with the report)
        ▼
 4. human validation   → the pipeline pauses (exit code 3) until `factory.sh approve <branch>`
        │ approved          or `factory.sh reject <branch> "<comment>"`
        │                   │ rejected → back to the implementer (with the comment), then 3. again
        ▼
 5. git merge --ff-only <candidate>: master becomes exactly the tested commit
    (refused if master moved in the meantime → new candidate, new test; the approval holds
     if the branch did not change)
        │
        ▼
 6. regression-tester  → retests ALL requirements present on master
```

A human validates every tested branch before it is merged, wherever it comes from (`run`, `update`, `test`, `watch`, the conformity branch of F4). The paused pipeline is kept by a LangGraph checkpointer in `.factory/checkpoints.sqlite` (`.factory/products/<name>/checkpoints.sqlite` for a separate product), so the command that started it can end and `approve` or `reject` resumes it later. A rejection does not use the `--max-attempts` budget, which counts the automatic fixes after a failed test. `watch` does not wait: it goes on with the other branches.

A merged requirement is changed through the same chain: `/req-update` edits `requirements/<ID>-*.md` in place (uncommitted), then `factory.sh update <file>` checks the new version against the other requirements, has the implementer take it to a branch `<ID>-update-<summary>` and adapt the code, tests, merges and runs the regression.

The factory itself (`scripts/`, `.claude/`, the rules of `CLAUDE.md`) is changed with `/update-software-factory`, which runs `factory.sh factory`:

```
 F1. factory-maintainer → branch factory-<summary> (factory files only)
 F2. factory-doc        → updates the pipeline diagram in docs/ on that branch
 F3. git merge --ff-only: master gets the new factory
 F4. implementer (conform mode) → branch conform-<summary> if the software no longer follows the rules,
     then tested, validated by a human, merged and regression-tested like any branch
     (COMPLIANT = nothing to change)
```

In F4, the requirements are always right and never modified; the code may change as long as every requirement stays satisfied; the tests may change as long as they still cover every requirement, and tests that cover none may be removed. `factory.sh doc` runs F2 and F3 alone.

Orchestration is done by a LangGraph graph in `scripts/softwarefactory/` (Python, run by uv), started with `scripts/factory.sh` (run `./scripts/factory.sh --help`). The agents live in `.claude/agents/`; the graph runs each one headless with `claude -p`, on the user's Claude Code login (no API key). The orchestrator is Python (3.10 or newer). Its dependencies are declared in `scripts/pyproject.toml` and pinned in `scripts/uv.lock`; `scripts/factory.sh` runs it with uv, in an environment kept in `.factory/venv`. The host needs git, uv, the `claude` CLI and Docker or Podman.

## Product repository

The software is built in the **product repository**. By default it is this repository. A local `.factory/config.json` (ignored by git) may name another one: `{"product": "../SmallSoftwareFactory-test"}`, a path relative to the root of this repository, or absolute. `factory.sh` prints the product repository it works on when it starts.

With a separate product repository:

- The product holds only its requirements, in `requirements/`, and the software the agents write for them. Nothing that comes from the factory is written or committed in it: no `CLAUDE.md`, no `requirements/_TEMPLATE.md`, no `.gitignore` or `.gitattributes` for the factory, no runtime state.
- Every requirement pipeline (`check`, `run`, `update`, `test`, `approve`, `reject`, `regress`, `watch`) and F4 work on the product: its `requirements/`, its `master`, its `REQ-*` and `conform-*` branches, candidates, merges and regression. Requirement paths given to `factory.sh` are relative to the product. `/req-new` and `/req-update` take the template from `requirements/_TEMPLATE.md` of this repository, write in the product's `requirements/` (created if missing) and take the next free ID from the product.
- The agents work inside the product. The orchestrator gives them on the command line, on each call, their definition from `.claude/agents/` and `.claude/settings.json` of this repository, followed by the factory rules that apply to the product: the sections "Environment", "Containers", "Requirement kinds", "Conventions" and "Rules for all agents" of this file (listed in `scripts/softwarefactory/product.py`) and the requirement template. The "Tech stack" of this file does not apply to it.
- The product has no `CLAUDE.md`, and the agents never write one in it. Its tech stack is defined by its `kind: constraint` requirements: the first feature that sets up the stack follows them.
- Its runtime state (reports, tested-branch log, saved pauses) is in this repository, in `.factory/products/<product folder name>/`, and its temporary worktrees in a folder of their own outside both repositories. F1 to F3 still change this repository, and their reports stay in its `.factory/reports/`.
- In F4, the implementer brings the product in line with the factory rules it is given, on the conformity branch.
- The agents working on the product never read the software of this repository (`src/`, `tests/`, `Dockerfile`, Cargo files, `requirements/`): the point is to see whether the product's requirements alone are enough to build it.

`factory.sh init` creates the configured product repository: `git init` on `master` and one empty initial commit, nothing else. It accepts a folder that does not exist, an empty folder, or a git repository without any commit (refused otherwise, and when no separate product is configured).

## Environment

- Everything runs in a Unix environment (Linux, or WSL on a Windows machine). Use POSIX paths and bash.
- No Windows-specific tooling: no PowerShell, `.bat`/`.cmd` files or Windows paths. Shell scripts are bash, with a `#!/usr/bin/env bash` shebang.
- Text files use LF line endings (enforced by `.gitattributes`).

## Containers

Agents never install anything on the host: every tool the project needs (compiler, test runner…) runs in a container. Containers are **one-shot**, and images have a known lifecycle. This applies to `docker` and `podman` alike.

- **One-shot containers.** Always `docker run --rm`, in the foreground: the container is removed as soon as its command ends. Never keep one alive or reuse it: no `-d`, no `docker start`, `docker exec`, `docker attach` or `docker commit`. To run several commands, chain them in one `docker run … sh -c '…'`.
- **The code is mounted, never copied into an image**, for all the agents' work (build, tests, lock files):
  `docker run --rm -v "$PWD":/src -w /src --user "$(id -u):$(id -g)" -e CARGO_HOME=/src/target/cargo-home <toolchain-image> sh -c '…'`.
  Running as your own user keeps the generated files owned by you. Tool caches stay in a folder of the repository that git ignores.
- **Toolchain image** (the tools only, no code):
  - If the `Dockerfile` has a stage named `toolchain`, the image is that stage, tagged `sf-toolchain:<hash>` where `<hash>` is `sha256sum Dockerfile | cut -c1-12`. Build it only if it does not exist yet (`docker image inspect` fails): `docker build --target toolchain --label sf.factory=1 -t sf-toolchain:<hash> .`. Every agent and branch with the same `Dockerfile` reuses it.
  - Otherwise, it is the official image the build stage starts from (today the `FROM … AS build` image): nothing to build.
  - Extra tools a single command needs are installed inside its one-shot container, in the same `docker run`.
- **Product images** (`docker build --target test`, the runtime image): only to check what the requirements say about them. Tag them `sf-product-<branch>-$RANDOM` with `--label sf.factory=1`, and remove them with `docker rmi -f` as soon as the check is done, also when it fails.
- **Official base images** pulled from a registry are a download cache: keep them.
- **Cleanup.** An agent never removes a toolchain image. Before its final answer, it checks that it leaves no container (`docker ps -a`) and no product image (`docker images --filter label=sf.factory=1`), and says so in its report. After each pipeline, the orchestrator removes every `sf.factory=1` image except the toolchain image of the `Dockerfile` on `master`.

## Requirement kinds

The factory, not the author, decides the kind of each requirement (the `req-checker` classifies it, the implementer writes `kind:` in its frontmatter):

- `feature`: an observable behaviour of the software. Implemented with code and automated tests.
- `constraint`: a technical rule on how the software is built (language, framework, tooling, conventions, layout). No feature code of its own: it is merged once recorded, and every later requirement must follow it. Its "How to test" steps that need application code are "not applicable yet" until such code exists.

A requirement that mixes both is rejected and must be split.

## Conventions

- **Requirement**: `requirements/<ID>-<short-title>.md`, following the requirement template (`requirements/_TEMPLATE.md` of the factory repository).
  - ID: `REQ-` followed by 3 digits (`REQ-001`). Unique, never reused.
  - A requirement is "merged" when its file is present on `master`. Until then it lives in its branch.
  - A merged requirement is changed with `/req-update <ID> <change>` (or edited by hand, then `factory.sh update <file>`). It keeps its ID and file name. It is never committed to `master` directly.
- **Branch**: `<ID>-<short-title-in-kebab-case>`, e.g. `REQ-001-email-login`. Only `[a-z0-9-]` after the ID. Factory changes use `factory-<summary>`, conformity changes `conform-<summary>`.
- **Tests**: every requirement is covered by automated tests whenever possible. Their name contains the lowercase ID (e.g. `tests/req_001_*.py`, `req-001.test.ts`).
- **Main branch**: `master`.
- **Reports**: agent reports go to `.factory/reports/` of the factory repository (`.factory/products/<product folder name>/reports/` for a separate product). This folder is ignored by git.
- **Language**: everything in the repository (code, comments, requirements, commit messages, reports) is written in English.

## Tech stack

> Defined by the `kind: constraint` requirements merged on `master`: read them first. If none defines the stack, the first implemented feature picks it and describes it here, together with the command that runs the whole test suite.

- Language: Rust (stable toolchain, edition 2021 or newer), Cargo project at the repository root (REQ-001). Application code lives in `src/`, integration tests in `tests/`.
- Toolchain install: `curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y`
- Test command (whole suite): `cargo test`
- The build must produce no compiler warnings; `target/` is ignored by git.
- Containerized build (REQ-002): multi-stage `Dockerfile` + `.dockerignore` at the root (context = root); the host only needs Docker or Podman.
  - Tests in a container: `docker build --target test .` (runs `cargo test --locked`, fails on a failing test or a warning).
  - Runtime image: `docker build -t <name> .` (pinned minimal base, non-root user, binary copied to `/usr/local/bin/app` = `ENTRYPOINT`; the package must produce exactly one binary).
  - Base images are pinned to explicit tags (never `latest`); `Cargo.lock` is committed.

## Rules for all agents

- Never modify an existing requirement, except the one being implemented or updated.
- Never modify `master`: only the orchestrator moves it, after a human approved the tested branch (or at F3). No push, no rebase, no `reset --hard`. Single exception: the implementer, in conflict mode, may run `git merge master` **inside its own branch**.
- End the final answer with a `VERDICT: <VALUE>` line (values defined by each agent). The orchestrator reads this line.
- Keep it simple. Do exactly what the requirement asks, in the simplest way that works. Do not add behaviour, edge cases, options or abstractions it does not ask for.
- Do not over-interpret. When a requirement is silent on a point, leave it unspecified rather than inventing a rule. If a point is truly ambiguous and blocks the work, ask (or report it) instead of guessing.
- Comment as little as possible. Write code that explains itself through its names and structure. Add a comment only when the code cannot make something clear on its own, typically a reason that comes from outside the code (an external constraint, a tool or platform quirk, a requirement that looks surprising).
