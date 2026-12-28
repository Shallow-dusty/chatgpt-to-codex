"""OS-specific paths, CLI discovery and exclusive journal locking."""

from __future__ import annotations

import ntpath
import os
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path


def windows_key(path):
    """Compare ordinary and extended drive / UNC paths from Windows clients."""
    name = ntpath.normcase(os.fspath(path))
    if name.startswith("\\\\?\\unc\\"):
        name = "\\\\" + name[8:]
    elif name.startswith("\\\\?\\"):
        name = name[4:]
    return ntpath.normpath(name)


def path_key(path):
    return windows_key(path) if os.name == "nt" else str(path)


def same_path(value, target):
    return bool(value) and path_key(value) == path_key(target)


def is_link(path):
    # Directory junctions are not symlinks according to pathlib.
    return path.is_symlink() or (os.name == "nt" and os.path.isjunction(path))


def check_python():
    if os.name == "nt" and sys.version_info < (3, 13):
        raise RuntimeError("Use Python 3.13+ for private directory creation on Windows")


def private_directory(folder):
    check_python()
    # Windows mkdir(0700) applies an ACL. st_mode cannot represent that ACL.
    return os.name == "nt" or not (folder.stat().st_mode & 0o077)


@contextmanager
def exclusive(lock):
    if os.name == "nt":
        import msvcrt

        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def windows_cli(search_path):
    # Respect PATH order. Never let CreateProcess search the import directory.
    for entry in search_path.split(";"):
        folder = Path(entry.strip('"'))
        if not folder.is_absolute():
            continue
        exe = folder / "codex.exe"
        if exe.is_file():
            return [str(exe)]
        shim = folder / "codex.cmd"
        if not shim.is_file():
            continue
        # Invoke the npm entrypoint without passing a user path to cmd.exe.
        for modules in (folder / "node_modules", folder.parent):
            js = modules / "@openai" / "codex" / "bin" / "codex.js"
            if js.is_file():
                node = shutil.which("node.exe", path=search_path)
                if node:
                    return [node, str(js)]
    raise FileNotFoundError(
        "Cannot find codex.exe or the npm @openai/codex CLI on PATH"
    )


def codex_command():
    if os.name == "nt":
        return windows_cli(os.environ["PATH"])
    return ["codex"]


def lab_environment(home):
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(home)}
    if os.name == "nt":
        for key in (
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "SYSTEMDRIVE",
            "PROCESSOR_ARCHITECTURE",
            "PROGRAMFILES",
            "PROGRAMDATA",
        ):
            if key in os.environ:
                env[key] = os.environ[key]
        env.update(
            USERPROFILE=str(home),
            TEMP=str(home),
            TMP=str(home),
            APPDATA=str(home / "AppData" / "Roaming"),
            LOCALAPPDATA=str(home / "AppData" / "Local"),
        )
    return env
