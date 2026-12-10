---
name: req-update
description: Changes an already merged SoftwareFactory requirement by editing its file in requirements/, then runs the whole factory chain on it (consistency check, implementation, tests, human validation, merge, regression). Use when the user wants to modify, amend, relax, extend or fix an existing requirement.
argument-hint: <REQ-xxx> <free-form description of the change>
---

Change requested by the user: $ARGUMENTS

**Product repository.** The requirement belongs to the git repository of the current directory: `<product>` is `git rev-parse --show-toplevel`. If the current directory is not in a git repository, stop and tell the user to run `git init` first. If `<product>` is `${CLAUDE_PLUGIN_ROOT}` (the factory itself), stop: the factory never builds software in its own repository. Run every git command in the product (`git -C <product> …`), and write nothing in it but the requirement.

**GitHub.** The product is on GitHub when `git -C <product> config --get remote.origin.url` is a github.com address. Then every change comes from an issue labeled `factory`, and the tested branch waits for the user as a pull request. The requirement keeps its ID, whatever the number of the issue. Run every `gh` command from `<product>`. If `gh` is missing or not logged in (`gh auth status`), stop and tell the user to install it and to run `gh auth login`, answering yes when it offers to authenticate Git.

1. **Find the requirement.** The first argument is its ID (`REQ-` + at least 3 digits); the rest is the change. If there is no ID, or no change, ask the user.
   - It must be merged in the product: `git -C <product> ls-tree --name-only master requirements/ | grep "^requirements/<ID>-"`.
   - If it is not on `master` yet (only a file in `requirements/` or a branch in progress), stop: tell the user to edit that file directly, or to wait until it is merged.
   - If an update of the same ID is already in progress (a branch `<ID>-*` not merged into master: `git -C <product> branch --no-merged master --list "<ID>-*"`), stop and tell the user.
   - The main checkout of the product must be on `master`, and no tracked file other than this requirement may be modified (`git -C <product> status --porcelain --untracked-files=no`). Otherwise, tell the user what is modified and stop.
   - If the requirement file already has uncommitted changes, show them (`git -C <product> diff master -- <file>`) and ask whether to build on them or start again from the version on `master`.
2. **Edit the requirement file in place**, `<product>/requirements/<ID>-<title>.md`, in English. The user may describe the change in any language: translate it, and never copy non-English text into the file. Keep talking to the user in their own language.
   - Keep the `id` and the file name. Change the title only if the user asks.
   - Remove the `kind` line from the frontmatter: the factory decides the kind again.
   - Change only what the request is about, and keep the rest word for word. Do not say how to test it: the agents decide that from the description.
   - If the change is too vague to describe precisely, first ask the user the necessary questions.
   - Do not commit: the implementer takes the change to its branch.
3. **Show the change** to the user as a short summary of what is added, removed or changed (`git -C <product> diff master -- <file>`).
4. **On GitHub, create the issue**, unless you were given one (`/sf:issues`): create the label if it is missing (`gh label list --search factory --json name`, then `gh label create factory --description "Built by SoftwareFactory"`), then the issue: `gh issue create --label factory --title "<ID>: <short summary of the change>" --body-file -`, with the summary of step 3 on its standard input. It prints the URL of the issue, which ends with its number.
5. **Start the whole chain** without asking for confirmation. Run, from `<product>`, as a background Bash command (it can take a long time). The requirement path is relative to the product:
   `${CLAUDE_PLUGIN_ROOT}/scripts/factory.sh update requirements/<file>.md`, followed on GitHub by `--issue <number>`
   Tell the user right away: the requirement file, the URL of the issue on GitHub, and that the chain is running.
6. **Report when the command ends** (you are notified when the background command exits). Read its output and the reports it points to, then tell the user:
   - if it ended with `Waiting for human validation` (exit code 3): the branch waits for the user's validation. Tell the user the repository, the kind the factory chose, the branch, its pull request on GitHub (its URL is in the output), its **full diff** (`git -C <product> diff master...<branch>`, shown in a code block; for a very large diff, show it all except generated files such as lock files and say what was left out), what the implementer's report says, and the test result (the test report the output points to). Then ask plainly whether to merge it, or to refuse it with a comment saying what to change. On GitHub, add that `/sf:issues accept <issue>` and `/sf:issues comment <issue> <remarks>` do the same, also in a later session. Then run, as a background Bash command, `${CLAUDE_PLUGIN_ROOT}/scripts/factory.sh approve <branch>` or `${CLAUDE_PLUGIN_ROOT}/scripts/factory.sh reject <branch> "<comment in English>"` from `<product>` (the comment may be given in any language: translate it), and report again by these rules when it ends;
   - if it ended with `still waits for human validation` (exit code 2, on GitHub): GitHub could not publish or merge the branch. Tell the user why (the `ERROR:` line) and what to do. Nothing is lost: once it is solved, `approve` tries again;
   - if it ended with `Done.`: the kind the factory chose, the branch merged into `master`, what the implementer changed besides the requirement, and the regression result;
   - if it stopped at the consistency check (`CONFLICT`): the contradictions found and a suggested rewording. The change stays uncommitted in the requirement file, so it can be reworked; until then, it blocks any other factory run. To drop it: `git -C <product> restore <file>`;
   - if it stopped later: at which stage, why, and the report path. Say where the change is now: still uncommitted on `master` (implementer blocked before committing), on the update branch, or already on `master` (the regression failed after the merge).
