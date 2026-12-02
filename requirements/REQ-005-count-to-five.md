---
id: REQ-005
title: Count to five after the greeting
kind: feature
---
<!-- Do not add a `kind` field: the factory classifies the requirement (feature or constraint). -->

# REQ-005 — Count to five after the greeting

## Description

After printing `Hello World !` (REQ-004), the program counts from 1 to 5 on standard output,
one value per line, the value increasing by one every second. After `5`, the program exits
(REQ-003).

- If it is interrupted (`SIGINT` or `SIGTERM`) while counting, it stops and does not print
  the remaining values.
- If the command line is rejected (REQ-003), it does not count.

## How to test

`APP` is the absolute path of the software's binary, run in the environment it was built
for (on the host, or inside the `rust` build container of REQ-002).

1. Run `"$APP" </dev/null > out.txt; echo "exit=$?"; cat out.txt`.
   → Expected: `exit=0`, and `out.txt` holds the lines `Hello World !`, `1`, `2`, `3`, `4`,
   `5`, in that order.
2. Run `"$APP" </dev/null | while read -r line; do echo "$(date +%s.%N) $line"; done`.
   → Expected: each value is printed about one second after the previous one (between
   0.5 and 1.5 seconds).
3. Run `env --default-signal=INT,TERM "$APP" </dev/null > out.txt & pid=$!; sleep 2.5; kill -INT $pid; wait $pid; echo "exit=$?"; cat out.txt`.
   → Expected: `exit=130`, and `out.txt` starts with `Hello World !` and does not contain
   `5`.
4. Run `"$APP" --req-005-unknown-option </dev/null > out.txt; echo "exit=$?"; cat out.txt`.
   → Expected: a non-zero exit code, and `out.txt` contains only the line `Hello World !`.
5. The automated tests carrying `req_005` in their name cover steps 1 to 4 and run with the
   whole suite (`cargo test`).
   → Expected: they pass.
