#!/usr/bin/env python3
"""Code navigation for agents: compiler-accurate symbol answers from clangd, run in the dev image.

  def     <file>:<line>[:<col>] [symbol]   where the symbol is defined
  refs    <file>:<line>[:<col>] [symbol]   every use of it in the firmware build
  callers <file>:<line>[:<col>] [symbol]   the functions that call it, with each call
  type    <file>:<line>[:<col>] [symbol]   its type and declaration
  symbol  <name>                           where a name (or Class::member) is declared and defined
  check   <file>                           clangd's errors and warnings for the file
  setup                                    once per machine: pull the dev image, make the compile list, index

The symbol is the name on that line that is meant; without it, the first name on the line. Each place in an
answer prints as <path>:<line>: <source line>, the path relative to the checkout. It answers for the checkout
it is in, a clone or a git worktree: run that checkout's own copy. File arguments are relative to the current
folder.

clangd runs in the dev image, the image scripts/dev/dev_image.py finds for this checkout, with the checkout
mounted where the dev container has it and a worktree's git folder at its own path. The mount path, clangd
and its arguments come from .devcontainer/devcontainer.json (workspaceFolder, and clangd.path and
clangd.arguments under the editor settings); the compile list's folder from .clangd. The image's entrypoint
loads the ESP-IDF environment, which puts ESP-IDF's clangd on the PATH.

The answers cover the firmware build only: its compile list, configured for the default board. Host tests,
code switched off by the sdkconfig or an #ifdef, and the on-target test app are not in it: use grep there.
When the compile list is missing, as in a fresh clone or a new worktree, or older than a committed build
input (CMakeLists.txt, a .cmake file, Kconfig, an sdkconfig file, a board file), it is made in the dev image
first: configure only, about a minute, no build. A compile list configured outside the dev image is refused,
because its paths do not exist in the container.

A lookup never starts slow work it cannot finish: when the dev image is not on this machine it stops at once
and says so (exit 3: use grep). Only `setup` pulls the image (several GB) and waits for the whole index. A
lookup waits up to 30 s for the index and then answers with what there is, saying so. A new worktree starts
from a copy of the main checkout's index. The index lives in .cache/ in the checkout (git-ignored).

Docker runs the container as this account, so what it writes into the checkout stays this account's. When
the docker command is Podman (podman-docker), it runs as container root, which rootless Podman maps to this
account. On a host with no docker command but a podman command, the containers run through `podman`, the
same way: as container root. CODE_NAV_DEBUG=1 shows clangd's log.

Exit code: 0 answered, 1 no answer (no result, check found errors, or clangd failed or did not answer in
time), 2 usage error, 3 not set up here (use grep), 4 no answer yet because the index is still being built.
The board tools use 2 for both a usage and a setup error; here 3 tells an agent to fall back to grep.
"""

import argparse
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "dev"))  # dev_image: the image to run clangd in
import dev_image  # noqa: E402

DEVCONTAINER = ".devcontainer/devcontainer.json"
# The committed files a firmware configure reads: when one is newer than the compile list, it is made again.
BUILD_INPUT = re.compile(
    r"(^|/)(CMakeLists\.txt|[^/]*\.cmake|Kconfig[^/]*|sdkconfig[^/]*|idf_component\.yml"
    r"|dependencies\.lock)$|^boards/"
)
# CMake projects of their own, not part of the firmware build.
OTHER_PROJECTS = ("tests/host/", "tests/esp32/")
# code_nav's folder, git-ignored: code_nav's clangd config (XDG_CONFIG_HOME), and clangd's index of the
# headers outside the checkout (ESP-IDF, the toolchain; XDG_CACHE_HOME), as a throwaway container would lose
# clangd's default place for it. clangd keeps the index of the checkout's own files next to the compile list,
# in <compile dir>/INDEX. It indexes only the compile list's files in the checkout, not the ESP-IDF sources.
CACHE = ".cache/code_nav"
INDEX = ".cache/clangd/index"
# Added unless devcontainer.json sets them. Four index threads, so the indexer does not take every core of
# a shared machine. The log level is info with CODE_NAV_DEBUG=1.
DEFAULT_ARGS = (("--background-index", "--background-index"), ("-j", "-j=4"))


