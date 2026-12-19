"""Unit tests for all 9 zero-cross-coupling Capability Packs in Layer 2."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from nanotask.core import (
    HookPipeline,
    ImagePart,
    Message,
    ProviderResponse,
    ReplayProvider,
    RunEngine,
    RunOutcome,
    RunResult,
    RunState,
    RunStatus,
    TextPart,
    ToolCall,
    ToolContext,
    ToolRegistry,
    ToolResult,
    tool,
)
from nanotask.packs import (
    ChildRunRequest,
    ContextPack,
    FsPack,
    GitIsoPack,
    GuardrailPack,
    MCPGateway,
    MCPPack,
    MCPServerSpec,
    PolicyPack,
    PolicyRule,
    ShellPack,
    SkillsPack,
    SubagentPack,
)
from nanotask.platform import LocalTarget
from nanotask.storage import InMemoryStore


class _TestRegistrar:
    def __init__(self) -> None:
        self.tools = ToolRegistry()
        self.hooks = HookPipeline()
        self.verifiers: list[Any] = []
        self.assembler: Any = None
        self.closers: list[Any] = []

    def add_tool(self, t: Any) -> None:
        self.tools.register(t)

    def add_hook(self, h: Any) -> None:
        self.hooks.add(h)

    def add_verifier(self, v: Any) -> None:
        self.verifiers.append(v)

    def set_context_assembler(self, a: Any) -> None:
        self.assembler = a

    def on_close(self, cb: Any) -> None:
        self.closers.append(cb)


async def test_fs_pack_crud_and_apply_patch(tmp_path: Path) -> None:
    reg = _TestRegistrar()
    FsPack(LocalTarget(tmp_path)).register(reg)

    provider = ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("c1", "write", {"path": "a.py", "content": "x = 1\ny = 2\nz = 3\n"}),)),
        ProviderResponse(tool_calls=(ToolCall("c2", "apply_patch", {"path": "a.py", "patch": "@@ -1,3 +1,3 @@\n x = 1\n-y = 2\n+y = 20\n z = 3\n"}),)),
        ProviderResponse(tool_calls=(ToolCall("c3", "grep", {"pattern": "y = 20"}),)),
        ProviderResponse(text="all patched"),
    ])
    engine = RunEngine(provider=provider, tools=reg.tools, store=InMemoryStore(), hooks=reg.hooks)
    res = await engine.run(RunState(messages=[Message.user("patch a.py")]))
    assert res.status == RunStatus.COMPLETED
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 1\ny = 20\nz = 3\n"
    assert any(a.kind == "diff" for a in res.artifacts)


async def test_shell_pack_foreground_and_background(tmp_path: Path) -> None:
    reg = _TestRegistrar()
    ShellPack(LocalTarget(tmp_path), logs_dir=tmp_path / "bg_logs").register(reg)

    exec_tool = reg.tools.get("exec")
    assert exec_tool is not None
    state = RunState()
    ctx = ToolContext(run_id=state.run_id, turn=1, call_id="s1", cancel=__import__("nanotask.core").core.CancellationToken(), state=state)
    out = await exec_tool.execute({"command": f'"{sys.executable}" -c "print(\'shell_ok\')"'}, ctx)
    assert not out.is_error and "shell_ok" in out.plain_text()

    process = reg.tools.get("process")
    assert process and reg.tools.get("exec_argv") is None
    assert (await process.execute({"action": "invalid"}, ctx)).is_error
    assert (await process.execute({"action": "kill"}, ctx)).is_error

    started = json.loads((await process.execute({"action": "start", "command": f'"{sys.executable}" -c "import time; print(\'bg_hi\', flush=True); time.sleep(10)"'}, ctx)).plain_text())
    pid = started["process_id"]
    assert pid in (await process.execute({"action": "list"}, ctx)).plain_text()
    await asyncio.sleep(0.35)
    paged = json.loads((await process.execute({"action": "output", "process_id": pid}, ctx)).plain_text())
    assert "bg_hi" in paged["output"]

    killed = json.loads((await process.execute({"action": "kill", "process_id": pid}, ctx)).plain_text())
    assert killed["status"] == "killed"
    for closer in reg.closers:
        await closer()


async def test_context_pack_offload_image_decay_l2_l3_and_pins(tmp_path: Path) -> None:
    reg = _TestRegistrar()
    pack = ContextPack(
        artifacts_dir=tmp_path / "artifacts",
        context_window_tokens=2_000,
        soft_clear_ratio=0.60,
        hard_handoff_ratio=0.80,
        offload_threshold_chars=500,
        media_retention_turns=3,
        tail_turns=2,
        extra_slots=["当前设备页面与坐标"],
    )
    pack.register(reg)

    # 1. Test L1 output offloading via after_tool hook
    state = RunState(run_id="run_ctx", system_prompt="sys", turn=1)
    big_res = ToolResult.ok("A" * 2000, call_id="c_big", name="dump")
    offloaded = await reg.hooks.run_after_tool(state, ToolCall("c_big", "dump"), big_res)
    assert offloaded.metadata.get("offloaded") is True
    assert len(offloaded.artifacts) == 1
    assert Path(offloaded.artifacts[0].path).read_text(encoding="utf-8") == "A" * 2000

    # 2. Test L1 multimodal image decay (only last 3 turns retain raw ImagePart)
    img_pack = ContextPack(context_window_tokens=20_000, media_retention_turns=3)
    state2 = RunState(run_id="run_img", system_prompt="sys", turn=10)
    for t in range(1, 11):
        state2.messages.append(
            Message.tool(
                ToolResult(
                    call_id=f"shot_{t}",
                    name="screenshot",
                    parts=(TextPart(f"screen {t}"), ImagePart(path=f"shot_{t}.png", summary=f"page {t}")),
                ),
                turn=t,
            )
        )
    ctx_out = await img_pack.assembler.build(state2, [])
    retained_images = [
        p.path for m in ctx_out.messages for p in m.parts if isinstance(p, ImagePart)
    ]
    assert retained_images == ["shot_7.png", "shot_8.png", "shot_9.png", "shot_10.png"]
    assert ctx_out.manifest["decayed_images"] == 6

    # 3. Test L2 observation clearing never mutates assistant tool_calls
    state3 = RunState(run_id="run_l2", system_prompt="sys", turn=6, last_input_tokens=1_350)
    state3.messages = [
        Message.user("fix bug", turn=1),
        Message.assistant("calling read", tool_calls=(ToolCall("tc1", "read", {"path": "main.py", "content": "keep_me"}),), turn=1),
        Message.tool(ToolResult.ok("X" * 1_500, call_id="tc1", name="read"), turn=1),
        Message.assistant("ok", turn=5),
    ]
    ctx_l2 = await pack.assembler.build(state3, [])
    assert ctx_l2.manifest["l2_cleared"] == 1
    # Assistant tool_calls arguments MUST remain untouched!
    assert state3.messages[1].tool_calls[0].arguments == {"path": "main.py", "content": "keep_me"}
    assert "Cleared observation" in state3.messages[2].plain_text()

    # 4. Test L3 structured anti-amnesia handoff preserves objective, pins, dead ends, extra slots
    state4 = RunState(
        run_id="run_l3",
        system_prompt="sys",
        turn=8,
        last_input_tokens=1_850,
        pinned_facts=["SHA256 salt = 0xdeadbeef"],
    )
    state4.messages = [
        Message.user("Original verbatim objective", turn=1),
        Message.tool(ToolResult.error("bad offset 0x10", call_id="e1", name="trace"), turn=2),
        Message.assistant("working on step 7", turn=7),
        Message.assistant("working on step 8", turn=8),
    ]
    ctx_l3 = await pack.assembler.build(state4, [])
    assert ctx_l3.manifest["l3_folded"] is True
    handoff_text = ctx_l3.messages[0].plain_text()
    assert "Original verbatim objective" in handoff_text
    assert "SHA256 salt = 0xdeadbeef" in handoff_text
    assert "bad offset 0x10" in handoff_text
    assert "当前设备页面与坐标" in handoff_text


async def test_policy_and_privacy_pack() -> None:
    reg = _TestRegistrar()
    PolicyPack(
        rules=[PolicyRule(tool_pattern="danger", action="deny", reason="blocked by rule")],
        ask_tools={"pay"},
        known_secrets=("sk-secret-literal-999",),
    ).register(reg)

    @tool(name="danger")
    async def danger() -> str:
        return "boom"

    @tool(name="leak")
    async def leak() -> str:
        return "Bearer tok_abc123 and sk-secret-literal-999 and X9kL2mP8qR4tV7wZ1yB3nC6dF0gH5jK9"

    reg.add_tool(danger)
    reg.add_tool(leak)

    provider = ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("c1", "danger"), ToolCall("c2", "leak"))),
        ProviderResponse(text="done"),
    ])
    engine = RunEngine(provider=provider, tools=reg.tools, store=InMemoryStore(), hooks=reg.hooks)
    state = RunState(messages=[Message.user("go")])
    res = await engine.run(state)
    assert res.status == RunStatus.COMPLETED
    tool_msgs = [m for m in state.messages if m.role == "tool"]
    assert "Denied: blocked by rule" in tool_msgs[0].plain_text()
    assert "tok_abc123" not in tool_msgs[1].plain_text()
    assert "sk-secret-literal-999" not in tool_msgs[1].plain_text()
    assert "X9kL2mP8qR4tV7wZ1yB3nC6dF0gH5jK9" not in tool_msgs[1].plain_text()


async def test_skills_and_mcp_and_subagents_and_git_and_guardrails(tmp_path: Path) -> None:
    # 1. SkillsPack
    skill_dir = tmp_path / "my_skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("---\nname: demo_skill\ndescription: A demo skill\ntags: [demo]\n---\nFollow step 1.", encoding="utf-8")
    sreg = _TestRegistrar()
    SkillsPack([tmp_path], run_budget_chars=500).register(sreg)
    state = RunState()
    ctx = ToolContext(run_id=state.run_id, turn=1, call_id="sk1", cancel=__import__("nanotask.core").core.CancellationToken(), state=state)
    search_res = await sreg.tools.get("search_skills").execute({"query": "demo"}, ctx)  # type: ignore[union-attr]
    assert "demo_skill" in search_res.plain_text()
    load_res = await sreg.tools.get("load_skill").execute({"name": "demo_skill"}, ctx)  # type: ignore[union-attr]
    assert "Follow step 1." in load_res.plain_text()
    assert load_res.metadata.get("sha256")

    # 2. MCPPack (lazy discover before call + isolated health)
    class _MockMCPClient:
        async def connect(self, spec: MCPServerSpec, *, resolved_env: Mapping[str, str], resolved_headers: Mapping[str, str]) -> None:
            return None

        async def list_tools(self) -> list[dict[str, Any]]:
            return [{"name": "ping", "description": "ping remote", "inputSchema": {"type": "object"}}]

        async def call_tool(self, name: str, arguments: Mapping[str, Any], *, timeout: float) -> str:
            return f"pong:{arguments.get('v')}"

        async def close(self) -> None:
            return None

    gw = MCPGateway({"demo": MCPServerSpec(name="demo", command="mock")}, client_factory=_MockMCPClient)
    await gw.start()
    assert gw.health["demo"].state == "online"
    mreg = _TestRegistrar()
    MCPPack(gw).register(mreg)
    # Fail-closed before discover
    bad_call = await mreg.tools.get("call_dynamic_tool").execute({"tool_name": "mcp_demo_ping", "arguments": {"v": 1}}, ctx)  # type: ignore[union-attr]
    assert bad_call.is_error
    await mreg.tools.get("discover_dynamic_tools").execute({"query": "ping"}, ctx)  # type: ignore[union-attr]
    good_call = await mreg.tools.get("call_dynamic_tool").execute({"tool_name": "mcp_demo_ping", "arguments": {"v": 7}}, ctx)  # type: ignore[union-attr]
    assert good_call.plain_text() == "pong:7"

    # 3. SubagentPack depth enforcement
    async def mock_child(req: ChildRunRequest) -> RunResult:
        return RunResult(run_id=req.child_run_id, status=RunStatus.COMPLETED, outcome=RunOutcome.SUCCESS, final_text=f"child:{req.role.name}", error=None, turns=1, usage=__import__("nanotask.core").core.TokenUsage())

    sub_reg = _TestRegistrar()
    SubagentPack(mock_child, max_depth=1).register(sub_reg)
    sub_ok = await sub_reg.tools.get("spawn_subagent").execute({"prompt": "inspect", "role": "explore"}, ctx)  # type: ignore[union-attr]
    assert "child:explore" in sub_ok.plain_text()
    state.pack_data["subagent_depth"] = 1
    sub_denied = await sub_reg.tools.get("spawn_subagent").execute({"prompt": "deep", "role": "explore"}, ctx)  # type: ignore[union-attr]
    assert sub_denied.is_error and "depth limit" in sub_denied.plain_text()

    # 4. GitIsoPack (read-only inspection of a real git repo)
    repo = tmp_path / "repo"
    repo.mkdir()
    lt = LocalTarget(repo)
    await lt.exec_command(["git", "init"])
    await lt.exec_command(["git", "config", "user.email", "test@example.com"])
    await lt.exec_command(["git", "config", "user.name", "Test"])
    (repo / "f.txt").write_text("v1\n", encoding="utf-8")
    await lt.exec_command(["git", "add", "f.txt"])
    await lt.exec_command(["git", "commit", "-m", "init"])

    greg = _TestRegistrar()
    GitIsoPack(lt, non_git_backup_dir=tmp_path / "backups").register(greg)
    (repo / "f.txt").write_text("v2\n", encoding="utf-8")
    diff_res = await greg.tools.get("git_diff").execute({}, ctx)  # type: ignore[union-attr]
    assert "-v1" in diff_res.plain_text() and "+v2" in diff_res.plain_text()
    assert set(greg.tools.names()) == {"git_status", "git_diff"}
    assert (repo / "f.txt").read_text(encoding="utf-8") == "v2\n"

    # 5. GuardrailPack anti-thrash triggers NEED_HUMAN after repeating identical call
    g_reg = _TestRegistrar()
    GuardrailPack(max_repeat_actions=3).register(g_reg)
    g_reg.add_tool(tool(lambda x: f"same:{x}", name="poke"))
    thrash_provider = ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("t1", "poke", {"x": 1}),)),
        ProviderResponse(tool_calls=(ToolCall("t2", "poke", {"x": 1}),)),
        ProviderResponse(tool_calls=(ToolCall("t3", "poke", {"x": 1}),)),
        ProviderResponse(tool_calls=(ToolCall("t4", "poke", {"x": 1}),)),
    ])
    g_engine = RunEngine(provider=thrash_provider, tools=g_reg.tools, store=InMemoryStore(), hooks=g_reg.hooks)
    g_res = await g_engine.run(RunState(messages=[Message.user("keep poking")]))
    assert g_res.status == RunStatus.NEED_HUMAN
    assert g_res.outcome == RunOutcome.NEED_HUMAN
