# Contributing

## Development Workflow

This project uses [Git Flow](https://www.atlassian.com/git/tutorials/comparing-workflows/gitflow-workflow)
with [Conventional Commits](https://www.conventionalcommits.org/).

### Branch Naming

Format: `<type>/<short-description>` (lowercase, hyphens only, max 40 characters)

| Prefix | Purpose |
|---|---|
| `feature/` | New feature or capability |
| `bugfix/` | Bug fix |
| `release/` | Release preparation |
| `hotfix/` | Emergency fix on production |

Examples:
```
feature/spi-dma-support
bugfix/health-check-timeout
release/v1.2.0
hotfix/nvs-corruption
```

### Commit Messages

Format: `<type>(<scope>): <Subject>`

Pull requests are squash-merged, so the PR title becomes the commit subject on `main`. The subject rules below apply
to the PR title.

| Type | When to use |
|---|---|
| `feat` | New feature |
| `fix` | Bug fix |
| `refactor` | Code change with no functional change |
| `test` | Adding or updating tests |
| `docs` | Documentation only |
| `build` | Build system or dependency changes |
| `ci` | CI/CD changes |
| `chore` | Housekeeping (gitignore, formatting) |

The `scope` is the component or area affected:
```
feat(spi): Add DMA transfer support
fix(health): Handle NXP timeout correctly
test(gpio): Host unit tests for the interrupt handler
build(cmake): Add sensor_manager to the SRCS list
ci(release): Signing key restore step
```

Rules:
- Subject: starts with a capital letter after the colon, and is an imperative or a short noun phrase, with no
  trailing period
- Length: the PR title is at most 72 characters, not counting the ` (#NN)` that GitHub appends on merge
- One logical change per commit
- No "WIP" commits in PRs — squash before requesting review

### Pull Request Process

1. Branch from `main`; pull requests go back to `main`
2. Keep PRs focused — one logical change per PR
3. Self-review your diff before requesting review
4. At least **1 approval** required before merge
5. Respond to all review comments before merging
6. Rebase onto the latest `main` before merge; pull requests are squash-merged

### Code Standards

See `docs/standards/coding-standards.md` for:
- C++17 naming conventions
- File organization rules
- Clang-format settings
- Include guard format

### Adding a New Component

Production code lives in the shared `components/app_core` component; `main/` holds only the composition root
(`main.cpp`). Follow the recipe in `docs/standards/architecture-patterns.md`, "Adding a Module": the files to
create, their CMake and host test registration, and the wiring in `main.cpp` and `App`.

### Running Tests Before Opening a PR

Every pull request meets the definition of done in `docs/standards/definition-of-done.md`: the checks to
run, with the command for each, and an issue for anything left unfinished. The pull request template has a
section for the checks run and one for those issues.

### Pull Request Checks

`.github/workflows/pr_checks.yml` runs on every pull request and on every push to `main`. Each check is its
own job, so one failure does not hide the others. To make them required, add these names under branch
protection (Settings, Branches, "Require status checks to pass"):

| Check | Runs | Fails when |
|---|---|---|
| `Format` | `./scripts/checks/check_format.sh` with clang-format 19.1.2 and ruff 0.17.6 | a C or C++ file does not match `.clang-format`, or a Python file is not what `ruff format` makes of it (`ruff.toml`) |
| `Lint` | `./scripts/checks/lint.sh`: shellcheck, and ruff 0.17.6 with `ruff.toml` | a shell or Python file has a finding, a Python line over 110 characters included |
| `Secrets` | `./scripts/checks/check_secrets.sh <base>` with gitleaks 8.30.1, then the scan's own tests on a generated key | a commit the change adds holds a key, a token or a certificate's private key, or the scan no longer finds a generated one |
| `Agent docs` | `./scripts/checks/check_agent_docs.py` | an agent doc names a path or slash command that does not exist, or the README names a path that does not exist, or the README, `AGENTS.md` and `docs/agent-usage-guide.md` name different skills, or the README's and `AGENTS.md`'s skill tables differ in their words |
| `Skill links` | `./scripts/checks/check_skill_links.py` | a skill in `.agents/skills/` has no link in `.claude/skills/`, or a link there is broken, absolute or points to another skill |
| `Interface includes` | `./scripts/checks/check_interface_includes.py` | a file includes another module's concrete header (`foo/foo.hpp`) where the module has an interface (`foo/foo_if.hpp`); `main/main.cpp` and a module's own test are exempt |
| `Firmware build` | `CI=1 idf.py build` | the dev firmware does not build, or its sdkconfig drifts |
| `On-target test app build` | `CI=1 ./tests/esp32/run_tests.sh --build-only` | the on-target test app does not build |
| `Host tests` | `./tests/host/run_tests.sh` | a host test fails or does not build |
| `Script tests` | `REQUIRE_GITLEAKS=1 REQUIRE_PDFTOTEXT=1 REQUIRE_RUFF=1 REQUIRE_CLANG_FORMAT=1 ./scripts/run_all_tests.sh --scripts` | a test of the Python scripts fails, or the dev image lacks gitleaks, pdftotext, ruff or clang-format, or its clang-format is not the version the `Format` check installs |
| `Skill frontmatter` | `./scripts/checks/check_skill_frontmatter.py` | a skill's `SKILL.md` in `.agents/skills/` has no frontmatter, frontmatter that PyYAML cannot parse, a key given twice, no `name` or `description`, or a `name` that is not its folder's |
| `Part skills` | `./scripts/checks/check_part_skills.py`: `./scripts/dev/datasheet.py check` on each `.agents/skills/part-*/` whose pinned PDFs are committed under its `source/`; a part skill whose PDF is not committed is listed as not checked, and CI downloads nothing | a fact of a part skill is not on its PDF's page, a pin's checksum does not match, or a citation is wrong (`datasheet.py`'s own list); a template or project with no part skill passes |
| `Build variants` | `./scripts/checks/check_variants.sh` | the dev, test and release configurations leak into each other |
| `Release boot in QEMU` | `./scripts/checks/check_release_boot_qemu.py` | a release ZIP fails its check, or, written with plain esptool, its first boot in QEMU burns other eFuses than `docs/security_hardening.md` lists, or the app does not start after the lock |
| `Dev ZIP in QEMU` | `./scripts/checks/check_release_boot_qemu.py --type dev` | a dev ZIP fails its check, or, written with plain esptool from its `flash_args`, does not boot in QEMU and print its version |
| `Smoke e2e in QEMU` | `./tests/e2e/run_e2e.sh smoke --qemu` | the firmware does not boot to App in QEMU, or the core dump of a crash at boot does not name the crashing function, read by the e2e helper and by `scripts/dev/board.py coredump --file` |

The ESP-IDF jobs run in the dev image: the dev container's image, pulled from the GitHub Container Registry
([Dev Image](#dev-image)). Each ESP-IDF job in `pr_checks.yml` downloads it in a step of its own,
`Download the dev image`, before its check, so a failed download fails that step and never reads as a failed
check. The release workflow uses the same image and downloads it the same way. Every command in the table also
runs locally in the dev container. A script test (`tests/scripts/test_workflows.py`) keeps the table equal to
`pr_checks.yml`: it fails when a check has no row, a row names no check, or a row's first command is not one
its check runs, where a placeholder such as `<base>` stands for one argument.

<!-- TEMPLATE-EXAMPLE-BEGIN strip -->
In the template itself every check also runs on the tree a new project is in after `/new-project`: the
examples stripped (`scripts/setup/strip_template_examples.py`), then the identity set with made-up values that
say they are a CI probe (`scripts/setup/project_identity.py set`). `.github/workflows/template_checks.yml`
calls these checks with those two commands as their setup, and its jobs are named
`Examples stripped / <check>`. Require them too. The strip removes this paragraph and that workflow.
<!-- TEMPLATE-EXAMPLE-END strip -->

### Dev Image

CI does not build the dev container's image, it pulls it: `ghcr.io/<owner>/<repository>-dev`, tagged with a
hash of the committed files the image is built from. So `.devcontainer/Dockerfile` is the only place that
names the ESP-IDF version, the QEMU build and the tool versions of the jobs that run in the image, and they
run with exactly those. The `Format`, `Lint` and `Secrets` jobs run outside it and install clang-format,
ruff and gitleaks at the image's versions: its ruff and gitleaks are pinned in the Dockerfile, its
clang-format is ESP-IDF's esp-clang, and the `Script tests` check fails when a pinned version differs from
the image's.

The image is built from every file in `.devcontainer/` except `devcontainer.json`. That file holds the dev
container's own settings: editor settings, and build arguments such as the AWS tools
(`docs/cloud-key-storage-aws.md`). The published image is the default build, without those arguments, and a
change to `devcontainer.json` alone needs no new image.

A commit that changes one of the image's files needs its image published, or the ESP-IDF jobs fail at their
`Find the dev image` step with the command to run. On a machine with Docker, outside the dev container, with
that commit checked out:

```bash
docker login ghcr.io              # with a token that may write packages (write:packages)
./scripts/dev/dev_image.py publish    # builds the image from .devcontainer/ and pushes it under that commit's tag
docker logout ghcr.io             # the login is only for the push; without a credential helper Docker
                                  # keeps it unencrypted in ~/.docker/config.json
```

To change the ESP-IDF version: change `IDF_VERSION` in the Dockerfile, commit, publish, open the pull request.
The image's clang-format is ESP-IDF's esp-clang: the new ESP-IDF's `tools/tools.json` gives its version, in
the `esp-clang` entry. If that is not the pin's version, then before you publish, move the `Format` job's
pin to it, then the Dockerfile's comment and each other place the pin test lists: a Dockerfile edit after
publishing changes the tag again. The `Script tests` check fails, naming the image's clang-format, when they
differ. Then run `./scripts/checks/check_format.sh --fix` in the dev container, which has the new
clang-format.
`./scripts/dev/dev_image.py name` prints the image a checkout belongs to.

The first push of a package needs two more steps, on the package's page on GitHub. Connect it to the
repository if the page offers "Connect Repository". And open it to CI: a new package is private, and a private
package that the repository may not read looks to CI like one that is not published. For a public repository,
make it public (the package's settings, "Change visibility"), so that pull requests from forks can pull it;
that cannot be undone, and an organisation has to allow public packages first (its settings, Packages,
"Package creation"). To keep it private, give the repository read access instead (the package's settings,
"Manage Actions access").

A project made from this template uses the template's image for as long as the image's files are unchanged,
and from its first change to them on publishes its own in the same way.

Old tags pile up on the registry. A tag may be deleted when nothing pulls it any more: no commit on `main`, no
open pull request, and no project made from this repository that still has those files unchanged. On the
registry a tag is a name for an image, and two tags can name the same image: deleting that image there
removes both.

### Formatting

Formatting is automatic. The devcontainer formats C, C++ and Python on save with the versions the `Format`
check pins: C and C++ with the C/C++ extension and the image's clang-format, Python with the ruff extension
and the image's ruff. A Claude Code hook (`.claude/hooks/format_edited_file.py`) formats each C, C++ and
Python file an agent edits. Python is laid out by `ruff format` with the settings of `ruff.toml`. To format
everything:

```bash
./scripts/checks/check_format.sh --fix
```

The `Format` check uses clang-format 19.1.2 and ruff 0.17.6. Other versions format a few constructs
differently; when the check and your editor disagree, install the same versions with
`pipx install clang-format==19.1.2` and `pipx install ruff==0.17.6`.

### Commit Hook

`.githooks/pre-commit` scans every staged file for keys and tokens with the `Secrets` check's gitleaks
(`./scripts/checks/check_secrets.sh --staged`), checks the staged C, C++, shell and Python files with the same
tools as the `Format` and `Lint` checks (clang-format and `ruff format` for the layout), and refuses the
commit with the fix command on a finding. A secrets finding names the file and the line, never the secret. The
devcontainer turns it on when it is created. In a clone used outside the devcontainer, turn it on once:

```bash
git config core.hooksPath .githooks
```

A tool missing on the machine is skipped with a warning, since CI still runs it. The devcontainer has all
four: clang-format, shellcheck, ruff and gitleaks. To have the hook scan where you commit on the host,
install gitleaks there ([README](README.md), "Host Tools"). Skip the hook once with `git commit --no-verify`.
