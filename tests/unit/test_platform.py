"""Cross-platform tests for Layer 1 platform/ (sandbox, lock, secrets, process tree, SSH, targets)."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

from nanotask.core import CancellationToken, RunCancelledError
from nanotask.platform import (
    DirectoryLock,
    DirectoryLockedError,
    EncryptedFileSecretStore,
    EnvSecretStore,
    LocalTarget,
    PathSandbox,
    RemoteDaemonTunnel,
    SandboxViolationError,
    SecretRedactor,
    SecretStoreError,
    SSHTarget,
    decode_stream_chunk,
    parse_ssh_config,
    resolve_app_paths,
    run_command,
    spawn_managed_process,
)


def test_path_sandbox_guards(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    sb = PathSandbox(ws)
    assert sb.display_path(sb.resolve("sub/file.txt", write=True)) == "sub/file.txt"

    with pytest.raises(SandboxViolationError):
        sb.resolve("../outside.txt", write=False)
    with pytest.raises(SandboxViolationError):
        sb.resolve(".git/config", write=True)
    with pytest.raises(SandboxViolationError):
        sb.resolve("bad\x00name.txt", write=False)

    sb_read = PathSandbox(ws, allow_outside_read=True)
    assert sb_read.resolve(outside, write=False) == outside.resolve()
    with pytest.raises(SandboxViolationError):
        sb_read.resolve(outside, write=True)

    # extra_read_roots permits reading offloaded artifacts strictly read-only while blocking other outside paths
    art_dir = tmp_path / "artifacts"
    art_dir.mkdir()
    art_file = art_dir / "out.txt"
    art_file.write_text("offloaded", encoding="utf-8")
    sb_art = PathSandbox(ws, extra_read_roots=(art_dir,))
    assert sb_art.resolve(art_file, write=False) == art_file.resolve()
    with pytest.raises(SandboxViolationError):
        sb_art.resolve(art_file, write=True)
    with pytest.raises(SandboxViolationError):
        sb_art.resolve(outside, write=False)

    if os.name == "nt":
        with pytest.raises(SandboxViolationError):
            sb.resolve("NUL", write=True)
        with pytest.raises(SandboxViolationError):
            sb.resolve(r"\\server\share\x", write=False)


def test_directory_lock_conflict_and_release(tmp_path: Path) -> None:
    lock1 = DirectoryLock(tmp_path)
    lock2 = DirectoryLock(tmp_path)
    lock1.acquire()
    try:
        with pytest.raises(DirectoryLockedError) as exc_info:
            lock2.acquire()
        assert str(os.getpid()) in str(exc_info.value)
    finally:
        lock1.release()

    with lock2:
        pass


def test_secret_stores_and_redactor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Env backend
    monkeypatch.setenv("NANOTASK_SECRET_OPENAI_KEY", "sk-live-999999")
    env_store = EnvSecretStore()
    assert env_store.get("secret://openai_key") == "sk-live-999999"
    with pytest.raises(SecretStoreError):
        env_store.set("secret://openai_key", "nope")

    # EncryptedFile backend
    enc_path = tmp_path / "secrets.enc"
    store = EncryptedFileSecretStore(enc_path, passphrase="correct-horse-battery")
    store.set("provider_key", "sk-super-secret-value")
    assert store.get("provider_key") == "sk-super-secret-value"
    assert "sk-super-secret-value" not in enc_path.read_text(encoding="utf-8")

    wrong = EncryptedFileSecretStore(enc_path, passphrase="wrong-passphrase")
    with pytest.raises(SecretStoreError):
        wrong.get("provider_key")

    store.delete("provider_key")
    assert store.get("provider_key") is None

    # SecretRedactor
    redactor = SecretRedactor(known_secrets=("my-raw-secret-1234",))
    scrubbed = redactor.redact_value({
        "api_key": "abc",
        "token": "tok_secret",
        "last_real_input_tokens": 1234,
        "msg": "Authorization: Bearer tok_xyz and my-raw-secret-1234",
    })
    assert scrubbed["api_key"] == "[REDACTED]"
    assert scrubbed["token"] == "[REDACTED]"
    assert scrubbed["last_real_input_tokens"] == 1234
    assert "tok_xyz" not in scrubbed["msg"]
    assert "my-raw-secret-1234" not in scrubbed["msg"]


def test_incremental_utf8_stream_decoder() -> None:
    raw = "你好世界".encode()
    # Split mid-character
    part1, consumed1, enc = decode_stream_chunk(raw[:4], final=False)
    assert part1 == "你"
    assert consumed1 == 3
    assert enc == "utf-8"
    part2, consumed2, _ = decode_stream_chunk(raw[consumed1:], final=True, encoding=enc)
    assert part2 == "好世界"
    assert consumed2 == len(raw) - 3


async def test_process_tree_kill_leaves_no_grandchild_orphan(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    # Spawn a parent python process that spawns a long-sleeping grandchild python process
    child_script = (
        "import subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"open(r'{pid_file}', 'w').write(str(p.pid)); "
        "time.sleep(30)"
    )
    managed = await spawn_managed_process([sys.executable, "-c", child_script], cwd=tmp_path)

    deadline = time.monotonic() + 5.0
    while not pid_file.exists() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert pid_file.exists(), "grandchild pid file was not written"
    grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())

    await managed.terminate_tree(grace_seconds=0.2)
    await asyncio.sleep(0.2)

    assert not _pid_is_alive(grandchild_pid), f"grandchild pid {grandchild_pid} survived tree kill!"


async def test_run_command_timeout_and_cancel(tmp_path: Path) -> None:
    res = await run_command(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        cwd=tmp_path,
        timeout=0.2,
    )
    assert res.timed_out is True

    token = CancellationToken()

    async def cancel_soon() -> None:
        await asyncio.sleep(0.15)
        token.cancel("abort")

    task = asyncio.create_task(cancel_soon())
    with pytest.raises(RunCancelledError):
        await run_command(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            cwd=tmp_path,
            timeout=10.0,
            cancel=token,
        )
    await task


async def test_local_target_crud_and_ssh_parsing(tmp_path: Path) -> None:
    target = LocalTarget(tmp_path)
    await target.write_bytes("dir/hello.txt", b"hello world")
    assert await target.read_bytes("dir/hello.txt") == b"hello world"
    st = await target.stat("dir/hello.txt")
    assert st.exists and st.is_file and st.size == 11
    assert "dir/hello.txt" in await target.glob("*.txt")
    await target.move_path("dir/hello.txt", "dir/renamed.txt")
    assert not (await target.stat("dir/hello.txt")).exists
    await target.delete_path("dir/renamed.txt")
    assert not (await target.stat("dir/renamed.txt")).exists

    cmd_res = await target.exec_command([sys.executable, "-c", "print('ok')"])
    assert cmd_res.exit_code == 0
    assert cmd_res.stdout.strip() == "ok"

    # SSH config parsing + SSHTarget path guards + daemon launch command
    ssh_cfg = tmp_path / "ssh_config"
    ssh_cfg.write_text(
        """
