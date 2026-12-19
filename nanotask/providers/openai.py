"""Zero-mixin OpenAI-compatible provider (CodeBuddy proxy / OpenAI Responses & Chat + multimodal)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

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
from nanotask.providers.base import ProviderCapabilities, ProviderError, encode_image_part
from nanotask.providers.transport import HTTPTransport


def infer_api_surface(model: str) -> Literal["responses", "chat"]:
    name = model.strip().lower().rsplit("/", 1)[-1]
    return "responses" if re.search(r"(?:^|[-_.:])(?:gpt|o[134]|codex)(?:[-_.]|$)", name) else "chat"


class OpenAIProvider:
    """Streaming OpenAI-compatible client (supports CodeBuddy local proxy & official OpenAI)."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8765/v1",
        model: str = "gpt-5.6-sol",
        api_key: str | None = None,
        api_surface: Literal["responses", "chat"] = "responses",
        reasoning_effort: Literal["off", "minimal", "low", "medium", "high", "xhigh"] = "off",
        timeout: float = 60.0,
        stall_timeout: float = 90.0,
        max_retries: int = 4,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = model
        self.api_surface = api_surface
        self.reasoning_effort = reasoning_effort
        headers = {"Accept": "text/event-stream", "Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self.transport = HTTPTransport(
            base_url=base_url,
            headers=headers,
            secrets_to_redact=(api_key,) if api_key else (),
            timeout=timeout,
            stall_timeout=stall_timeout,
            max_retries=max_retries,
            client=client,
        )

    async def close(self) -> None:
        await self.transport.close()

    @property
    def configured_key(self) -> str | None:
        return self.transport.headers.get("Authorization", "").removeprefix("Bearer ").strip() or None

    def with_model(self, model: str) -> OpenAIProvider:
        """Clone this provider targeting a different model while preserving endpoint, auth, and timeouts."""
        target_model = model.strip()
        if not target_model or target_model == self.model:
            return self
        auth = self.transport.headers.get("Authorization", "")
        api_key = auth.removeprefix("Bearer ").strip() or None
        return OpenAIProvider(
            base_url=self.transport.base_url,
            model=target_model,
            api_key=api_key,
            api_surface=self.api_surface,
            reasoning_effort=self.reasoning_effort,
            stall_timeout=self.transport.stall_timeout,
            max_retries=self.transport.max_retries,
        )

    async def health(self) -> ProviderCapabilities:
        try:
            data = await self.transport.get_json("/models", timeout=5.0)
            raw = data.get("data", [])
            models = tuple(str(item["id"]) for item in raw if isinstance(item, Mapping) and item.get("id"))
            return ProviderCapabilities(healthy=True, models=models, api_surface=self.api_surface)
        except ProviderError:
            return ProviderCapabilities(healthy=False, models=(), api_surface=self.api_surface)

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
        if self.api_surface == "responses":
            try:
                return await self._complete_responses(
                    system_prompt, messages, tools, ephemeral_tail, cache_key, on_delta, cancel
                )
            except ProviderError as exc:
                if exc.status_code not in {404, 405, 501}:
                    raise
                self.api_surface = "chat"
        return await self._complete_chat(
            system_prompt, messages, tools, ephemeral_tail, cache_key, on_delta, cancel
        )

    async def _complete_responses(
        self,
        system_prompt: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        ephemeral_tail: Sequence[str],
        cache_key: str | None,
        on_delta: DeltaCallback | None,
        cancel: CancellationToken | None,
    ) -> ProviderResponse:
        payload = _build_responses_payload(
            self.model, self.reasoning_effort, system_prompt, messages, tools, ephemeral_tail, cache_key
        )
        text_chunks: list[str] = []
        reasoning_chunks: list[str] = []
        calls_by_key: dict[str, dict[str, str]] = {}
        ordered_keys: list[str] = []
        state_box: dict[str, Any] = {"usage": TokenUsage(), "finish_reason": "stop"}

        def reset_attempt() -> None:
            text_chunks.clear()
            reasoning_chunks.clear()
            calls_by_key.clear()
            ordered_keys.clear()
            state_box.update({"usage": TokenUsage(), "finish_reason": "stop"})

        async for sse in self.transport.stream_sse(
            "/responses",
            payload,
            cancel=cancel,
            is_committed=lambda: bool(text_chunks),
            on_retry=reset_attempt,
        ):
            if sse.data == "[DONE]":
                break
            event = _safe_json(sse.data)
            if event is None:
                continue
            await _handle_responses_event(
                event, sse.event, text_chunks, reasoning_chunks, calls_by_key, ordered_keys, state_box, on_delta
            )

        tool_calls = tuple(
            ToolCall(
                id=calls_by_key[k]["call_id"] or k,
                name=calls_by_key[k]["name"],
                arguments=_parse_args(calls_by_key[k]["arguments"]),
            )
            for k in ordered_keys
        )
        finish = "tool_calls" if tool_calls else str(state_box["finish_reason"])
        meta: dict[str, Any] = {}
        if reasoning_chunks:
            meta["reasoning_summary"] = "".join(reasoning_chunks)
        return ProviderResponse(
            text="".join(text_chunks),
            tool_calls=tool_calls,
            usage=state_box["usage"],
            finish_reason=finish,
            metadata=meta,
        )

    async def _complete_chat(
        self,
        system_prompt: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        ephemeral_tail: Sequence[str],
        cache_key: str | None,
        on_delta: DeltaCallback | None,
        cancel: CancellationToken | None,
    ) -> ProviderResponse:
        payload = _build_chat_payload(
            self.model, self.reasoning_effort, system_prompt, messages, tools, ephemeral_tail, cache_key
        )
        text_chunks: list[str] = []
        reasoning_chunks: list[str] = []
        calls_by_idx: dict[int, dict[str, str]] = {}
        state_box: dict[str, Any] = {"usage": TokenUsage(), "finish_reason": "stop"}

        def reset_attempt() -> None:
            text_chunks.clear()
            reasoning_chunks.clear()
            calls_by_idx.clear()
            state_box.update({"usage": TokenUsage(), "finish_reason": "stop"})

        async for sse in self.transport.stream_sse(
            "/chat/completions",
            payload,
            cancel=cancel,
            is_committed=lambda: bool(text_chunks),
            on_retry=reset_attempt,
        ):
            if sse.data == "[DONE]":
                break
            event = _safe_json(sse.data)
            if event is None:
                continue
            if isinstance(event.get("error"), Mapping):
                raise ProviderError(str(event["error"]))
            if isinstance(event.get("usage"), Mapping):
                state_box["usage"] = _parse_usage(event["usage"])
            choices = event.get("choices")
            if not isinstance(choices, list) or not choices:
                continue
            choice = choices[0]
            if choice.get("finish_reason"):
                state_box["finish_reason"] = str(choice["finish_reason"])
            delta = choice.get("delta")
            if not isinstance(delta, Mapping):
                continue
            content = delta.get("content")
            if isinstance(content, str) and content:
                text_chunks.append(content)
                await _emit_delta(on_delta, content)
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                reasoning_chunks.append(reasoning)
            _accumulate_chat_tool_calls(delta.get("tool_calls"), calls_by_idx)

        tool_calls = tuple(
            ToolCall(
                id=slot["id"] or f"call_{idx}",
                name=slot["name"],
                arguments=_parse_args(slot["arguments"]),
            )
            for idx, slot in sorted(calls_by_idx.items())
        )
        meta: dict[str, Any] = {}
        if reasoning_chunks:
            meta["reasoning_summary"] = "".join(reasoning_chunks)
        return ProviderResponse(
            text="".join(text_chunks),
            tool_calls=tool_calls,
            usage=state_box["usage"],
            finish_reason="tool_calls" if tool_calls else str(state_box["finish_reason"]),
            metadata=meta,
        )