# How long a request may take, how long a lookup waits for the index, and how long setup waits for all of it.
REQUEST_TIMEOUT_S = 120
LOOKUP_INDEX_WAIT_S = 30
SETUP_INDEX_WAIT_S = 3600
# How long clangd gets to exit on its own, then after a terminate, before it is killed.
CLOSE_WAIT_S = 2
# The commands that take <file>:<line>[:<col>] [symbol].
POSITION_COMMANDS = ("def", "refs", "callers", "type")
# LSP symbol kinds, as printed by `symbol`.
SYMBOL_KINDS = {
    5: "class",
    6: "method",
    8: "field",
    9: "constructor",
    10: "enum",
    11: "interface",
    12: "function",
    13: "variable",
    14: "constant",
    22: "enum-member",
    23: "struct",
    26: "type-parameter",
}

NO_DOCKER = "Neither docker nor podman is installed, so clangd cannot run in the dev image. Use grep."
# Exit codes besides 0 (answered) and 1 (no answer): a usage error, a machine or checkout not set up for
# lookups (use grep), and an index not built yet.
USAGE = 2
NOT_SET_UP = 3
INDEX_NOT_READY = 4


class CodeNavError(Exception):
    """A lookup that cannot be answered: a usage error, a checkout or machine not set up for it, or clangd
    failing. The message says what to do; exit_code is the exit code it ends the run with."""

    def __init__(self, message, exit_code=NOT_SET_UP):
        super().__init__(message)
        self.exit_code = exit_code


@dataclass(frozen=True)
class Config:
    """What code_nav reads from devcontainer.json and .clangd."""

    inside: str  # where the checkout is mounted in the container
    clangd: str  # the clangd binary
    clangd_args: tuple  # clangd's arguments, ${workspaceFolder} replaced
    compile_dir: str  # the compile list's folder, relative to the checkout


@dataclass(frozen=True)
class Engine:
    """The container engine and the command that runs it: Docker, Podman behind the docker command
    (podman-docker), or the podman command itself on a host that has no docker command."""

    podman: bool
    command: str = "docker"


DOCKER = Engine(podman=False)
PODMAN = Engine(podman=True)
PODMAN_COMMAND = Engine(podman=True, command="podman")


@dataclass(frozen=True)
class Checkout:
    root: Path  # the checkout's top folder: a clone or a worktree
    main_root: Path  # the main checkout, whose git folder a worktree uses
    git_dir: Path  # the git folder all checkouts share


def engine_from_version(version):
    """The engine behind the docker command, from what `docker --version` prints."""
    return PODMAN if "podman" in version.lower() else DOCKER


def find_engine():
    """The engine to run the dev image with: the docker command (Docker, or Podman behind it), and only when
    there is none the podman command. Raises CodeNavError when there is none this account can use."""
    if shutil.which("docker") is None:
        if shutil.which("podman") is None:
            raise CodeNavError(NO_DOCKER)
        if subprocess.run(["podman", "info"], capture_output=True, check=False).returncode != 0:
            raise CodeNavError(
                "podman info failed: this account cannot use Podman (is rootless Podman set "
                "up for it?). Use grep."
            )
        return PODMAN_COMMAND
    version = subprocess.run(["docker", "--version"], capture_output=True, text=True, check=False)
    if subprocess.run(["docker", "info"], capture_output=True, check=False).returncode != 0:
        raise CodeNavError(
            "docker info failed: this account cannot use Docker (is it in the docker group, "
            "is the daemon running?). Use grep."
        )
    return engine_from_version(version.stdout)


