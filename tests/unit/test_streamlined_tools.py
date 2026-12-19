from __future__ import annotations

from base64 import b64decode
from pathlib import Path
from typing import Any

import httpx
import pytest

from nanotask.app import coding_harness
from nanotask.core import (
    EventKind,
    ImagePart,
    ProviderResponse,
    ReplayProvider,
    RunStatus,
    ToolCall,
)
from nanotask.packs.web import pack as web
from nanotask.storage import InMemoryStore


async def test_ask_human_pauses_and_resumes(tmp_path: Path) -> None:
    provider = ReplayProvider([
        ProviderResponse(tool_calls=[
            ToolCall(id="ask", name="ask_human", arguments={"question": "Which target?", "options": ["mac", "ios"]}),
            ToolCall(id="write", name="write", arguments={"path": "skipped.txt", "content": "unsafe guess"}),
        ]),
        ProviderResponse(text="Proceeding with iOS."),
    ])
    store = InMemoryStore()
    harness = coding_harness(tmp_path, provider=provider, store=store)
    handle = harness.start("Choose a target")
    assert (await handle.wait()).status == RunStatus.NEED_HUMAN
    events = await store.list_events(handle.run_id)
    assert await store.load_latest_checkpoint(handle.run_id) is not None
    questions = [e.payload["reason"] for e in events if e.kind == EventKind.HUMAN_REQUESTED]
    assert questions == ["Which target?\n1. mac\n2. ios"]
    assert not (tmp_path / "skipped.txt").exists()
    assert {m.tool_call_id for m in handle.state.messages if m.role == "tool"} == {"write", "ask"}
    final = await handle.provide_human_input_and_resume("ios").wait()
    assert final.status == RunStatus.COMPLETED
    assert final.final_text == "Proceeding with iOS."
    assert any(m.metadata.get("human_input") for m in handle.state.messages)


async def test_view_image_parts_and_validation(tmp_path: Path) -> None:
    png = b"\x89PNG\r\n\x1a\n"
    (tmp_path / "small.png").write_bytes(png)
    (tmp_path / "fake.png").write_bytes(b"text")
    (tmp_path / "large.png").write_bytes(png + b"\0" * (10 * 1024 * 1024))
    provider = ReplayProvider([
        ProviderResponse(tool_calls=[ToolCall(id=name, name="view_image", arguments={"path": f"{name}.png"})
                                     for name in ("small", "fake", "large")]),
        ProviderResponse(text="done"),
    ])
    handle = coding_harness(tmp_path, provider=provider, read_only=True).start("Look at the images")
    await handle.wait()
    messages = {m.tool_call_id: m for m in handle.state.messages if m.role == "tool"}
    image = next(p for p in messages["small"].parts if isinstance(p, ImagePart))
    assert image.mime_type == "image/png" and b64decode(image.data_b64) == png
    assert all(not any(isinstance(p, ImagePart) for p in messages[key].parts) for key in ("fake", "large"))


async def test_web_fetch_pins_public_destination_and_extracts_text(monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolve(host: str, port: int) -> str:
        assert (host, port) == ("example.org", 443)
        return "93.184.216.34"

    def respond(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "93.184.216.34"
        assert req.headers["host"] == "example.org"
        assert req.extensions["sni_hostname"] == "example.org"
        return httpx.Response(200, headers={"content-type": "text/html"}, stream=httpx.ByteStream(
            b"<head><title>Hidden</title></head><p>Hello &amp; world</p><script>ignored</script><p>Next</p>"
        ))

    client = httpx.AsyncClient

    def mock_client(**kwargs: Any) -> httpx.AsyncClient:
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(web, "_public_address", resolve)
    monkeypatch.setattr(httpx, "AsyncClient", mock_client)
    assert await web._fetch("https://example.org", 16) == "Hello & world\nNe"


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "http://127.0.0.1", "http://169.254.169.254", "http://[::1]",
    "http://[::ffff:127.0.0.1]", "https://user@example.org", "https://example.org:8443",
])
async def test_web_fetch_refuses_disallowed_destinations(url: str) -> None:
    with pytest.raises(ValueError):
        await web._fetch(url, 200)
