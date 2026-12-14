---
name: setup-ci
description: "Finalise the CI workflows, CODEOWNERS and the release signing key setup for this project. Started only by the user."
disable-model-invocation: true
---

# Setup CI

Finalise CI workflow and CODEOWNERS for this project.

## Steps

1. Read `docs/standards/security-and-release.md`

Ask the user:
1. Project name (for release ZIP and GitHub Release title)
2. Team GitHub usernames (for CODEOWNERS)
3. ESP-IDF version (default: v5.5.2)
4. Secure Boot + flash encryption needed?
5. Where is the master copy of the signing key kept?
   - **Default**: a password manager or encrypted offline storage. No cloud questions follow, and
     `INSTALL_AWS` in `.devcontainer/devcontainer.json` stays `"false"`.
   - **AWS S3** (opt-in): ask for the bucket name and its region. Then set `"INSTALL_AWS": "true"` under
     `build.args` in `.devcontainer/devcontainer.json`, uncomment the `~/.aws` mount line there, and point the
     user to `docs/cloud-key-storage-aws.md` for the login, bucket and access-rights steps.

CI reads the key from the `SECURE_BOOT_SIGNING_KEY` GitHub secret in both cases.

## Files to Create / Update

**`.github/CODEOWNERS`**
```
/main/ @<username>
/components/ @<username>
/.github/ @<username>
/scripts/ @<username>
```

**`.github/workflows/esp32_release.yml`**
- Update project name in release title
- Verify ESP-IDF version
- Verify host test step
- Verify signing key handling

**`.github/workflows/pr_checks.yml`**
- Verify the ESP-IDF jobs run in the dev image (the `Find the dev image` step, `scripts/dev_image.py`) and
  that an image is published for the current `.devcontainer/Dockerfile` (`./scripts/dev_image.py ref`)
- Verify the `target` matches the default board (`boards/default.txt`)

## Branch Protection

Tell the user to require the pull request checks on `main`: the check names are in `CONTRIBUTING.md`, "Pull
Request Checks". Repository settings are the user's to change; do not change them yourself.

## GitHub Secrets

For release builds, instruct user to add:
- `SECURE_BOOT_SIGNING_KEY` (base64-encoded RSA-3072 key)

Provide the exact generation and encoding commands.
