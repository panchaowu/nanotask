"""Unit tests for Phase 2: zero-mixin OpenAI/Anthropic providers, stall watchdog, and 6-table SQLiteStore."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from nanotask.core import (
    EventKind,
    ImagePart,
    Message,
    ProviderResponse,
    ReplayProvider,
    RunEngine,
    RunState,
    RunStatus,
    TextPart,
    ToolRegistry,
    ToolSpec,
)
from nanotask.providers import (
    AnthropicProvider,
    OpenAIProvider,
    ProviderAuthError,
    ProviderStallError,
    lookup_model_limits,
)
from nanotask.storage import OptimisticLockError, SQLiteStore


class _AsyncBytesStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], *, delay: float = 0.0) -> None:
        self._chunks = chunks
        self._delay = delay

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            if self._delay > 0:
                await asyncio.sleep(self._delay)
            yield chunk


async def test_openai_responses_streaming_multimodal_and_usage(tmp_path: Path) -> None:
    png = tmp_path / "screen.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    captured_body: dict[str, object] = {}

    sse_lines = [
        b'data: {"type":"response.output_text.delta","delta":"Hello "}\n\n',
        b'data: {"type":"response.output_text.delta","delta":"world"}\n\n',
        b'data: {"type":"response.output_item.added","item":{"type":"function_call","id":"fc_1","call_id":"call_1","name":"tap","arguments":""}}\n\n',
        b'data: {"type":"response.function_call_arguments.delta","item_id":"fc_1","delta":"{\\"x\\": 42}"}\n\n',
        b'data: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":500,"output_tokens":30,"input_tokens_details":{"cached_tokens":400}}}}\n\n',
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/responses")
        captured_body.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, stream=_AsyncBytesStream(sse_lines))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(
        base_url="https://mock.local/v1",
        model="gpt-5.6-sol",
        api_key="sk-test-secret-123456",
        api_surface="responses",
        client=client,
    )
    deltas: list[str] = []
    msg = Message.user("see screen", parts=(ImagePart(path=str(png)),))
    spec = ToolSpec(name="tap", description="tap", parameters={"type": "object", "properties": {"x": {"type": "integer"}}})

    resp = await provider.complete(
        "sys prompt",
        [msg],
        [spec],
        ephemeral_tail=["[Meter: 10%]"],
        on_delta=lambda d: deltas.append(d),
    )
    await client.aclose()

    assert resp.text == "Hello world"
    assert "".join(deltas) == "Hello world"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].id == "call_1"
    assert resp.tool_calls[0].arguments == {"x": 42}
    assert resp.usage.input_tokens == 500
    assert resp.usage.cached_tokens == 400
    assert "instructions" not in captured_body
    raw_input = captured_body["input"]
    assert isinstance(raw_input, list)
    assert raw_input[0] == {"type": "message", "role": "developer", "content": "sys prompt"}
    assert any(
        isinstance(c, dict) and c.get("type") == "input_image"
        for item in raw_input
        if isinstance(item, dict) and isinstance(item.get("content"), list)
        for c in item["content"]
    )


@pytest.mark.parametrize("status", [404, 405, 501, 401])
async def test_responses_fallback_only_for_missing_endpoint(status: int) -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.endswith("/responses"):
            return httpx.Response(status, json={"error": {"message": "unavailable"}})
        body = json.loads(request.content)
        assert body["messages"][0] == {"role": "system", "content": "workspace rules"}
        return httpx.Response(200, stream=_AsyncBytesStream([
            b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n',
        ]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAIProvider(base_url="https://mock.local/v1", api_surface="responses", client=client)
        if status == 401:
            with pytest.raises(Exception, match="401"):
                await provider.complete("workspace rules", [], [])
            assert provider.api_surface == "responses" and paths == ["/v1/responses"]
        else:
            for _ in range(2):
                assert (await provider.complete("workspace rules", [], [])).text == "ok"
            assert provider.api_surface == "chat"
            assert paths == ["/v1/responses", "/v1/chat/completions", "/v1/chat/completions"]


async def test_openai_chat_completions_streaming() -> None:
    sse_lines = [
        b'data: {"choices":[{"delta":{"content":"Hi!"}}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"tc1","function":{"name":"read","arguments":"{\\"path\\":"}}]}}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"a.py\\"}"}}]}}]}\n\n',
        b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":200,"completion_tokens":25,"prompt_tokens_details":{"cached_tokens":150}}}\n\n',
        b"data: [DONE]\n\n",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(200, stream=_AsyncBytesStream(sse_lines))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(
        base_url="https://mock.local/v1",
        model="gpt-5.6-sol",
        api_surface="chat",
        client=client,
    )
    resp = await provider.complete("sys", [Message.user("read a.py")], [])
    await client.aclose()

    assert resp.text == "Hi!"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "read"
    assert resp.tool_calls[0].arguments == {"path": "a.py"}
    assert resp.usage.cached_tokens == 150


async def test_anthropic_streaming_with_prompt_caching() -> None:
    captured: dict[str, object] = {}
    sse_lines = [
        b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":50,"cache_read_input_tokens":300}}}\n\n',
        b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Working"}}\n\n',
        b'event: content_block_start\ndata: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"tu_1","name":"ls"}}\n\n',
        b'event: content_block_delta\ndata: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"path\\":\\".\\"}"}}\n\n',
        b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":40}}\n\n',
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, stream=_AsyncBytesStream(sse_lines))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AnthropicProvider(
        api_key="sk-ant-test-99999",
        base_url="https://mock.anthropic/v1",
        client=client,
    )
    resp = await provider.complete("static sys", [Message.user("go")], [])
    await client.aclose()

    assert resp.text == "Working"
    assert resp.tool_calls[0].name == "ls"
    assert resp.tool_calls[0].arguments == {"path": "."}
    assert resp.usage.cached_tokens == 300
    assert resp.usage.input_tokens == 350
    sys_blocks = captured["system"]
    assert isinstance(sys_blocks, list)
    assert sys_blocks[0]["cache_control"] == {"type": "ephemeral"}


async def test_stall_watchdog_ignores_keepalive_comments_and_redacts_auth_error() -> None:
    # 1. Real wire SSE keepalives (`: keepalive\n\n` with trailing blank line) must STILL trigger ProviderStallError!
    keepalives = [b": keepalive\n\n" for _ in range(10)]

    def stalled_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_AsyncBytesStream(keepalives, delay=0.04))

    client = httpx.AsyncClient(transport=httpx.MockTransport(stalled_handler))
    provider = OpenAIProvider(
        base_url="https://mock.local/v1",
        api_surface="responses",
        stall_timeout=0.14,
        max_retries=0,
        client=client,
    )
    with pytest.raises(ProviderStallError):
        await provider.complete("sys", [Message(role="user", parts=(TextPart("hi"),))], [])
    await client.aclose()

    # 1b. Incomplete chunked read mid-reasoning (before any visible output_text delta) must retry cleanly!
    attempts = 0

    class _DroppingReasoningStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'event: response.created\ndata: {"type":"response.created"}\n\n'
            yield b'event: response.reasoning_summary_text.delta\ndata: {"type":"response.reasoning_summary_text.delta","delta":"stale_thought_"}\n\n'
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body (incomplete chunked read)")

    def flaky_reasoning_handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(200, stream=_DroppingReasoningStream())
        return httpx.Response(
            200,
            stream=_AsyncBytesStream([
                b'event: response.reasoning_summary_text.delta\ndata: {"type":"response.reasoning_summary_text.delta","delta":"clean_thought"}\n\n',
                b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"Recovered answer"}\n\n',
                b'event: response.completed\ndata: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":10,"output_tokens":5}}}\n\n',
            ]),
        )

    client_retry = httpx.AsyncClient(transport=httpx.MockTransport(flaky_reasoning_handler))
    provider_retry = OpenAIProvider(
        base_url="https://mock.local/v1",
        api_surface="responses",
        max_retries=2,
        client=client_retry,
    )
    provider_retry.transport.backoff_base = 0.01
    recovered = await provider_retry.complete("sys", [Message.user("hi")], [])
    await client_retry.aclose()
    assert attempts == 2
    assert recovered.text == "Recovered answer"
    assert recovered.metadata["reasoning_summary"] == "clean_thought"

    # 2. 401 fails fast without retry and redacts api_key
    calls = 0

    def auth_handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, text="invalid key sk-ultra-secret-token")

    client2 = httpx.AsyncClient(transport=httpx.MockTransport(auth_handler))
    provider2 = OpenAIProvider(
        base_url="https://mock.local/v1",
        api_key="sk-ultra-secret-token",
        max_retries=3,
        client=client2,
    )
    with pytest.raises(ProviderAuthError) as exc_info:
        await provider2.complete("sys", [Message.user("hi")], [])
    await client2.aclose()
    assert calls == 1
    assert "sk-ultra-secret-token" not in str(exc_info.value)

    # 3. Model limits lookup
    assert lookup_model_limits("gpt-5.6-sol").context_window == 400_000
    assert lookup_model_limits("custom-model", overrides={"custom-model": 64_000}).context_window == 64_000


async def test_codebuddy_proxy_responses_output_item_done_cache_key_and_failed_stream() -> None:
    captured: dict[str, object] = {}
    sse_lines = [
        b'data: {"type":"response.reasoning_summary_text.delta","delta":"thinking..."}\n\n',
        b'data: {"type":"response.output_item.done","item":{"type":"function_call","id":"fc_done","call_id":"call_done","name":"read","arguments":"{\\"path\\":\\"README.md\\"}"}}\n\n',
        b'data: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":300,"output_tokens":20,"prompt_cache_hit_tokens":250}}}\n\n',
    ]

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, stream=_AsyncBytesStream(sse_lines))

    client = httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))
    provider = OpenAIProvider(
        base_url="http://127.0.0.1:8765/v1",
        model="gpt-5.6-sol",
        api_surface="responses",
        reasoning_effort="off",
        client=client,
    )
    resp = await provider.complete("sys", [Message.user("read readme")], [], cache_key="thread_cb_1")
    await client.aclose()

    assert captured["prompt_cache_key"] == "thread_cb_1"
    assert captured["reasoning"] == {"effort": "none"}
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].id == "call_done"
    assert resp.tool_calls[0].arguments == {"path": "README.md"}
    assert resp.usage.cached_tokens == 250
    assert resp.metadata["reasoning_summary"] == "thinking..."

    # response.failed must raise ProviderError instead of silently succeeding
    fail_lines = [b'data: {"type":"response.failed","error":{"message":"upstream failed"}}\n\n']
    client2 = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=_AsyncBytesStream(fail_lines))))
    provider2 = OpenAIProvider(base_url="http://127.0.0.1:8765/v1", max_retries=0, client=client2)
    with pytest.raises(RuntimeError, match="upstream failed"):
        await provider2.complete("sys", [Message.user("hi")], [])
    await client2.aclose()


async def test_sqlite_store_six_tables_durability_and_maintenance(tmp_path: Path) -> None:
    db = SQLiteStore(tmp_path / "nanotask_v2.sqlite3")
    try:
        await db.upsert_workspace("ws_1", name="Remote Linux", root_path="/home/dev/app", host_id="ssh://gpu-box")
        await db.upsert_thread("th_1", workspace_id="ws_1", title="Fix build")

        workspaces = await db.list_workspaces()
        assert len(workspaces) == 1
        assert workspaces[0]["host_id"] == "ssh://gpu-box"

        threads = await db.list_threads("ws_1")
        assert len(threads) == 1 and threads[0]["title"] == "Fix build"

        # Drive a real RunEngine against SQLiteStore
        provider = ReplayProvider([ProviderResponse(text="all done!")], stream_chunk_size=3)
        engine = RunEngine(provider=provider, tools=ToolRegistry(), store=db)
        state = RunState(run_id="run_sql_1", thread_id="th_1", messages=[Message.user("hello")])
        res = await engine.run(state)
        assert res.status == RunStatus.COMPLETED

        events = await db.list_events("run_sql_1")
        assert [e.seq for e in events] == list(range(1, len(events) + 1))
        assert any(e.kind == EventKind.MODEL_DELTA for e in events)

        cp = await db.load_latest_checkpoint("run_sql_1")
        assert cp is not None and cp.turn == 1

        # Crash recovery: simulate an orphaned running row
        orphan = RunState(run_id="run_orphan", thread_id="th_1", status=RunStatus.RUNNING)
        await db.save_run_summary(orphan)
        marked = await db.mark_active_runs_interrupted()
        assert marked == 1
        summary = await db.get_run_summary("run_orphan")
        assert summary is not None and summary["status"] == "interrupted"

        # Optimistic locked pack_state
        v1 = await db.set_pack_state("run", "run_sql_1", "context", "pins", {"facts": ["f1"]}, expected_version=0)
        assert v1 == 1
        with pytest.raises(OptimisticLockError):
            await db.set_pack_state("run", "run_sql_1", "context", "pins", {"facts": []}, expected_version=0)

        # Maintenance: prune deltas + stats + checkpoint + vacuum
        pruned = await db.prune_stream_deltas()
        assert pruned >= 3
        stats = await db.stats()
        assert stats["workspaces"] == 1 and stats["runs"] == 2 and stats["pack_state"] == 1
        await db.wal_checkpoint()
        await db.vacuum()
    finally:
        db.close()
