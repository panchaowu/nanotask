"""Bounded, public-only HTTP fetching for the coding harness."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from html.parser import HTMLParser

import httpx

from nanotask.core import PackRegistrar, ToolResult, tool

_MAX_BYTES = 2 * 1024 * 1024


class _ReadableText(HTMLParser):
    _hidden = {"head", "script", "style", "template", "noscript"}
    _blocks = {"p", "div", "br", "li", "section", "article", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__()
        self.fragments: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._hidden:
            self.hidden.append(tag)
        elif tag in self._blocks and not self.hidden:
            self.fragments.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        elif tag in self._blocks and not self.hidden:
            self.fragments.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.fragments.append(data)

    def text(self) -> str:
        return "\n".join(line for raw in "".join(self.fragments).splitlines() if (line := " ".join(raw.split())))


async def _public_address(host: str, port: int) -> str:
    resolved = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(info[4][0]) for info in resolved]
    if not addresses or any(
        not addr.is_global or addr.is_multicast
        or (isinstance(addr, ipaddress.IPv6Address) and (
            addr.ipv4_mapped is not None or addr.sixtofour is not None or addr.teredo is not None
            or addr in ipaddress.IPv6Network("64:ff9b::/96")
        ))
        for addr in addresses
    ):
        raise ValueError("Only public Internet addresses are allowed")
    return str(addresses[0])


async def _fetch(raw_url: str, max_chars: int) -> str:
    url = httpx.URL(raw_url)
    if url.scheme not in {"http", "https"} or not url.host or url.userinfo:
        raise ValueError("Use a public HTTP(S) URL without credentials")
    port = 443 if url.scheme == "https" else 80
    if url.port not in {None, port}:
        raise ValueError("Only standard HTTP(S) ports are allowed")
    hostname = url.raw_host.decode("ascii")
    address = await _public_address(hostname, port)
    # Pin the checked destination; preserve virtual hosting and TLS verification of the original hostname.
    headers = {"Host": url.netloc.decode("ascii"), "Accept-Encoding": "identity"}
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=10.0) as client:
        async with client.stream(
            "GET", url.copy_with(host=address), headers=headers, extensions={"sni_hostname": hostname},
        ) as response:
            response.raise_for_status()
            media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            html = media_type in {"text/html", "application/xhtml+xml"}
            if not (html or media_type.startswith("text/") or media_type == "application/json" or media_type.endswith("+json")):
                raise ValueError("Only textual responses are supported")
            if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
                raise ValueError("Compressed responses are not supported")
            data = bytearray()
            async for chunk in response.aiter_raw(chunk_size=16_384):
                data.extend(chunk[:_MAX_BYTES - len(data)])
                if len(data) == _MAX_BYTES:
                    break
            try:
                text = data.decode(response.encoding or "utf-8", errors="replace")
            except (LookupError, UnicodeError):
                text = data.decode("utf-8", errors="replace")
    if html:
        parser = _ReadableText()
        parser.feed(text)
        parser.close()
        text = parser.text()
    return text[:max_chars]


class WebPack:
    name = "web"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def register(self, registrar: PackRegistrar) -> None:
        @tool(name="web_fetch", description="Fetch public HTTP(S) text or readable HTML. Does not follow redirects.", read_only=True)
        async def web_fetch(url: str, max_chars: int = 20_000) -> ToolResult:
            if not 1 <= max_chars <= 100_000:
                return ToolResult.error("max_chars must be between 1 and 100000", name="web_fetch")
            try:
                async with asyncio.timeout(15):
                    text = await _fetch(url, max_chars)
            except httpx.HTTPStatusError as exc:
                return ToolResult.error(f"HTTP {exc.response.status_code} (redirects are not followed)", name="web_fetch")
            except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
                return ToolResult.error(str(exc) or type(exc).__name__, name="web_fetch")
            return ToolResult.ok(text or "(no readable text)", name="web_fetch")

        registrar.add_tool(web_fetch)
