# Definition of Done

What every task meets before anyone calls it done: a feature, a fix or a docs change, made by an agent or a
person. The issue's own acceptance criteria apply on top of this checklist, and need the same proof.

---

## Three Rules

- **No "done" without the command output that proves it.** The output is the only proof a reviewer can
  check. "It builds" without it is a guess.
- **Host tests passing is not a firmware build.** Host tests build the business logic for the PC. Only the
  ESP-IDF build compiles the wrappers and `main/main.cpp` and checks the sdkconfig, so build the firmware too.
- **A hardware run where nothing passed is a failure.** A run with zero passed tests checked nothing, whether
  every test was skipped, ignored, deselected or never reached. Read the passed count, not only the exit code.
  The on-target and e2e runners fail such a run.

---

## The Checklist

| Step                                                      | Command                                                         | When                              |
| --------------------------------------------------------- | --------------------------------------------------------------- | --------------------------------- |
| Host tests pass                                           | `./tests/host/run_tests.sh`                                     | Always                            |
| Script tests pass                                         | `./scripts/run_all_tests.sh --scripts`                          | Always                            |
| The firmware builds                                       | `CI=1 idf.py build`                                             | Always                            |
| The on-target test app builds                             | `CI=1 ./tests/esp32/run_tests.sh --build-only`                  | Always                            |
| E2E suites pass in QEMU                                   | `./tests/e2e/run_e2e.sh all --qemu`                             | A suite, or code it runs, changed |
| Board run: the on-target and e2e tiers pass on a board    | `./tests/esp32/run_tests.sh`, then `./tests/e2e/run_e2e.sh all` | The change reaches the device     |
| `docs/requirements.md` is updated                         | `git diff <base> -- docs/requirements.md`                       | Behaviour changed                 |
| Format check passes (C, C++ and Python)                   | `./scripts/checks/check_format.sh`                                     | Always                            |
| Lint passes                                               | `./scripts/checks/lint.sh`                                             | Always                            |
| No key or token in the new commits (gitleaks 8.30.1)      | `./scripts/checks/check_secrets.sh <base>`                             | Always                            |
| Agent doc check passes                                    | `./scripts/checks/check_agent_docs.py`                                 | Always                            |
| Skill link check passes                                   | `./scripts/checks/check_skill_links.py`                                | Always                            |
| Interface include check passes                            | `./scripts/checks/check_interface_includes.py`                         | Always                            |
| Skill frontmatter check passes                            | `./scripts/checks/check_skill_frontmatter.py`                          | Always                            |
| Part skill check passes                                   | `./scripts/dev/datasheet.py check .agents/skills/part-<name>`       | A part skill changed              |
| Every pull request check passes                           | `gh pr checks <number>`                                         | Always, once the PR is open       |
| The PR description lists every command run and its result | `gh pr view <number>`                                           | Always, once the PR is open       |

### Where the Commands Run

The ESP-IDF commands need an ESP-IDF environment: the dev container, or a host with ESP-IDF's `export.sh`
sourced. The skill frontmatter check is one of them: it parses with the PyYAML of ESP-IDF's Python. A dev
container cannot open a git worktree, because it cannot see the main checkout's git folder. From the host, run
them in the dev image instead, with that folder mounted at its own path. The same lines work in a plain clone:

```bash
eval "$(./scripts/dev/dev_image.py ref)"    # image= and tag= of the image published for this checkout
git_dir="$(git rev-parse --path-format=absolute --git-common-dir)"
docker run --rm -v "$PWD:/workspace/project" -v "$git_dir:$git_dir" -w /workspace/project \
    --user "$(id -u):$(id -g)" -e HOME=/tmp "$image:$tag" ./tests/host/run_tests.sh
```

The part skill check, `./scripts/dev/datasheet.py`, reads PDFs with pdftotext, from the poppler-utils package
that the dev image installs, so it runs in the dev image, the same way. On a host without pdftotext, the
script tests that read a PDF skip; CI runs them in the dev image.

### The Steps in Detail

- **E2E suites.** Every suite boots the firmware, so a change to code that runs at boot reaches all of them.
  `all --qemu` runs every suite marked `qemu` and skips the board-only ones, which run in the board run. To
  run one suite: `./tests/e2e/run_e2e.sh <suite> --qemu`.
- **Board run.** A change reaches the device when it touches anything built into the firmware or a test
  image, or anything that flashes or talks to a board (`scripts/dev/board.py`, the test runners). A change to
  docs, CI or host-only scripts needs no board run. The runners pick the board as `testing-strategy.md`
  says: `--port`, else `ESPPORT`, else the only board connected. With no board attached, the board run is a
  leftover (below): the task is done when the rest of the checklist is, and the board run is tracked as its
  own issue.
- **Requirements.** What the update holds is in `AGENTS.md`, "Always Update Requirements". The diff against
  the branch the work started from shows it. A change with no behaviour change says so in the PR description.
- **Secrets scan.** `check_secrets.sh` runs gitleaks, pinned to 8.30.1, on the commits from the base branch
  to HEAD, and the commit hook runs it on the staged changes. The dev image has it, so run it there as the
  other commands (above), or on a host that has it (README, "Host Tools"). A finding names the file, the line
  and the commit, never the secret. A key that reached a pushed commit is public: revoke it, then remove it.
- **Part skill check.** `./scripts/dev/datasheet.py check` proves a part skill's facts against its pinned PDFs
  (`.agents/skills/datasheet-to-part-skill/SKILL.md`). The `Part skills` pull request check
  (`./scripts/checks/check_part_skills.py`) runs it on every part skill whose PDFs are committed under its
  `source/`, as a private repo does. CI downloads nothing, so a part skill whose PDF is not committed, in a
  public repo, is listed in that job's output as not checked and passes it: its proof is the local run, with
  `--pdf <source>=<file>` for each PDF. The job passes when there is no part skill.
- **Pull request checks.** Every job in `.github/workflows/pr_checks.yml` (`CONTRIBUTING.md`, "Pull Request
  Checks"). Those the checklist above does not name, such as the build variants and the release boot in
  QEMU, also run before the PR when the change touches what they check: sdkconfig files, board files, the
  release scripts.
- **PR description.** The "Checks Run" section of `.github/PULL_REQUEST_TEMPLATE.md`: every command run,
  where it ran (host, dev container, dev image, QEMU or board) and its result, the exit code and the test
  counts. A check that did not run is never listed as passed: the description says why, and links its
  leftover issue in the "Leftovers" section.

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
