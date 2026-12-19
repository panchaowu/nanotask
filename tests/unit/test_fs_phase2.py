from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from nanotask.core import CancellationToken, RunState, ToolContext, ToolRegistry
from nanotask.core.protocols import CommandResult
from nanotask.packs.fs import FsPack, PatchApplyError
from nanotask.packs.fs.apply import apply_patch
from nanotask.packs.fs.patch import parse_codex_patch
from nanotask.platform.grep import grep_target
from nanotask.platform.sandbox import SandboxViolationError
from nanotask.platform.target import LocalTarget, SSHTarget


class _Registrar:
    def __init__(self) -> None:
        self.registry = ToolRegistry()
        self.add_tool = self.registry.register


def _patch(*body: str) -> str:
    return "\n".join(("*** Begin Patch", *body, "*** End Patch", ""))


def _symlink(path: Path, destination: Path) -> None:
    try:
        path.symlink_to(destination, target_is_directory=destination.is_dir())
    except OSError:
        pytest.skip("symlink creation is unavailable")


async def test_codex_multi_file_tool_with_artifacts(tmp_path: Path) -> None:
    (tmp_path / "update.txt").write_bytes(b"first\r\nanchor\r\nold\r\nlast\r\nold\r\n")
    (tmp_path / "move.txt").write_bytes(b"before\n")
    (tmp_path / "remove.txt").write_bytes(b"removed\n")
    (tmp_path / "pure-move.txt").write_bytes(b"keep")
    registrar = _Registrar()
    FsPack(LocalTarget(tmp_path)).register(registrar)  # type: ignore[arg-type]
    tool = registrar.registry.get("apply_patch")
    assert tool is not None and tool.spec.parameters["required"] == ["patch"]
    state = RunState()
    context = ToolContext(state.run_id, 1, "patch-1", CancellationToken(), state)
    result = await tool.execute({"patch": _patch(
        "*** Add File: dir/new.txt", "+new", "+", "+*** End Patch",
        "*** Update File: update.txt", "@@ anchor", " last", "-old", "+end", "*** End of File",
        "*** Delete File: remove.txt",
        "*** Update File: move.txt", "*** Move to: moved/path with spaces.txt", "@@", "-before", "+after",
        "*** Update File: pure-move.txt", "*** Move to: renamed.txt",
    )}, context)
    assert not result.is_error, result.plain_text()
    assert result.call_id == "patch-1"
    assert (tmp_path / "dir/new.txt").read_bytes() == b"new\n\n*** End Patch\n"
    assert (tmp_path / "update.txt").read_bytes() == b"first\r\nanchor\r\nold\r\nlast\r\nend\r\n"
    assert (tmp_path / "moved/path with spaces.txt").read_bytes() == b"after\n"
    assert (tmp_path / "renamed.txt").read_bytes() == b"keep"
    assert not any((tmp_path / name).exists() for name in ("remove.txt", "move.txt", "pure-move.txt"))
    assert [(a.kind, a.path, a.data["operation"]) for a in result.artifacts] == [
        ("diff", "dir/new.txt", "add"), ("diff", "update.txt", "update"),
        ("diff", "remove.txt", "delete"), ("diff", "moved/path with spaces.txt", "move"),
        ("diff", "renamed.txt", "move"),
    ]
    assert "-removed" in result.artifacts[2].data["diff"]
    assert "--- /dev/null" in result.artifacts[0].data["diff"]
    assert "+++ /dev/null" in result.artifacts[2].data["diff"]
    assert "rename from move.txt" in result.artifacts[3].data["diff"]
    assert "+++ b/moved/path with spaces.txt" in result.artifacts[3].data["diff"]


