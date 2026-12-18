"""Cross-platform interactive PTY sessions (Windows ConPTY via pywinpty, POSIX pty, and SSH -tt PTY)."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import os
import re
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from nanotask.platform.ssh import build_ssh_base_args

_MAX_SCROLLBACK_CHARS = 200_000

# Terminal query sequences (DA1/DA2, DSR cursor position, OSC color queries, focus/win32-input mode)
# that must NEVER be replayed into xterm.js on reconnect, otherwise xterm auto-replies with garbage
# escape strings straight into the running shell's stdin!
_TERMINAL_QUERY_RE = re.compile(
    r"\x1b\[[?>=]?(?:[0-9;]*)[cn]"
    r"|\x1b\](?:10|11|12);?\?(?:\x07|\x1b\\)"
    r"|\x1b\[\?(?:1004|9001)[hl]"
)


def strip_terminal_queries(text: str) -> str:
    """Strip terminal device-query sequences from scrollback replay so reconnecting never injects replies."""
    return _TERMINAL_QUERY_RE.sub("", text)


def default_local_shell() -> tuple[list[str], str]:
    """Return (argv, display_name) for the platform's default interactive shell."""
    if os.name == "nt":
        for exe, label in (("pwsh.exe", "pwsh"), ("powershell.exe", "powershell"), ("cmd.exe", "cmd")):
            found = shutil.which(exe)
            if found:
                args = [found, "-NoLogo"] if label in {"pwsh", "powershell"} else [found]
                return args, label
        return ["cmd.exe"], "cmd"
    shell = os.environ.get("SHELL") or shutil.which("zsh") or shutil.which("bash") or "/bin/sh"
    return [shell, "-i"], Path(shell).name


def build_ssh_pty_argv(
    ssh_host: str,
    *,
    workspace: str = "",
    ssh_port: int | None = None,
    identity_file: str | None = None,
    password: str | None = None,
) -> list[str]:
    """Build an interactive `ssh -tt` command that allocates a remote PTY in the target workspace."""
    base = build_ssh_base_args(
        ssh_host,
        port=ssh_port,
        identity_file=identity_file,
        password=password,
        use_control_master=False,
    )
    # Remove BatchMode=yes so interactive SSH works cleanly while keeping KeepAlive options.
    filtered: list[str] = []
    i = 0
    while i < len(base):
        if base[i] == "-o" and i + 1 < len(base) and base[i + 1] == "BatchMode=yes":
            i += 2
            continue
        filtered.append(base[i])
        i += 1
    host_arg = filtered[-1]
    prefix = filtered[:-1]
    if workspace and workspace not in {".", "/"}:
        # Compatible with Linux bash, macOS zsh (with -il for completion & PATH), and Android /bin/sh or /system/bin/sh
        remote_cmd = (
            f"cd {shlex.quote(workspace)} 2>/dev/null || true; "
            's=${SHELL:-}; [ -x "$s" ] || s=$(command -v zsh || command -v bash || command -v sh || echo /system/bin/sh); '
            'case "$s" in */zsh|*/bash) exec "$s" -il ;; *) exec "$s" ;; esac'
        )
        return [*prefix, "-tt", host_arg, remote_cmd]
    return [*prefix, "-tt", host_arg]