def _wire_reasoning_effort(effort: str) -> str:
    return "none" if effort == "off" else effort


def _build_responses_payload(
    model: str,
    reasoning_effort: str,
    system_prompt: str,
    messages: Sequence[Message],
    tools: Sequence[ToolSpec],
    ephemeral_tail: Sequence[str],
    cache_key: str | None,
) -> dict[str, Any]:
    reasoning: dict[str, Any] = {"effort": _wire_reasoning_effort(reasoning_effort)}
    if reasoning_effort != "off":
        reasoning["summary"] = "detailed"
    inputs = _encode_responses_input(messages, ephemeral_tail)
    if system_prompt:
        inputs.insert(0, {"type": "message", "role": "developer", "content": system_prompt})
    payload: dict[str, Any] = {
        "model": model,
        "stream": True,
        "input": inputs,
        "reasoning": reasoning,
    }
    if cache_key:
        payload["prompt_cache_key"] = cache_key
    if tools:
        payload["tools"] = [
            {
                "type": "function",
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in tools
        ]
    return payload


def _build_chat_payload(
    model: str,
    reasoning_effort: str,
    system_prompt: str,
    messages: Sequence[Message],
    tools: Sequence[ToolSpec],
    ephemeral_tail: Sequence[str],
    cache_key: str | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "stream": True,
        "stream_options": {"include_usage": True},
        "messages": _encode_chat_messages(system_prompt, messages, ephemeral_tail),
        "reasoning_effort": _wire_reasoning_effort(reasoning_effort),
    }
    if cache_key:
        payload["prompt_cache_key"] = cache_key
    if tools:
        payload["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ]
    return payload


async def _handle_responses_event(
    event: Mapping[str, Any],
    sse_event: str,
    text_chunks: list[str],
    reasoning_chunks: list[str],
    calls_by_key: dict[str, dict[str, str]],
    ordered_keys: list[str],
    state_box: dict[str, Any],
    on_delta: DeltaCallback | None,
) -> None:
    ev_type = str(event.get("type") or sse_event)
    if ev_type == "response.output_text.delta":
        delta = str(event.get("delta", ""))
        if delta:
            text_chunks.append(delta)
            await _emit_delta(on_delta, delta)
    elif ev_type in {"response.reasoning_summary_text.delta", "response.reasoning_text.delta"}:
        delta = str(event.get("delta", ""))
        if delta:
            reasoning_chunks.append(delta)
    elif ev_type == "response.output_item.added":
        _upsert_responses_call(event, calls_by_key, ordered_keys, overwrite_args=False)
    elif ev_type == "response.output_item.done":
        _upsert_responses_call(event, calls_by_key, ordered_keys, overwrite_args=True)
    elif ev_type == "response.function_call_arguments.delta":
        key = str(event.get("item_id") or event.get("call_id") or event.get("output_index", ""))
        if key not in calls_by_key:
            calls_by_key[key] = {"call_id": str(event.get("call_id") or key), "name": "", "arguments": ""}
            ordered_keys.append(key)
        calls_by_key[key]["arguments"] += str(event.get("delta", ""))
    elif ev_type in {"response.failed", "error"}:
        raise ProviderError(str(event.get("error") or event.get("message") or "Responses stream failed"))
    elif ev_type == "response.incomplete":
        state_box["finish_reason"] = "length"
        resp_obj = event.get("response")
        if isinstance(resp_obj, Mapping):
            state_box["usage"] = _parse_usage(resp_obj.get("usage"))
    elif ev_type == "response.completed":
        resp_obj = event.get("response")
        if isinstance(resp_obj, Mapping):
            state_box["usage"] = _parse_usage(resp_obj.get("usage"))
            state_box["finish_reason"] = str(resp_obj.get("status", "completed"))


def _upsert_responses_call(
    event: Mapping[str, Any],
    calls_by_key: dict[str, dict[str, str]],
    ordered_keys: list[str],
    *,
    overwrite_args: bool,
) -> None:
    item = event.get("item")
    if not isinstance(item, Mapping) or item.get("type") != "function_call":
        return
    key = str(item.get("id") or item.get("call_id") or event.get("output_index", ""))
    if key not in calls_by_key:
        calls_by_key[key] = {
            "call_id": str(item.get("call_id") or item.get("id") or key),
            "name": str(item.get("name", "")),
            "arguments": str(item.get("arguments", "")),
        }
        ordered_keys.append(key)
        return
    slot = calls_by_key[key]
    if item.get("call_id"):
        slot["call_id"] = str(item["call_id"])
    if item.get("name"):
        slot["name"] = str(item["name"])
    if overwrite_args and item.get("arguments") is not None:
        slot["arguments"] = str(item["arguments"])


def _accumulate_chat_tool_calls(
    raw_calls: Any,
    calls_by_idx: dict[int, dict[str, str]],
) -> None:
    if not isinstance(raw_calls, list):
        return
    for tc in raw_calls:
        if not isinstance(tc, Mapping):
            continue
        idx = int(tc.get("index", 0))
        slot = calls_by_idx.setdefault(idx, {"id": "", "name": "", "arguments": ""})
        if tc.get("id"):
            slot["id"] = str(tc["id"])
        fn = tc.get("function")
        if isinstance(fn, Mapping):
            if fn.get("name"):
                slot["name"] += str(fn["name"])
            if fn.get("arguments"):
                slot["arguments"] += str(fn["arguments"])


def _encode_responses_input(
    messages: Sequence[Message], ephemeral_tail: Sequence[str]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == "tool":
            items.append({
                "type": "function_call_output",
                "call_id": msg.tool_call_id or "",
                "output": _encode_responses_tool_output(msg),
            })
            continue
        if msg.role == "assistant":
            text = msg.plain_text()
            if text:
                items.append({"role": "assistant", "content": [{"type": "output_text", "text": text}]})
            for call in msg.tool_calls:
                items.append({
                    "type": "function_call",
                    "call_id": call.id,
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, ensure_ascii=False),
                })
            continue
        items.append({"role": msg.role, "content": _encode_responses_parts(msg)})

    if ephemeral_tail:
        tail_text = "\n".join(t for t in ephemeral_tail if t)
        if tail_text:
            items.append({"role": "user", "content": [{"type": "input_text", "text": tail_text}]})
    return items


def _encode_responses_parts(msg: Message) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for part in msg.parts:
        if isinstance(part, TextPart):
            out.append({"type": "input_text", "text": part.text})
        elif isinstance(part, ImagePart):
            mime, b64 = encode_image_part(part)
            out.append({"type": "input_image", "image_url": f"data:{mime};base64,{b64}"})
        elif isinstance(part, ArtifactRefPart):
            out.append({"type": "input_text", "text": f"[Artifact {part.artifact_id}: {part.summary}]"})
    return out or [{"type": "input_text", "text": ""}]


def _encode_responses_tool_output(msg: Message) -> str | list[dict[str, Any]]:
    if not any(isinstance(p, ImagePart) for p in msg.parts):
        return msg.plain_text()
    return _encode_responses_parts(msg)


def _encode_chat_messages(
    system_prompt: str, messages: Sequence[Message], ephemeral_tail: Sequence[str]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if system_prompt:
        out.append({"role": "system", "content": system_prompt})
    for msg in messages:
        if msg.role == "tool":
            out.append({
                "role": "tool",
                "tool_call_id": msg.tool_call_id or "",
                "content": msg.plain_text(),
            })
            images = [p for p in msg.parts if isinstance(p, ImagePart)]
            if images:
                img_blocks: list[dict[str, Any]] = [
                    {"type": "text", "text": f"[Attached image(s) from tool '{msg.tool_name or ''}']"}
                ]
                for img in images:
                    mime, b64 = encode_image_part(img)
                    img_blocks.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                out.append({"role": "user", "content": img_blocks})
            continue
        if msg.role == "assistant":
            entry: dict[str, Any] = {"role": "assistant", "content": msg.plain_text() or None}
            if msg.tool_calls:
                entry["tool_calls"] = [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)},
                    }
                    for c in msg.tool_calls
                ]
            out.append(entry)
            continue
        if any(isinstance(p, ImagePart) for p in msg.parts):
            blocks: list[dict[str, Any]] = []
            for p in msg.parts:
                if isinstance(p, TextPart):
                    blocks.append({"type": "text", "text": p.text})
                elif isinstance(p, ImagePart):
                    mime, b64 = encode_image_part(p)
                    blocks.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
                elif isinstance(p, ArtifactRefPart):
                    blocks.append({"type": "text", "text": f"[Artifact {p.artifact_id}: {p.summary}]"})
            out.append({"role": msg.role, "content": blocks})
        else:
            out.append({"role": msg.role, "content": msg.plain_text()})

    if ephemeral_tail:
        tail_text = "\n".join(t for t in ephemeral_tail if t)
        if tail_text:
            out.append({"role": "user", "content": tail_text})
    return out