@pytest.mark.parametrize("body", [
    ("*** Update File: existing.txt", "@@", "-not present", "+no"),
    ("*** Update File: existing.txt", "@@", "-same", "+ambiguous"),
    ("*** Add File: existing.txt", "+no"),
    ("*** Delete File: missing.txt",),
    ("*** Delete File: directory",),
    ("*** Update File: existing.txt", "*** Move to: occupied.txt"),
    ("*** Update File: existing.txt", "*** Move to: ../outside.txt"),
    ("*** Add File: existing.txt/child", "+no"),
    ("*** Add File: ./created.txt/child", "+no"),
    ("*** Add File: ./created.txt", "+no"),
    ("*** Add File: .git/path", "+no"),
    ("*** Add File: invalid.txt", "missing prefix"),
    ("*** Update File: existing.txt", "@@", "-same", "+no", "*** End of File", "@@", "+later"),
])
async def test_preflight_failure_leaves_all_files_unchanged(tmp_path: Path, body: tuple[str, ...]) -> None:
    (tmp_path / "existing.txt").write_bytes(b"same\nother\nsame\n")
    (tmp_path / "occupied.txt").touch()
    (tmp_path / "directory").mkdir()
    result = await apply_patch(LocalTarget(tmp_path), _patch("*** Add File: created.txt", "+yes", *body), None)
    assert result.is_error and "preflight" in result.plain_text()
    assert not result.artifacts
    assert not (tmp_path / "created.txt").exists()
    assert (tmp_path / "existing.txt").read_bytes() == b"same\nother\nsame\n"


@pytest.mark.parametrize("path", ["../outside", "/abs", "C:drive", r"C:\abs", r"\\server\share", "a\x00b"])
def test_codex_rejects_unsafe_paths(path: str) -> None:
    with pytest.raises(PatchApplyError, match="workspace-relative"):
        parse_codex_patch(_patch(f"*** Add File: {path}", "+no"))


async def test_apply_patch_requires_envelope(tmp_path: Path) -> None:
    result = await apply_patch(LocalTarget(tmp_path), "@@\n-old\n+new", None)
    assert result.is_error
    assert not list(tmp_path.iterdir())


async def test_preflight_rejects_symlink_escape(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _symlink(workspace / "alias", tmp_path)
    result = await apply_patch(LocalTarget(workspace, allow_outside_read=True), _patch(
        "*** Add File: created.txt", "+ok", "*** Add File: alias/escaped.txt", "+no",
    ), None)
    assert result.is_error and not list(tmp_path.glob("*.txt"))
    assert not (workspace / "created.txt").exists()


@pytest.mark.parametrize("force_fallback", [False, True])
async def test_grep_root_glob_and_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, force_fallback: bool) -> None:
    if not force_fallback and not shutil.which("rg"):
        pytest.skip("ripgrep is not installed")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "a.txt").write_bytes(b"skip\r\n--look\r\n--look again\r\n")
    (sub / "b.txt").write_bytes(b"--look elsewhere\n")
    (sub / "not.txt").write_bytes(b"\0--look\n")
    (sub / "skip.py").write_bytes(b"--look\n")
    (sub / ".git").mkdir()
    (sub / ".git/inside.txt").write_bytes(b"git-only\n")
    (tmp_path / "outside.txt").write_bytes(b"--look\n")
    target = LocalTarget(tmp_path)
    if force_fallback:
        monkeypatch.setattr(target, "exec_command", AsyncMock(side_effect=FileNotFoundError("rg")))
    assert await grep_target(target, "--look", "*.txt", 2, root="sub") == (
        "sub/a.txt:2:--look\nsub/a.txt:3:--look again\n... (capped at 2 matches)"
    )
    assert await grep_target(target, "git-only", root="sub") == "(no matches)"
    assert await grep_target(target, "nonexistent", root="sub") == "(no matches)"
    with pytest.raises(ValueError, match="positive"):
        await grep_target(target, "a", max_matches=0)


async def test_search_tools_accept_path_and_grep_accepts_single_file(tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    file = sub / "a.txt"
    file.write_text("no\nneedle\n", encoding="utf-8")
    git = sub / ".git"
    git.mkdir()
    (git / "config").write_text("needle", encoding="utf-8")
    target = LocalTarget(tmp_path)
    assert await grep_target(target, "needle", root=str(file)) == "sub/a.txt:2:needle"
    with pytest.raises(SandboxViolationError, match=r"\.git"):
        await grep_target(target, "needle", root=str(git / "config"))

    registrar = _Registrar()
    FsPack(target).register(registrar)  # type: ignore[arg-type]
    grep = registrar.registry.get("grep")
    glob = registrar.registry.get("glob")
    assert grep is not None and glob is not None
    state = RunState()
    ctx = ToolContext(state.run_id, 1, "c", CancellationToken(), state)
    assert (await grep.execute({"pattern": "needle", "root": "missing", "path": "sub/a.txt"}, ctx)).plain_text() == "sub/a.txt:2:needle"
    assert (await glob.execute({"pattern": "*.txt", "root": "missing", "path": "sub"}, ctx)).plain_text() == "sub/a.txt"


async def test_grep_does_not_search_outside_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"not in workspace\n")
    _symlink(workspace / "outside.txt", outside)
    _symlink(workspace / "outside-dir", tmp_path)
    target = LocalTarget(workspace, allow_outside_read=True)
    with pytest.raises(SandboxViolationError):
        await grep_target(target, "not in workspace", root="outside-dir")
    assert await grep_target(target, "not in workspace") == "(no matches)"
    monkeypatch.setattr(target, "exec_command", AsyncMock(side_effect=FileNotFoundError("rg")))
    assert await grep_target(target, "not in workspace") == "(no matches)"


