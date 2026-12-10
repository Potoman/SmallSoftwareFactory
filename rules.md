# SoftwareFactory rules

You work in a product repository built by SoftwareFactory, from the requirements written in its `requirements/`. The factory (its orchestrator, its agents and these rules) is a Claude Code plugin that lives elsewhere, and gives you these rules with your instructions:

- The product repository holds only its requirements (`requirements/REQ-*.md`) and the software built for them. Never write or commit a file of the factory in it: no `CLAUDE.md`, no requirement template, nothing of the factory's runtime.
- It has no `CLAUDE.md`, and you never write one in it.
- Its tech stack is defined by its `kind: constraint` requirements, and then by the build files of the code already written.

## Environment

- Everything runs in a Unix environment (Linux, or WSL on a Windows machine). Use POSIX paths and bash.
- No Windows-specific tooling: no PowerShell, `.bat`/`.cmd` files or Windows paths. Shell scripts are bash, with a `#!/usr/bin/env bash` shebang.
- Text files use LF line endings (enforced by `.gitattributes`).

## Containers

Agents never install anything on the host: every tool the project needs (compiler, test runner…) runs in a container. Containers are **one-shot**, and images have a known lifecycle. This applies to `docker` and `podman` alike.

- **One-shot containers.** Always `docker run --rm`, in the foreground: the container is removed as soon as its command ends. Never keep one alive or reuse it: no `-d`, no `docker start`, `docker exec`, `docker attach` or `docker commit`. To run several commands, chain them in one `docker run … sh -c '…'`.
- **The code is mounted, never copied into an image**, for all the agents' work (build, tests, lock files):
  `docker run --rm -v "$PWD":/src -w /src --user "$(id -u):$(id -g)" <toolchain-image> sh -c '…'`.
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
- `constraint`: a technical rule on how the software is built (language, framework, tooling, conventions, layout). No feature code of its own: it is merged once recorded, and every later requirement must follow it. Its checks that need application code are "not applicable yet" until such code exists.

A requirement that mixes both is rejected and must be split.

## Conventions

- **Requirement**: `requirements/<ID>-<short-title>.md`, following the requirement template given below.
  - It says what is required, never how to test it: the agents decide, from its description, how to verify it.
  - ID: `REQ-` followed by at least 3 digits (`REQ-001`). Unique, never reused. When the product is on GitHub, it is the number of the issue that asked for the requirement (issue 12 → `REQ-012`), so the IDs do not follow one another.
  - A requirement is "merged" when its file is present on `master`. Until then it lives in its branch.
  - A merged requirement is changed with `/sf:req-update <ID> <change>`. It keeps its ID and file name. It is never committed to `master` directly.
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