def find_image(checkout, engine, *, pull, local_has=None, registry_has=None, pull_image=None):
    """<image>:<tag>, the dev image of the checkout, through dev_image's lookup with the engine's command.
    With pull=False (a lookup) only an image already on this machine counts; with pull=True (setup) the
    published one is pulled when it is not. Raises CodeNavError with what to do."""
    if not pull:
        registry_has = lambda reference: False  # noqa: E731 - nothing is asked of the registry
    try:
        return dev_image.find_or_pull(
            checkout.root,
            engine=engine.command,
            local_has=local_has,
            registry_has=registry_has,
            pull=pull_image,
            announce=info,
        )
    except dev_image.SetupError as error:
        raise CodeNavError(str(error)) from None
    except dev_image.ImageError as error:
        if error.kind == "docker_missing":
            raise CodeNavError(f"{error} Use grep.") from None
        if error.kind == "not_published" and not pull:
            raise CodeNavError(
                "The dev image is not on this machine yet. Use grep for now: "
                "./scripts/dev/code_nav.py setup pulls it once (several GB, can take a long "
                "time)."
            ) from None
        raise CodeNavError(str(error)) from None


def find_checkout(folder):
    """The git checkout holding the folder. Raises CodeNavError outside one."""

    def git(*args):
        result = subprocess.run(
            ["git", "-C", str(folder), *args], capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            raise CodeNavError(f"{folder} is not in a git checkout: run code_nav inside the repository.")
        return result.stdout.strip()

    root = Path(git("rev-parse", "--show-toplevel")).resolve()
    git_dir = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    return Checkout(root=root, main_root=git_dir.parent, git_dir=git_dir)


def container_command(engine, image, checkout, config, command, *, workdir=None, interactive=False, env=()):
    """The docker run command line that runs `command` in the dev image, the checkout mounted at the dev
    container's path. The image's entrypoint loads the ESP-IDF environment first."""
    # Rootless Podman: container root is this account. Any other user maps to a borrowed ID.
    user = "0:0" if engine.podman else f"{os.getuid()}:{os.getgid()}"
    argv = [engine.command, "run", "--rm"]
    if interactive:
        argv += ["-i", "--init"]
    argv += ["--user", user, "-e", "HOME=/tmp"]
    for variable in env:
        argv += ["-e", variable]
    argv += ["-v", f"{checkout.root}:{config.inside}"]
    if not checkout.git_dir.is_relative_to(checkout.root):
        argv += ["-v", f"{checkout.git_dir}:{checkout.git_dir}"]
    argv += ["-w", workdir or config.inside, image, *command]
    return argv


def clangd_command(engine, image, checkout, config):
    """The command line that starts clangd in the dev image, speaking LSP on stdin and stdout."""
    env = (f"XDG_CACHE_HOME={config.inside}/{CACHE}", f"XDG_CONFIG_HOME={config.inside}/{CACHE}/config")
    clangd = [config.clangd, *config.clangd_args, f"--path-mappings={checkout.root}={config.inside}"]
    return container_command(engine, image, checkout, config, clangd, interactive=True, env=env)


def write_clangd_config(checkout):
    """code_nav's own clangd config, read in place of a user's: no index of the C++ standard library. clangd
    19 builds one in every new process, for seconds after the answer and without saving it, and a lookup
    would wait for it on exit. The project's index holds the standard library symbols its files use."""
    path = checkout.root / CACHE / "config" / "clangd" / "config.yaml"
    text = "# Written by scripts/dev/code_nav.py on every run.\nIndex:\n  StandardLibrary: No\n"
    if not path.is_file() or path.read_text() != text:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def run_captured(argv):
    """Runs a command with its output collected (stdout and stderr together)."""
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )


def newer_build_inputs(checkout, since):
    """The committed build inputs of the firmware changed after `since` (a modification time)."""
    listed = subprocess.run(
        ["git", "-C", str(checkout.root), "ls-files", "-z"], capture_output=True, text=True, check=True
    ).stdout.split("\0")
    newer = []
    for name in listed:
        if not name or not BUILD_INPUT.search(name) or name.startswith(OTHER_PROJECTS):
            continue
        path = checkout.root / name
        if path.is_file() and path.stat().st_mtime > since:
            newer.append(name)
    return newer


