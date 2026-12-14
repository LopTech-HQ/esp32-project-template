#!/usr/bin/env python3
"""The Secure Boot signing key: make it in the dev image and give it to CI, without ever printing it.

Usage:
  ./scripts/signing_key.py new [--repo <owner>/<name>]

  new   For a project that uses Secure Boot. Checks first, then makes the key and sets the CI secret:
          1. gh (the GitHub CLI) is installed and logged in to github.com.
          2. GitHub lets this account list the repository's Actions secrets (the access that setting one
             needs, though a token limited to reading secrets passes here and fails at the send), and
             the repository has no SECURE_BOOT_SIGNING_KEY secret yet. This script never replaces one.
          3. The repository is not the template's own, and keys/ is git-ignored.
        Only then it makes a Secure Boot V2 RSA-3072 key in the dev image (espsecure.py) and writes it to
        keys/secure_boot_signing_key.pem, the file release builds sign with (git-ignored, mode 600). A key
        already in that file is used as it is, never replaced: running again after a failed send sends the
        same key. Last, it sets the SECURE_BOOT_SIGNING_KEY secret to the base64 of the file, the format
        .github/workflows/esp32_release.yml restores, passing it to gh secret set on stdin.

  --repo <owner>/<name>   The GitHub repository that gets the secret. Default: the origin remote's.

Saving the master copy of the key (password manager or encrypted offline storage) is the user's step, and
the script ends by saying so. The build never makes a key.

The key is never printed or logged. It goes from the container to this script on the container's stdout,
with Docker's logging off for that run, and to gh on stdin. In error output from a tool that handled the
key, anything that could be key material is hidden: a PEM block and any long run of base64.

When a check fails, nothing is made and the script says what to do by hand: log in and run it again, or add
the secret on GitHub (docs/release_process.md, "Signing Key Management"). When setting the secret fails, the
key stays in keys/.

Exit code: 0 when the secret is set; 1 when it is not, because GitHub or a tool refused (no rights, the
secret exists, making or sending the key failed); 2 on a usage or setup error (a --repo that is not
<owner>/<name>, gh or Docker missing, not logged in, no dev image or a failed pull, keys/ not git-ignored,
a file in keys/ that is not a private key, the template's own repository).
"""

import argparse
import base64
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))  # dev_image: the repository and the dev image

import dev_image  # noqa: E402

SECRET = "SECURE_BOOT_SIGNING_KEY"
# The key sdkconfig.release names (CONFIG_SECURE_BOOT_SIGNING_KEY) and scripts/build_release.sh checks.
KEY_FILE = "keys/secure_boot_signing_key.pem"
RERUN = "./scripts/signing_key.py new"
BY_HAND_DOC = 'docs/release_process.md, "Signing Key Management"'

# Run in the dev image. The key is made in /dev/shm, a memory file system, so it never reaches the container's
# disk, and it is the only thing on stdout: espsecure.py's own message goes to stderr.
GENERATE = ("espsecure.py generate_signing_key --version 2 --scheme rsa3072 /dev/shm/key.pem >&2 "
            "&& cat /dev/shm/key.pem")
_PEM = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----\n.+?\n-----END [A-Z0-9 ]*PRIVATE KEY-----\n?",
                  re.DOTALL)
# <owner>/<name> as GitHub allows them: an owner of letters, digits and inner hyphens, a name that may also
# hold dots and underscores.
_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")
# Hidden in a tool's error output: a PEM block, from the line of its BEGIN marker to the line of its END
# marker, and any run of base64 as long as half a line of a key file.
_PEM_MARKER = re.compile(r"-----(BEGIN|END) [A-Z0-9 ]+-----")
_KEY_LIKE = re.compile(r"[A-Za-z0-9+/=]{32,}")


class SetupError(Exception):
    """The machine or the checkout is not ready, and nothing was made: exit code 2."""


class RefusedError(Exception):
    """GitHub or a tool refused, and the secret is not set: exit code 1."""


def check_ignored(root):
    """The key file is git-ignored, so it can never be committed."""
    result = subprocess.run(["git", "-C", str(root), "check-ignore", "--quiet", KEY_FILE],
                            stdin=subprocess.DEVNULL, capture_output=True, check=False)
    if result.returncode != 0:
        raise SetupError(f"{KEY_FILE} is not git-ignored here, so a key there could be committed. Nothing "
                         "was made. Put keys* back in .gitignore, as the template has it, then run this "
                         "again.")