# comment
Host gpu-box dev-box
    HostName 10.0.0.5
    User alice
    Port 2222
    IdentityFile ~/.ssh/id_ed25519
    ProxyJump bastion

Host *
    ServerAliveInterval 30
""",
        encoding="utf-8",
    )
    hosts = parse_ssh_config(ssh_cfg)
    assert [h.alias for h in hosts] == ["gpu-box", "dev-box"]
    assert hosts[0].hostname == "10.0.0.5"
    assert hosts[0].port == 2222
    assert hosts[0].proxy_jump == "bastion"

    ssh_target = SSHTarget("gpu-box", "/home/alice/repo")
    assert ssh_target.resolve_remote_path("src/a.py", write=True) == "/home/alice/repo/src/a.py"
    with pytest.raises(SandboxViolationError):
        ssh_target.resolve_remote_path("../../etc/passwd", write=False)
    with pytest.raises(SandboxViolationError):
        ssh_target.resolve_remote_path(".git/HEAD", write=True)

    tunnel = RemoteDaemonTunnel("gpu-box", local_port=18765, remote_port=18765)
    assert tunnel.local_ws_url == "ws://127.0.0.1:18765/ws"

    # AppPaths override
    paths = resolve_app_paths(tmp_path / "custom_home")
    paths.ensure_dirs()
    assert paths.data_dir.is_dir()


def _pid_is_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return bool(code.value == 259)  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
