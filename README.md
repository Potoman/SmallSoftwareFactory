# SmallSoftwareFactory

A software factory driven by Claude Code agents. You write **requirements**, one sentence each, that
say *what* the software must do. A chain of agents checks them, implements them, tests them and
asks you before anything reaches `master`.

- **You** decide what to build and approve every merge.
- **The agents** decide how to build it and how to test it.
- **The orchestrator** (a LangGraph graph in Python) runs the agents headless with `claude -p` on
  your Claude Code login. It needs no API key.

## Requirements of the host

- Linux or WSL, bash, git
- [uv](https://docs.astral.sh/uv/) (it installs the orchestrator's Python environment in `.factory/venv`)
- the `claude` CLI (Claude Code), logged in
- Docker or Podman: every build and test runs in one-shot containers, nothing is installed on the host

## The product repository

The factory builds the software in a **product repository**, separate from the factory:

```bash
echo '{"product": "../MyProduct"}' > .factory/config.json   # local, ignored by git
./scripts/factory.sh init                                      # git init + one empty commit
```

The product repository holds only its requirements (`requirements/REQ-*.md`) and the software the
agents write for them. The factory's rules, agents, reports and saved state stay in this repository
(`.factory/products/<product>/`).

Without `.factory/config.json`, the product is this repository itself. It still holds the Rust
software built with the first version of the factory (`src/`, `tests/`, `requirements/`).

## Pipeline of `/req-new`

In Claude Code, describe the need in any language:

```
/req-new When the software starts, it displays "Hello World !".
```

```mermaid
flowchart TD
    A(["/req-new + your need"]) --> B["requirements/REQ-xxx-title.md<br/>written in the product, not committed"]
    B --> C["1 · req-checker<br/>contradiction with another requirement?<br/>kind: feature or constraint"]
    C -->|CONFLICT| X1["Stop: contradictions reported,<br/>rewording suggested"]
    C -->|OK| D["2 · implementer<br/>branch REQ-xxx-title<br/>requirement + code + tests"]
    D --> E["3 · candidate commit<br/>master + merge --no-ff"]
    E --> F["3 · branch-tester<br/>tests that exact commit"]
    F -->|FAIL or conflict| G["implementer fixes the branch<br/>(3 attempts by default)"]
    G --> E
    F -->|PASS| H{{"4 · human validation<br/>full diff shown: merge?"}}
    H -->|"refused + comment"| G
    H -->|approved| I["5 · merge --ff-only<br/>master = the tested commit"]
    I --> J["6 · regression-tester<br/>retests every requirement on master"]
    J --> K(["Done"])
```

1. **Write.** The skill finds the next free ID in the product, writes the requirement in English from
   your sentence, without adding anything, and leaves it uncommitted. A requirement has a title and
   a description, and never says how to implement or test it.
2. **Check** (`req-checker`). It looks for a contradiction with the merged requirements and those in
   progress, and classifies the requirement:
   - `feature`: observable behaviour, implemented with code and tests;
   - `constraint`: a rule on how the software is built (language, containers…). It is recorded, and
     every later requirement follows it.
3. **Implement** (`implementer`). On its own branch `REQ-xxx-title`, it commits the requirement, the
   code and tests whose name carries the ID. For a constraint, recording it is often all there is to
   do.
4. **Test** (`branch-tester`). The orchestrator builds the candidate commit, `master` plus a merge of
   the branch, in a temporary worktree. The tester checks it against the requirement and runs the
   whole test suite. On a failure or a merge conflict, the implementer fixes the branch and it is
   tested again.
5. **Validate.** The pipeline pauses (exit code 3). Claude shows you the full diff and the test result
   and asks whether to merge:
   - yes: `./scripts/factory.sh approve <branch>`;
   - no: `./scripts/factory.sh reject <branch> "<what to change>"`. The implementer applies your
     comment, the branch is tested again and comes back to you.
6. **Merge.** `master` is fast-forwarded to the exact commit that was tested. If `master` moved in the
   meantime, a new candidate is built and tested.
7. **Regression** (`regression-tester`). Every requirement on `master` is retested.

`/req-update <ID> <change>` follows the same chain for a requirement already merged: it edits the file
in place, and the implementer adapts the code on a branch `REQ-xxx-update-…`.

## Changing the factory

```
/update-software-factory <what to change>
```

The `factory-maintainer` makes the change on a branch `factory-…`, `factory-doc` updates the
pipeline diagram in `docs/`, then the branch is merged into `master`. The product is not touched:
the new rules apply to the next requirements.

## Commands

All of them go through `./scripts/factory.sh` (`--help` for the details):

| Command | What it does |
|---|---|
| `run <requirement>` | the whole pipeline above for a new requirement |
| `update <requirement>` | the same for a merged requirement edited in place |
| `check <requirement>` | consistency check and classification only |
| `test <branch>` | test, validation, merge and regression of an existing branch |
| `approve <branch>` / `reject <branch> "<comment>"` | answer a paused pipeline |
| `regress` | retest every requirement on `master` |
| `watch` | test new or updated `REQ-*` branches as they appear |
| `factory <change-file>` / `doc` | change the factory / update its diagram only |
| `init` | create the configured product repository |

Exit codes: `0` done, `1` pipeline stopped, `2` usage or environment error, `3` waiting for your
validation.

## Layout

| Path | Content |
|---|---|
| `CLAUDE.md` | the rules every agent follows |
| `.claude/agents/` | the agents: `req-checker`, `implementer`, `branch-tester`, `regression-tester`, `factory-maintainer`, `factory-doc` |
| `.claude/skills/` | `/req-new`, `/req-update`, `/update-software-factory` |
| `scripts/factory.sh`, `scripts/softwarefactory/` | the orchestrator (LangGraph graph, git and container helpers) |
| `docs/factory-pipeline.*` | the full pipeline diagram, kept up to date by `factory-doc` |
| `requirements/_TEMPLATE.md` | the requirement template |
| `.factory/` | local only: config, reports, saved pauses, Python environment |
