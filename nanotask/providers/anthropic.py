"""Zero-mixin Anthropic Messages API provider with prompt caching and multimodal support."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import DeltaCallback
from nanotask.core.types import (
    ArtifactRefPart,
    ImagePart,
    Message,
    ProviderResponse,
    TextPart,
    TokenUsage,
    ToolCall,
    ToolSpec,
)
from nanotask.providers.base import encode_image_part
from nanotask.providers.transport import HTTPTransport


class AnthropicProvider:
    """Native Anthropic Messages streaming provider with automatic ephemeral prompt caching."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "claude-sonnet-5-5",
        base_url: str = "https://api.anthropic.com/v1",
        max_tokens: int = 8192,
        anthropic_version: str = "2023-06-01",
        timeout: float = 60.0,
        stall_timeout: float = 90.0,
        max_retries: int = 4,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = model
        self.max_tokens = max_tokens
        headers = {
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": anthropic_version,
        }
        self.transport = HTTPTransport(
            base_url=base_url,
            headers=headers,
            secrets_to_redact=(api_key,),
            timeout=timeout,
            stall_timeout=stall_timeout,
            max_retries=max_retries,
            client=client,
        )

    async def close(self) -> None:
        await self.transport.close()

    def with_model(self, model: str) -> AnthropicProvider:
        """Clone this provider targeting a different model while preserving endpoint, auth, and timeouts."""
        target_model = model.strip()
        if not target_model or target_model == self.model:
            return self
        return AnthropicProvider(
            api_key=self.transport.headers.get("x-api-key", ""),
            model=target_model,
            base_url=self.transport.base_url,
            max_tokens=self.max_tokens,
            anthropic_version=self.transport.headers.get("anthropic-version", "2023-06-01"),
            stall_timeout=self.transport.stall_timeout,
            max_retries=self.transport.max_retries,
        )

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
        payload = _build_anthropic_payload(
            self.model, self.max_tokens, system_prompt, messages, tools, ephemeral_tail
        )
        text_chunks: list[str] = []
        blocks: dict[int, dict[str, Any]] = {}
        stats = {"input": 0, "output": 0, "cached": 0}
        state_box = {"finish_reason": "end_turn"}

        def reset_attempt() -> None:
            text_chunks.clear()
            blocks.clear()
            stats.update({"input": 0, "output": 0, "cached": 0})
            state_box["finish_reason"] = "end_turn"

        async for sse in self.transport.stream_sse(
            "/messages",
            payload,
            cancel=cancel,
            is_committed=lambda: bool(text_chunks),
            on_retry=reset_attempt,
        ):
            try:
                event = json.loads(sse.data)
            except ValueError:
                continue
            ev_type = str(event.get("type") or sse.event)
            if ev_type == "content_block_delta":
                await _handle_anthropic_delta(event, blocks, text_chunks, on_delta)
            elif ev_type == "content_block_start":
                _handle_anthropic_block_start(event, blocks)
            elif ev_type == "message_start":
                msg_usage = (event.get("message") or {}).get("usage") or {}
                stats["input"] = int(msg_usage.get("input_tokens", 0))
                stats["cached"] = int(msg_usage.get("cache_read_input_tokens", 0))
            elif ev_type == "message_delta":
                delta = event.get("delta") or {}
                if delta.get("stop_reason"):
                    state_box["finish_reason"] = str(delta["stop_reason"])
                ev_usage = event.get("usage") or {}
                if "output_tokens" in ev_usage:
                    stats["output"] = int(ev_usage["output_tokens"])

        tool_calls = tuple(
            ToolCall(id=blk["id"], name=blk["name"], arguments=_parse_tool_json(blk["json"]))
            for _, blk in sorted(blocks.items())
        )
        return ProviderResponse(
            text="".join(text_chunks),
            tool_calls=tool_calls,
            usage=TokenUsage(
                input_tokens=stats["input"] + stats["cached"],
                output_tokens=stats["output"],
                cached_tokens=stats["cached"],
            ),
            finish_reason=state_box["finish_reason"],
        )


def _build_anthropic_payload(
    model: str,
    max_tokens: int,
    system_prompt: str,
    messages: Sequence[Message],
    tools: Sequence[ToolSpec],
    ephemeral_tail: Sequence[str],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "stream": True,
        "messages": _encode_anthropic_messages(messages, ephemeral_tail),
    }
    if system_prompt:
        payload["system"] = [
            {"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}
        ]
    if tools:
        encoded_tools = [
            {"name": t.name, "description": t.description, "input_schema": t.parameters}
            for t in tools
        ]
        encoded_tools[-1]["cache_control"] = {"type": "ephemeral"}
        payload["tools"] = encoded_tools
    return payload


def _handle_anthropic_block_start(event: Mapping[str, Any], blocks: dict[int, dict[str, Any]]) -> None:
    idx = int(event.get("index", 0))
    cb = event.get("content_block") or {}
    if cb.get("type") == "tool_use":
        blocks[idx] = {"id": str(cb.get("id", "")), "name": str(cb.get("name", "")), "json": ""}


async def _handle_anthropic_delta(
    event: Mapping[str, Any],
    blocks: dict[int, dict[str, Any]],
    text_chunks: list[str],
    on_delta: DeltaCallback | None,
) -> None:
    idx = int(event.get("index", 0))
    delta = event.get("delta") or {}
    if delta.get("type") == "text_delta":
        chunk = str(delta.get("text", ""))
        if chunk:
            text_chunks.append(chunk)
            if on_delta is not None:
                out = on_delta(chunk)
                if out is not None:
                    await out
    elif delta.get("type") == "input_json_delta" and idx in blocks:
        blocks[idx]["json"] += str(delta.get("partial_json", ""))


def _encode_anthropic_messages(
    messages: Sequence[Message], ephemeral_tail: Sequence[str]
) -> list[dict[str, Any]]:
    encoded: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == "tool":
            content = _encode_parts(msg)
            block = {"type": "tool_result", "tool_use_id": msg.tool_call_id or "", "content": content}
            if encoded and encoded[-1]["role"] == "user":
                encoded[-1]["content"].append(block)
            else:
                encoded.append({"role": "user", "content": [block]})
            continue
        if msg.role == "assistant":
            blocks: list[dict[str, Any]] = []
            text = msg.plain_text()
            if text:
                blocks.append({"type": "text", "text": text})
            for call in msg.tool_calls:
                blocks.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments})
            encoded.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            continue
        encoded.append({"role": "user", "content": _encode_parts(msg)})

    if ephemeral_tail:
        tail = "\n".join(t for t in ephemeral_tail if t)
        if tail:
            if encoded and encoded[-1]["role"] == "user":
                encoded[-1]["content"].append({"type": "text", "text": tail})
            else:
                encoded.append({"role": "user", "content": [{"type": "text", "text": tail}]})
    return encoded


def _encode_parts(msg: Message) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for part in msg.parts:
        if isinstance(part, TextPart):
            blocks.append({"type": "text", "text": part.text})
        elif isinstance(part, ImagePart):
            mime, b64 = encode_image_part(part)
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
        elif isinstance(part, ArtifactRefPart):
            blocks.append({"type": "text", "text": f"[Artifact {part.artifact_id}: {part.summary}]"})
    return blocks or [{"type": "text", "text": ""}]


def _parse_tool_json(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
        return dict(parsed) if isinstance(parsed, Mapping) else {"raw": parsed}
    except ValueError:
        return {"_raw_invalid_json": raw}
