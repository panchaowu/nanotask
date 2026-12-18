"""Hierarchical cooperative cancellation token for runs and child subagents."""

from __future__ import annotations

import asyncio


class RunCancelledError(Exception):
    """Raised when an active run or tool call observes cancellation."""

    def __init__(self, reason: str = "cancelled") -> None:
        super().__init__(reason)
        self.reason = reason


class CancellationToken:
    """Thread-safe / asyncio-friendly cancellation signal with parent -> child propagation."""

    def __init__(self, parent: CancellationToken | None = None) -> None:
        self._event = asyncio.Event()
        self._reason: str = ""
        self._children: list[CancellationToken] = []
        if parent is not None:
            parent._register_child(self)

    def _register_child(self, child: CancellationToken) -> None:
        if self._event.is_set():
            child.cancel(self._reason)
            return
        self._children.append(child)

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    def cancel(self, reason: str = "cancelled") -> None:
        if self._event.is_set():
            return
        self._reason = reason
        self._event.set()
        for child in self._children:
            child.cancel(reason)

    def child(self) -> CancellationToken:
        return CancellationToken(parent=self)

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise RunCancelledError(self._reason or "cancelled")

    async def wait(self) -> str:
        await self._event.wait()
        return self._reason
