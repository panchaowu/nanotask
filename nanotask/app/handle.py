"""RunHandle: live human-in-the-loop handle supporting steer, pause/resume, approval, cancel, and fork."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncIterator, Callable

from nanotask.core import (
    CancellationToken,
    EventBus,
    Message,
    RunEngine,
    RunEvent,
    RunResult,
    RunState,
    RunStatus,
    TextPart,
    ToolResult,
    new_id,
)


class RunHandle:
    """Interactive control handle returned by Harness.start()."""

    def __init__(
        self,
        *,
        engine: RunEngine,
        state: RunState,
        cancel_token: CancellationToken,
        event_bus: EventBus,
        task: asyncio.Future[RunResult],
        on_resume_factory: Callable[[RunState, set[str] | None], asyncio.Task[RunResult]] | None = None,
    ) -> None:
        self._engine = engine
        self.state = state
        self._cancel = cancel_token
        self._event_bus = event_bus
        self._task = task
        self._on_resume_factory = on_resume_factory
        self._before_restart: Callable[[], None] | None = None
        self._after_restart: Callable[[], None] | None = None

    @property
    def run_id(self) -> str:
        return self.state.run_id

    @property
    def engine(self) -> RunEngine:
        return self._engine

    @property
    def status(self) -> RunStatus:
        return self.state.status

    @property
    def done(self) -> bool:
        return self._task.done()

    def steer(self, text: str) -> None:
        """Inject live guidance before the next model turn without restarting the run."""
        self.state.enqueue_steer(text)

    def cancel(self, reason: str = "cancelled by caller") -> None:
        self._cancel.cancel(reason)

    async def wait(self) -> RunResult:
        return await self._task

    def add_done_callback(self, callback: Callable[[asyncio.Future[RunResult]], None]) -> None:
        self._task.add_done_callback(callback)

    def bind_restart(self, before: Callable[[], None], after: Callable[[], None]) -> None:
        """Install supervisor lifecycle callbacks for each in-place restart."""
        self._before_restart, self._after_restart = before, after

    def events(self) -> AsyncIterator[RunEvent]:
        return self._event_bus.subscribe(run_id=self.run_id)

    def approve_and_resume(self, call_id: str | None = None) -> RunHandle:
        """Approve the pending tool call and resume execution from the saved checkpoint."""
        pending = self.state.pending_approval
        target_id = call_id or (pending.tool_call.id if pending is not None else "")
        if pending is None or target_id != pending.tool_call.id:
            raise RuntimeError("no matching pending tool approval")
        self._prepare_restart(RunStatus.WAITING_APPROVAL)
        self.state.resume_generation += 1
        return self._restart(approved_call_ids={target_id})

    def reject_and_resume(self, reason: str = "rejected by user") -> RunHandle:
        """Reject the pending tool call (feeding denial back to model) and resume execution."""
        pending = self.state.pending_approval
        if pending is None:
            raise RuntimeError("no pending tool approval to reject")
        self._prepare_restart(RunStatus.WAITING_APPROVAL)
        rejected_call = pending.tool_call
        self.state.pending_approval = None
        if self.state.pending_tool_calls and self.state.pending_tool_calls[0].id == rejected_call.id:
            self.state.pending_tool_calls.pop(0)
        self.state.messages.append(
            Message.tool(
                ToolResult.error(f"Approval rejected: {reason}", call_id=rejected_call.id, name=rejected_call.name),
                turn=self.state.turn,
            )
        )
        self.state.resume_generation += 1
        return self._restart(approved_call_ids=None)

    def provide_human_input_and_resume(self, text: str) -> RunHandle:
        """Resume a NEED_HUMAN paused run after the user resolves an external blocker (e.g. captcha)."""
        self._prepare_restart(RunStatus.NEED_HUMAN)
        self.state.messages.append(
            Message(role="user", parts=(TextPart(text),), turn=self.state.turn, metadata={"human_input": True})
        )
        self.state.resume_generation += 1
        return self._restart(approved_call_ids=None)

    def fork_state(self, *, at_turn: int | None = None) -> RunState:
        """Create an isolated forked RunState at `at_turn` (or current turn) to explore another path."""
        cutoff = self.state.turn if at_turn is None else at_turn
        kept_msgs = [copy.deepcopy(m) for m in self.state.messages if m.turn <= cutoff]
        return RunState(
            run_id=new_id("run"),
            thread_id=self.state.thread_id,
            parent_run_id=self.state.run_id,
            system_prompt=self.state.system_prompt,
            turn=cutoff,
            messages=kept_msgs,
            pinned_facts=list(self.state.pinned_facts),
            deps=dict(self.state.deps),
        )

    def _prepare_restart(self, status: RunStatus) -> None:
        if not self.done or self.status != status:
            raise RuntimeError(f"run is not paused in {status.value} status")
        if self._before_restart is not None:
            self._before_restart()

    def _restart(self, *, approved_call_ids: set[str] | None) -> RunHandle:
        if self._on_resume_factory is not None:
            self._task = self._on_resume_factory(self.state, approved_call_ids)
        else:
            self._cancel = CancellationToken()
            self._task = asyncio.create_task(
                self._engine.run(
                    self.state,
                    cancel=self._cancel,
                    approved_call_ids=approved_call_ids,
                )
            )
        if self._after_restart is not None:
            self._after_restart()
        return self