def entry_path(entry):
    """The source file of a compile list entry, as an absolute path in the container."""
    return posixpath.normpath(posixpath.join(entry.get("directory", ""), entry.get("file", "")))


def ensure_compile_list(engine, image, checkout, config, run=run_captured):
    """Makes the firmware build's compile list in the dev image when it is missing, or older than a build
    input. Configures only, about a minute: no build. Raises CodeNavError when the configure fails, or when
    the compile list there was made outside the dev image."""
    folder = checkout.root / config.compile_dir
    compile_list = folder / "compile_commands.json"
    if compile_list.is_file():
        try:
            entries = json.loads(compile_list.read_text())
            first = entry_path(entries[0]) if entries else ""
        except (json.JSONDecodeError, IndexError, TypeError, AttributeError):
            first = ""
        if first and not first.startswith(config.inside + "/"):
            raise CodeNavError(
                f"{config.compile_dir}/ was configured outside the dev image (its paths "
                f"start with {first.rsplit('/', 2)[0]}, not {config.inside}). code_nav needs "
                f"the one the dev image makes: move {config.compile_dir}/ away and run "
                "again, or use grep."
            )
        newer = newer_build_inputs(checkout, compile_list.stat().st_mtime)
        if not newer:
            return
        more = f" and {len(newer) - 1} more" if len(newer) > 1 else ""
        info(
            f"{newer[0]}{more} changed since the compile list was made: making it again (configure only, "
            "about a minute)"
        )
    else:
        info(f"making the compile list in {config.compile_dir}/ (configure only, about a minute)")
    result = run(
        container_command(
            engine, image, checkout, config, ["idf.py", "-B", config.compile_dir, "reconfigure"]
        )
    )
    if result.returncode != 0:
        tail = "\n".join((result.stdout or "").strip().splitlines()[-15:])
        raise CodeNavError(
            f"The configure in the dev image failed (idf.py -B {config.compile_dir} "
            f"reconfigure):\n{tail}\nFix the build, or use grep."
        )
    # CMake may leave the file alone when nothing in it changed. Stamp it, so it counts as fresh.
    compile_list.touch()


def seed_index(checkout, config):
    """A new worktree starts from a copy of the main checkout's index. Every checkout is mounted at the same
    path in the container, so the index's paths hold for each, and clangd only indexes what differs."""
    if checkout.root == checkout.main_root:
        return
    for folder in (f"{config.compile_dir}/{INDEX}", CACHE):
        source, target = checkout.main_root / folder, checkout.root / folder
        if source.is_dir() and not target.exists():
            info(f"starting from the main checkout's index ({folder})")
            try:
                shutil.copytree(source, target)
            except OSError as error:
                info(f"could not copy it ({error}); clangd indexes from scratch")


def parse_target(spec, symbol, cwd=None):
    """(file, line, column) of <file>:<line>[:<col>], line and column counted from 0 as LSP does. The column
    is the symbol's first whole-word match on the line, else the first name on it. Raises CodeNavError."""
    match = re.match(r"^(.*?):(\d+)(?::(\d+))?$", spec)
    if not match:
        raise CodeNavError(f"Expected <file>:<line>[:<col>], got '{spec}'.", USAGE)
    path = (Path(cwd or Path.cwd()) / match.group(1)).resolve()
    if not path.is_file():
        raise CodeNavError(f"There is no such file: {match.group(1)}", USAGE)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    line = int(match.group(2))
    if not 1 <= line <= len(lines):
        raise CodeNavError(f"{match.group(1)} has {len(lines)} lines; line {line} is not one of them.", USAGE)
    text = lines[line - 1]
    if match.group(3):
        column = int(match.group(3)) - 1
    elif symbol:
        hit = re.search(r"\b" + re.escape(symbol) + r"\b", text)
        if hit is None:
            raise CodeNavError(f"'{symbol}' is not on line {line} of {match.group(1)}.", USAGE)
        column = hit.start()
    else:
        hit = re.search(r"[A-Za-z_]\w*", text)
        column = hit.start() if hit else 0
    return path, line - 1, column


