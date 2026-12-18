"""Pack protocol: standardized composable capability unit."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol

from nanotask.core.hooks import Hook
from nanotask.core.protocols import ContextAssembler, ExitVerifier
from nanotask.core.tools import Tool

CloseCallback = Callable[[], Awaitable[None] | None]


class PackRegistrar(Protocol):
    def add_tool(self, tool: Tool) -> None: ...

    def add_hook(self, hook: Hook) -> None: ...

    def add_verifier(self, verifier: ExitVerifier) -> None: ...

    def set_context_assembler(self, assembler: ContextAssembler) -> None: ...

    def on_close(self, callback: CloseCallback) -> None: ...


class Pack(Protocol):
    name: str
    version: str
    dependencies: tuple[str, ...]

    def register(self, registrar: PackRegistrar) -> None: ...
