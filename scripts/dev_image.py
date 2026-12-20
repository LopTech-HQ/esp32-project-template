#!/usr/bin/env python3
"""The dev image: the image of the dev container, published so that CI runs in the same one.

The image is built from .devcontainer/ on a developer's machine and pushed to the GitHub Container Registry.
CI never builds it. It pulls the image whose tag is a hash of the committed files the image is built from, so
the versions in the Dockerfile are the only ones there are, and a change to one of those files without a
published image fails at once, with the command to run.

The image is built from every file in .devcontainer/ except devcontainer.json. That file holds the dev
container's own settings: editor settings, and build arguments such as the AWS tools. The published image
is the default build, without those arguments, and a change to devcontainer.json alone needs no new image.

  name      Print <image>:<tag> for this checkout. Looks at nothing but git.
  ref       For CI. Print `image=<image>` and `tag=<tag>` of the published image for this checkout, in the
            form of a GitHub Actions output file. Fails when no image is published for it, or when the image
            is private and may not be read: the registry gives the same answer for both.
  publish   Build the image from .devcontainer/ and push it. Run `docker login ghcr.io` first, with a token
            that may write packages.

The image is ghcr.io/<owner>/<repository>-dev, in lower case as the registry wants it. In CI the repository
is GITHUB_REPOSITORY, elsewhere the `origin` remote. `ref` looks for the repository's own image first and
then for the template's, which has the same tag as long as the project has not changed those files. So a
project made from the template needs no image of its own until it changes its Dockerfile.

The board tools and the signing key script do not call a command: they import `find_or_pull(root)`, which
returns the image of this checkout from this machine, or from the registry after a pull, and raises
`ImageError` with the reason when there is none. Each of them words its own message around it.

`find_or_pull(root, engine="podman")` does the same through Podman, for a host that has rootless Podman and
no docker command (scripts/code_nav.py uses it there). The engine is "docker" unless the caller says
otherwise, so the board tools and the signing key script, which run `docker` afterwards, never take a
Podman they cannot run with. Podman is asked `podman image exists` and `podman pull`. The registry is not
asked through it: `podman manifest inspect` of an image in a registry reads only a manifest list, and the
dev image is a single image manifest, so it fails for an image that is published. The registry's own HTTP
API answers instead, with the anonymous token a public package gives (`registry_has_image`).

`publish` refuses uncommitted changes to those files, because the tag is the hash of the committed ones. It
labels the image with the repository's address, the label GitHub reads to link a package to its repository,
and builds without provenance and SBOM attachments, so the image carries nothing from the machine that built
it. The first push of a package is not the end: see what `publish` prints.

Exit code: 0 on success, 1 when no image is published or docker fails, 2 on a usage or setup error.
"""

import argparse
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REGISTRY = "ghcr.io"
FOLDER = ".devcontainer"
# The dev container's own settings. Not part of the image, so not part of its tag.
SETTINGS = f"{FOLDER}/devcontainer.json"
# The repository this template lives in. Its image is the fallback of every project made from it.
TEMPLATE_REPOSITORY = "LopTech-HQ/esp32-project-template"
TAG_LENGTH = 12
# What a registry is asked for when it is asked whether an image is there: any kind of manifest.
MANIFEST_TYPES = ("application/vnd.oci.image.manifest.v1+json", "application/vnd.oci.image.index.v1+json",
                  "application/vnd.docker.distribution.manifest.v2+json",
                  "application/vnd.docker.distribution.manifest.list.v2+json")
REGISTRY_TIMEOUT_S = 20

