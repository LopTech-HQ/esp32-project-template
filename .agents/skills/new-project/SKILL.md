---
name: new-project
description: "Set up a copy of this template as a new project: host check, template examples, project name, version and code owners, Secure Boot and the signing key, then the first build and the pull request checks. Use when asked to set up this project, start a new project from the template, or finish its setup."
---

# New Project

Takes a fresh copy of the template to a project that builds and passes every pull request check. The scripts do
the work; you ask the questions, run the scripts and show what they did.

**Ask before each change.** A step that changes a file, the git history, GitHub or the host starts by saying
what will change, with the exact command, and runs only on the user's yes. Checks, dry runs and reading need no
yes. Where a question has a default, say it; the user's answer wins.

Work through the sections in order. A step the scripts report as done already is skipped with one line saying
so, so the skill also finishes a setup that stopped halfway.

## Host check

Run `./scripts/check_host.py`. It changes nothing. Exit 0: go on. Exit 1: take its `missing:` lines one at a
time. Each ends with the README section that installs the item: offer that section's commands, run them only on
a yes, and run the check again. Commands that need `sudo`, a password or an installer window are the user's to
run: hand them over and wait. The USB serial driver line may not apply (the check says when): the user decides.
On Windows without WSL the check points to the README's WSL route: the setup goes on from a WSL 2 shell, so
stop until the user is in one. Exit 2: report its message and stop.

The host gets only what the check names. ESP-IDF, the compilers, clang-format and QEMU come with the dev image.

Done when the check exits 0, or every line still missing is one the user chose to skip.

<!-- TEMPLATE-EXAMPLE-BEGIN strip -->
## Template examples

The template's example code goes first. A repository made with GitHub's "Use this template" strips itself: the
Template cleanup workflow pushes the stripped result to `main` on the first push. So while
`scripts/template_examples.txt` is still here:

1. When `origin` is on GitHub, fetch it. If `origin/main` no longer has `scripts/template_examples.txt`, the
   workflow ran: pull it.
2. Otherwise the workflow did not run. Show the dry run, `./scripts/strip_template_examples.py --dry-run`, then
   run `./scripts/strip_template_examples.py` and commit the staged result as
   `chore: Strip the template examples`. The strip refuses a tree with uncommitted changes.

Done when `scripts/template_examples.txt` is gone. The strip removes this section with it.

<!-- TEMPLATE-EXAMPLE-END strip -->
## Project identity

`./scripts/project_identity.py show` prints each field and marks the ones still on the template's placeholder.
Ask for:

- the project name, 1 to 31 letters, digits, `_` and `-`: it names the CMake project, the firmware binary and
  the release ZIPs;
- a starting version, only when the project has released firmware already: `version.txt` holds the newest
  release, and the template's `0.0.0` means none yet, so the default leaves it;
- the code owners' GitHub handles (`@user` or `@org/team`), or none for a project with one developer, which
  writes no `.github/CODEOWNERS`.

Show what `./scripts/project_identity.py set <name> --dry-run` would change, with `--start-version <version>`
and one `--owner <handle>` per owner as answered. Then run it without `--dry-run`, show `git diff`, and commit
as `chore: Set the project identity`. Exit 1 means a field holds another value already: show the fields it
names and ask the user what to do.

Done when the script printed "Set:" or "Already set:" for every field asked for, and the change is committed.

## Secure Boot and the signing key

A release build (`./scripts/build_release.sh --type release`, or the release workflow) signs the firmware with
the project's signing key, and its first boot turns on Secure Boot and flash encryption and locks the unit for
good (`docs/standards/security-and-release.md`). Dev builds and every pull request check run without the key.

Ask, in order:

1. **Secure Boot on or off.** Off: nothing is made or changed, and this section ends. Tell the user that release
   builds keep Secure Boot (`sdkconfig.release`) and stop until a key exists, and that
   `./scripts/signing_key.py new` makes one when they need it.
2. **Where the master copy of the key is kept.** The master copy is the key's source of truth and is never
   deleted: units already shipped accept only firmware signed with it.
    - A password manager or encrypted offline storage, the default: nothing in the repo changes.
    - AWS S3, opt-in: ask for the bucket and its region. Set `"INSTALL_AWS": "true"` under `build.args` in
      `.devcontainer/devcontainer.json`, uncomment the `~/.aws` mount line there, and commit as
      `chore: Turn on the AWS tools for the signing key`. Point the user to `docs/cloud-key-storage-aws.md`
      for the login, the bucket, its access rights and the upload, with their bucket and region filled in.
3. **Make the key.** Run `./scripts/signing_key.py new` on the host; `--repo <owner>/<name>` when `origin` is
   not the project's GitHub repository. It checks the gh login and the repository's secrets before it makes
   anything, makes the key in the dev image at `keys/secure_boot_signing_key.pem` (git-ignored), and sets the
   `SECURE_BOOT_SIGNING_KEY` secret from it. It never replaces a secret or a key file: a key already in
   `keys/` is the one it sends. Pass on what it prints. When it stops because the repository has the secret
   already, an earlier run did this step: go on. On any other exit 1 or 2, its message says what to do by hand
   (log in and run it again, or add the secret on GitHub): give the user that route.

The key file stays unread. Work with its path only: no command, message, log or commit of yours shows its
contents.

Then the user saves the master copy from `keys/secure_boot_signing_key.pem` to the place chosen in question 2.
Until they confirm, that file is the only copy: wait for the confirmation.

Done when Secure Boot is off, or when the secret is set (or the user has the manual route) and the user has
confirmed the master copy.

## First build and the pull request checks

1. Run the "Always" rows of the checklist in `docs/standards/definition-of-done.md` where ESP-IDF is: the dev
   container, or the dev image from the host ("Where the Commands Run" there). The firmware build proves the
   new name builds.
2. Ask where the setup commits go, then push them: to `main` of a new repository without branch protection, or
   to a branch with a pull request.
3. Watch the run of `.github/workflows/pr_checks.yml` (`gh run watch`) until it ends. A failed check gets fixed
   in the project and pushed again. When the `Find the dev image` step fails, the project changed
   `.devcontainer/` and needs its own image: `CONTRIBUTING.md`, "Dev Image". Publishing it is the user's step,
   since it needs a token that may write packages.

Done when every pull request check passed on GitHub, with the run's output shown.

## Branch protection

Repository settings are the user's: give the steps and change nothing. On GitHub, protect `main`: require a pull
request before merging, and require the status checks that `CONTRIBUTING.md`, "Pull Request Checks", lists
(Settings, Branches, "Require status checks to pass"). GitHub offers a check there once it has run, which the
section above made sure of.

## Report

End with the commits made, the checks run and their results, and what is left to the user: the master copy if
not confirmed, branch protection, and the next step, the requirements and the architecture through the issue
workflow (`AGENTS.md`, "Agent skills").
