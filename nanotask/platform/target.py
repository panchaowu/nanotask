"""ExecutionTarget implementations: LocalTarget and Agentless SSHTarget."""

from __future__ import annotations

import asyncio
import base64
import fnmatch
import os
import shlex
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from nanotask.core import ExecutionTarget, ToolContext
from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import CommandResult, FileStat
from nanotask.platform.process import run_command
from nanotask.platform.sandbox import PathSandbox, SandboxViolationError
from nanotask.platform.ssh import build_ssh_auth_env, build_ssh_base_args


class LocalTarget:
    """Sandboxed local filesystem & process-tree ExecutionTarget."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        name: str = "local",
        allow_outside_read: bool = False,
        extra_read_roots: Sequence[str | Path] = (),
        scope_prefix: Path | None = None,
    ) -> None:
        self.name = name
        self.sandbox = PathSandbox(
            workspace,
            allow_outside_read=allow_outside_read,
            extra_read_roots=extra_read_roots,
            scope_prefix=scope_prefix,
        )
        self.workspace = str(self.sandbox.root)

    def scoped(self, rel_subdir: str) -> LocalTarget:
        """Derive a strictly contained workspace with repository-relative paths."""
        prefix = Path(rel_subdir)
        if prefix.anchor or ".." in prefix.parts:
            raise SandboxViolationError(f"invalid scope: {rel_subdir}")
        root = self.sandbox.resolve(prefix, write=True, must_exist=True)
        if root == self.sandbox.root or not root.is_dir():
            raise SandboxViolationError(f"scope must be a subdirectory: {rel_subdir}")
        return LocalTarget(root, name=self.name, scope_prefix=prefix)

    async def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        target = self.sandbox.resolve(path, write=False, must_exist=True)

        def _read() -> bytes:
            with target.open("rb") as fh:
                return fh.read(max_bytes) if max_bytes is not None else fh.read()

        return await asyncio.to_thread(_read)

    async def validate_write_path(self, path: str) -> str:
        """Validate a prospective write without modifying disk."""
        if os.name == "nt" and any(
            part not in {".", ".."} and (":" in part or part.endswith((" ", ".")))
            for part in Path(path).parts if part != Path(path).anchor
        ):
            raise SandboxViolationError(f"ambiguous Windows path: {path}")
        resolved = self.sandbox.resolve(path, write=True)
        for parent in resolved.parents:
            if parent.exists() and not parent.is_dir():
                raise NotADirectoryError(str(parent))
        return os.path.normcase(resolved).replace(os.sep, "/")

    async def write_bytes(self, path: str, data: bytes) -> None:
        target = self.sandbox.resolve(path, write=True, must_exist=False)

        def _write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

        await asyncio.to_thread(_write)

    async def delete_path(self, path: str) -> None:
        target = self.sandbox.resolve(path, write=True, must_exist=True)

        def _delete() -> None:
            if target.is_dir():
                target.rmdir()
            else:
                target.unlink()

        await asyncio.to_thread(_delete)

    async def move_path(self, src: str, dst: str) -> None:
        src_p = self.sandbox.resolve(src, write=True, must_exist=True)
        dst_p = self.sandbox.resolve(dst, write=True, must_exist=False)

        def _move() -> None:
            dst_p.parent.mkdir(parents=True, exist_ok=True)
            src_p.replace(dst_p)

        await asyncio.to_thread(_move)

    async def stat(self, path: str) -> FileStat:
        resolved = self.sandbox.resolve(path, write=False, must_exist=False)
        disp = self.sandbox.display_path(resolved)

        def _stat() -> FileStat:
            if not resolved.exists():
                return FileStat(path=disp, exists=False, is_dir=False, is_file=False, size=0)
            st = resolved.stat()
            return FileStat(
                path=disp,
                exists=True,
                is_dir=resolved.is_dir(),
                is_file=resolved.is_file(),
                size=st.st_size if resolved.is_file() else 0,
            )

        return await asyncio.to_thread(_stat)

    async def list_dir(self, path: str = ".") -> list[FileStat]:
        resolved = self.sandbox.resolve(path, write=False, must_exist=True)

        def _list() -> list[FileStat]:
            entries: list[FileStat] = []
            for child in sorted(resolved.iterdir(), key=lambda p: p.name.casefold()):
                is_file = child.is_file()
                entries.append(
                    FileStat(
                        path=self.sandbox.display_path(child),
                        exists=True,
                        is_dir=child.is_dir(),
                        is_file=is_file,
                        size=child.stat().st_size if is_file else 0,
                    )
                )
            return entries

        return await asyncio.to_thread(_list)

    async def glob(self, pattern: str, *, root: str = ".") -> list[str]:
        base = self.sandbox.resolve(root, write=False, must_exist=True)

        def _glob() -> list[str]:
            matches: list[str] = []
            for item in sorted(base.rglob("*")):
                rel = item.relative_to(base).as_posix()
                if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(item.name, pattern):
                    matches.append(self.sandbox.display_path(item))
            return matches

        return await asyncio.to_thread(_glob)

    async def exec_command(
        self,
        command: str | Sequence[str],
        *,
        cwd: str = ".",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
        cancel: CancellationToken | None = None,
    ) -> CommandResult:
        resolved_cwd = self.sandbox.resolve(cwd, write=False, must_exist=True)
        return await run_command(command, cwd=resolved_cwd, timeout=timeout, env=env, cancel=cancel)

    async def close(self) -> None:
        return None


def active_worktree_target(target: ExecutionTarget, ctx: ToolContext | None) -> ExecutionTarget:
    if not isinstance(target, LocalTarget) or ctx is None:
        return target
    binding = ctx.state.pack_data.get("active_worktree")
    if binding is None:
        return target
    scoped = target.scoped(binding["rel_path"])
    if Path(scoped.workspace) != Path(binding["path"]):
        raise SandboxViolationError("active worktree path changed; reactivate the worktree")
    return scoped


def workspace_path(target: ExecutionTarget, path: str) -> str:
    """Strip an active scope's redundant prefix from tool arguments and labels."""
    if isinstance(target, LocalTarget) and target.sandbox.scope_prefix is not None:
        return target.sandbox.display_path(target.sandbox.resolve(path))
    return path


