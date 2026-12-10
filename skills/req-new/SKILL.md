---
name: req-new
description: Writes a new SoftwareFactory requirement in requirements/ with the next free ID, then runs the whole factory chain on it (consistency check, implementation, tests, human validation, merge, regression). Use when the user wants to add, write or describe a new requirement or feature.
argument-hint: <free-form description of the feature>
---

Need expressed by the user: $ARGUMENTS

If the need is a change to an already merged requirement (modify, relax, extend or fix it), do not write a new requirement: use the `req-update` skill instead.

**Product repository.** The requirement belongs to the git repository of the current directory: `<product>` is `git rev-parse --show-toplevel`. If the current directory is not in a git repository, stop and tell the user to run `git init` first. If `<product>` is `${CLAUDE_PLUGIN_ROOT}` (the factory itself), stop: the factory never builds software in its own repository. Run every git command in the product (`git -C <product> …`), and write nothing in it but the requirement. A repository without any commit is fine: the factory creates its initial commit.

**GitHub.** The product is on GitHub when `git -C <product> config --get remote.origin.url` is a github.com address. Then every requirement comes from an issue labeled `factory`, its ID is the number of the issue on at least 3 digits (issue 12 → `REQ-012`), and the tested branch waits for the user as a pull request. Run every `gh` command from `<product>`. If `gh` is missing or not logged in (`gh auth status`), stop and tell the user to install it and to run `gh auth login`, answering yes when it offers to authenticate Git.

1. **Find the next free ID** in the product (on GitHub, skip this step: step 3 gives the ID). Take the highest `REQ-NNN` number used among:
   - the files on master: `git -C <product> ls-tree --name-only master requirements/` (none when the repository has no commit yet);
   - the files in the `<product>/requirements/` folder;
   - the branches: `git -C <product> branch --list "REQ-*"`.

   The next ID is that number + 1, on 3 digits. If there is none, it is `REQ-001`.
2. **Write the requirement** in English, following the template `${CLAUDE_PLUGIN_ROOT}/requirements/_TEMPLATE.md`. The user may describe the need in any language: translate it, and never copy non-English text into the file. Keep talking to the user in their own language.
   - a short title;
   - a precise description that covers edge cases.

   Do not say how to test it: the agents decide that from the description.

   Do not ask the user whether it is a feature or a technical constraint, and do not write a `kind` field: the factory decides that during the consistency check. Write it the same way in both cases.

   If the need is too vague to describe precisely, first ask the user the necessary questions.
3. **On GitHub, create the issue**, unless you were given one (`/sf:issues`). First check that the main checkout is ready (step 4), so as not to leave an issue behind. Then create the label if it is missing (`gh label list --search factory --json name`, then `gh label create factory --description "Built by SoftwareFactory"`), then the issue: `gh issue create --label factory --title "<title>" --body-file -`, with the description on its standard input. It prints the URL of the issue, which ends with its number.

   **Save** the file as `<product>/requirements/<ID>-<short-kebab-title>.md` (create the `requirements/` folder if it is missing). Do not commit it: the implementer will commit it on its branch.
4. **Start the whole chain** without asking for confirmation. Do not call the `req-checker` yourself: the `run` command does the consistency check as its first stage and stops there on a conflict.
   - First make sure the main checkout of the product is on `master` with no modified tracked files (`git -C <product> status --porcelain --untracked-files=no` must be empty); otherwise the script refuses to start. If it is not clean, tell the user what is modified and stop.
   - Run, from `<product>`, as a background Bash command (it can take a long time). The requirement path is relative to the product:
     `${CLAUDE_PLUGIN_ROOT}/scripts/factory.sh run requirements/<file>.md`, followed on GitHub by `--issue <number>`
   - Tell the user right away: the requirement file path, the URL of the issue on GitHub, and that the chain is running.
5. **Report when the command ends** (you are notified when the background command exits). Read its output and the reports it points to, then tell the user:
   - if it ended with `Waiting for human validation` (exit code 3): the branch waits for the user's validation. Tell the user the repository, the kind the factory chose, the branch, its pull request on GitHub (its URL is in the output), its **full diff** (`git -C <product> diff master...<branch>`, shown in a code block; for a very large diff, show it all except generated files such as lock files and say what was left out), what the implementer's report says, and the test result (the test report the output points to). Then ask plainly whether to merge it, or to refuse it with a comment saying what to change. On GitHub, add that `/sf:issues accept <issue>` and `/sf:issues comment <issue> <remarks>` do the same, also in a later session. Then run, as a background Bash command, `${CLAUDE_PLUGIN_ROOT}/scripts/factory.sh approve <branch>` or `${CLAUDE_PLUGIN_ROOT}/scripts/factory.sh reject <branch> "<comment in English>"` from `<product>` (the comment may be given in any language: translate it), and report again by these rules when it ends;
   - if it ended with `still waits for human validation` (exit code 2, on GitHub): GitHub could not publish or merge the branch. Tell the user why (the `ERROR:` line) and what to do. Nothing is lost: once it is solved, `approve` tries again;
   - if it ended with `Done.`: the kind the factory chose (feature or constraint), the branch merged into `master` and the regression result;
   - if it stopped at the consistency check (`CONFLICT`): the contradictions found, and a suggested rewording of the requirement (or a split into a constraint and a feature, if it mixed both). The requirement file stays uncommitted in `requirements/`: to try again, rework it there and, on GitHub, in its issue (`gh issue edit <number> --body-file -`), then run the same command again;
   - if it stopped later: at which stage (implementation, candidate test, fix after a rejection, merge, regression), why, and the report path.
