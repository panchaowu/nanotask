"""HarnessBuilder & Harness: the primary SDK-first composition API for external secondary dev."""

from __future__ import annotations

import asyncio
import copy
import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from nanotask.app.handle import RunHandle
from nanotask.app.profile import BootstrapCallback, BootstrapResult, HarnessProfile
from nanotask.app.recovery import load_recovery_state
from nanotask.core import (
    CancellationToken,
    ContentPart,
    ContextAssembler,
    EventBus,
    ExecutionTarget,
    ExitVerifier,
    Hook,
    HookPipeline,
    Message,
    Pack,
    Provider,
    RunBudget,
    RunEngine,
    RunResult,
    RunState,
    RunStatus,
    Store,
    Tool,
    ToolRegistry,
    new_id,
)
from nanotask.storage import InMemoryStore

CloseHook = Callable[[], Awaitable[None] | None]


class _BuilderRegistrar:
    def __init__(self, builder: HarnessBuilder) -> None:
        self._b = builder

    def add_tool(self, tool: Tool) -> None:
        self._b.with_tool(tool)

    def add_hook(self, hook: Hook) -> None:
        self._b.with_hook(hook)

    def add_verifier(self, verifier: ExitVerifier) -> None:
        self._b.with_verifier(verifier)

    def set_context_assembler(self, assembler: ContextAssembler) -> None:
        self._b.with_context_assembler(assembler)

    def on_close(self, callback: CloseHook) -> None:
        self._b._closers.append(callback)


class Harness:
    """Runnable agent harness assembled from a Provider, Packs, Profile, Tools, Hooks, and Verifiers."""

    def __init__(
        self,
        *,
        engine: RunEngine,
        event_bus: EventBus,
        store: Store,
        system_prompt: str,
        deps: Mapping[str, Any],
        bootstrap: BootstrapCallback | None = None,
        closers: Sequence[CloseHook] = (),
        profile_name: str = "default",
        target: ExecutionTarget | None = None,
    ) -> None:
        self.engine = engine
        self.event_bus = event_bus
        self.store = store
        self.system_prompt = system_prompt
        self.deps = dict(deps)
        self.bootstrap = bootstrap
        self._closers = list(closers)
        self.profile_name = profile_name
        self.target = target
        self._handles: dict[str, RunHandle] = {}
        self._loading_runs: set[str] = set()

    def start(
        self,
        prompt: str,
        *,
        parts: tuple[ContentPart, ...] = (),
        user_metadata: Mapping[str, Any] | None = None,
        mission: Mapping[str, Any] | None = None,
        pinned_facts: Sequence[str] = (),
        metadata: Mapping[str, Any] | None = None,
        prior_messages: Sequence[Message] = (),
        thread_id: str | None = None,
        run_id: str | None = None,
        deps: Mapping[str, Any] | None = None,
        cancel: CancellationToken | None = None,
    ) -> RunHandle:
        merged_deps = {**self.deps, **(dict(deps) if deps else {})}
        user_msg = Message.user(prompt, parts=parts, turn=0, pinned=True)
        if user_metadata:
            user_msg = Message(
                role="user",
                parts=user_msg.parts,
                id=user_msg.id,
                turn=0,
                pinned=True,
                metadata=dict(user_metadata),
            )
        initial_msgs = [*prior_messages, user_msg]
        state = RunState(
            run_id=run_id or new_id("run"),
            thread_id=thread_id or new_id("thread"),
            system_prompt=self.system_prompt,
            messages=initial_msgs,
            deps=merged_deps,
            pinned_facts=list(dict.fromkeys(pinned_facts)),
            pack_data={"mission": copy.deepcopy(dict(mission))} if mission is not None else {},
            metadata=copy.deepcopy(dict(metadata or {})),
        )
        if state.run_id in self._handles or state.run_id in self._loading_runs:
            raise ValueError(f"run {state.run_id!r} already exists in this harness")
        return self._launch(state, cancel, bootstrap=True, check_existing=run_id is not None)

    async def resume(
        self,
        run_id: str,
        *,
        prompt: str = "",
        deps: Mapping[str, Any] | None = None,
        cancel: CancellationToken | None = None,
    ) -> RunHandle:
        """Restore a safe boundary; the caller must own this run across harnesses/processes.

        Bootstrap does not rerun. Human and approval pauses must be resolved explicitly.
        """
        prior = self._handles.get(run_id)
        if run_id in self._loading_runs or (prior is not None and (
            not prior.done or prior.status in {RunStatus.WAITING_APPROVAL, RunStatus.NEED_HUMAN}
        )):
            raise RuntimeError(f"run {run_id!r} is already managed by this harness")
        self._loading_runs.add(run_id)
        try:
            state = await load_recovery_state(self.store, run_id)
            state.deps = {**self.deps, **dict(deps or {})}
            state.enqueue_steer(prompt)
            return self._launch(state, cancel)
        finally:
            self._loading_runs.remove(run_id)

    resume_from_checkpoint = resume

    def _launch(
        self,
        state: RunState,
        cancel: CancellationToken | None,
        *,
        bootstrap: bool = False,
        check_existing: bool = False,
    ) -> RunHandle:
        token = cancel or CancellationToken()

        async def _drive() -> RunResult:
            if check_existing and await self.store.list_events(state.run_id):
                raise ValueError(f"run {state.run_id!r} already exists; use resume instead")
            if bootstrap:
                await self._run_bootstrap(state)
            return await self.engine.run(state, cancel=token)

        task: asyncio.Future[RunResult]
        if state.status in {RunStatus.WAITING_APPROVAL, RunStatus.NEED_HUMAN}:
            task = asyncio.get_running_loop().create_future()
            task.set_result(self.engine.result_for_state(state))
        else:
            if not bootstrap:
                state.resume_generation += 1
            task = asyncio.create_task(_drive())
        handle = RunHandle(
            engine=self.engine,
            state=state,
            cancel_token=token,
            event_bus=self.event_bus,
            task=task,
        )
        self._handles[state.run_id] = handle
        return handle

    async def run(
        self,
        prompt: str,
        *,
        parts: tuple[ContentPart, ...] = (),
        mission: Mapping[str, Any] | None = None,
        pinned_facts: Sequence[str] = (),
        metadata: Mapping[str, Any] | None = None,
        thread_id: str | None = None,
        run_id: str | None = None,
        deps: Mapping[str, Any] | None = None,
        cancel: CancellationToken | None = None,
    ) -> RunResult:
        handle = self.start(
            prompt,
            parts=parts,
            mission=mission,
            pinned_facts=pinned_facts,
            metadata=metadata,
            thread_id=thread_id,
            run_id=run_id,
            deps=deps,
            cancel=cancel,
        )
        return await handle.wait()

    async def _run_bootstrap(self, state: RunState) -> None:
        if self.bootstrap is None:
            return
        raw = self.bootstrap(state)
        result: BootstrapResult = await raw if inspect.isawaitable(raw) else raw
        for fact in result.pinned_facts:
            if fact and fact not in state.pinned_facts:
                state.pinned_facts.append(fact)
        state.artifacts.extend(result.artifacts)
        if result.text or result.parts:
            state.messages.append(
                Message.user(
                    f"[Initial Environment Observations]\n{result.text}".strip(),
                    parts=result.parts,
                    turn=0,
                    pinned=False,
                )
            )

    async def close(self) -> None:
        for closer in self._closers:
            out = closer()
            if inspect.isawaitable(out):
                await out
        if self.target is not None:
            await self.target.close()
        await self.engine.provider.close()
        await self.event_bus.close()


