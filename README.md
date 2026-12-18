# SmallSoftwareFactory

A software factory driven by Claude Code agents, packaged as the Claude Code plugin `sf`. In any
project, you write **requirements**, one sentence each, that say *what* the software must do. A chain
of agents checks them, implements them, tests them and asks you before anything reaches `master`.

- **You** decide what to build and approve every merge.
- **The agents** decide how to build it and how to test it.
- **The orchestrator** (a LangGraph graph in Python) runs the agents headless with `claude -p` on
  your Claude Code login. It needs no API key.

## Requirements of the host

- Linux, macOS or Windows. On Windows, [Git for Windows](https://gitforwindows.org/): its Git Bash runs
  `factory.sh` and the commands of the agents, as it runs those of Claude Code
- git
- [uv](https://docs.astral.sh/uv/) (it installs the orchestrator's Python environment in `~/.cache/softwarefactory/`)
- the `claude` CLI (Claude Code), logged in
- the tools the product needs (compiler, test runner…), installed beforehand: the agents never install a
  tool, and use containers only when a requirement of the product asks for them
- the [GitHub CLI](https://cli.github.com/) (`gh`), logged in with `gh auth login` (answer yes when it offers to
  authenticate Git)

## Installation

In Claude Code, once per machine:

```
/plugin marketplace add Potoman/SmallSoftwareFactory
/plugin install sf@softwarefactory
```

To get the latest version: `claude plugin marketplace update softwarefactory`, then `claude plugin update sf`.

## The product repository

The factory builds the software of the git repository you start Claude Code in, from its GitHub issues:

```bash
gh repo create my-project --private --clone && cd my-project
claude
> /sf:requirement new The software is written in Rust.
> /sf:requirement start 1
```

Everything runs on your machine, when you ask for it: no GitHub Actions, no runner, no secret on GitHub.

The product repository holds only its requirements (`requirements/REQ-*.md`) and the software the
agents write for them: no file of the factory is committed in it. Create it empty: the factory makes its first
commit, on `master`, which must be its default branch. From then on, `master` moves on GitHub only, and the
local one follows it. The factory keeps its worktrees in the product, in `.factory/`, which it has git ignore
(in `.git/info/exclude`, not in a committed file). Reports, saved pauses and where each requirement stands go
to `~/.local/state/softwarefactory/<project>-<hash>/`.

## Pipeline of `/sf:requirement`

A requirement is a GitHub issue labeled `factory`, for its whole life, and reaches `master` through a pull request:

```
/sf:requirement list                  the requirements: issue number, title, and open, update or merged
/sf:requirement show 12               print issue 12
/sf:requirement new <need>            create the issue of a need, and start nothing
/sf:requirement edit 12 <change>      change what issue 12 asks, reopening it if it was merged
/sf:requirement start 12              run the chain on issue 12, up to its pull request
/sf:requirement comment 12 <remarks>  send its pull request back to the implementer
/sf:requirement accept 12             merge its pull request, then run the regression
```

```mermaid
flowchart TD
    N(["/sf:requirement new + your need"]) -->|creates the issue| I["GitHub issue 12, label factory"]
    I -->|"/sf:requirement start 12<br/>or Start on the dashboard"| B["requirements/REQ-012-title.md<br/>written in the product, not committed"]
    B --> C["1 · req-checker<br/>contradiction with another requirement?<br/>kind: feature or constraint"]
    C -->|CONFLICT| X1["Stop: contradictions reported,<br/>rewording suggested"]
    C -->|OK| D["2 · implementer<br/>branch REQ-012-title, in its worktree<br/>code + tests"]
    D --> E["3 · candidate commit<br/>master + merge --no-ff"]
    E --> F["3 · branch-tester<br/>tests that exact commit"]
    F -->|FAIL or conflict| G["implementer fixes the branch<br/>(3 attempts by default)"]
    G --> E
    F -->|PASS| P["push of the branch<br/>pull request: Closes #12"]
    P --> H{{"4 · human validation<br/>full diff shown: merge?"}}
    H -->|"/sf:requirement comment 12"| G
    H -->|"/sf:requirement edit 12"| R["req-checker on the revised requirement,<br/>committed on the branch;<br/>the implementer brings the branch in line"]
    R --> E
    H -->|"/sf:requirement accept 12<br/>or the Merge button of GitHub"| M["5 · the pull request is merged<br/>the issue is closed"]
    M --> J["6 · regression-tester<br/>retests every requirement on master"]
    J --> K(["Done"])
    K -.->|"/sf:requirement edit 12<br/>reopens the issue"| I
```

1. **Write.** Describe the need in any language, in Claude Code with `new`, or on GitHub in an issue you
   label `factory`. Nothing starts yet: you can write several, even while the chain runs on another one, and
   change them, on GitHub or with `edit`. `new` creates no issue for a need that contradicts an existing one,
   and offers to edit that one instead; a need that only adds to an issue is a new issue, since a small
   requirement is easier to implement and test. `start` writes the requirement in English from the issue as it then is, without adding
   anything, and leaves it uncommitted. Its ID is the number of the issue: `REQ-012` for issue 12. A requirement
   has a title and a description, and never says how to implement or test it.
2. **Check** (`req-checker`). It looks for a contradiction with the merged requirements and those in
   progress, and classifies the requirement:
   - `feature`: observable behaviour, implemented with code and tests;
   - `constraint`: a rule on how the software is built (language, containers…). It is recorded, and
     every later requirement follows it.
   Once checked, the requirement is committed on its own branch, named after its file (`REQ-012-title`, or
   `REQ-012-update-1` for an update), and leaves the main checkout: the next checks see it there.
3. **Implement** (`implementer`). The branch is checked out in a worktree of its own,
   `.factory/worktree/REQ-012-title`, where the implementer commits the code and tests whose name carries
   the ID, and makes its fixes, until the branch is merged. For a constraint, the requirement on the branch
   is often all there is to it.
4. **Test** (`branch-tester`). The orchestrator builds the candidate commit, `master` plus a merge of
   the branch, in a temporary worktree. The tester checks it against the requirement and runs the
   whole test suite. On a failure or a merge conflict, the implementer fixes the branch and it is
   tested again.
5. **Validate.** The branch is pushed and the pipeline pauses (exit code 3). The pull request holds the
   requirement, then each test report and each of your remarks as comments. Claude shows you the full diff
   and the test result and asks whether to merge. Answer there, later with `accept` or `comment`, or on the
   [dashboard](#dashboard). After your remarks, the implementer fixes the branch, which is tested again and
   comes back to you. The factory does not read a comment you write on GitHub itself.
6. **Merge.** The pull request is merged with a merge commit, only if it is still the commit that was tested
   on top of the current `master`. Otherwise, a new candidate is built and tested first. You can also use the
   Merge button of GitHub: the next `start`, `comment` or `accept`, or the dashboard within a minute while it
   runs, sees it and runs the regression.
7. **Regression** (`regression-tester`). Every requirement on `master` is retested.

To change a requirement, change its issue: `/sf:requirement edit 12 <change>` rewrites what it asks, as you
would on GitHub. The requirement follows its issue, and keeps its ID:

- not started yet, `start` takes the new text;
- merged, the issue is reopened, and `start` updates the requirement in place: it goes through the same chain,
  and the implementer brings the code in line on a branch `REQ-012-update-1`, whose pull request closes the
  issue again;
- waiting for your validation, the new version of the requirement is checked, then committed on the branch,
  and the implementer brings the branch in line with it. The branch is tested again and comes back to you.
  Refused by the check, it stays uncommitted in the product, and the branch waits as it was.

`comment` is for remarks on the branch, `edit` for a change of what the requirement asks.

If GitHub cannot be reached when the branch is published or merged, or a tracked file modified in the main
checkout of the product stands in the way of the merge, the branch keeps waiting for you: accept it again once
it is solved. A pull request closed without being merged stops its pipeline: `/sf:requirement start 12`
takes up a branch that stopped.

## Dashboard

```
/sf:dashboard
```

serves a board of the product's requirements on <http://localhost:8085> (another port:
`/sf:dashboard --port 8090`). It refreshes by itself, and keeps running after the Claude Code session
until `/sf:dashboard stop`. Each requirement is a card in the column of its stage:

| Column | The requirement… |
|---|---|
| Todo | is an open issue labeled `factory`, and no pipeline was started on it |
| In progress | is checked by the `req-checker`, or implemented or fixed by the `implementer` |
| In review (by the agents) | is written from your need, or rewritten from your comment, by the `issue-editor`, tested by the `branch-tester`, or by the `regression-tester` once merged |
| Waiting for approval (by you) | passed its test and waits for your validation |
| Done | is merged into `master` |

A card shows what happens to the requirement and for how long, its branch, the attempt of the candidate
test and links to its last report and, on GitHub, to its pull request. A pipeline that stopped, because it failed or was killed, leaves its
card in the column where it stopped, marked in red. A new issue appears in Todo within a minute, as `#12`, and
becomes `REQ-012` once started. A reopened issue comes back to Todo, marked `update`.

The first tag of a card, framed, says why it is in its column:

| Column | Tags |
|---|---|
| Todo | `new`: an issue never implemented; `update`: a change of a merged requirement |
| In progress | `check`: the `req-checker` checks the requirement; `implementation`; `fix: failed test`, `fix: merge conflict`, `fix: your remarks` or `fix: revised requirement`: what the `implementer` fixes |
| In review | `writing`: the issue is written from your need, or rewritten from your comment; `implementation`: the candidate merge of the branch is tested; `merging`; `after merge`: the regression tests on `master` |
| Waiting for approval | `your approval` |
| Done | `merged`; `after merge` when the regression tests failed |

On GitHub, the Todo column starts with an empty card: write a need in it, then click **Create**. It goes
to In review, tagged `writing`, while the `issue-editor` agent writes an issue from it (`factory.sh new
"<need>"`), as `/sf:requirement new` does: unless it contradicts an open issue or a merged requirement, the
issue is created on GitHub, labeled `factory`, and comes in Todo as `#N`. Nothing starts. A need the factory
refused comes back in the empty card, with why.

A card of the Todo column whose issue is open has a **Start** button: a click runs the chain on
the issue, as with `/sf:requirement start 12` (`factory.sh start 12`). The `req-writer` agent writes its
requirement in English from the issue as it then is, a new one or an update of the merged one, and the card
follows the pipeline up to your approval. A branch the issue has already, stopped before its pull request,
is taken up instead. If the factory cannot start it (the issue was closed, a tracked file is modified in the
main checkout…), the card says why.

Its **Comment** button opens a text box, to change what the issue asks before starting it. Once sent, the
card goes to In review, tagged `writing`: the `issue-editor` agent rewrites the title and the body of the
issue from your comment (`factory.sh edit 12 "<comment>"`), and the issue is updated on GitHub. The card
then comes back to Todo with the new text, and nothing starts until you click Start.

On GitHub, a card of the Done column has an **Edit** button, to change a merged requirement: write what
to change, then click **Send change**. The card goes to In review, tagged `writing`, while the
`issue-editor` rewrites its issue from your change (`factory.sh edit 12 "<change>"`). The issue is then
reopened, and comes in Todo as `#12`, marked `update`: Start updates the requirement, through the whole
chain. An issue closed without its requirement merged was dropped: the factory refuses to edit it.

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

The dashboard is a server of the orchestrator, in Python with no dependency
(`scripts/softwarefactory/dashboard.py`), started in a process of its own: it reads the product's git
repository and the stage of each requirement that the orchestrator records in its state, in `board/`.
It applies your decisions itself, with the agents, as `approve` and `reject` would, one at a time, and
starts the issues you start as `start` would, at once, since pipelines run side by side; its log is
`dashboard.log` in the state folder. Its page is a React page (`dashboard/src/`), built by Vite
into `dashboard/dist/`, which is committed: starting the dashboard builds nothing. After a change to
`dashboard/src/`, build it again (Node.js needed, or a one-shot `node` container) and commit `dist/`:

```bash
cd dashboard && npm ci && npm run check && npm run build
```

## Changing the factory

Open Claude Code in this repository and ask for the change. It is made on a branch `factory-…`,
with the pipeline diagram in `docs/` updated when the pipeline changes, and merged into `master` only
once you approved its full diff. Products are not touched: the new rules apply to their next
requirements.

To try the factory as it is on disk, without installing it, use the `test/` folder (ignored by git),
a product repository of its own, with a private GitHub repository made for that as its `origin`:

```bash
gh repo create sf-sandbox --private && mkdir -p test && cd test && git init
git remote add origin git@github.com:<you>/sf-sandbox.git
claude --plugin-dir ..
> /sf:requirement new The software is written in Rust.
> /sf:requirement start 1
```

`--plugin-dir` loads the plugin from this folder for the session: edits are picked up at the next
start, or with `/reload-plugins`.

## Commands

The skills run them for you. By hand, run `scripts/factory.sh` of the plugin from the product
repository (`--help` for the details):

| Command | What it does |
|---|---|
| `run <requirement>` | the whole pipeline above for a new requirement |
| `update <requirement>` | the same for a merged requirement edited in place |
| `start <issue>` | on GitHub: the `req-writer` writes the requirement of the issue, a new one or an update of the merged one, then `run` or `update`; or `test` to take up the unmerged branch of the issue |
| `new "<need>"` | on GitHub: the `issue-editor` writes an issue from the need, unless it contradicts an open issue or a merged requirement, and the issue is created, labeled `factory`; nothing starts |
| `edit <issue> "<comment>"` | on GitHub: the `issue-editor` rewrites from the comment an issue not started yet, or a closed one whose requirement is merged, reopened then to update it; nothing starts |
| `check <requirement>` | consistency check and classification only |
| `test <branch>` | test, validation, merge and regression of an existing branch |
| `approve <branch>` / `reject <branch> "<comment>"` | answer a paused pipeline (on GitHub, the number of the issue will do for `<branch>`) |
| `revise <branch>` | answer a paused pipeline with a new version of its requirement, written in place in the product: it is checked, committed on the branch, and the implementer brings the branch in line |
| `sync` | on GitHub: follow the pull requests merged or closed there, and give the open issues to the dashboard |
| `regress` | retest every requirement on `master` |
| `watch` | test new or updated `REQ-*` branches as they appear |
| `dashboard [stop]` | start (or stop) the dashboard on <http://localhost:8085> (`--port N` for another port) |

On GitHub, `run` and `update` need the issue: `--issue 12`. In a repository whose `origin` is not on GitHub, these
commands work without an issue nor a pull request: `approve` merges the branch into the local `master`.

The pipelines of a product run at the same time, each one in the worktree of its requirement: start
several issues, and they are implemented and tested side by side. They take turns only where they share the
main checkout and `master`: the consistency checks, one after the other so that each one sees the requirements
checked before it, and the merges. A requirement has one pipeline at a time: a second command on it waits for
the first one to end. The worktree of a requirement is removed once its branch is merged; that of a pipeline
that stopped stays, to be looked at, and `/sf:requirement start` takes it up.

Tools that look for a project file in the parent folders find the product's own from a worktree of
`.factory/`: a Cargo workspace at the root of the product, for example, must exclude `.factory`.

Exit codes: `0` done, `1` pipeline stopped, or a revision refused by the check (the branch then still waits
for your validation), `2` usage or environment error (GitHub included: the branch then still waits for your
validation), `3` waiting for your validation.

## Layout

| Path | Content |
|---|---|
| `.claude-plugin/` | the plugin manifest (`sf`) and its marketplace (`softwarefactory`) |
| `skills/` | `/sf:requirement`, `/sf:dashboard` |
| `.claude/agents/` | the agents run by the orchestrator: `req-writer` (for a start from the dashboard or `factory.sh start`), `issue-editor` (for a need or a comment from the dashboard, or `factory.sh new` and `edit`), `req-checker`, `implementer`, `branch-tester`, `regression-tester` |
| `rules.md` | the rules every agent follows |
| `CLAUDE.md` | how to develop the factory itself |
| `scripts/factory.sh`, `scripts/softwarefactory/` | the orchestrator (LangGraph graph, git helpers, the dashboard's server) |
| `dashboard/` | the dashboard's page (React, TypeScript), and its build in `dist/` |
| `docs/factory-pipeline.*` | the full pipeline diagram |
| `requirements/_TEMPLATE.md` | the requirement template (the requirements themselves live in the product) |
| `test/` | local only: a product repository to try the factory |