class SSHTarget:
    """Mode B agentless ExecutionTarget over OpenSSH (zero remote Python requirement)."""

    def __init__(
        self,
        host: str,
        workspace: str,
        *,
        port: int | None = None,
        identity_file: str | None = None,
        password: str | None = None,
        allow_outside_read: bool = False,
        allow_outside_write: bool = False,
    ) -> None:
        if not workspace.startswith("/"):
            raise ValueError("SSHTarget workspace must be an absolute POSIX path")
        self.host = host
        self.name = f"ssh://{host}"
        self.workspace = str(PurePosixPath(workspace))
        self.port = port
        self.identity_file = identity_file
        self.password = password or None
        self.allow_outside_read = allow_outside_read
        self.allow_outside_write = allow_outside_write

    def resolve_remote_path(self, path: str = ".", *, write: bool = False) -> str:
        if "\x00" in path:
            raise SandboxViolationError("remote path contains NUL byte")
        raw = PurePosixPath(path)
        combined = raw if raw.is_absolute() else PurePosixPath(self.workspace) / raw
        normalized = _normalize_posix(combined)
        inside = normalized == self.workspace or normalized.startswith(f"{self.workspace.rstrip('/')}/")
        if not inside:
            if write and not self.allow_outside_write:
                raise SandboxViolationError(f"remote path escapes workspace: {path}")
            if not write and not self.allow_outside_read:
                raise SandboxViolationError(f"remote path escapes workspace: {path}")
        if write and inside:
            rel = normalized.removeprefix(self.workspace).lstrip("/")
            if any(part.casefold() == ".git" for part in PurePosixPath(rel).parts):
                raise SandboxViolationError("writes inside .git are forbidden")
        return normalized

    async def validate_workspace_path(self, path: str, *, write: bool = False) -> str:
        """Check containment and reject remote symlinks below the workspace root."""
        remote = self.resolve_remote_path(path, write=write)
        root = PurePosixPath(self.workspace)
        requested = PurePosixPath(remote)
        if not requested.is_relative_to(root):
            raise SandboxViolationError(f"path escapes workspace: {path}")
        checks = []
        for entry in (requested, *requested.parents):
            if entry == root:
                break
            quoted = shlex.quote(str(entry))
            checks.append(f"[ ! -L {quoted} ]")
            if entry != requested:
                checks.append(f"{{ [ ! -e {quoted} ] || [ -d {quoted} ]; }}")
        if checks:
            result = await self._ssh_exec(" && ".join(checks))
            if result.exit_code != 0 or result.timed_out:
                raise SandboxViolationError(f"cannot validate remote path: {path}")
        return remote

    async def validate_write_path(self, path: str) -> str:
        return await self.validate_workspace_path(path, write=True)

    async def _ssh_exec(
        self,
        remote_cmd: str,
        *,
        timeout: float = 60.0,
        cancel: CancellationToken | None = None,
    ) -> CommandResult:
        argv = [
            *build_ssh_base_args(
                self.host,
                port=self.port,
                identity_file=self.identity_file,
                password=self.password,
            ),
            remote_cmd,
        ]
        return await run_command(
            argv,
            cwd=Path.cwd(),
            timeout=timeout,
            env=build_ssh_auth_env(self.password),
            cancel=cancel,
        )

    async def probe(self, *, timeout: float = 10.0) -> tuple[bool, str, str, str]:
        """Verify SSH reachability and detect remote home directory + OS string."""
        res = await self._ssh_exec("echo __NT_OK__ && pwd && uname -srm", timeout=timeout)
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        if res.exit_code == 0 and "__NT_OK__" in lines:
            idx = lines.index("__NT_OK__")
            tail = lines[idx + 1 :]
            home_dir = next((ln for ln in tail if ln.startswith("/")), self.workspace)
            os_info = next((ln for ln in tail if ln != home_dir), "")
            return True, home_dir, os_info, ""
        err = (res.stderr or res.stdout or f"exit_code={res.exit_code}").strip()[:240]
        return False, self.workspace, "", err

    async def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        remote = self.resolve_remote_path(path, write=False)
        q = shlex.quote(remote)
        # Avoid GNU-only `base64 -w 0` so macOS BSD and Android Toybox work identically.
        cmd = f"head -c {int(max_bytes)} < {q} | base64" if max_bytes is not None else f"base64 < {q}"
        res = await self._ssh_exec(cmd)
        if res.exit_code != 0:
            raise FileNotFoundError(f"remote read failed ({remote}): {res.stderr.strip()}")
        return base64.b64decode(res.stdout.encode("ascii"))

    async def write_bytes(self, path: str, data: bytes) -> None:
        remote = self.resolve_remote_path(path, write=True)
        parent = str(PurePosixPath(remote).parent)
        b64 = base64.b64encode(data).decode("ascii")
        cmd = (
            f"mkdir -p -- {shlex.quote(parent)} && "
            f"printf '%s' {shlex.quote(b64)} | base64 -d > {shlex.quote(remote)}"
        )
        res = await self._ssh_exec(cmd)
        if res.exit_code != 0:
            raise OSError(f"remote write failed ({remote}): {res.stderr.strip()}")

    async def delete_path(self, path: str) -> None:
        remote = self.resolve_remote_path(path, write=True)
        res = await self._ssh_exec(f"rm -f -- {shlex.quote(remote)}")
        if res.exit_code != 0:
            raise OSError(f"remote delete failed ({remote}): {res.stderr.strip()}")

    async def move_path(self, src: str, dst: str) -> None:
        r_src = self.resolve_remote_path(src, write=True)
        r_dst = self.resolve_remote_path(dst, write=True)
        parent = str(PurePosixPath(r_dst).parent)
        cmd = f"mkdir -p -- {shlex.quote(parent)} && mv -- {shlex.quote(r_src)} {shlex.quote(r_dst)}"
        res = await self._ssh_exec(cmd)
        if res.exit_code != 0:
            raise OSError(f"remote move failed: {res.stderr.strip()}")

    async def stat(self, path: str) -> FileStat:
        remote = self.resolve_remote_path(path, write=False)
        q = shlex.quote(remote)
        cmd = (
            f"if [ -d {q} ]; then echo D 0; elif [ -f {q} ]; then size=$(wc -c < {q}) && echo F $size; "
            f"elif [ -e {q} ] || [ -L {q} ]; then echo E 0; else echo N 0; fi"
        )
        res = await self._ssh_exec(cmd)
        parts = res.stdout.strip().split()
        kind = parts[0] if parts else "N"
        if res.exit_code != 0 or res.timed_out or len(parts) != 2 or kind not in {"D", "F", "E", "N"}:
            raise OSError(f"remote stat failed ({remote}): {res.stderr.strip()}")
        size = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        return FileStat(
            path=remote,
            exists=kind != "N",
            is_dir=kind == "D",
            is_file=kind == "F",
            size=size,
        )

    async def list_dir(self, path: str = ".") -> list[FileStat]:
        remote = self.resolve_remote_path(path, write=False)
        res = await self._ssh_exec(f"ls -1Ap -- {shlex.quote(remote)}")
        if res.exit_code != 0:
            raise FileNotFoundError(f"remote list_dir failed ({remote}): {res.stderr.strip()}")
        items: list[FileStat] = []
        for entry in res.stdout.splitlines():
            if not entry:
                continue
            is_dir = entry.endswith("/")
            name = entry.rstrip("/")
            full = f"{remote.rstrip('/')}/{name}"
            items.append(FileStat(path=full, exists=True, is_dir=is_dir, is_file=not is_dir))
        return items

    async def glob(self, pattern: str, *, root: str = ".") -> list[str]:
        remote = self.resolve_remote_path(root, write=False)
        cmd = f"cd {shlex.quote(remote)} && find . -maxdepth 8 -name {shlex.quote(pattern)} -print"
        res = await self._ssh_exec(cmd)
        return [line.removeprefix("./") for line in res.stdout.splitlines() if line.strip()]

    async def exec_command(
        self,
        command: str | Sequence[str],
        *,
        cwd: str = ".",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
        cancel: CancellationToken | None = None,
    ) -> CommandResult:
        remote_cwd = self.resolve_remote_path(cwd, write=False)
        cmd_str = command if isinstance(command, str) else shlex.join(command)
        env_prefix = ""
        if env:
            env_prefix = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items()) + " "
        full = f"cd {shlex.quote(remote_cwd)} && {env_prefix}{cmd_str}"
        return await self._ssh_exec(full, timeout=timeout, cancel=cancel)

    async def close(self) -> None:
        return None


def _normalize_posix(path: PurePosixPath) -> str:
    parts: list[str] = []
    for part in path.parts:
        if part in {"/", ""}:
            continue
        if part == ".":
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/" + "/".join(parts)