def info(message):
    print(f"code_nav: {message}", file=sys.stderr, flush=True)


def strip_jsonc(text):
    """devcontainer.json is JSON with comments: removes // and /* */ outside strings, and trailing commas."""
    out, i, n, in_string = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_string:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_string = False
        elif c == '"':
            in_string = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def read_config(root):
    """Reads devcontainer.json and .clangd of the checkout. Raises CodeNavError when they cannot be used."""
    root = Path(root)
    path = root / DEVCONTAINER
    if not path.is_file():
        raise CodeNavError(f"No {DEVCONTAINER}: code_nav runs clangd in the dev container's image.")
    try:
        devcontainer = json.loads(strip_jsonc(path.read_text()))
    except json.JSONDecodeError as error:
        raise CodeNavError(f"{DEVCONTAINER} is not valid JSON: {error}") from None
    target = re.search(r"target=([^,]+)", devcontainer.get("workspaceMount", ""))
    inside = devcontainer.get("workspaceFolder") or (target.group(1) if target else None)
    if not inside:
        raise CodeNavError(
            f"{DEVCONTAINER} has no workspaceFolder or workspaceMount target: the checkout's "
            "path in the container."
        )
    settings = devcontainer.get("customizations", {}).get("vscode", {}).get("settings", {})
    args = [arg.replace("${workspaceFolder}", inside) for arg in settings.get("clangd.arguments", [])]
    log = "--log=info" if os.environ.get("CODE_NAV_DEBUG") else "--log=error"
    for prefix, default in (*DEFAULT_ARGS, ("--log", log)):
        if not any(arg.startswith(prefix) for arg in args):
            args.append(default)
    return Config(
        inside=inside,
        clangd=settings.get("clangd.path", "clangd"),
        clangd_args=tuple(args),
        compile_dir=compile_dir(root, inside, args),
    )


def compile_dir(root, inside, args):
    """The compile list's folder, relative to the checkout, as clangd finds it: its --compile-commands-dir
    argument, else CompilationDatabase in .clangd, else build."""
    for arg in args:
        if arg.startswith("--compile-commands-dir="):
            return arg.split("=", 1)[1].removeprefix(inside).strip("/") or "."
    path = Path(root) / ".clangd"
    text = path.read_text() if path.is_file() else ""
    match = re.search(r"^\s*CompilationDatabase:\s*(\S+)\s*$", text, re.MULTILINE)
    return match.group(1) if match else "build"


# --- clangd over LSP ---


def file_uri(path):
    return "file://" + quote(str(path))


def uri_path(uri):
    return Path(unquote(uri.removeprefix("file://")))


