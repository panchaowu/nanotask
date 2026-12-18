"""Unit tests for SSH host upsert/delete/persistence, askpass auth env, and PTY argv."""

from __future__ import annotations

from pathlib import Path

from nanotask.app import HarnessBuilder, HostConfig, HostRegistry, RunSupervisor
from nanotask.core import ReplayProvider
from nanotask.platform import (
    LocalTarget,
    build_ssh_auth_env,
    build_ssh_base_args,
    build_ssh_pty_argv,
)
from nanotask.server import ControlPlaneHub
from nanotask.storage import SQLiteStore


async def test_ssh_host_upsert_delete_and_sqlite_persistence(tmp_path: Path) -> None:
    db = tmp_path / "nanotask.db"
    harness = (
        HarnessBuilder()
        .with_provider(ReplayProvider([]))
        .with_target(LocalTarget(tmp_path))
        .with_store(SQLiteStore(db))
        .build()
    )
    hosts = HostRegistry(
        [
            HostConfig(id="local", mode="local", workspace=str(tmp_path)),
            HostConfig(id="ssh://old-box", mode="ssh_agentless", host="old-box", workspace="/"),
        ],
        discover_ssh_config=False,
    )
    hub = ControlPlaneHub(harness=harness, supervisor=RunSupervisor(), hosts=hosts)
    await hub.hydrate_from_store()

    # 1. Upsert passwordless Android SSH host (auto_test=False for offline unit test)
    res1 = await hub.handle_command({
        "type": "cmd.host.upsert",
        "payload": {
            "id": "android",
            "host": "root@192.0.2.12",
            "workspace": "/data/ssh/root",
            "auto_test": False,
        },
    })
    assert res1["ok"] is True

    # 2. Upsert password-protected macOS SSH host; password must NOT leak into HostView
    res2 = await hub.handle_command({
        "type": "cmd.host.upsert",
        "payload": {
            "id": "mac",
            "host": "mac",
            "password": "test-pass",
            "workspace": "/Users/devuser",
            "auto_test": False,
        },
    })
    assert res2["ok"] is True

    views = {h.id: h for h in hub.projection.snapshot.hosts}
    assert "ssh://android" in views
    assert views["ssh://android"].has_password is False
    assert "ssh://mac" in views
    assert views["ssh://mac"].has_password is True
    assert "test-pass" not in views["ssh://mac"].model_dump_json()

    # 3. Delete ssh://old-box and switch-fallback check
    await hub.handle_command({"type": "cmd.host.switch", "payload": {"host_id": "ssh://old-box"}})
    assert hub.projection.snapshot.active_host_id == "ssh://old-box"
    del_res = await hub.handle_command({"type": "cmd.host.delete", "payload": {"host_id": "ssh://old-box"}})
    assert del_res["ok"] is True
    assert del_res["removed"] is True
    assert hub.projection.snapshot.active_host_id == "local"
    assert all(h.id != "ssh://old-box" for h in hub.projection.snapshot.hosts)

    # 4. Restart simulation: fresh HostRegistry + hydrate_from_store restores custom hosts & keeps deleted host hidden
    hosts2 = HostRegistry(
        [
            HostConfig(id="local", mode="local", workspace=str(tmp_path)),
            HostConfig(id="ssh://old-box", mode="ssh_agentless", host="old-box", workspace="/"),
        ],
        discover_ssh_config=False,
    )
    hub2 = ControlPlaneHub(harness=harness, supervisor=RunSupervisor(), hosts=hosts2)
    await hub2.hydrate_from_store()
    ids2 = {h.id for h in hub2.projection.snapshot.hosts}
    assert "ssh://old-box" not in ids2
    assert "ssh://android" in ids2
    assert "ssh://mac" in ids2
    assert hosts2.get_config("ssh://mac").password == "test-pass"


def test_ssh_args_askpass_and_universal_pty_argv() -> None:
    no_pwd_args = build_ssh_base_args("root@192.0.2.12", password=None)
    assert "StrictHostKeyChecking=accept-new" in no_pwd_args
    assert "BatchMode=yes" in no_pwd_args

    pwd_args = build_ssh_base_args("mac", password="test-pass")
    assert "StrictHostKeyChecking=accept-new" in pwd_args
    assert "BatchMode=yes" not in pwd_args

    auth_env = build_ssh_auth_env("test-pass")
    assert auth_env is not None
    assert auth_env["SSH_ASKPASS_REQUIRE"] == "force"
    assert auth_env["NANOTASK_SSH_PASS"] == "test-pass"
    assert Path(auth_env["SSH_ASKPASS"]).exists()

    pty_argv = build_ssh_pty_argv("root@192.0.2.12", workspace="/data/ssh/root")
    assert "-tt" in pty_argv
    assert "/system/bin/sh" in pty_argv[-1]
