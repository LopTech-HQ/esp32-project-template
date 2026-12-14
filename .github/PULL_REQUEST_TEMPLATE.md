## Description

<!-- Briefly describe what this PR does -->

## Type of Change

<!-- Mark the relevant option with an [x] -->

- [ ] Bug fix
- [ ] New feature
- [ ] Enhancement/Improvement
- [ ] Documentation update
- [ ] Refactoring
- [ ] Configuration change

## Related Issue/Task

<!-- Link to related issue, task, or ticket number -->

## Checks Run

<!-- Every command run for this PR, where it ran (host, dev container, dev image, QEMU or board) and its
     result: the exit code and the test counts. Add the e2e and board runs when they apply. A check that did
     not run is not listed as passed: say why, and link its leftover issue.
     The checklist: docs/standards/definition-of-done.md -->

| Command | Where | Result |
| --- | --- | --- |
| `./tests/host/run_tests.sh` | | |
| `./scripts/run_all_tests.sh --scripts` | | |
| `CI=1 idf.py build` | | |
| `CI=1 ./tests/esp32/run_tests.sh --build-only` | | |
| `./scripts/check_format.sh` | | |
| `./scripts/lint.sh` | | |
| `./scripts/check_agent_docs.py` | | |

## Leftovers

<!-- One issue for each thing this PR leaves undone: a board run that could not happen (labels needs-triage
     and board-run), an unfinished item, anything noticed along the way (label needs-triage). Write "None"
     when there are none. -->

- #

## Additional Notes

<!-- Any additional information, screenshots, or context -->