class Clangd:
    """clangd in the dev image, spoken to over LSP on its stdin and stdout."""

    def __init__(self, argv):
        debug = bool(os.environ.get("CODE_NAV_DEBUG"))
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None if debug else subprocess.DEVNULL
        )
        self.messages, self.changed, self.next_id = [], threading.Condition(), 0
        self.indexing = None  # None: not started yet, True: running, False: idle
        self.progress = ""
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        stream = self.proc.stdout
        while True:
            header = b""
            while not header.endswith(b"\r\n\r\n"):
                byte = stream.read(1)
                if not byte:
                    with self.changed:
                        self.changed.notify_all()
                    return
                header += byte
            length = re.search(rb"Content-Length: *(\d+)", header)
            if length is None:
                continue
            message = json.loads(stream.read(int(length.group(1))))
            if message.get("method") == "$/progress":
                value = message["params"].get("value", {})
                if value.get("kind") == "begin":
                    self.indexing = True
                elif value.get("kind") == "end":
                    self.indexing = False
                if value.get("message"):
                    self.progress = value["message"]
            if "method" in message and "id" in message:  # a request from clangd, such as progress create
                self._send({"jsonrpc": "2.0", "id": message["id"], "result": None})
            with self.changed:
                self.messages.append(message)
                self.changed.notify_all()

    def _send(self, message):
        body = json.dumps(message).encode()
        try:
            self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass  # clangd has stopped: the waiting request reports it

    def _stopped(self):
        stopped = f"clangd stopped (exit code {self.proc.poll()})."
        return CodeNavError(f"{stopped} CODE_NAV_DEBUG=1 shows its log.", 1)

    def request(self, method, params, timeout=REQUEST_TIMEOUT_S):
        """Sends a request and returns its result. Raises CodeNavError when clangd stops or does not
        answer."""
        self.next_id += 1
        request_id = self.next_id
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        end = time.monotonic() + timeout
        with self.changed:
            while True:
                for message in self.messages:
                    if message.get("id") == request_id and "method" not in message:
                        if "error" in message:
                            refusal = message["error"].get("message")
                            raise CodeNavError(f"clangd refused {method}: {refusal}", 1)
                        return message.get("result")
                if self.proc.poll() is not None:
                    raise self._stopped()
                left = end - time.monotonic()
                if left <= 0:
                    raise CodeNavError(f"clangd did not answer {method} within {timeout} s.", 1)
                self.changed.wait(min(left, 0.5))

    def notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def start(self, root):
        self.request(
            "initialize",
            {
                "processId": os.getpid(),
                "rootUri": file_uri(root),
                "capabilities": {
                    "window": {"workDoneProgress": True},
                    "textDocument": {"hover": {"contentFormat": ["plaintext"]}},
                },
            },
        )
        self.notify("initialized", {})

    def open(self, path):
        """Opens a file. The first one makes clangd load the compile list and start the background index."""
        self.notify(
            "textDocument/didOpen",
            {
                "textDocument": {
                    "uri": file_uri(path),
                    "languageId": "cpp",
                    "version": 1,
                    "text": path.read_text(encoding="utf-8", errors="replace"),
                }
            },
        )

    def wait_index(self, *, complete, limit_s=LOOKUP_INDEX_WAIT_S):
        """Waits for the background index to go idle. A lookup waits at most limit_s; complete=True (setup)
        also waits out the batches that follow, up to an hour. Returns True when the index is idle."""
        start = time.monotonic()
        while self.indexing is None and time.monotonic() - start < 5:
            if self.proc.poll() is not None:
                raise self._stopped()
            time.sleep(0.05)
        if self.indexing is None:
            return True
        idle_since, last_note = None, start
        while True:
            now = time.monotonic()
            if self.proc.poll() is not None:
                raise self._stopped()
            if not self.indexing:
                if not complete:
                    return True
                idle_since = idle_since or now
                if now - idle_since > 5:
                    return True
            else:
                idle_since = None
            if not complete and now - start > limit_s:
                return False
            if complete and now - start > SETUP_INDEX_WAIT_S:
                info("the index did not finish within an hour; stopping")
                return False
            if self.indexing and now - last_note > 15:
                info(f"indexing {self.progress}".strip())
                last_note = now
            time.sleep(0.1)

    def diagnostics(self, path, timeout=60):
        """clangd's diagnostics for an open file, or None when it reports none within the timeout."""
        end = time.monotonic() + timeout
        with self.changed:
            while time.monotonic() < end:
                for message in reversed(self.messages):
                    if message.get("method") == "textDocument/publishDiagnostics" and message["params"][
                        "uri"
                    ] == file_uri(path):
                        return message["params"]["diagnostics"]
                if self.proc.poll() is not None:
                    raise self._stopped()
                self.changed.wait(0.5)
        return None

    def close(self):
        """Asks clangd to stop; terminates it, then kills it, if it does not exit in time. Index shards are
        written whole, so stopping it early loses no more than the files not indexed yet."""
        if self.proc.poll() is None:
            try:
                self.request("shutdown", None, timeout=5)
                self.notify("exit", None)
            except CodeNavError:
                pass
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        for stop in (None, self.proc.terminate, self.proc.kill):
            if stop is not None:
                stop()
            try:
                self.proc.wait(timeout=CLOSE_WAIT_S)
                return
            except subprocess.TimeoutExpired:
                continue


