"""Offline deterministic ReplayProvider for millisecond regression tests and bug reproduction."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import DeltaCallback
from nanotask.core.types import Message, ProviderResponse, ToolSpec


@dataclass(frozen=True, slots=True)
class RecordedCall:
    system_prompt: str
    messages: tuple[Message, ...]
    tool_names: tuple[str, ...]
    ephemeral_tail: tuple[str, ...]


class ReplayProvider:
    """Deterministic scripted provider that records every prompt sent to the model."""

    def __init__(
        self,
        responses: Sequence[ProviderResponse],
        *,
        model: str = "replay-mock",
        stream_chunk_size: int = 0,
    ) -> None:
        self.model = model
        self._responses = list(responses)
        self._cursor = 0
        self._stream_chunk_size = max(0, stream_chunk_size)
        self.calls: list[RecordedCall] = []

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
    ) -> ProviderResponse:
        if cancel is not None:
            cancel.raise_if_cancelled()
        self.calls.append(
            RecordedCall(
                system_prompt=system_prompt,
                messages=tuple(messages),
                tool_names=tuple(t.name for t in tools),
                ephemeral_tail=tuple(ephemeral_tail),
            )
        )
        if self._cursor >= len(self._responses):
            raise RuntimeError(
                f"ReplayProvider exhausted after {self._cursor} turn(s); no scripted response left"
            )
        response = self._responses[self._cursor]
        self._cursor += 1
        if on_delta is not None and response.text:
            chunks = (
                [response.text]
                if self._stream_chunk_size == 0
                else [
                    response.text[i : i + self._stream_chunk_size]
                    for i in range(0, len(response.text), self._stream_chunk_size)
                ]
            )
            for chunk in chunks:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                res = on_delta(chunk)
                if res is not None:
                    await res
        return response

    async def close(self) -> None:
        return None