class HarnessBuilder:
    """Fluent composition builder validating pack dependencies and wiring RunEngine cleanly."""

    def __init__(self, *, target: ExecutionTarget | None = None) -> None:
        self._target = target
        self._provider: Provider | None = None
        self._store: Store | None = None
        self._event_bus: EventBus | None = None
        self._budget: RunBudget = RunBudget()
        self._system_prompts: list[str] = []
        self._tools = ToolRegistry()
        self._hooks = HookPipeline()
        self._verifiers: list[ExitVerifier] = []
        self._packs: list[Pack] = []
        self._context_assembler: ContextAssembler | None = None
        self._deps: dict[str, Any] = {}
        self._bootstrap: BootstrapCallback | None = None
        self._profile_name: str = "default"
        self._closers: list[CloseHook] = []

    def with_provider(self, provider: Provider) -> HarnessBuilder:
        self._provider = provider
        return self

    def with_target(self, target: ExecutionTarget) -> HarnessBuilder:
        self._target = target
        return self

    def with_store(self, store: Store) -> HarnessBuilder:
        self._store = store
        return self

    def with_event_bus(self, bus: EventBus) -> HarnessBuilder:
        self._event_bus = bus
        return self

    def with_budget(self, budget: RunBudget) -> HarnessBuilder:
        self._budget = budget
        return self

    def with_system_prompt(self, prompt: str) -> HarnessBuilder:
        if prompt.strip():
            self._system_prompts.append(prompt.strip())
        return self

    def with_deps(self, deps: Mapping[str, Any]) -> HarnessBuilder:
        self._deps.update(deps)
        return self

    def with_context_assembler(self, assembler: ContextAssembler) -> HarnessBuilder:
        self._context_assembler = assembler
        return self

    def with_tool(self, tool: Tool) -> HarnessBuilder:
        self._tools.register(tool)
        return self

    def with_hook(self, hook: Hook) -> HarnessBuilder:
        self._hooks.add(hook)
        return self

    def with_verifier(self, verifier: ExitVerifier) -> HarnessBuilder:
        self._verifiers.append(verifier)
        return self

    def with_pack(self, pack: Pack) -> HarnessBuilder:
        self._packs.append(pack)
        return self

    def with_profile(self, profile: HarnessProfile) -> HarnessBuilder:
        self._profile_name = profile.name
        if profile.system_prompt:
            self.with_system_prompt(profile.system_prompt)
        if profile.on_bootstrap is not None:
            self._bootstrap = profile.on_bootstrap
        for item in profile.tools:
            self.with_tool(item)
        for hook in profile.hooks:
            self.with_hook(hook)
        for verifier in profile.verifiers:
            self.with_verifier(verifier)
        return self

    def build(self) -> Harness:
        if self._provider is None:
            raise ValueError("HarnessBuilder requires a Provider; call .with_provider(...)")

        pack_names = {p.name for p in self._packs}
        for pack in self._packs:
            missing = [dep for dep in pack.dependencies if dep not in pack_names]
            if missing:
                raise ValueError(f"Pack '{pack.name}' missing required dependencies: {missing}")

        registrar = _BuilderRegistrar(self)
        for pack in self._packs:
            pack.register(registrar)

        store = self._store or InMemoryStore()
        bus = self._event_bus or EventBus()
        engine = RunEngine(
            provider=self._provider,
            tools=self._tools,
            store=store,
            hooks=self._hooks,
            event_bus=bus,
            context_assembler=self._context_assembler,
            verifiers=self._verifiers,
            budget=self._budget,
        )
        return Harness(
            engine=engine,
            event_bus=bus,
            store=store,
            system_prompt="\n\n".join(self._system_prompts),
            deps=self._deps,
            bootstrap=self._bootstrap,
            closers=self._closers,
            profile_name=self._profile_name,
            target=self._target,
        )
