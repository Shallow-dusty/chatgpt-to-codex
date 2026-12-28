"""OS-specific paths, CLI discovery and exclusive journal locking."""

from __future__ import annotations

import ntpath
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from functools import lru_cache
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


def store_cli():
    """Read the current user's registered Store package. No directory crawling."""
    system = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT")
    if not system:
        return None
    powershell = Path(system) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not powershell.is_file():
        return None
    query = (
        "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
        "Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | "
        "Where-Object { $_.PackageFamilyName -eq 'OpenAI.Codex_2p2nqsd0c76g0' } | "
        "Sort-Object Version -Descending | Select-Object -First 1 -ExpandProperty InstallLocation"
    )
    try:
        raw = subprocess.check_output(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", query],
            stderr=subprocess.DEVNULL,
            timeout=12,
            stdin=subprocess.DEVNULL,
        )
        root = Path(raw.decode("utf-8-sig").strip())
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None
    exe = root / "app" / "resources" / "codex.exe"
    return [str(exe)] if root.is_absolute() and exe.is_file() else None


def windows_candidates(search_path):
    for entry in search_path.split(";"):
        folder = Path(entry.strip('"'))
        if not folder.is_absolute():
            continue
        exe = folder / "codex.exe"
        if exe.is_file():
            yield [str(exe)]
        if (folder / "codex.cmd").is_file():
            for modules in (folder / "node_modules", folder.parent):
                js = modules / "@openai" / "codex" / "bin" / "codex.js"
                if js.is_file():
                    node = shutil.which("node.exe", path=search_path)
                    if node:
                        yield [node, str(js)]
    bundled = store_cli()
    if bundled:
        yield bundled


def cli_version(command):
    value = subprocess.check_output(
        [*command, "--version"],
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=12,
    ).strip()
    if not value.startswith("codex-cli ") or len(value.splitlines()) != 1:
        raise ValueError("invalid Codex CLI version")
    return value.split()[-1]


def windows_cli(search_path):
    seen = set()
    for candidate in windows_candidates(search_path):
        ident = tuple(windows_key(part) for part in candidate)
        if ident in seen:
            continue
        seen.add(ident)
        try:
            cli_version(candidate)
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        return candidate
    raise FileNotFoundError(
        "No working Codex CLI found on PATH or in the registered OpenAI.Codex desktop package"
    )


@lru_cache(maxsize=1)
def codex_command():
    if os.name == "nt":
        return windows_cli(os.environ.get("PATH", ""))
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