def _parse_usage(raw: Any) -> TokenUsage:
    """Parse usage across OpenAI Responses, Chat Completions, CodeBuddy, and DeepSeek dialects."""
    if not isinstance(raw, Mapping):
        return TokenUsage()
    input_tokens = int(raw.get("input_tokens") or raw.get("prompt_tokens") or 0)
    output_tokens = int(raw.get("output_tokens") or raw.get("completion_tokens") or 0)
    cached_candidates = [
        (raw.get("input_tokens_details") or {}).get("cached_tokens")
        if isinstance(raw.get("input_tokens_details"), Mapping)
        else 0,
        (raw.get("prompt_tokens_details") or {}).get("cached_tokens")
        if isinstance(raw.get("prompt_tokens_details"), Mapping)
        else 0,
        raw.get("prompt_cache_hit_tokens") or 0,
        raw.get("cache_read_input_tokens") or 0,
    ]
    cached_tokens = max((int(c) for c in cached_candidates if isinstance(c, int)), default=0)
    out_details = raw.get("output_tokens_details") or raw.get("completion_tokens_details") or {}
    reasoning_tokens = (
        int(out_details.get("reasoning_tokens", 0)) if isinstance(out_details, Mapping) else 0
    )
    return TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        reasoning_tokens=reasoning_tokens,
    )


def _parse_args(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
        return dict(parsed) if isinstance(parsed, Mapping) else {"raw": parsed}
    except ValueError:
        return {"_raw_invalid_json": raw}


def _safe_json(raw: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(raw)
        return dict(parsed) if isinstance(parsed, Mapping) else None
    except ValueError:
        return None


async def _emit_delta(on_delta: DeltaCallback | None, chunk: str) -> None:
    if on_delta is None:
        return
    outcome = on_delta(chunk)
    if outcome is not None:
        await outcome
