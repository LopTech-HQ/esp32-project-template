# Definition of Done

What every task meets before anyone calls it done: a feature, a fix or a docs change, made by an agent or a
person. The issue's own acceptance criteria apply on top of this checklist, and need the same proof.

---

## Three Rules

- **No "done" without the command output that proves it.** The output is the only proof a reviewer can
  check. "It builds" without it is a guess.
- **Host tests passing is not a firmware build.** Host tests build the business logic for the PC. Only the
  ESP-IDF build compiles the wrappers, `main/main.cpp` and the sdkconfig, so build the firmware too.
- **A hardware run where nothing passed is a failure.** A run with zero passed tests checked nothing, whether
  every test was skipped, deselected or never reached. The test runners exit non-zero on it: report it as a
  failure, never as a pass.

---

## The Checklist

| Step                                                         | Command                                                          | When                              |
| ------------------------------------------------------------ | ---------------------------------------------------------------- | --------------------------------- |
| Host tests pass                                              | `./tests/host/run_tests.sh`                                      | Always                            |
| Script tests pass                                            | `./scripts/run_all_tests.sh --scripts`                           | Always                            |
| The firmware builds                                          | `CI=1 idf.py build`                                              | Always                            |
| The on-target test app builds                                | `CI=1 ./tests/esp32/run_tests.sh --build-only`                   | Always                            |
| E2E suites pass                                              | `./tests/e2e/run_e2e.sh <suite> --qemu`                          | A suite, or code it runs, changed |
| Board run: the on-target and e2e tiers pass on a board       | `./tests/esp32/run_tests.sh`, then `./tests/e2e/run_e2e.sh all`  | The change reaches the device     |
| `docs/requirements.md` is updated                            | `git diff <base> -- docs/requirements.md`                        | Behaviour changed                 |
| Format check passes                                          | `./scripts/check_format.sh`                                      | Always                            |
| Lint passes                                                  | `./scripts/lint.sh`                                              | Always                            |
| Agent doc check passes                                       | `./scripts/check_agent_docs.py`                                  | Always                            |
| Every pull request check passes                              | `gh pr checks <number>`                                          | Always, once the PR is open       |
| The PR description lists every command run and its result   | `.github/PULL_REQUEST_TEMPLATE.md`, "Checks Run" and "Leftovers" | Always                            |

### Where the Commands Run

The ESP-IDF commands need an ESP-IDF environment: the dev container, a host with ESP-IDF's `export.sh`
sourced, or the dev image from the host (`./scripts/dev_image.py name` prints the image for this checkout):

```bash
docker run --rm -v "$PWD:/workspace/project" -w /workspace/project --user "$(id -u):$(id -g)" -e HOME=/tmp \
    "$(./scripts/dev_image.py name)" ./tests/host/run_tests.sh
```

A git worktree keeps its history in the main checkout's git folder, which the dev container cannot see. In
the dev image, mount that folder at its own path too, from inside the worktree:

```bash
git_dir="$(git rev-parse --git-common-dir)"
docker run --rm -v "$PWD:/workspace/project" -v "$git_dir:$git_dir" -w /workspace/project \
    --user "$(id -u):$(id -g)" -e HOME=/tmp "$(./scripts/dev_image.py name)" ./tests/host/run_tests.sh
```

### The Steps in Detail

- **E2E suites.** Every suite boots the firmware, so a change to code that runs at boot reaches all of them.
  `./tests/e2e/run_e2e.sh all --qemu` runs every suite marked `qemu`; a board-only suite runs in the board
  run.
- **Board run.** A change reaches the device when it touches anything built into the firmware or a test
  image, or anything that flashes or talks to a board (`scripts/board.py`, the test runners). A change to
  docs, CI or host-only scripts needs no board run. The runners pick the board as `testing-strategy.md`
  says: `--port`, else `ESPPORT`, else the only board connected. With no board attached, the board run is a
  leftover (below): the task is done when the rest of the checklist is, and the board run is tracked as its
  own issue.
- **Requirements.** A change in behaviour gets a changelog row with its issue ID, the new revision header,
  and every state definition, behaviour table and diagram it touches (`AGENTS.md`, "Always Update
  Requirements"). The diff against the branch the work started from shows them. A change with no behaviour
  change says so in the PR description.
- **Pull request checks.** The checks in `CONTRIBUTING.md`, "Pull Request Checks". Three of them are not in
  the table above: run them before the PR when the change touches what they check (sdkconfig files, board
  files, the release scripts): `./scripts/check_variants.sh`, `./scripts/check_release_boot_qemu.py` and
  `./scripts/check_release_boot_qemu.py --type dev`.
- **PR description.** Every command run, where it ran (host, dev container, dev image, QEMU or board) and
  its result: the exit code and the test counts. A check that did not run is never listed as passed: the
  description says why, and links its leftover issue.

---

## Leftovers Become Issues

Nothing unfinished lives only in a PR description, a commit message or a chat, because nobody reads a merged
PR again. Each of these gets its own issue in the project's tracker (`docs/agents/issue-tracker.md`),
labelled `needs-triage` and linked from the PR's "Leftovers" section, whether or not it is ready to triage:

- a board run that could not happen, also labelled `board-run`;
- any item left unfinished, including one the PR description calls pending;
- anything noticed mid-work that the task does not cover.

A board-run issue names the PR, the commit and the commands to run, so whoever has a board can run it
without reading the PR. They post the commands and their output on the issue and close it, and open a bug
for anything that failed.

```bash
gh issue create --label needs-triage --label board-run --title "Board run for #<pr>" --body "..."
gh issue list --label board-run    # the board runs still pending
```

The `board-run` label is made once per tracker. On GitHub:

```bash
gh label create board-run --color 5319E7 \
    --description "A board run that could not happen yet: run it when a board is attached"
```

Another tracker (Linear, Plane) uses a label of the same name.
