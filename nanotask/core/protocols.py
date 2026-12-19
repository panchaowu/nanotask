"""Core extension protocols: Provider, Store, ContextAssembler, ExitVerifier, ExecutionTarget."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from nanotask.core.cancellation import CancellationToken
from nanotask.core.events import EventKind, RunEvent
from nanotask.core.types import (
    Checkpoint,
    Message,
    PromptContext,
    ProviderResponse,
    RunState,
    ToolSpec,
    VerifyResult,
)

DeltaCallback = Callable[[str], Awaitable[None] | None]


class Provider(Protocol):
    model: str

    async def complete(
        self,
        system_prompt: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        *,
        ephemeral_tail: Sequence[str] = (),
        cache_key: str | None = None,
        on_delta: DeltaCallback | None = None,
        cancel: CancellationToken | None = None,
    ) -> ProviderResponse: ...

    async def close(self) -> None: ...


class Store(Protocol):
    async def append_event(
        self, run_id: str, kind: EventKind, payload: dict[str, Any]
    ) -> RunEvent: ...

    async def list_events(self, run_id: str, *, after_seq: int = 0) -> list[RunEvent]: ...

    async def save_checkpoint(self, checkpoint: Checkpoint) -> None: ...

    async def load_latest_checkpoint(self, run_id: str) -> Checkpoint | None: ...

    async def save_run_summary(self, state: RunState) -> None: ...

    async def get_pack_state(
        self, scope_type: str, scope_id: str, pack_name: str, key: str
    ) -> tuple[int, dict[str, Any]] | None: ...

    async def set_pack_state(
        self,
        scope_type: str,
        scope_id: str,
        pack_name: str,
        key: str,
        value: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> int: ...


class ContextAssembler(Protocol):
    async def build(self, state: RunState, tool_specs: Sequence[ToolSpec]) -> PromptContext: ...


class ExitVerifier(Protocol):
    name: str

    async def verify(self, state: RunState) -> VerifyResult: ...


@dataclass(frozen=True, slots=True)
class FileStat:
    path: str
    exists: bool
    is_dir: bool
    is_file: bool
    size: int = 0


@dataclass(frozen=True, slots=True)
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    duration_seconds: float = 0.0


class ExecutionTarget(Protocol):
    """Unified execution surface implemented by LocalTarget and Agentless SSHTarget."""

    name: str
    workspace: str

    async def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes: ...

    async def validate_write_path(self, path: str) -> str:
        """Validate a prospective write without modifying disk; return its canonical path."""
        ...

    async def write_bytes(self, path: str, data: bytes) -> None: ...

    async def delete_path(self, path: str) -> None: ...

    async def move_path(self, src: str, dst: str) -> None: ...

    async def stat(self, path: str) -> FileStat: ...

    async def list_dir(self, path: str = ".") -> list[FileStat]: ...

    async def glob(self, pattern: str, *, root: str = ".") -> list[str]: ...

    async def exec_command(
        self,
        command: str | Sequence[str],
        *,
        cwd: str = ".",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
        cancel: CancellationToken | None = None,
    ) -> CommandResult: ...

    async def close(self) -> None: ...