# --- Answers ---


def location_line(checkout, config, uri, line):
    """<path>:<line>: <source line> of a location clangd names: relative to the checkout when it is in it,
    else the path inside the dev image."""
    path = uri_path(uri)
    if path.is_relative_to(config.inside) and not path.is_relative_to(checkout.root):
        path = checkout.root / path.relative_to(config.inside)  # an unmapped path inside the container
    if path.is_relative_to(checkout.root):
        relative = path.relative_to(checkout.root)
        try:
            source = path.read_text(encoding="utf-8", errors="replace").splitlines()[line].strip()
        except (OSError, IndexError):
            source = ""
        return f"{relative}:{line + 1}: {source[:160]}"
    return f"{path}:{line + 1}: (in the dev image)"


def print_locations(checkout, config, locations):
    for location in locations:
        uri = location.get("uri") or location.get("targetUri", "")
        found = location.get("range") or location.get("targetSelectionRange") or location["targetRange"]
        print(location_line(checkout, config, uri, found["start"]["line"]))


def first_compiled_file(checkout, config):
    """A file of the checkout that is in the compile list: opening it makes clangd load the list."""
    entries = json.loads((checkout.root / config.compile_dir / "compile_commands.json").read_text())
    for entry in entries:
        name = entry_path(entry)
        generated = name.startswith(f"{config.inside}/{config.compile_dir}/")
        if name.startswith(config.inside + "/") and not generated:
            path = checkout.root / name.removeprefix(config.inside + "/")
            if path.is_file():
                return path
    raise CodeNavError(f"The compile list in {config.compile_dir}/ has no file of this checkout.")


def answer_position(clangd, checkout, config, command, path, line, column):
    """def, refs, callers and type: the answer about the symbol at a position. Returns the exit code."""
    position = {"textDocument": {"uri": file_uri(path)}, "position": {"line": line, "character": column}}
    if command == "type":
        hover = clangd.request("textDocument/hover", position)
        if not hover:
            print("no results")
            return 1
        contents = hover.get("contents", "")
        print(contents.get("value", "") if isinstance(contents, dict) else str(contents))
        return 0
    if command == "def":
        found = clangd.request("textDocument/definition", position) or []
        found = found if isinstance(found, list) else [found]
        print_locations(checkout, config, found)
    elif command == "refs":
        found = clangd.request(
            "textDocument/references", {**position, "context": {"includeDeclaration": False}}
        )
        found = sorted(found or [], key=lambda f: (f["uri"], f["range"]["start"]["line"]))
        print_locations(checkout, config, found)
    else:
        items = clangd.request("textDocument/prepareCallHierarchy", position) or []
        found = []
        for item in items:
            for call in clangd.request("callHierarchy/incomingCalls", {"item": item}) or []:
                caller = call["from"]
                for call_range in call.get("fromRanges") or [caller["selectionRange"]]:
                    found.append((caller["uri"], call_range["start"]["line"], caller["name"]))
        for uri, at, name in sorted(found):
            print(f"{location_line(checkout, config, uri, at)}  [in {name}]")
    if not found:
        print("no results")
        return 1
    return 0


def answer_symbol(clangd, checkout, config, query):
    """symbol: where a name is declared and defined, by name. `Class::member` narrows it to a scope."""
    scope, _, name = query.rpartition("::")
    found = clangd.request("workspace/symbol", {"query": name}) or []

    def in_scope(container):
        return not scope or container == scope or container.endswith(f"::{scope}")

    hits = [s for s in found if s.get("name") == name and in_scope(s.get("containerName") or "")]
    for item in sorted(hits, key=lambda s: (s["location"]["uri"], s["location"]["range"]["start"]["line"])):
        container = f"{item['containerName']}::" if item.get("containerName") else ""
        location = item["location"]
        where = location_line(checkout, config, location["uri"], location["range"]["start"]["line"])
        print(f"{SYMBOL_KINDS.get(item.get('kind'), 'symbol')} {container}{item['name']}  {where}")
    if not hits:
        print("no results")
        return 1
    return 0