def check_logged_in():
    """gh is installed and logged in to github.com."""
    if shutil.which("gh") is None:
        raise SetupError("gh (the GitHub CLI) is not installed, so no key was made. Install it "
                         f"(https://cli.github.com), log in with gh auth login, then run {RERUN} again.")
    result = subprocess.run(["gh", "auth", "status", "--hostname", "github.com"], stdin=subprocess.DEVNULL,
                            capture_output=True, check=False)
    if result.returncode != 0:
        raise SetupError("gh is not logged in to github.com, so no key was made. Log in, then run this "
                         f"again:\n  gh auth login\n  {RERUN}")


def target_repository(root, given):
    """<owner>/<name> of the repository that gets the secret: --repo, else the origin remote's."""
    if given:
        if _REPOSITORY.fullmatch(given) is None:
            raise SetupError(f"--repo {given} is not <owner>/<name>, as in Example-Org/my-project. Nothing "
                             "was made.")
        repository = given
    else:
        try:
            repository = dev_image.repository_from_remote(dev_image.git(root, "remote", "get-url", "origin"))
        except dev_image.SetupError as error:
            raise SetupError(f"{error} Pass the repository with --repo <owner>/<name>.") from None
    if repository.lower() == dev_image.TEMPLATE_REPOSITORY.lower():
        raise SetupError(
            f"{repository} is the template's own repository, and its CI key is not this project's. Nothing "
            "was made. Make the project's repository from the template and set it as the origin remote, or "
            "pass it with --repo <owner>/<name>.")
    return repository


