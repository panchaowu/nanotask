"""Shared async HTTP/SSE transport with stall watchdog, bounded retries, and secret redaction."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from nanotask.core.cancellation import CancellationToken, RunCancelledError
from nanotask.platform.secrets import SecretRedactor
from nanotask.providers.base import (
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderStallError,
    ProviderTransportError,
)


@dataclass(frozen=True, slots=True)
class SSEMessage:
    event: str
    data: str


_NON_RETRYABLE_ERROR_MARKERS = (
    "invalid_request",
    "cyber_policy",
    "content_policy",
    "content_filter",
    "policy_violation",
    "context_length_exceeded",
    "model_not_found",
)


def _extract_readable_error(body: str) -> str:
    """Unwrap nested JSON error messages from proxies so the UI shows clear text."""
    text = body.strip()
    for _ in range(2):
        if not text.startswith("{"):
            break
        try:
            parsed = json.loads(text)
        except ValueError:
            break
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and isinstance(err.get("message"), str):
                text = err["message"].strip()
                continue
            if isinstance(parsed.get("message"), str):
                text = parsed["message"].strip()
                continue
        break
    return text[:600]


class HTTPTransport:
    """Composed HTTP/SSE transport (no mixins) with keepalive-immune stall detection."""

    def __init__(
        self,
        *,
        base_url: str,
        headers: Mapping[str, str],
        secrets_to_redact: tuple[str, ...] = (),
        timeout: float = 60.0,
        stall_timeout: float = 90.0,
        max_retries: int = 4,
        backoff_base: float = 0.5,
        backoff_max: float = 20.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = dict(headers)
        self.stall_timeout = max(0.0, stall_timeout)
        self.max_retries = max(0, max_retries)
        self.backoff_base = max(0.0, backoff_base)
        self.backoff_max = max(0.0, backoff_max)
        self.redactor = SecretRedactor(known_secrets=secrets_to_redact)
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(timeout))

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def get_json(self, path: str, *, timeout: float = 10.0) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            resp = await self._client.get(url, headers=self.headers, timeout=timeout)
        except httpx.RequestError as exc:
            raise ProviderTransportError(self.redactor.redact_text(str(exc)), retryable=True) from exc
        self._raise_for_status(resp.status_code, resp.text)
        data: Any = resp.json()
        return dict(data) if isinstance(data, Mapping) else {}

    async def stream_sse(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        cancel: CancellationToken | None = None,
        is_committed: Callable[[], bool] | None = None,
        on_retry: Callable[[], None] | None = None,
    ) -> AsyncIterator[SSEMessage]:
        """Yield parsed SSE messages; retries safely until visible output is committed."""
        url = f"{self.base_url}{path}"
        attempt = 0
        while True:
            if cancel is not None:
                cancel.raise_if_cancelled()
            emitted_any = False
            try:
                async with self._client.stream("POST", url, headers=self.headers, json=payload) as resp:
                    if resp.status_code >= 400:
                        body = (await resp.aread()).decode("utf-8", errors="replace")
                        self._raise_for_status(resp.status_code, body)
                    async for msg in self._iter_sse_with_watchdog(resp, cancel=cancel):
                        if is_committed is None and msg.event not in {
                            "response.created",
                            "response.in_progress",
                            "ping",
                        }:
                            emitted_any = True
                        yield msg
                        if is_committed is not None and is_committed():
                            emitted_any = True
                return
            except RunCancelledError:
                raise
            except ProviderError as exc:
                committed = is_committed() if is_committed is not None else emitted_any
                if committed or not exc.retryable or attempt >= self.max_retries:
                    raise
                if on_retry is not None:
                    on_retry()
                await self._sleep_backoff(attempt, cancel)
                attempt += 1
            except httpx.RequestError as exc:
                committed = is_committed() if is_committed is not None else emitted_any
                wrapped = ProviderTransportError(self.redactor.redact_text(str(exc)), retryable=True)
                if committed or attempt >= self.max_retries:
                    raise wrapped from exc
                if on_retry is not None:
                    on_retry()
                await self._sleep_backoff(attempt, cancel)
                attempt += 1

    async def _iter_sse_with_watchdog(
        self,
        resp: httpx.Response,
        *,
        cancel: CancellationToken | None,
    ) -> AsyncIterator[SSEMessage]:
        """Parse SSE while ignoring keepalive comments (`: ...\\n\\n`) for the stall timer."""
        line_iter = resp.aiter_lines().__aiter__()
        event_name = ""
        data_lines: list[str] = []

        while True:
            line = await self._next_line(line_iter, cancel=cancel, ignore_blank=not data_lines)
            if line is None:
                if data_lines:
                    yield SSEMessage(event=event_name or "message", data="\n".join(data_lines))
                return

            # Empty line dispatches accumulated SSE event.
            if line == "":
                if data_lines:
                    yield SSEMessage(event=event_name or "message", data="\n".join(data_lines))
                    event_name = ""
                    data_lines = []
                continue

            # Keepalive comments (e.g. ': ping') must NOT satisfy the stall watchdog!
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").lstrip())

    async def _next_line(
        self,
        line_iter: AsyncIterator[str],
        *,
        cancel: CancellationToken | None,
        ignore_blank: bool = False,
    ) -> str | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.stall_timeout if self.stall_timeout > 0 else None

        while True:
            remaining = (deadline - loop.time()) if deadline is not None else None
            if remaining is not None and remaining <= 0:
                raise ProviderStallError(
                    f"Provider stream stalled with no content for {self.stall_timeout:.1f}s",
                    retryable=True,
                )

            next_task: asyncio.Task[str] = asyncio.create_task(line_iter.__anext__())  # type: ignore[arg-type]
            cancel_task = asyncio.create_task(cancel.wait()) if cancel is not None else None
            wait_set: set[asyncio.Task[Any]] = {next_task}
            if cancel_task is not None:
                wait_set.add(cancel_task)
            try:
                done, _ = await asyncio.wait(
                    wait_set,
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if cancel_task is not None and cancel_task in done:
                    next_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                        await next_task
                    raise RunCancelledError(cancel.reason if cancel else "cancelled")
                if next_task not in done:
                    next_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                        await next_task
                    raise ProviderStallError(
                        f"Provider stream stalled with no content for {self.stall_timeout:.1f}s",
                        retryable=True,
                    )
                try:
                    line = next_task.result()
                except StopAsyncIteration:
                    return None
                # Ignore comment keepalives (and trailing blank line of ': keepalive\n\n')
                # without resetting deadline!
                if line.startswith(":") or (ignore_blank and line == ""):
                    continue
                return line
            finally:
                if cancel_task is not None and not cancel_task.done():
                    cancel_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await cancel_task

    def _raise_for_status(self, status_code: int, body: str) -> None:
        if status_code < 400:
            return
        readable = self.redactor.redact_text(_extract_readable_error(body))
        lower_raw = body.casefold()
        if status_code in {401, 403}:
            raise ProviderAuthError(
                f"HTTP {status_code}: {readable}", status_code=status_code, retryable=False
            )
        if status_code == 429:
            raise ProviderRateLimitError(
                f"HTTP 429: {readable}", status_code=429, retryable=True
            )
        if any(marker in lower_raw for marker in _NON_RETRYABLE_ERROR_MARKERS):
            raise ProviderError(
                f"HTTP {status_code}: {readable}", status_code=status_code, retryable=False
            )
        if status_code >= 500 and status_code != 501:
            raise ProviderTransportError(
                f"HTTP {status_code}: {readable}", status_code=status_code, retryable=True
            )
        raise ProviderError(f"HTTP {status_code}: {readable}", status_code=status_code, retryable=False)

    async def _sleep_backoff(self, attempt: int, cancel: CancellationToken | None) -> None:
        delay = min(self.backoff_max, self.backoff_base * (2**attempt))
        if delay <= 0:
            return
        if cancel is None:
            await asyncio.sleep(delay)
            return
        try:
            await asyncio.wait_for(cancel.wait(), timeout=delay)
            raise RunCancelledError(cancel.reason or "cancelled")
        except TimeoutError:
            return