_REMOTE = re.compile(r"^(?:https://|ssh://git@|git@)github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


class SetupError(Exception):
    """The checkout or the machine is not set up for the command."""


class RunError(Exception):
    """git or docker failed."""


class ImageError(Exception):
    """No dev image could be had for the checkout. The message is the reason; `kind` says which one:
    docker_missing, not_published (every candidate looked for is named) or pull_failed."""

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def repository_from_remote(address):
    """Returns <owner>/<repository> of a GitHub remote address."""
    match = _REMOTE.match(address.strip())
    if match is None:
        raise SetupError(f"The origin remote is not a GitHub repository: '{address.strip()}'. The dev image "
                         "is named after the repository on GitHub.")
    return f"{match.group(1)}/{match.group(2)}"


def image_name(repository):
    return f"{REGISTRY}/{repository.lower()}-dev"


def image_tag(inputs_hash_):
    return inputs_hash_[:TAG_LENGTH]


def git(root, *args):
    """Runs git in the checkout and returns what it prints. Raises SetupError when git fails."""
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SetupError(f"git {' '.join(args)} failed in {root}: {result.stderr.strip()}")
    return result.stdout


def repository(root, environ=None):
    """<owner>/<repository>: GITHUB_REPOSITORY in CI, the origin remote elsewhere."""
    environ = os.environ if environ is None else environ
    if environ.get("GITHUB_REPOSITORY"):
        return environ["GITHUB_REPOSITORY"]
    return repository_from_remote(git(root, "remote", "get-url", "origin"))


def inputs_hash(root):
    """A hash of the committed files the image is built from: .devcontainer/ without devcontainer.json.

    It is taken over git's own list of those files (mode, object hash and path of each), so it is the same
    on every machine and changes when one of the files changes, appears or goes.
    """
    listed = git(root, "ls-tree", "-r", "-z", "HEAD", "--", FOLDER).split("\0")
    entries = [entry for entry in listed if entry and entry.split("\t", 1)[-1] != SETTINGS]
    if not entries:
        raise SetupError(f"No committed files to build the image from in {FOLDER}/ of {root}.")
    return hashlib.sha256("\n".join(entries).encode()).hexdigest()


def inputs_are_dirty(root):
    """True when a file the image is built from has uncommitted changes."""
    return bool(git(root, "status", "--porcelain", "--", FOLDER, f":(exclude){SETTINGS}").strip())


def candidates(repository_):
    """The images that may hold this checkout's tag: the repository's own, then the template's."""
    names = [image_name(repository_)]
    template = image_name(TEMPLATE_REPOSITORY)
    if template not in names:
        names.append(template)
    return names


def image_exists(reference, engine="docker"):
    """True when the registry has the image. A registry that refuses the question counts as "no"."""
    if engine == "podman":
        return registry_has_image(reference)
    result = subprocess.run([engine, "manifest", "inspect", reference], stdin=subprocess.DEVNULL,
                            capture_output=True, check=False)
    return result.returncode == 0


def _head_manifest(opener, url, token):
    """True when the registry answers 200 to a HEAD request for the manifest; the HTTPError of any other
    answer is raised."""
    headers = {"Accept": ", ".join(MANIFEST_TYPES)}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, method="HEAD", headers=headers)
    with opener(request, timeout=REGISTRY_TIMEOUT_S) as response:
        return response.status == 200


def _anonymous_token(opener, challenge):
    """The token the registry's token server gives without a login, for what its `WWW-Authenticate: Bearer
    realm="...",service="...",scope="..."` challenge asks for. None when the challenge names no server over
    HTTPS or the server gives none."""
    fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    if not fields.get("realm", "").startswith("https://"):
        return None
    query = urllib.parse.urlencode({key: fields[key] for key in ("service", "scope") if key in fields})
    with opener(urllib.request.Request(f"{fields['realm']}?{query}"), timeout=REGISTRY_TIMEOUT_S) as response:
        answer = json.load(response)
    token = answer.get("token") if isinstance(answer, dict) else None
    return token if isinstance(token, str) and token else None


def registry_has_image(reference, *, opener=None):
    """True when the registry has the image <registry>/<repository>:<tag>, asked over the registry's HTTP API
    (the OCI distribution API) with the anonymous token a public package gives. Nothing else can be asked:
    `podman manifest inspect` reads a manifest list only, and the dev image is a single image manifest.
    A private package, a registry that cannot be reached and an answer that makes no sense count as "no".
    `opener` takes the place of urllib's urlopen in a test."""
    opener = urllib.request.urlopen if opener is None else opener
    host, _, rest = reference.partition("/")
    repository, _, tag = rest.rpartition(":")
    if not (host and repository and tag) or "/" in tag:
        return False
    url = f"https://{host}/v2/{repository}/manifests/{tag}"
    try:
        try:
            return _head_manifest(opener, url, None)
        except urllib.error.HTTPError as error:
            if error.code != 401:
                return False
            challenge = error.headers.get("WWW-Authenticate", "") if error.headers else ""
            token = _anonymous_token(opener, challenge)
        return token is not None and _head_manifest(opener, url, token)
    except (OSError, ValueError):  # urllib's errors are OSErrors, a body that is not JSON a ValueError
        return False


def find_image(repository_, tag, exists=None):
    """Returns the first candidate image that is published with this tag, or None."""
    exists = image_exists if exists is None else exists
    for name in candidates(repository_):
        if exists(f"{name}:{tag}"):
            return name
    return None


def image_on_machine(reference, engine="docker"):
    """True when the engine has the image on this machine. Podman has a command for exactly this question:
    `podman image exists`, which exits 0 when the image is there and 1 when it is not."""
    check = ["image", "exists"] if engine == "podman" else ["image", "inspect"]
    result = subprocess.run([engine, *check, reference], stdin=subprocess.DEVNULL, capture_output=True,
                            check=False)
    return result.returncode == 0


def pull_image(reference, engine="docker"):
    """Pulls the image, with the engine's output on the terminal. True when it worked."""
    result = subprocess.run([engine, "pull", reference], stdin=subprocess.DEVNULL, check=False)
    return result.returncode == 0


def _say(message):
    print(message, file=sys.stderr, flush=True)