async def test_ssh_grep_argv_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    target = SSHTarget("test", "/workspace")
    ssh = AsyncMock(side_effect=[
        CommandResult(0, "", ""),  # root validation
        CommandResult(0, "D 0\n", ""),
        CommandResult(127, "", "rg not found"),
        CommandResult(0, "./a.txt\0./ignored.py\0", ""),
        CommandResult(0, "F 8\n", ""),
        CommandResult(0, "LS1ncmVwIQo=\n", ""),
    ])
    monkeypatch.setattr(target, "_ssh_exec", ssh)
    assert await grep_target(target, "--grep!", "*.txt", root="sub with space") == "sub with space/a.txt:1:--grep!"
    command = ssh.await_args_list[2].args[0]
    assert command.startswith("cd '/workspace/sub with space' && rg ")
    assert " --no-config --no-follow " in command and " -e '--grep!' -- ." in command
    assert " -type f -print0" in ssh.await_args_list[3].args[0]
    assert "--iglob=!node_modules" in command
    assert "-iname node_modules" in ssh.await_args_list[3].args[0]
    with pytest.raises(SandboxViolationError):
        await grep_target(target, "anything", root="../outside")
    assert ssh.await_count == 6


@pytest.mark.parametrize("python_fallback", [False, True])
async def test_grep_prunes_noise_unless_explicitly_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, python_fallback: bool,
) -> None:
    for folder in ("src", "node_modules/pkg", "nested/.venv", ".nanotask/worktrees/wt", "ui_dist"):
        directory = tmp_path / folder
        directory.mkdir(parents=True)
        (directory / "hit.txt").write_text("needle\n", encoding="utf-8")
    target = LocalTarget(tmp_path)
    if python_fallback:
        monkeypatch.setattr(target, "exec_command", AsyncMock(side_effect=FileNotFoundError("rg")))
    elif not shutil.which("rg"):
        pytest.skip("ripgrep not installed")
    assert await grep_target(target, "needle") == "src/hit.txt:1:needle"
    assert await grep_target(target, "needle", root="node_modules/pkg") == "node_modules/pkg/hit.txt:1:needle"
    assert await grep_target(target, "needle", root=".nanotask/worktrees/wt") == ".nanotask/worktrees/wt/hit.txt:1:needle"


async def test_ssh_patch_preflight_rejects_symlink_without_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    target = SSHTarget("test", "/workspace")
    ssh = AsyncMock(side_effect=[
        CommandResult(0, "", ""), CommandResult(0, "N 0\n", ""),
        CommandResult(1, "", ""),  # a component of the second path is a symlink
    ])
    monkeypatch.setattr(target, "_ssh_exec", ssh)
    result = await apply_patch(target, _patch(
        "*** Add File: new.txt", "+new", "*** Add File: link/other.txt", "+other",
    ), None)
    assert result.is_error and "cannot validate remote path" in result.plain_text()
    assert ssh.await_count == 3
    assert "[ ! -L /workspace/link ]" in ssh.await_args_list[2].args[0]


async def test_empty_file_add_and_delete_still_emit_diffs(tmp_path: Path) -> None:
    target = LocalTarget(tmp_path)
    (tmp_path / "old").touch()
    result = await apply_patch(target, _patch("*** Add File: new", "*** Delete File: old"), None)
    assert not result.is_error and (tmp_path / "new").read_bytes() == b""
    assert not (tmp_path / "old").exists()
    assert [a.data["diff"] for a in result.artifacts] == [
        "--- /dev/null\n+++ b/new\n", "--- a/old\n+++ /dev/null\n",
    ]