def answer_check(clangd, checkout, path):
    """check: clangd's errors and warnings for a file. Returns the exit code."""
    diagnostics = clangd.diagnostics(path)
    if diagnostics is None:
        info(f"clangd reported nothing on {path.relative_to(checkout.root)} in time; try again.")
        return 1
    if not diagnostics:
        print("no errors or warnings")
        return 0
    for diagnostic in diagnostics:
        severity = {1: "error", 2: "warning", 3: "info", 4: "hint"}.get(diagnostic.get("severity"), "note")
        print(
            f"{path.relative_to(checkout.root)}:{diagnostic['range']['start']['line'] + 1}: {severity}: "
            f"{diagnostic['message'].splitlines()[0]}"
        )
    return 1 if any(d.get("severity") == 1 for d in diagnostics) else 0


# --- Command line ---


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="code_nav.py",
        description="Symbol answers from clangd in the dev image, for the firmware build.",
        epilog="Full description: the comment at the top of this file.",
    )
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    for name, text in (
        ("def", "where the symbol at the position is defined"),
        ("refs", "every use of it in the firmware build"),
        ("callers", "the functions that call it, with each call"),
        ("type", "its type and declaration"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("position", metavar="<file>:<line>[:<col>]")
        sub.add_argument("symbol", nargs="?", help="the name on that line that is meant (default: the first)")
    commands.add_parser("symbol", help="where a name is declared and defined").add_argument(
        "name", metavar="<name>", help="a name, or Class::member"
    )
    commands.add_parser("check", help="clangd's errors and warnings for a file").add_argument(
        "file", metavar="<file>"
    )
    commands.add_parser("setup", help="once per machine: pull the dev image, make the compile list, index it")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return None, USAGE if stop.code else 0
    if args.command is None:
        parser.print_help()
        return None, USAGE
    return args, 0


def run(args):
    checkout = find_checkout(ROOT)
    config = read_config(checkout.root)
    target = path = None
    if args.command in POSITION_COMMANDS:
        target = parse_target(args.position, args.symbol)
        path = target[0]
    elif args.command == "check":
        path = (Path.cwd() / args.file).resolve()
        if not path.is_file():
            raise CodeNavError(f"There is no such file: {args.file}", USAGE)
    if path is not None and not path.is_relative_to(checkout.root):
        raise CodeNavError(f"{path} is not in this checkout ({checkout.root}).", USAGE)
    engine = find_engine()
    image = find_image(checkout, engine, pull=args.command == "setup")
    ensure_compile_list(engine, image, checkout, config)
    seed_index(checkout, config)
    write_clangd_config(checkout)
    clangd = Clangd(clangd_command(engine, image, checkout, config))
    try:
        clangd.start(checkout.root)
        clangd.open(path or first_compiled_file(checkout, config))
        if args.command == "setup":
            clangd.wait_index(complete=True)
            print("ready: lookups answer in a few seconds")
            return 0
        if args.command == "check":
            return answer_check(clangd, checkout, path)
        ready = clangd.wait_index(complete=False)
        if not ready:
            info(
                f"the index is still being built ({clangd.progress}); the answer may be incomplete. "
                "./scripts/dev/code_nav.py setup finishes it."
            )
        if args.command == "symbol":
            code = answer_symbol(clangd, checkout, config, args.name)
        else:
            code = answer_position(clangd, checkout, config, args.command, *target)
        if code != 0 and not ready:
            return INDEX_NOT_READY
        return code
    finally:
        clangd.close()


def main(argv=None):
    args, code = parse_args(sys.argv[1:] if argv is None else argv)
    if args is None:
        return code
    try:
        return run(args)
    except CodeNavError as error:
        print(f"Error: {error}", file=sys.stderr)
        return error.exit_code


if __name__ == "__main__":
    sys.exit(main())