def find_or_pull(root, *, engine="docker", local_has=None, registry_has=None, pull=None, announce=None):
    """Returns <image>:<tag>, the dev image for this checkout: the one on this machine, else the first
    candidate the registry has, pulled first. Raises SetupError when the checkout cannot say which image it
    needs, and ImageError with the reason when the engine is missing, no candidate has the tag or the pull
    fails. The kind of that error is still "docker_missing" for a missing Podman: it is the engine's command
    that is not there.

    engine is the command that is used, "docker" or "podman". local_has, registry_has and pull are the three
    steps, each taking an image reference (pull returns True when it worked); they default to the engine's
    own and a test passes its own. announce gets the line saying a pull starts, and defaults to stderr. A
    caller words its own message around the ImageError.
    """
    local_has = functools.partial(image_on_machine, engine=engine) if local_has is None else local_has
    registry_has = functools.partial(image_exists, engine=engine) if registry_has is None else registry_has
    pull = functools.partial(pull_image, engine=engine) if pull is None else pull
    announce = _say if announce is None else announce
    if shutil.which(engine) is None:
        raise ImageError("docker_missing", f"{engine.capitalize()} is not installed.")
    tag = image_tag(inputs_hash(root))
    repository_ = repository(root)
    names = candidates(repository_)
    for name in names:
        if local_has(f"{name}:{tag}"):
            return f"{name}:{tag}"
    name = find_image(repository_, tag, registry_has)
    if name is not None:
        reference = f"{name}:{tag}"
        announce(f"Pulling the dev image {reference} (once) ...")
        if not pull(reference):
            raise ImageError("pull_failed", f"{engine} pull {reference} failed.")
        return reference
    looked = "\n".join(f"  {name}:{tag}" for name in names)
    raise ImageError("not_published", f"No dev image is published for this checkout (tag {tag}). "
                                      f"Looked for:\n{looked}")


def docker(*args):
    """Runs a docker command with its output on the terminal. Raises RunError when it fails."""
    try:
        result = subprocess.run(["docker", *args], stdin=subprocess.DEVNULL, check=False)
    except FileNotFoundError:
        raise SetupError("docker not found. Publish from a machine with Docker, outside the dev container.") \
            from None
    if result.returncode != 0:
        raise RunError(f"docker {args[0]} failed with exit code {result.returncode}.")


def cmd_name(root):
    print(f"{image_name(repository(root))}:{image_tag(inputs_hash(root))}")
    return 0


def cmd_ref(root):
    repository_ = repository(root)
    tag = image_tag(inputs_hash(root))
    name = find_image(repository_, tag)
    if name is None:
        looked = "\n".join(f"  {candidate}:{tag}" for candidate in candidates(repository_))
        raise RunError(f"No dev image for this checkout (tag {tag}) can be pulled here. Looked for:\n"
                       f"{looked}\n"
                       f"Either it is not published yet, because a file the image is built from changed "
                       f"({FOLDER}/, all but devcontainer.json). On a machine with Docker, at this commit: "
                       f"docker login {REGISTRY}, then\n"
                       "  ./scripts/dev_image.py publish\n"
                       "Or it is published but private, and this repository may not read it. Make the "
                       "package public, or give the repository access in the package's settings on GitHub "
                       "(\"Manage Actions access\").")
    print(f"image={name}")
    print(f"tag={tag}")
    return 0


def cmd_publish(root):
    if inputs_are_dirty(root):
        raise SetupError(f"{FOLDER}/ has uncommitted changes. Commit them first: the image's tag is the hash "
                         "of the committed files.")
    repository_ = repository(root)
    reference = f"{image_name(repository_)}:{image_tag(inputs_hash(root))}"
    folder = Path(root) / FOLDER
    print(f"Building {reference} from {FOLDER}/ ...", flush=True)
    docker("build", "--provenance=false", "--sbom=false",
           "--label", f"org.opencontainers.image.source=https://github.com/{repository_}",
           "--tag", reference, "--file", str(folder / "Dockerfile"), str(folder))
    print(f"Pushing {reference} ...", flush=True)
    docker("push", reference)
    print(f"Published {reference}.\n"
          "If this was the package's first push, finish on its page on GitHub (the owner's Packages):\n"
          "  1. Connect it to the repository, if the page offers \"Connect Repository\".\n"
          "  2. A new package is private, and CI cannot read it. For a public repository make it public: "
          "Package settings, \"Change visibility\". If Public is greyed out, the organisation's settings "
          "(Packages, \"Package creation\") must allow public packages first. To keep it private, give "
          "the repository access instead: Package settings, \"Manage Actions access\".")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="The dev image: name it, find it for CI, publish it.",
                                     epilog="Full description: the comment at the top of this file.")
    parser.add_argument("command", choices=("name", "ref", "publish"))
    parser.add_argument("--repo", default=str(ROOT), metavar="<folder>",
                        help="the checkout to work on (default: the one this script is in)")
    args = parser.parse_args(argv)
    try:
        return {"name": cmd_name, "ref": cmd_ref, "publish": cmd_publish}[args.command](Path(args.repo))
    except SetupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except RunError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
