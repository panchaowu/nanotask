"""Cross-process directory ownership lock with PID/host conflict diagnostics."""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path
from typing import BinaryIO

from nanotask.core.types import utc_now_iso


class DirectoryLockedError(RuntimeError):
    """Raised when another NanoTask process already owns the target data directory."""


class DirectoryLock:
    """Exclusive non-blocking lock file (Win32 msvcrt / POSIX fcntl)."""

    def __init__(self, directory: str | Path, filename: str = "nanotask.lock") -> None:
        self.path = Path(directory) / filename
        self._handle: BinaryIO | None = None

    def acquire(self) -> None:
        if self._handle is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b" ")
            handle.flush()
        handle.seek(0)

        try:
            _lock_file(handle)
        except OSError as exc:
            owner_hint = _read_owner_hint(self.path)
            handle.close()
            detail = f" ({owner_hint})" if owner_hint else ""
            raise DirectoryLockedError(
                f"NanoTask data directory is already locked: {self.path.parent}{detail}"
            ) from exc

        meta = json.dumps(
            {"pid": os.getpid(), "host": socket.gethostname(), "started_at": utc_now_iso()}
        ).encode("utf-8")
        handle.seek(1)
        handle.truncate()
        handle.write(meta)
        handle.flush()
        self._handle = handle

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            handle.seek(0)
            _unlock_file(handle)
        finally:
            handle.close()

    def __enter__(self) -> DirectoryLock:
        self.acquire()
        return self

    def __exit__(self, *_: object) -> None:
        self.release()


def _lock_file(handle: BinaryIO) -> None:
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(handle: BinaryIO) -> None:
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _read_owner_hint(path: Path) -> str:
    try:
        with path.open("rb") as fh:
            fh.seek(1)
            raw = fh.read()
        if raw:
            info = json.loads(raw.decode("utf-8", errors="ignore"))
            if isinstance(info, dict):
                return f"pid={info.get('pid')}, host={info.get('host')}, since={info.get('started_at')}"
    except (OSError, ValueError):
        return ""
    return ""