class PTYSession:
    """Interactive pseudo-terminal with ring-buffered scrollback and async subscriber fan-out."""

    def __init__(
        self,
        *,
        argv: list[str],
        cwd: Path,
        shell_name: str,
        cols: int = 120,
        rows: int = 30,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.argv = list(argv)
        self.cwd = cwd
        self.shell_name = shell_name
        self.cols = max(20, cols)
        self.rows = max(5, rows)
        self._env = dict(os.environ)
        self._env.setdefault("TERM", "xterm-256color")
        self._env.setdefault("COLORTERM", "truecolor")
        if env:
            self._env.update(env)

        self._lock = threading.Lock()
        self._scrollback: deque[str] = deque()
        self._scrollback_len = 0
        self._subscribers: dict[int, tuple[asyncio.AbstractEventLoop, asyncio.Queue[str | None]]] = {}
        self._next_sub_id = 1
        self._closed = False
        self.exit_code: int | None = None
        self.pid: int | None = None

        # Backend handles (exactly one is populated depending on OS)
        self._win_pty: Any = None
        self._posix_master_fd: int | None = None
        self._posix_proc: subprocess.Popen[bytes] | None = None
        self._reader_thread: threading.Thread | None = None
        self._on_exit: Callable[[int], None] | None = None

    @property
    def is_alive(self) -> bool:
        if self._closed or self.exit_code is not None:
            return False
        if self._win_pty is not None:
            with contextlib.suppress(Exception):
                return bool(self._win_pty.isalive())
            return False
        if self._posix_proc is not None:
            return self._posix_proc.poll() is None
        return False

    def start(self, *, on_exit: Callable[[int], None] | None = None) -> None:
        self._on_exit = on_exit
        if sys.platform == "win32":
            self._start_windows()
        else:
            self._start_posix()

    def _start_windows(self) -> None:
        try:
            winpty_mod: Any = importlib.import_module("winpty")
        except ImportError as exc:
            raise RuntimeError(
                "pywinpty is required for interactive Windows terminals (pip install pywinpty)"
            ) from exc

        pty_cls: Any = winpty_mod.PtyProcess
        proc = pty_cls.spawn(
            self.argv,
            cwd=str(self.cwd),
            env=self._env,
            dimensions=(self.rows, self.cols),
        )
        self._win_pty = proc
        self.pid = getattr(proc, "pid", None)
        self._reader_thread = threading.Thread(
            target=self._read_loop_windows,
            name=f"nanotask-pty-{self.pid or 'win'}",
            daemon=True,
        )
        self._reader_thread.start()

    def _read_loop_windows(self) -> None:
        proc = self._win_pty
        try:
            while not self._closed and proc is not None:
                try:
                    chunk = proc.read(4096)
                except EOFError:
                    break
                except Exception:
                    if not proc.isalive():
                        break
                    continue
                if not chunk:
                    if not proc.isalive():
                        break
                    continue
                text = chunk if isinstance(chunk, str) else chunk.decode("utf-8", errors="replace")
                self._publish(text)
        finally:
            code = 0
            if proc is not None:
                with contextlib.suppress(Exception):
                    status = getattr(proc, "exitstatus", None)
                    if isinstance(status, int):
                        code = status
            self._mark_exited(code)

    def _start_posix(self) -> None:
        if sys.platform == "win32":
            raise RuntimeError("POSIX PTY is unavailable on Windows")
        import fcntl
        import pty
        import termios

        master_fd, slave_fd = pty.openpty()
        winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
        with contextlib.suppress(OSError):
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)

        try:
            proc = subprocess.Popen(
                self.argv,
                cwd=str(self.cwd),
                env=self._env,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                start_new_session=True,
                close_fds=True,
            )
        except Exception:
            os.close(master_fd)
            os.close(slave_fd)
            raise
        os.close(slave_fd)
        self._posix_master_fd = master_fd
        self._posix_proc = proc
        self.pid = proc.pid
        self._reader_thread = threading.Thread(
            target=self._read_loop_posix,
            name=f"nanotask-pty-{proc.pid}",
            daemon=True,
        )
        self._reader_thread.start()

    def _read_loop_posix(self) -> None:
        fd = self._posix_master_fd
        proc = self._posix_proc
        try:
            while not self._closed and fd is not None:
                try:
                    raw = os.read(fd, 4096)
                except OSError:
                    break
                if not raw:
                    break
                self._publish(raw.decode("utf-8", errors="replace"))
        finally:
            code = 0
            if proc is not None:
                with contextlib.suppress(Exception):
                    code = proc.wait(timeout=1.0)
            self._mark_exited(code)

    def _publish(self, text: str) -> None:
        with self._lock:
            self._scrollback.append(text)
            self._scrollback_len += len(text)
            while self._scrollback_len > _MAX_SCROLLBACK_CHARS and self._scrollback:
                popped = self._scrollback.popleft()
                self._scrollback_len -= len(popped)
            subs = list(self._subscribers.values())
        for loop, queue in subs:
            if not loop.is_closed():
                loop.call_soon_threadsafe(self._safe_put, queue, text)

    def _mark_exited(self, code: int) -> None:
        with self._lock:
            if self.exit_code is None:
                self.exit_code = code
            subs = list(self._subscribers.values())
        for loop, queue in subs:
            if not loop.is_closed():
                loop.call_soon_threadsafe(self._safe_put, queue, None)
        if self._on_exit is not None:
            with contextlib.suppress(Exception):
                self._on_exit(code)

    @staticmethod
    def _safe_put(queue: asyncio.Queue[str | None], item: str | None) -> None:
        if queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(item)

    def get_scrollback(self) -> str:
        with self._lock:
            return strip_terminal_queries("".join(self._scrollback))

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> tuple[int, str, asyncio.Queue[str | None]]:
        queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=512)
        with self._lock:
            sub_id = self._next_sub_id
            self._next_sub_id += 1
            replay = strip_terminal_queries("".join(self._scrollback))
            self._subscribers[sub_id] = (loop, queue)
            if self.exit_code is not None:
                self._safe_put(queue, None)
        return sub_id, replay, queue

    def unsubscribe(self, sub_id: int) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)

    def write(self, data: str) -> None:
        if self._closed or not data:
            return
        if self._win_pty is not None:
            with contextlib.suppress(Exception):
                self._win_pty.write(data)
            return
        if self._posix_master_fd is not None:
            with contextlib.suppress(OSError):
                os.write(self._posix_master_fd, data.encode("utf-8", errors="replace"))

    def resize(self, cols: int, rows: int) -> None:
        self.cols = max(20, min(cols, 500))
        self.rows = max(5, min(rows, 200))
        if self._closed:
            return
        if self._win_pty is not None:
            with contextlib.suppress(Exception):
                self._win_pty.setwinsize(self.rows, self.cols)
            return
        if self._posix_master_fd is not None and sys.platform != "win32":
            import fcntl
            import termios

            winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
            with contextlib.suppress(OSError):
                fcntl.ioctl(self._posix_master_fd, termios.TIOCSWINSZ, winsize)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._win_pty is not None:
            proc, self._win_pty = self._win_pty, None
            with contextlib.suppress(Exception):
                proc.terminate(force=True)
            with contextlib.suppress(Exception):
                proc.close()
        if self._posix_proc is not None:
            proc, self._posix_proc = self._posix_proc, None
            if proc.poll() is None:
                if sys.platform != "win32":
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                else:
                    with contextlib.suppress(OSError):
                        proc.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=1.0)
                if proc.poll() is None:
                    if sys.platform != "win32":
                        with contextlib.suppress(ProcessLookupError, PermissionError):
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    else:
                        with contextlib.suppress(OSError):
                            proc.kill()
        if self._posix_master_fd is not None:
            fd, self._posix_master_fd = self._posix_master_fd, None
            with contextlib.suppress(OSError):
                os.close(fd)
        self._mark_exited(self.exit_code if self.exit_code is not None else -1)


def spawn_pty(
    *,
    cwd: Path,
    argv: list[str] | None = None,
    shell_name: str = "",
    cols: int = 120,
    rows: int = 30,
    env: Mapping[str, str] | None = None,
    on_exit: Callable[[int], None] | None = None,
) -> PTYSession:
    """Spawn and start an interactive PTY session cleanly on Windows or POSIX."""
    if argv is None:
        chosen_argv, chosen_name = default_local_shell()
    else:
        chosen_argv = list(argv)
        chosen_name = shell_name or Path(chosen_argv[0]).stem
    session = PTYSession(
        argv=chosen_argv,
        cwd=cwd,
        shell_name=chosen_name,
        cols=cols,
        rows=rows,
        env=env,
    )
    session.start(on_exit=on_exit)
    return session