def existing_secrets(repository):
    """The names of the repository's Actions secrets. GitHub answers only an account that may manage them."""
    result = subprocess.run(["gh", "secret", "list", "--repo", repository, "--app", "actions"],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RefusedError(
            f"GitHub did not let this account read the secrets of {repository}, so no key was made. gh said: "
            f"{result.stderr.strip()}\n"
            f"Setting a secret needs write access to the repository (in a personal repository, being a "
            f"collaborator). Run {RERUN} again as an account that has it, or make the key and add the "
            f"secret by hand: {BY_HAND_DOC}.")
    # Not a terminal, so gh prints one secret a line: its name, a tab, when it was last set.
    return {line.split("\t", 1)[0].strip() for line in result.stdout.splitlines() if line.strip()}


def scrub(text):
    """A tool's error output with anything that could be key material hidden: a PEM block, also one cut short,
    and every long run of base64."""
    lines, inside = [], False
    for line in text.splitlines():
        marker = _PEM_MARKER.search(line)
        if inside:
            inside = not (marker and marker.group(1) == "END")
            continue
        if marker:
            inside = marker.group(1) == "BEGIN"
            line = line[:marker.start()] + "[hidden]"
        lines.append(_KEY_LIKE.sub("[hidden]", line))
    return "\n".join(lines).strip()


def docker_has_image(reference):
    result = subprocess.run(["docker", "image", "inspect", reference], stdin=subprocess.DEVNULL,
                            capture_output=True, check=False)
    return result.returncode == 0


def find_or_pull_image(root):
    """<image>:<tag> of the dev image published for this checkout, pulled when it is not here yet."""
    if shutil.which("docker") is None:
        raise SetupError("Docker is not installed, and the key is made in the dev image. Nothing was made. "
                         f"Install Docker (README, \"Common Setup\"), then run {RERUN} again.")
    try:
        tag = dev_image.image_tag(dev_image.inputs_hash(root))
        repository = dev_image.repository(root)
    except dev_image.SetupError as error:
        raise SetupError(str(error)) from None
    candidates = dev_image.candidates(repository)
    for name in candidates:
        if docker_has_image(f"{name}:{tag}"):
            return f"{name}:{tag}"
    name = dev_image.find_image(repository, tag)
    if name is None:
        looked = "\n".join(f"  {candidate}:{tag}" for candidate in candidates)
        raise SetupError(f"No dev image is published for this checkout (tag {tag}), so no key was made. "
                         f"Looked for:\n{looked}\nPublish it first: ./scripts/dev_image.py publish "
                         "(CONTRIBUTING.md, \"Dev Image\").")
    reference = f"{name}:{tag}"
    print(f"Pulling the dev image {reference} (once) ...", flush=True)
    if subprocess.run(["docker", "pull", reference], stdin=subprocess.DEVNULL, check=False).returncode:
        raise SetupError(f"docker pull {reference} failed, so no key was made.")
    return reference


def make_key(image):
    """Makes a key in the dev image and returns it. The container has no network, and Docker keeps no log of
    its output."""
    print(f"Making a Secure Boot V2 RSA-3072 key in the dev image {image} ...", flush=True)
    result = subprocess.run(["docker", "run", "--rm", "--network=none", "--log-driver=none", image,
                             "bash", "-c", GENERATE], stdin=subprocess.DEVNULL, capture_output=True,
                            check=False)
    match = _PEM.search(result.stdout) if result.returncode == 0 else None
    if match is None:
        said = scrub(result.stderr.decode(errors="replace"))
        raise RefusedError(f"Making the key in the dev image failed (exit {result.returncode}), so no key "
                           f"was made and nothing was sent. It said:\n{said}")
    key = match.group(0)
    return key if key.endswith(b"\n") else key + b"\n"


def write_key(path, key):
    """Writes a new key file that only its owner can read. Never replaces a file."""
    path.parent.mkdir(mode=0o700, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as key_file:
        key_file.write(key)


def send_key(repository, key):
    """Sets the secret to the key's base64, the format the release workflow restores, passed on stdin."""
    value = base64.b64encode(key)
    result = subprocess.run(["gh", "secret", "set", SECRET, "--repo", repository, "--app", "actions"],
                            input=value, capture_output=True, check=False)
    if result.returncode != 0:
        said = scrub(result.stderr.decode(errors="replace"))
        raise RefusedError(
            f"gh secret set failed (exit {result.returncode}), so {repository} does not have the {SECRET} "
            f"secret. gh said:\n{said}\n"
            f"The key stays in {KEY_FILE} (git-ignored). Run {RERUN} again to send that same key, or add the "
            f"secret by hand: {BY_HAND_DOC}. Either way, save its master copy.")


def cmd_new(args):
    repository = target_repository(ROOT, args.repo)
    check_ignored(ROOT)
    check_logged_in()
    if SECRET in existing_secrets(repository):
        raise RefusedError(
            f"{repository} already has the {SECRET} secret, so no key was made. This script never replaces "
            "it: units that booted a release image take only images signed with its key. For a local release "
            f"build, copy the key from its master copy to {KEY_FILE}. To replace the "
            "secret on purpose, do it on GitHub: the repository's Settings, Secrets and variables, Actions.")
    path = ROOT / KEY_FILE
    if path.exists():
        key = path.read_bytes()
        if _PEM.fullmatch(key.strip() + b"\n") is None:
            raise SetupError(f"{KEY_FILE} is there but is not a PEM private key, so nothing was sent. This "
                             "script never replaces a key file: put the key from its master copy there, or "
                             f"move the file away to make a new key, then run {RERUN} again.")
        print(f"Sending the key already in {KEY_FILE}: this script never replaces a key file.")
    else:
        key = make_key(find_or_pull_image(ROOT))
        write_key(path, key)
        print(f"Made a new signing key: {KEY_FILE} (git-ignored, readable only by you).")
    send_key(repository, key)
    print(f"Set the {SECRET} secret on {repository}: release builds in CI sign with this key.\n"
          f"Your step now: save the master copy of {KEY_FILE} in the team password manager or encrypted "
          "offline storage (or in S3, with the AWS opt-in: docs/cloud-key-storage-aws.md). GitHub never "
          "shows a secret again, so the master copy is the key's only copy outside this folder.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="The Secure Boot signing key: make it and give it to CI.",
                                     epilog="Full description: the comment at the top of this file.")
    parser.add_argument("command", choices=("new",))
    parser.add_argument("--repo", metavar="<owner>/<name>",
                        help="the GitHub repository that gets the secret (default: the origin remote's)")
    args = parser.parse_args(argv)
    try:
        return cmd_new(args)
    except SetupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except RefusedError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
