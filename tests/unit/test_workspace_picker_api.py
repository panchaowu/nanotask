"""Workspace picker directory discovery on local and SSH hosts."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from nanotask import HarnessBuilder, HostConfig, HostRegistry, LocalTarget, ReplayProvider
from nanotask.core import FileStat
from nanotask.platform import SSHTarget, list_filesystem_roots, list_quick_dirs
from nanotask.server import ControlPlaneHub, create_web_app


def picker_client(workspace: Path, *extra_hosts: HostConfig) -> TestClient:
    hosts = HostRegistry(
        [HostConfig(id="local", mode="local", workspace=str(workspace)), *extra_hosts],
        discover_ssh_config=False,
    )
    harness = HarnessBuilder(target=LocalTarget(workspace)).with_provider(ReplayProvider([])).build()
    app, _ = create_web_app(ControlPlaneHub(harness=harness, hosts=hosts))
    return TestClient(TestServer(app))


async def test_local_picker_lists_roots_shortcuts_and_git_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    (home / "Documents").write_text("not a directory", encoding="utf-8")
    workspace = tmp_path / "workspace"
    (workspace / "repo" / ".git").mkdir(parents=True)
    (workspace / "worktree").mkdir()
    (workspace / "worktree" / ".git").write_text("gitdir: ../repo/.git", encoding="utf-8")
    (workspace / ".hidden").mkdir()
    (workspace / "ordinary").mkdir()
    (workspace / "file.txt").touch()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    roots = list_filesystem_roots()
    assert roots and all(Path(root).is_absolute() and Path(root).parent == Path(root) for root in roots)
    shortcuts = [{"label": "Home", "path": str(home)}, {"label": "Desktop", "path": str(home / "Desktop")}]
    assert list_quick_dirs() == shortcuts

    async with picker_client(workspace) as client:
        response = await client.get("/api/fs/dirs")
        assert response.status == 200
        data = await response.json()
        assert data == {
            "current": str(workspace),
            "parent": str(tmp_path),
            "roots": roots,
            "quick_paths": shortcuts,
            "dirs": [str(workspace / name) for name in ("ordinary", "repo", "worktree")],
            "entries": [
                {"name": name, "path": str(workspace / name), "is_git": is_git}
                for name, is_git in (("ordinary", False), ("repo", True), ("worktree", True))
            ],
        }
        response = await client.get("/api/fs/dirs", params={"show_hidden": "1"})
        assert response.status == 200
        data = await response.json()
        assert data["entries"][0] == {"name": ".hidden", "path": str(workspace / ".hidden"), "is_git": False}
        assert data["dirs"] == [entry["path"] for entry in data["entries"]]


async def test_ssh_picker_uses_one_posix_listing_per_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = "/srv/projects"
    listing = AsyncMock(return_value=[
        FileStat(path=f"{workspace}/repo", exists=True, is_dir=True, is_file=False),
        FileStat(path=f"{workspace}/.hidden", exists=True, is_dir=True, is_file=False),
        FileStat(path=f"{workspace}/file.txt", exists=True, is_dir=False, is_file=True),
    ])
    monkeypatch.setattr(SSHTarget, "list_dir", listing)

    remote = HostConfig(id="remote", mode="ssh_agentless", host="example.invalid", workspace=workspace)
    async with picker_client(tmp_path, remote) as client:
        response = await client.get("/api/fs/dirs", params={"host_id": "remote"})
        assert response.status == 200
        assert await response.json() == {
            "current": workspace,
            "parent": "/srv",
            "roots": ["/"],
            "quick_paths": [{"label": "Workspace", "path": workspace}, {"label": "Root", "path": "/"}],
            "dirs": [f"{workspace}/repo"],
            "entries": [{"name": "repo", "path": f"{workspace}/repo", "is_git": False}],
        }
        listing.assert_awaited_once_with(workspace)
        listing.reset_mock()
        response = await client.get("/api/fs/dirs", params={"host_id": "remote", "path": "/", "show_hidden": "1"})
        assert response.status == 200
        data = await response.json()
        assert data["parent"] == ""
        assert [entry["name"] for entry in data["entries"]] == ["repo", ".hidden"]
        listing.assert_awaited_once_with("/")
