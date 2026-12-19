"""Tests for Phase 1+2+3 Self-Iteration (AGENTS.md rules, read_lints, mission_update, Worktree+Verify+Apply, supervised reload) and transport/snapshot fixes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from nanotask.app import HostConfig, HostRegistry, RunSupervisor, coding_harness
from nanotask.core import (
    CancellationToken,
    ProviderResponse,
    ReplayProvider,
    RunState,
    ToolCall,
    ToolContext,
    ToolResult,
)
from nanotask.packs import LAST_KNOWN_GOOD_REF, SelfDevManager
from nanotask.platform import LocalTarget, WorkspaceSnapshotManager
from nanotask.platform.sandbox import SandboxViolationError
from nanotask.providers import HTTPTransport, ProviderError
from nanotask.server import ControlPlaneHub, create_web_app
from nanotask.storage import SQLiteStore


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return res.stdout.strip()


def _init_temp_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "test-bot")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    tests_dir = repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_app.py").write_text(
        "from app import add\ndef test_add() -> None:\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")


def test_transport_fails_fast_on_policy_500_with_readable_message() -> None:
    transport = HTTPTransport(base_url="http://127.0.0.1:1", headers={})
    body = json.dumps({
        "error": {
            "message": json.dumps({
                "type": "invalid_request",
                "code": "cyber_policy",
                "message": "This content was flagged for possible cybersecurity risk.",
            })
        }
    })
    with pytest.raises(ProviderError) as exc_info:
        transport._raise_for_status(500, body)
    assert exc_info.value.retryable is False
    assert "cyber_policy" in str(exc_info.value) or "cybersecurity risk" in str(exc_info.value)


async def test_git_snapshot_preview_gives_clear_error_when_workspace_is_not_git(tmp_path: Path) -> None:
    git_ws = tmp_path / "repo"
    non_git_ws = tmp_path / "plain_dir"
    _init_temp_git_repo(git_ws)
    non_git_ws.mkdir()

    mgr = WorkspaceSnapshotManager(tmp_path / "snaps")
    rec = await mgr.create_snapshot(LocalTarget(git_ws), host_id="local", label="before")
    assert rec.backend == "git"

    with pytest.raises(RuntimeError, match="not a Git repository"):
        await mgr.preview_restore(LocalTarget(non_git_ws), rec.snapshot_id)


async def test_active_worktree_switches_tools_and_cleans_artifact_paths(tmp_path: Path) -> None:
    _init_temp_git_repo(tmp_path)
    harness = coding_harness(tmp_path, provider=ReplayProvider([]), selfdev_manager=SelfDevManager(tmp_path))
    state = RunState()
    ctx = ToolContext(state.run_id, 1, "scope", CancellationToken(), state)

    async def call(tool_name: str, **args: object) -> ToolResult:
        tool = harness.engine.tools.get(tool_name)
        assert tool is not None
        result = await tool.execute(args, ctx)
        assert not result.is_error, result.plain_text()
        return result

    started = json.loads((await call("worktree", action="start", name="isolation")).plain_text())
    prefix = started["rel_path"]
    edited = await call("apply_patch", patch=f"*** Begin Patch\n*** Add File: {prefix}/new.txt\n+scoped\n*** End Patch")
    assert edited.artifacts[0].path == "new.txt"
    assert "scoped" in (await call("read", path="new.txt")).plain_text()
    assert (await call("grep", pattern="scoped", root=prefix)).plain_text() == "new.txt:1:scoped"
    assert "new.txt" in (await call("exec", command="git status --short", cwd=prefix)).plain_text()
    assert not (tmp_path / "new.txt").exists()
    read_tool = harness.engine.tools.get("read")
    assert read_tool is not None
    with pytest.raises(SandboxViolationError, match="path escapes workspace"):
        await read_tool.execute({"path": str(tmp_path / "app.py")}, ctx)
    await call("worktree", action="deactivate")
    assert "active_worktree" not in state.pack_data
    await call("worktree", action="activate", worktree_id=started["worktree_id"])
    await call("worktree", action="discard", worktree_id=started["worktree_id"])
    assert "active_worktree" not in state.pack_data


async def test_workspace_agents_md_rules_mission_update_and_read_lints(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# Project Rules\nAlways keep functions small.\n", encoding="utf-8")
    rules_dir = tmp_path / ".nanotask" / "rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "style.md").write_text("Prefer explicit type hints.\n", encoding="utf-8")
    skills_dir = tmp_path / ".nanotask" / "skills" / "demo_skill"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text(
        "---\nname: demo_skill\ndescription: Local skill\n---\nUse tests.\n",
        encoding="utf-8",
    )
    (tmp_path / "bad.py").write_text("import os\nx = 1\n", encoding="utf-8")

    provider = ReplayProvider([
        ProviderResponse(
            text="",
            tool_calls=[
                ToolCall(
                    id="c1",
                    name="mission_update",
                    arguments={
                        "phases": '[{"title":"Inspect bad.py","status":"completed"},{"title":"Fix unused import","status":"in_progress"}]'
                    },
                ),
                ToolCall(id="c2", name="read_lints", arguments={"paths": ["bad.py"]}),
            ],
        ),
        ProviderResponse(text="Checked lints."),
    ])

    db = tmp_path / "nanotask.db"
    harness = coding_harness(tmp_path, provider=provider, store=SQLiteStore(db))
    assert "[Workspace Rule: AGENTS.md]" in harness.system_prompt
    assert "[Workspace Rule: .nanotask/rules/style.md]" in harness.system_prompt
    assert "search_skills" in set(harness.engine.tools.names())
    assert "read_lints" in set(harness.engine.tools.names())
    assert "mission_update" in set(harness.engine.tools.names())

    hub = ControlPlaneHub(
        harness=harness,
        supervisor=RunSupervisor(),
        hosts=HostRegistry([HostConfig(id="local", mode="local", workspace=str(tmp_path))], discover_ssh_config=False),
    )
    hub.projection.register_run("run_t1", "th_t1", host_id="local", workspace=str(tmp_path), prompt="check")
    res = await harness.run("check", run_id="run_t1", thread_id="th_t1")
    assert res.status.value == "completed"

    run_view = hub.projection.snapshot.runs["run_t1"]
    lint_tc = next(tc for tc in run_view.tool_calls if tc.name == "read_lints")
    lint_report = json.loads(lint_tc.output)
    assert lint_report["ok"] is False
    assert any(c["tool"] == "ruff" and "F401" in c["output"] for c in lint_report["checks"])


async def test_selfdev_worktree_verify_apply_and_rollback_ref(tmp_path: Path) -> None:
    repo = tmp_path / "self_repo"
    _init_temp_git_repo(repo)
    orig_head = _git(repo, "rev-parse", "HEAD")

    mgr = SelfDevManager(repo)
    wt = await mgr.start("add-mul")
    assert wt.path.is_dir()
    assert len(mgr.list_worktrees()) == 1

    # Modify isolated worktree ONLY; main repo stays untouched!
    (wt.path / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n\n"
        "def mul(a: int, b: int) -> int:\n    return a * b\n",
        encoding="utf-8",
    )
    assert "mul" not in (repo / "app.py").read_text(encoding="utf-8")

    # Apply MUST fail before verify
    with pytest.raises(RuntimeError, match="unverified"):
        await mgr.apply(wt.worktree_id)

    # Verify passes pytest inside isolated worktree
    ver = await mgr.verify(wt.worktree_id, run_canary=False, run_ui=False)
    assert ver["ok"] is True

    # Modifying after verify invalidates fingerprint -> apply refuses!
    (wt.path / "app.py").write_text(
        (wt.path / "app.py").read_text(encoding="utf-8") + "\n# extra comment\n",
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="modified after verify"):
        await mgr.apply(wt.worktree_id)

    # Re-verify & apply -> merges cleanly and records rollback ref
    ver2 = await mgr.verify(wt.worktree_id, run_canary=False, run_ui=False)
    assert ver2["ok"] is True
    applied = await mgr.apply(wt.worktree_id, commit_message="feat: add mul")
    assert applied["ok"] is True
    assert applied["previous_head"] == orig_head
    assert _git(repo, "rev-parse", LAST_KNOWN_GOOD_REF) == orig_head
    assert "def mul" in (repo / "app.py").read_text(encoding="utf-8")
    assert not wt.path.exists()


async def test_worktree_custom_verify_json_and_restart_recovery(tmp_path: Path) -> None:
    repo = tmp_path / "custom_repo"
    _init_temp_git_repo(repo)
    nt_dir = repo / ".nanotask"
    nt_dir.mkdir()
    (nt_dir / "verify.json").write_text(
        json.dumps({"checks": [{"name": "smoke", "cmd": "python -c \"import app; assert app.add(2,3)==5\""}]}),
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "add verify.json")

    mgr1 = SelfDevManager(repo)
    wt = await mgr1.start("custom-check")
    assert wt.path.is_dir()

    # Simulate server restart: fresh SelfDevManager recovers unmerged worktree from git!
    mgr2 = SelfDevManager(repo)
    recovered = mgr2.list_worktrees()
    assert len(recovered) == 1
    rec_id = recovered[0]["worktree_id"]

    ver = await mgr2.verify(rec_id, self_dev_mode=False)
    assert ver["ok"] is True
    assert [c["name"] for c in ver["checks"]] == ["smoke"]
    await mgr2.discard(rec_id)


async def test_conditional_tool_mounting_and_opt_in_selfdev_toggle(tmp_path: Path) -> None:
    non_git = tmp_path / "plain_folder"
    non_git.mkdir()
    git_ws = tmp_path / "git_folder"
    _init_temp_git_repo(git_ws)

    # 1. Non-Git, single-host workspace -> NO worktree, NO selfdev_reload, NO host_*
    db1 = tmp_path / "db1.sqlite"
    base1 = coding_harness(non_git, provider=ReplayProvider([]), store=SQLiteStore(db1))
    hub1 = ControlPlaneHub(
        harness=base1,
        supervisor=RunSupervisor(),
        hosts=HostRegistry([HostConfig(id="local", mode="local", workspace=str(non_git))], discover_ssh_config=False),
    )
    tools1 = set(hub1._harness_for_host("local").engine.tools.names())
    assert {"read_lints", "mission_update"} <= tools1
    assert "worktree" not in tools1
    assert "selfdev_reload" not in tools1
    assert "host_list" not in tools1
    assert not {"git_status", "git_diff", "inspect_run_trace"} & tools1

    # 2. Git workspace with default self_dev_enabled=False -> gets unified `worktree`, NOT `selfdev_reload`
    db2 = tmp_path / "db2.sqlite"
    base2 = coding_harness(git_ws, provider=ReplayProvider([]), store=SQLiteStore(db2))
    hub2 = ControlPlaneHub(
        harness=base2,
        supervisor=RunSupervisor(),
        hosts=HostRegistry([HostConfig(id="local", mode="local", workspace=str(git_ws))], discover_ssh_config=False),
    )
    tools2 = set(hub2._harness_for_host("local").engine.tools.names())
    assert {"worktree", "git_status", "git_diff"} <= tools2
    assert "selfdev_reload" not in tools2

    # 3. Turning ON self_dev_enabled via cmd.policy.update mounts `selfdev_reload`
    await hub2.handle_command({
        "type": "cmd.policy.update",
        "payload": {"self_dev_enabled": True, "self_dev_require_approval": True},
    })
    tools3 = set(hub2._harness_for_host("local").engine.tools.names())
    assert "worktree" in tools3
    assert "selfdev_reload" in tools3


async def test_selfdev_reload_endpoint_requires_supervisor(tmp_path: Path) -> None:
    db = tmp_path / "nanotask.db"
    harness = coding_harness(tmp_path, provider=ReplayProvider([]), store=SQLiteStore(db))
    hub = ControlPlaneHub(
        harness=harness,
        supervisor=RunSupervisor(),
        hosts=HostRegistry([HostConfig(id="local", mode="local", workspace=str(tmp_path))], discover_ssh_config=False),
    )
    app, _ = create_web_app(hub, ui_dist_dir=tmp_path / "no-dist")

    async with TestServer(app) as server, TestClient(server) as client:
        r1 = await client.post("/api/selfdev/reload", json={"reason": "test"})
        assert r1.status == 409
        assert (await r1.json())["supervised"] is False

        triggered: list[bool] = []
        hub.set_reload_trigger(lambda: triggered.append(True))
        r2 = await client.post("/api/selfdev/reload", json={"reason": "apply"})
        assert r2.status == 200
        assert (await r2.json())["reloading"] is True
        assert hub.reload_requested is True
