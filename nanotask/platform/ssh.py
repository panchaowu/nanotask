"""OpenSSH config parsing, ControlMaster multiplexing, and Remote Daemon SSH tunnel bootstrap."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import shlex
import shutil
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

from nanotask.platform.encoding import decode_output
from nanotask.platform.paths import resolve_app_paths
from nanotask.platform.process import ManagedProcess, spawn_managed_process


@dataclass(frozen=True, slots=True)
class SSHHostConfig:
    alias: str
    hostname: str
    user: str = ""
    port: int = 22
    identity_file: str = ""
    proxy_jump: str = ""


def parse_ssh_config(config_path: str | Path | None = None) -> list[SSHHostConfig]:
    """Parse ~/.ssh/config Host blocks cleanly without third-party dependencies."""
    path = Path(config_path) if config_path is not None else Path.home() / ".ssh" / "config"
    if not path.exists():
        return []

    hosts: list[SSHHostConfig] = []
    current_aliases: list[str] = []
    props: dict[str, str] = {}

    def flush() -> None:
        for alias in current_aliases:
            if any(ch in alias for ch in "*?!"):
                continue
            port_str = props.get("port", "22")
            port = int(port_str) if port_str.isdigit() else 22
            hosts.append(
                SSHHostConfig(
                    alias=alias,
                    hostname=props.get("hostname", alias),
                    user=props.get("user", ""),
                    port=port,
                    identity_file=props.get("identityfile", ""),
                    proxy_jump=props.get("proxyjump", ""),
                )
            )

    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        key, val = parts[0].casefold(), parts[1].strip()
        if key == "host":
            flush()
            current_aliases = val.split()
            props = {}
        elif current_aliases and key not in props:
            props[key] = val
    flush()
    return hosts


def ssh_executable() -> str:
    found = shutil.which("ssh")
    if not found:
        raise FileNotFoundError("OpenSSH 'ssh' executable was not found in PATH")
    return found


def _control_socket_path(host: str) -> Path:
    digest = hashlib.sha256(host.encode("utf-8")).hexdigest()[:16]
    sock_dir = resolve_app_paths().cache_dir / "ssh-ctl"
    sock_dir.mkdir(parents=True, exist_ok=True)
    return sock_dir / f"ctl-{digest}.sock"


def ensure_ssh_askpass_helper() -> Path:
    """Create a secret-free SSH_ASKPASS helper script that echoes NANOTASK_SSH_PASS from env."""
    helper_dir = resolve_app_paths().cache_dir / "ssh-askpass"
    helper_dir.mkdir(parents=True, exist_ok=True)
    py_exe = sys.executable
    if os.name == "nt":
        script = helper_dir / "askpass.cmd"
        content = (
            "@echo off\r\n"
            f'"{py_exe}" -c "import os; print(os.environ.get(\'NANOTASK_SSH_PASS\', \'\'))"\r\n'
        )
        if not script.exists() or script.read_text(encoding="utf-8", errors="ignore") != content:
            script.write_text(content, encoding="utf-8")
        return script

    script = helper_dir / "askpass.sh"
    content = (
        "#!/bin/sh\n"
        f'exec {shlex.quote(py_exe)} -c "import os; print(os.environ.get(\'NANOTASK_SSH_PASS\', \'\'))"\n'
    )
    if not script.exists() or script.read_text(encoding="utf-8", errors="ignore") != content:
        script.write_text(content, encoding="utf-8")
        script.chmod(0o700)
    return script


def build_ssh_auth_env(password: str | None) -> dict[str, str] | None:
    """Return SSH_ASKPASS env overrides when password authentication is configured."""
    if not password:
        return None
    helper = ensure_ssh_askpass_helper()
    return {
        "SSH_ASKPASS": str(helper),
        "SSH_ASKPASS_REQUIRE": "force",
        "DISPLAY": "none",
        "NANOTASK_SSH_PASS": password,
    }


def build_ssh_base_args(
    host: str,
    *,
    port: int | None = None,
    identity_file: str | None = None,
    password: str | None = None,
    use_control_master: bool = True,
    connect_timeout: int = 10,
) -> list[str]:
    args = [
        ssh_executable(),
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"ConnectTimeout={connect_timeout}",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
    ]
    if not password:
        args.extend(["-o", "BatchMode=yes"])
    else:
        args.extend(["-o", "PreferredAuthentications=password,keyboard-interactive,publickey"])
    # OpenSSH ControlMaster UNIX sockets are POSIX-only; Windows OpenSSH runs clean direct sessions.
    if use_control_master and os.name != "nt":
        sock = _control_socket_path(host)
        args.extend([
            "-o",
            "ControlMaster=auto",
            "-o",
            f"ControlPath={sock}",
            "-o",
            "ControlPersist=600",
        ])
    if port is not None:
        args.extend(["-p", str(port)])
    if identity_file:
        args.extend(["-i", str(Path(identity_file).expanduser())])
    args.append(host)
    return args


def pick_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class RemoteDaemonTunnel:
    """Mode A SSH host: launches remote headless `nanotask daemon` over an encrypted loopback tunnel."""

    def __init__(
        self,
        host: str,
        *,
        remote_python: str = "python3",
        remote_port: int | None = None,
        local_port: int | None = None,
        port: int | None = None,
        identity_file: str | None = None,
    ) -> None:
        self.host = host
        self.remote_python = remote_python
        self.local_port = local_port or pick_free_loopback_port()
        self.remote_port = remote_port or self.local_port
        self.ssh_port = port
        self.identity_file = identity_file
        self._proc: ManagedProcess | None = None
        self.token: str = ""

    @property
    def local_ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.local_port}/ws"

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.process.returncode is None

    def build_launch_command(self) -> list[str]:
        base = build_ssh_base_args(
            self.host,
            port=self.ssh_port,
            identity_file=self.identity_file,
            use_control_master=False,
        )
        remote_cmd = (
            f"{shlex.quote(self.remote_python)} -m nanotask.cli.main daemon "
            f"--host 127.0.0.1 --port {self.remote_port}"
        )
        # Insert tunnel options right before the target host argument.
        tunnel_opts = [
            "-o",
            "ExitOnForwardFailure=yes",
            "-L",
            f"127.0.0.1:{self.local_port}:127.0.0.1:{self.remote_port}",
        ]
        return [*base[:-1], *tunnel_opts, base[-1], remote_cmd]

    async def start(self, *, ready_timeout: float = 20.0) -> str:
        if self.is_running:
            return self.token
        argv = self.build_launch_command()
        self._proc = await spawn_managed_process(
            argv,
            cwd=Path.cwd(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout = self._proc.process.stdout
        if stdout is None:
            await self.close()
            raise RuntimeError("SSH tunnel did not attach stdout")

        try:
            line = await asyncio.wait_for(stdout.readline(), timeout=ready_timeout)
        except TimeoutError as exc:
            await self.close()
            raise TimeoutError(
                f"Remote nanotask daemon on '{self.host}' did not report ready within {ready_timeout}s"
            ) from exc

        text = decode_output(line).strip()
        if not text.startswith("READY "):
            stderr_bytes = b""
            if self._proc.process.stderr is not None:
                with contextlib.suppress(TimeoutError):
                    stderr_bytes = await asyncio.wait_for(self._proc.process.stderr.read(4096), timeout=1.0)
            await self.close()
            raise RuntimeError(
                f"Remote daemon handshake failed on '{self.host}': {text or decode_output(stderr_bytes)}"
            )
        self.token = text.removeprefix("READY ").strip()
        return self.token

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            await proc.terminate_tree()
