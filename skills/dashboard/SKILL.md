---
name: dashboard
description: Starts the SoftwareFactory dashboard of the current project, a board of its requirements by stage (todo, in progress, in review, waiting for approval, done) served on http://localhost:8085, or stops it. Use when the user wants to see the board, the dashboard, or where the requirements stand.
argument-hint: "[stop] [--port N]"
---

Arguments: $ARGUMENTS

**Product repository.** The dashboard shows the git repository of the current directory: `<product>` is `git rev-parse --show-toplevel`. If the current directory is not in a git repository, stop and tell the user to run `git init` first. If `<product>` is `${CLAUDE_PLUGIN_ROOT}` (the factory itself), stop: the factory has no requirements of its own to show.

Run, from `<product>`, in the foreground: `${CLAUDE_PLUGIN_ROOT}/scripts/factory.sh dashboard`, followed by `stop` and `--port <N>` when the user gave them. It returns as soon as the dashboard is started or stopped. The first start builds the dashboard's container image and can take a minute.

Then tell the user, in their own language:
- once started: the URL it printed, that the board refreshes by itself, that a branch waiting for approval can be approved there, or sent back to the implementer with remarks, and that it keeps running after this session, until `/sf:dashboard stop` (with the same `--port`, if one was given);
- once stopped: that it is stopped;
- on an error (no Docker or Podman, the port already taken by another program…): the error and what to do, such as another port with `/sf:dashboard --port 8090`.
