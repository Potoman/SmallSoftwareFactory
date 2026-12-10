# SmallSoftwareFactory

A software factory driven by Claude Code agents, packaged as the Claude Code plugin `sf`. In any
project, you write **requirements**, one sentence each, that say *what* the software must do. A chain
of agents checks them, implements them, tests them and asks you before anything reaches `master`.

- **You** decide what to build and approve every merge.
- **The agents** decide how to build it and how to test it.
- **The orchestrator** (a LangGraph graph in Python) runs the agents headless with `claude -p` on
  your Claude Code login. It needs no API key.

## Requirements of the host

- Linux or WSL, bash, git
- [uv](https://docs.astral.sh/uv/) (it installs the orchestrator's Python environment in `~/.cache/softwarefactory/`)
- the `claude` CLI (Claude Code), logged in
- Docker or Podman: every build and test runs in one-shot containers, nothing is installed on the host
- for a product on GitHub: the [GitHub CLI](https://cli.github.com/) (`gh`), logged in with `gh auth login` (answer yes
  when it offers to authenticate Git)

## Installation

In Claude Code, once per machine:

```
/plugin marketplace add Potoman/SmallSoftwareFactory
/plugin install sf@softwarefactory
```

To get the latest version: `claude plugin marketplace update softwarefactory`, then `claude plugin update sf`.

## The product repository

The factory builds the software of the git repository you start Claude Code in:

```bash
mkdir my-project && cd my-project && git init
claude
> /sf:req-new The software is written in Rust.
```

The product repository holds only its requirements (`requirements/REQ-*.md`) and the software the
agents write for them: no file of the factory. The factory creates its initial commit if it has
none. Reports, saved pauses and where each requirement stands go to
`~/.local/state/softwarefactory/<project>-<hash>/`.

## Pipeline of `/sf:req-new`

In Claude Code, describe the need in any language:

```
/sf:req-new When the software starts, it displays "Hello World !".
```

```mermaid
flowchart TD
    A(["/sf:req-new + your need"]) --> B["requirements/REQ-xxx-title.md<br/>written in the product, not committed"]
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
   - yes: the branch is approved (`factory.sh approve <branch>`);
   - no, with a comment saying what to change (`factory.sh reject <branch> "<comment>"`). The
     implementer applies it, the branch is tested again and comes back to you.

   You can answer on the [dashboard](#dashboard) as well.
6. **Merge.** `master` is fast-forwarded to the exact commit that was tested. If `master` moved in the
   meantime, a new candidate is built and tested.
7. **Regression** (`regression-tester`). Every requirement on `master` is retested.

`/sf:req-update <ID> <change>` follows the same chain for a requirement already merged: it edits the file
in place, and the implementer adapts the code on a branch `REQ-xxx-update-…`.

## A product on GitHub

When the `origin` of the product is on github.com, requirements come from its issues and reach `master`
through pull requests. Everything still runs on your machine, when you ask for it: no GitHub Actions, no
runner, no secret on GitHub.

```
/sf:issues                       the open issues labeled "factory"
/sf:issues 12                    run the chain on issue 12, up to its pull request
/sf:issues comment 12 <remarks>  send its pull request back to the implementer
/sf:issues accept 12             merge its pull request, then run the regression
```

```mermaid
flowchart TD
    I(["GitHub issue 12, label factory"]) -->|"/sf:issues 12"| R["requirements/REQ-012-title.md"]
    N(["/sf:req-new + your need"]) -->|creates the issue| I
    R --> C["1 · check, 2 · implement, 3 · test<br/>on your machine, as above"]
    C -->|PASS| P["push of the branch<br/>pull request: Closes #12"]
    P --> H{{"4 · human validation"}}
    H -->|"/sf:issues comment 12"| F["implementer fixes the branch"]
    F --> C
    H -->|"/sf:issues accept 12"| M["5 · the pull request is merged<br/>the issue is closed"]
    H -->|"Merge button of GitHub"| M
    M --> G["6 · regression"]
```

- **Issue.** Write it in any language and label it `factory`. `/sf:req-new` and `/sf:req-update` create it for
  you, then run the chain at once. The ID of a new requirement is the number of its issue: `REQ-012` for
  issue 12. An update keeps the ID of its requirement.
- **Requirement.** It is still a file of `requirements/`, committed on the branch with the code and the tests:
  the agents read the requirements there, not in the issues.
- **Pull request.** The branch is pushed once it passed its test. The pull request holds the requirement, then
  each test report and each of your remarks as comments. A comment you write on GitHub itself is not read
  by the factory: use `/sf:issues comment`, or the dashboard.
- **Merge.** `accept` merges it with a merge commit, only if it is still the commit that was tested on top of
  the current `master`. Otherwise it is tested again first. You can also use the button of GitHub: the next
  `/sf:issues`, or the dashboard within a minute while it runs, sees it and runs the regression. A pull
  request closed without being merged stops its pipeline, and `/sf:issues 12` takes it up again.
- **`master`** moves on GitHub only, and the local one follows it. It must be the default branch of the
  repository. An empty repository is fine: the factory pushes the first `master`.

If GitHub cannot be reached when the branch is published or merged, the branch keeps waiting for you:
accept it again later.

## Dashboard

```
/sf:dashboard
```

serves a board of the product's requirements on <http://localhost:8085> (another port:
`/sf:dashboard --port 8090`). It refreshes by itself, and keeps running after the Claude Code session
until `/sf:dashboard stop`. Each requirement is a card in the column of its stage:

| Column | The requirement… |
|---|---|
| Todo | is written, and no pipeline runs on it |
| In progress | is checked by the `req-checker`, or implemented or fixed by the `implementer` |
| In review (by the agents) | is tested by the `branch-tester`, or by the `regression-tester` once merged |
| Waiting for approval (by you) | passed its test and waits for your validation |
| Done | is merged into `master` |

A card shows what happens to the requirement and for how long, its branch, the attempt of the candidate
test and links to its last report and, on GitHub, to its pull request. A pipeline that stopped, because it failed or was killed, leaves its
card in the column where it stopped, marked in red.

A card waiting for your approval also lists the files its branch changes, with the lines added and
removed, as `git diff --stat` does. A click on a file opens the whole diff of the branch at that file:
`git diff master...<branch>`, the diff Claude Code shows you before asking whether to merge.

Below the files, you answer the validation:

- **Approve**, then **Merge** to confirm: the branch is merged and the regression tests run, as with
  `factory.sh approve <branch>`;
- or write your remarks and **Send back with remarks** (Ctrl+Enter): the implementer takes them up on
  the branch, which is tested again and comes back to you, as with `factory.sh reject <branch>
  "<remarks>"`. Any language will do: the implementer still writes the branch in English.

The card then follows the pipeline across the board. If the factory refuses your decision, because the
branch no longer waits for it, the card says why.

The dashboard (`dashboard/`) is written in TypeScript: a Node server, with no dependency, and a React
page built by Vite. It runs in a container: it reads the product's git repository and the factory's
state, both mounted read-only. The orchestrator records the stage of each requirement in that state,
in `board/`. The only thing the dashboard writes is your decisions, in `decisions/`: a process of the
factory on your machine, started with the dashboard, applies them with the agents, as `approve` and
`reject` would. It ends with the dashboard, once the decision it applies, if any, is applied; its log is
`decisions.log` in the state folder.

## Changing the factory

Open Claude Code in this repository and ask for the change. It is made on a branch `factory-…`,
with the pipeline diagram in `docs/` updated when the pipeline changes, and merged into `master` only
once you approved its full diff. Products are not touched: the new rules apply to their next
requirements.

To try the factory as it is on disk, without installing it, use the `test/` folder (ignored by git),
a product repository of its own:

```bash
mkdir -p test && cd test && git init
claude --plugin-dir ..
> /sf:req-new The software is written in Rust.
```

Without an `origin`, `test/` tries the factory without GitHub. To try it with GitHub, give it a private
repository made for that as its `origin`.

`--plugin-dir` loads the plugin from this folder for the session: edits are picked up at the next
start, or with `/reload-plugins`.

## Commands

The skills run them for you. By hand, run `scripts/factory.sh` of the plugin from the product
repository (`--help` for the details):

| Command | What it does |
|---|---|
| `run <requirement>` | the whole pipeline above for a new requirement |
| `update <requirement>` | the same for a merged requirement edited in place |
| `check <requirement>` | consistency check and classification only |
| `test <branch>` | test, validation, merge and regression of an existing branch |
| `approve <branch>` / `reject <branch> "<comment>"` | answer a paused pipeline (on GitHub, the number of the issue will do for `<branch>`) |
| `sync` | on GitHub: follow the pull requests merged or closed there |
| `regress` | retest every requirement on `master` |
| `watch` | test new or updated `REQ-*` branches as they appear |
| `dashboard [stop]` | start (or stop) the dashboard on <http://localhost:8085> (`--port N` for another port) |

On GitHub, `run` and `update` need the issue: `--issue 12`.

The pipelines of a product run one at a time, since they work in its checkout: a command started while
another one runs waits for it to end.

Exit codes: `0` done, `1` pipeline stopped, `2` usage or environment error (GitHub included: the branch
then still waits for your validation), `3` waiting for your validation.

## Layout

| Path | Content |
|---|---|
| `.claude-plugin/` | the plugin manifest (`sf`) and its marketplace (`softwarefactory`) |
| `skills/` | `/sf:req-new`, `/sf:req-update`, `/sf:issues`, `/sf:dashboard` |
| `.claude/agents/` | the agents run by the orchestrator: `req-checker`, `implementer`, `branch-tester`, `regression-tester` |
| `rules.md` | the rules every agent follows |
| `CLAUDE.md` | how to develop the factory itself |
| `scripts/factory.sh`, `scripts/softwarefactory/` | the orchestrator (LangGraph graph, git and container helpers) |
| `dashboard/` | the dashboard (TypeScript: Node server, React page, its container image) |
| `docs/factory-pipeline.*` | the full pipeline diagram |
| `requirements/_TEMPLATE.md` | the requirement template (the requirements themselves live in the product) |
| `test/` | local only: a product repository to try the factory |
