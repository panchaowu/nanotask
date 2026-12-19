"""Built-in clean presets: minimal() (Freehand-style) and coding()."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from nanotask.app.builder import Harness, HarnessBuilder
from nanotask.app.handle import RunHandle
from nanotask.app.rules import discover_workspace_rules, discover_workspace_skill_dirs
from nanotask.core import ExecutionTarget, Provider, RunBudget, RunEvent, RunResult, Store
from nanotask.packs import (
    BackgroundProcessManager,
    ChildRunRequest,
    ContextPack,
    FsPack,
    GitIsoPack,
    GuardrailPack,
    HostDirectory,
    MCPGateway,
    MCPPack,
    PolicyPack,
    PolicyRule,
    ReloadCallback,
    RemoteHostsPack,
    SelfDevManager,
    SelfDevPack,
    ShellPack,
    SkillsPack,
    SubagentPack,
    SubagentRegistry,
)
from nanotask.packs.shell import ExecRecorder
from nanotask.packs.web import WebPack
from nanotask.platform import LocalTarget, SSHTarget, local_shell_info, resolve_app_paths
from nanotask.storage import InMemoryStore


def minimal_harness(
    workspace: str | Path,
    *,
    provider: Provider,
    target: ExecutionTarget | None = None,
    store: Store | None = None,
    budget: RunBudget | None = None,
) -> Harness:
    """Bitter-Lesson minimal preset: one shell pack, self-managed context, and meter."""
    paths = resolve_app_paths()
    exec_target = target or LocalTarget(workspace, extra_read_roots=(paths.artifacts_dir,))
    builder = (
        HarnessBuilder(target=exec_target)
        .with_provider(provider)
        .with_system_prompt(
            f"You are an autonomous agent working in workspace: {exec_target.workspace}. "
            "Use your tools directly to inspect, build, and verify results."
        )
        .with_pack(ShellPack(exec_target))
        .with_pack(ContextPack(artifacts_dir=paths.artifacts_dir, allow_self_manage=True))
        .with_pack(PolicyPack(default_action="allow", redact_secrets=True))
    )
    if store is not None:
        builder.with_store(store)
    if budget is not None:
        builder.with_budget(budget)
    return builder.build()


def _build_coding_system_prompt(
    exec_target: ExecutionTarget,
    *,
    read_only: bool,
    host_directory: HostDirectory | None,
    custom_system_prompt: str,
    preloaded_skill_bodies: Sequence[tuple[str, str]],
) -> str:
    mode_note = (
        " You are in READ-ONLY mode: inspect, analyze, and plan only; do not attempt mutations."
        if read_only
        else ""
    )
    sys_parts = [
        f"You are a software engineering and research agent. Your default workspace is '{exec_target.name}' "
        f"at '{exec_target.workspace}'. Read before editing, prefer surgical patches, and verify changes.{mode_note}\n"
        "For multi-step or open-ended exploration tasks, maintain the Living Mission Board via `mission_update`: "
        "record dynamic phases (updating/re-planning whenever new discoveries change direction), log verified discoveries "
        "with evidence and ruled-out dead ends, and set `fold_completed_phase=True` when completing a phase to keep "
        "context crisp (archived logs remain searchable via `search_run_archive`)."
    ]
    if host_directory is not None:
        host_lines = []
        for item in host_directory.list_hosts_info():
            status = "connected" if item.get("connected") else "idle"
            os_tag = f" ({item['os_info']})" if item.get("os_info") else ""
            host_lines.append(
                f"- {item['id']} -> {item.get('host', 'localhost')} | workspace={item.get('workspace', '.')} | {status}{os_tag}"
            )
        sys_parts.append(
            "[Multi-Device Collaboration]\n"
            "This session is NOT restricted to a single device. You can inspect, connect, edit, run commands, "
            "and transfer files across ALL configured local & SSH devices within the same conversation using "
            "`host_list`, `host_connect`, and `host_transfer`, and the `host` argument on file tools and `exec` "
            "(accepting short names like 'mac', 'ios', 'android', 'local').\n"
            f"Configured devices:\n{chr(10).join(host_lines)}"
        )
    if isinstance(exec_target, LocalTarget):
        sh_info = local_shell_info()
        sys_parts.append(
            f"[Local Execution Environment]\n"
            f"OS: {sh_info['os']} | `exec` shell: {sh_info['shell']} "
            f"(use {sh_info['shell']} syntax, NOT PowerShell cmdlets when shell is cmd.exe) | "
            f"Active Python: {sh_info['python']}"
        )
        for rule_label, rule_body in discover_workspace_rules(exec_target.workspace):
            sys_parts.append(f"[Workspace Rule: {rule_label}]\n{rule_body}")
    if custom_system_prompt.strip():
        sys_parts.append(f"[User Global Instructions]\n{custom_system_prompt.strip()}")
    for skill_name, skill_body in preloaded_skill_bodies:
        sys_parts.append(f"[Preloaded Skill: {skill_name}]\n{skill_body}")
    return "\n\n".join(sys_parts)


def _clone_provider_for_model(provider: Provider, requested_model: str) -> tuple[Provider, bool]:
    """Return (provider_to_use, owns_provider) honoring optional subagent model override."""
    target = requested_model.strip()
    if not target:
        return provider, False
    with_model_fn = getattr(provider, "with_model", None)
    if callable(with_model_fn):
        cloned: Any = with_model_fn(target)
        return cloned, cloned is not provider
    return provider, False


def _make_subagent_pack(
    *,
    exec_target: ExecutionTarget,
    provider: Provider,
    store: Store,
    budget: RunBudget | None,
    context_window: int,
    mcp_gateway: MCPGateway | None,
    skill_paths: Sequence[str | Path],
    preloaded_skill_bodies: Sequence[tuple[str, str]],
    custom_system_prompt: str,
    exec_policy: str,
    ask_tools: Iterable[str],
    deny_tools: Iterable[str],
    redact_secrets: bool,
    media_retention_turns: int,
    process_manager: BackgroundProcessManager | None,
    host_directory: HostDirectory | None,
    exec_recorder: ExecRecorder | None,
    subagent_registry: SubagentRegistry | None,
    child_event_listener: Callable[[RunEvent], Awaitable[None] | None] | None,
    on_child_started: Callable[[RunHandle, ChildRunRequest, str, str], None] | None,
) -> SubagentPack:
    async def _spawn_child(req: ChildRunRequest) -> RunResult:
        parent_cap = budget.max_turns if budget is not None else 0
        child_max_turns = parent_cap if 0 < parent_cap < 20 else 20
        child_budget = RunBudget(
            max_turns=child_max_turns,
            context_window_tokens=context_window,
        )
        child_host_id = exec_target.name
        child_target = exec_target
        if req.host and host_directory is not None:
            child_host_id = host_directory.resolve_host_id(req.host)
            child_target = host_directory.get_target(child_host_id)

        child_provider, owns_provider = _clone_provider_for_model(provider, req.model)
        child_model_name = str(getattr(child_provider, "model", "") or req.model)
        child = coding_harness(
            child_target.workspace,
            provider=child_provider,
            target=child_target,
            store=store,
            budget=child_budget,
            read_only=not req.role.can_write,
            enable_subagents=False,
            mcp_gateway=mcp_gateway,
            skill_paths=skill_paths,
            preloaded_skill_bodies=preloaded_skill_bodies,
            custom_system_prompt=custom_system_prompt,
            exec_policy=exec_policy,
            ask_tools=ask_tools,
            deny_tools=deny_tools,
            redact_secrets=redact_secrets,
            media_retention_turns=media_retention_turns,
            process_manager=process_manager,
            host_directory=host_directory,
            exec_recorder=exec_recorder,
            child_event_listener=child_event_listener,
            on_child_started=on_child_started,
        )
        if child_event_listener is not None:
            child.event_bus.add_listener(child_event_listener)
        handle = child.start(
            f"[Role: {req.role.name} | Scope: {req.scope}]\n{req.prompt}",
            run_id=req.child_run_id,
            thread_id=req.thread_id or None,
            cancel=req.cancel,
            metadata={
                "host_id": child_host_id, "workspace": child_target.workspace, "role": req.role.name,
                "background": req.background, "read_only": not req.role.can_write,
            },
        )
        handle.state.parent_run_id = req.parent_run_id
        handle.state.pack_data["subagent_depth"] = req.depth
        handle.state.pack_data["root_run_id"] = req.root_run_id
        if on_child_started is not None:
            on_child_started(handle, req, child_host_id, child_model_name)
        try:
            return await handle.wait()
        finally:
            if owns_provider:
                close_fn = getattr(child_provider, "close", None)
                if callable(close_fn):
                    await close_fn()

    return SubagentPack(
        _spawn_child,
        max_depth=2,
        max_concurrency=3,
        registry=subagent_registry,
    )


def _has_git_context(target: ExecutionTarget) -> bool:
    if isinstance(target, SSHTarget):
        return True
    if not isinstance(target, LocalTarget):
        return False
    root = Path(target.workspace).resolve()
    return any((parent / ".git").exists() for parent in (root, *root.parents))


def _host_resolver(directory: HostDirectory) -> Callable[[str], ExecutionTarget]:
    def resolve(host: str) -> ExecutionTarget:
        return directory.get_target(directory.resolve_host_id(host))

    return resolve


def coding_harness(
    workspace: str | Path,
    *,
    provider: Provider,
    target: ExecutionTarget | None = None,
    store: Store | None = None,
    budget: RunBudget | None = None,
    read_only: bool = False,
    enable_subagents: bool = True,
    mcp_gateway: MCPGateway | None = None,
    skill_paths: Sequence[str | Path] = (),
    preloaded_skill_bodies: Sequence[tuple[str, str]] = (),
    custom_system_prompt: str = "",
    exec_policy: str = "allow",
    ask_tools: Iterable[str] = (),
    deny_tools: Iterable[str] = (),
    redact_secrets: bool = True,
    media_retention_turns: int = 3,
    process_manager: BackgroundProcessManager | None = None,
    host_directory: HostDirectory | None = None,
    exec_recorder: ExecRecorder | None = None,
    subagent_registry: SubagentRegistry | None = None,
    child_event_listener: Callable[[RunEvent], Awaitable[None] | None] | None = None,
    on_child_started: Callable[[RunHandle, ChildRunRequest, str, str], None] | None = None,
    selfdev_manager: SelfDevManager | None = None,
    self_dev_enabled: bool = False,
    on_selfdev_reload: ReloadCallback | None = None,
) -> Harness:
    """Full-featured engineering harness: Fs + Shell + Git + Hosts + Context + Policy + Skills + MCP + Subagents + Guardrails."""
    # The trace tool and child harnesses must read from the same store the engine writes to.
    if store is None:
        store = InMemoryStore()
    paths = resolve_app_paths()
    exec_target = target or LocalTarget(workspace, extra_read_roots=(paths.artifacts_dir,))
    system_prompt = _build_coding_system_prompt(
        exec_target,
        read_only=read_only,
        host_directory=host_directory,
        custom_system_prompt=custom_system_prompt,
        preloaded_skill_bodies=preloaded_skill_bodies,
    )

    rules: list[PolicyRule] = []
    if exec_policy in {"ask", "deny"}:
        for pat in ("exec", "process"):
            rules.append(
                PolicyRule(
                    tool_pattern=pat,
                    action="ask" if exec_policy == "ask" else "deny",
                    risk="high",
                    reason=f"Shell execution policy is set to '{exec_policy}'",
                )
            )

    target_resolver = _host_resolver(host_directory) if host_directory is not None else None
    shell_pack = ShellPack(
        exec_target,
        logs_dir=paths.logs_dir if isinstance(exec_target, LocalTarget) and process_manager is None else None,
        target_resolver=target_resolver,
        exec_recorder=exec_recorder,
    )
    if process_manager is not None and isinstance(exec_target, LocalTarget):
        shell_pack.bg = process_manager

    context_window = budget.context_window_tokens if budget is not None else 128_000
    builder = (
        HarnessBuilder(target=exec_target)
        .with_provider(provider)
        .with_store(store)
        .with_system_prompt(system_prompt)
        .with_pack(FsPack(exec_target, read_only=read_only, target_resolver=target_resolver))
        .with_pack(WebPack())
        .with_pack(
            ContextPack(
                artifacts_dir=paths.artifacts_dir,
                context_window_tokens=context_window,
                media_retention_turns=media_retention_turns,
                compaction_provider=provider,
            )
        )
        .with_pack(
            PolicyPack(
                rules=rules,
                ask_tools=ask_tools,
                deny_tools=deny_tools,
                default_action="allow",
                redact_secrets=redact_secrets,
            )
        )
        .with_pack(GuardrailPack())
    )
    if _has_git_context(exec_target):
        builder.with_pack(GitIsoPack(exec_target))
    if not read_only:
        builder.with_pack(shell_pack)
    builder.with_pack(
        SelfDevPack(
            exec_target,
            read_only=read_only,
            store=store,
            manager=selfdev_manager,
            self_dev_enabled=self_dev_enabled,
            on_reload=on_selfdev_reload,
        )
    )
    if host_directory is not None:
        builder.with_pack(RemoteHostsPack(host_directory, read_only=read_only))
    merged_skill_paths = list(skill_paths)
    if isinstance(exec_target, LocalTarget):
        for local_sd in discover_workspace_skill_dirs(exec_target.workspace):
            if str(local_sd) not in {str(p) for p in merged_skill_paths}:
                merged_skill_paths.append(local_sd)
    if merged_skill_paths:
        builder.with_pack(SkillsPack(paths=merged_skill_paths))
    if mcp_gateway is not None:
        builder.with_pack(MCPPack(mcp_gateway))

    if enable_subagents and not read_only:
        builder.with_pack(
            _make_subagent_pack(
                exec_target=exec_target,
                provider=provider,
                store=store,
                budget=budget,
                context_window=context_window,
                mcp_gateway=mcp_gateway,
                skill_paths=skill_paths,
                preloaded_skill_bodies=preloaded_skill_bodies,
                custom_system_prompt=custom_system_prompt,
                exec_policy=exec_policy,
                ask_tools=ask_tools,
                deny_tools=deny_tools,
                redact_secrets=redact_secrets,
                media_retention_turns=media_retention_turns,
                process_manager=process_manager,
                host_directory=host_directory,
                exec_recorder=exec_recorder,
                subagent_registry=subagent_registry,
                child_event_listener=child_event_listener,
                on_child_started=on_child_started,
            )
        )
    if budget is not None:
        builder.with_budget(budget)
    return builder.build()
